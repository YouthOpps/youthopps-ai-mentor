"""Read owner-authorized RSS and its public discovery index without crawling details."""
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import json
import re
from threading import Lock
import time
from xml.etree.ElementTree import ParseError
from urllib.parse import urljoin, urlparse

from defusedxml import ElementTree
import httpx

from .models import Category, Eligibility, Opportunity

FEED_URL = 'https://www.youthopps.org/feeds/all.xml'
LISTING_URL = 'https://www.youthopps.org/opportunities/'
ALLOWED_HOSTS = {'www.youthopps.org', 'youthopps.org'}
MAX_BYTES = 32 * 1024 * 1024
CATEGORY_MAP = {'scholarships': Category.scholarship, 'internships': Category.internship,
                'fellowships': Category.fellowship}


class SourceUnavailable(RuntimeError):
    """The source could not supply a usable current or bounded-stale snapshot."""

    def __init__(self, message, retry_after=60):
        super().__init__(message)
        self.retry_after = retry_after


class SourceRateLimited(SourceUnavailable):
    """Honor a host-wide rate limit instead of silently retrying enrichment."""


class PageFields(HTMLParser):
    def __init__(self):
        super().__init__()
        self.index = None
        self.deadline = None
        self.text = []

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if fields.get('data-index') and self.index is None:
            self.index = fields['data-index']
        if tag == 'time' and fields.get('datetime') and self.deadline is None:
            self.deadline = fields['datetime']

    def handle_data(self, data):
        self.text.append(data)


def plain_text(value):
    parser = PageFields()
    parser.feed(value or '')
    return ' '.join(' '.join(parser.text).split())


def safe_url(url):
    parsed = urlparse(url)
    if parsed.scheme != 'https' or parsed.hostname not in ALLOWED_HOSTS or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise SourceUnavailable('The source returned an unsupported URL.')
    return url


def parse_deadline(value):
    """Preserve calendar dates and explicit timezone-bearing closing instants."""
    if not value:
        return None, None
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            return date.fromisoformat(value), None
        instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if instant.tzinfo is not None:
            return instant.date(), instant.astimezone(timezone.utc)
    except (ValueError, TypeError):
        pass
    return None, None


def description_deadline(text):
    # Require an explicit deadline label; never use pubDate, an academic year, or an arbitrary date.
    label = r'(?:^|[.!?;\n]\s*)(?:(?:application deadline|deadline|closing date|termin zgłoszeń|termin składania wniosków)\s*:\s*|apply by\s+)'
    timestamp = r'(\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?)(?![\dT])'
    match = re.search(label + timestamp, text, re.I)
    return parse_deadline(match.group(1)) if match else (None, None)


def interest_tags(text):
    text = text.casefold()
    tags = []
    patterns = {
        'technology': r'\b(?:computer science|computer engineering|software|programming|developer|computing|informatics|technology|web development)\b',
        'ai': r'\b(?:artificial intelligence|machine learning|ai)\b',
        'research': r'\bresearch\b', 'climate': r'\b(?:climate|environmental)\b',
        'education': r'\b(?:education|teaching)\b',
    }
    for tag, pattern in patterns.items():
        if re.search(pattern, text):
            tags.append(tag)
    return tags


class FeedRepository:
    mode = 'live'

    def __init__(self, client=None, ttl=60, stale_ttl=900, clock=time.monotonic):
        self.client = client
        self.ttl = ttl
        self.stale_ttl = stale_ttl
        self.clock = clock
        self.lock = Lock()
        self._items = None
        self._loaded_at = None
        self._fetched_at = None
        self._latest_publication = None
        self._stale = False
        self._index_available = False
        self._next_retry = 0

    def _read(self, client, url):
        for _ in range(4):
            safe_url(url)
            with client.stream('GET', url, headers={'User-Agent': 'YouthOpp-AI-Mentor/1.0', 'Accept': 'application/rss+xml, application/json, text/html'}) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    url = urljoin(url, response.headers.get('location', ''))
                    continue
                if response.status_code == 429:
                    retry_after = response.headers.get('Retry-After', '')
                    try:
                        delay = int(retry_after)
                    except ValueError:
                        try:
                            delay = int((parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds())
                        except (ValueError, TypeError, IndexError):
                            delay = 60
                    raise SourceRateLimited('The source rate limit requires a later retry.', retry_after=max(60, delay))
                response.raise_for_status()
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise SourceUnavailable('The source response exceeded the size limit.')
                    chunks.append(chunk)
                return b''.join(chunks)
        raise SourceUnavailable('The source returned too many redirects.')

    def _load(self, client):
        root = ElementTree.fromstring(self._read(client, FEED_URL), forbid_dtd=True, forbid_entities=True, forbid_external=True)
        channel = root.find('channel')
        if channel is None or root.tag != 'rss':
            raise SourceUnavailable('The source did not return RSS 2.0.')
        index, index_available = {}, False
        try:
            page = PageFields()
            page.feed(self._read(client, LISTING_URL).decode('utf-8'))
            if not page.index:
                raise SourceUnavailable('Discovery index is missing.')
            rows = json.loads(self._read(client, urljoin(LISTING_URL, page.index)))
            if not isinstance(rows, list):
                raise SourceUnavailable('Invalid discovery index.')
            index = {row['id']: row for row in rows if isinstance(row, dict) and isinstance(row.get('id'), str)}
            index_available = True
        except (httpx.HTTPError, ValueError, SourceUnavailable, UnicodeError) as error:
            if isinstance(error, SourceRateLimited):
                raise
            # RSS remains useful; unknown destinations must not become publisher countries.
            pass
        items, seen, publications = [], set(), []
        for element in channel.findall('item')[:20000]:
            title = plain_text(element.findtext('title'))
            link = element.findtext('link', '').strip()
            try:
                safe_url(link)
            except (SourceUnavailable, ValueError):
                continue
            identifier = urlparse(link).path.rstrip('/').rsplit('/', 1)[-1]
            if not title or not identifier or identifier in seen:
                continue
            seen.add(identifier)
            description = plain_text(element.findtext('description'))
            row = index.get(identifier, {})
            categories = row.get('category', [])
            if isinstance(categories, str):
                categories = [categories]
            if not isinstance(categories, list):
                categories = []
            categories = [x for x in categories if isinstance(x, str)]
            category = next((CATEGORY_MAP[x] for x in categories if x in CATEGORY_MAP), Category.other)
            if category == Category.other:
                # Only explicit English type words are classified; publisher-country categories are never used.
                words = (title + ' ' + description).casefold()
                for term, kind in CATEGORY_MAP.items():
                    if re.search(r'\b' + term.rstrip('s') + r's?\b', words):
                        category = kind
                        break
            destinations = row.get('destination', [])
            destinations = [c for c in destinations if isinstance(c, str) and re.fullmatch(r'[A-Z]{2}', c)] if isinstance(destinations, list) else []
            countries = row.get('eligible', [])
            countries = [c for c in countries if isinstance(c, str) and re.fullmatch(r'[A-Z]{2}', c)] if isinstance(countries, list) else []
            html_fields = PageFields()
            html_fields.feed(row.get('html', '') if isinstance(row.get('html', ''), str) else '')
            deadline, instant = parse_deadline(html_fields.deadline)
            deadline_source = 'discovery_index' if deadline else None
            if deadline is None:
                deadline, instant = description_deadline(description)
                deadline_source = 'rss_description' if deadline else None
            publisher = next((e.text for e in element.findall('category') if e.get('domain') == 'publisher-country'), None)
            publication = None
            try:
                publication = parsedate_to_datetime(element.findtext('pubDate', ''))
                if publication.tzinfo is None:
                    publication = None
            except (ValueError, TypeError, IndexError):
                pass
            if publication:
                publications.append(publication)
            items.append(Opportunity(
                id=identifier, title=title, description=description,
                country=destinations[0] if destinations else 'Unknown', host_countries=destinations,
                publisher_country=publisher if publisher and re.fullmatch(r'[A-Z]{2}', publisher) else None,
                category=category, source_categories=categories,
                deadline=deadline, deadline_at=instant, deadline_source=deadline_source,
                interests=interest_tags(title + ' ' + description),
                eligibility=Eligibility(description='Only explicitly supplied conditions are available. Verify age, education, citizenship, residence, visa and work authorization with the publisher. ' + description, countries=countries or None),
                source_url=link, publisher=element.findtext('source'), published_at=publication,
                is_mock=False,
            ))
        if not items:
            raise SourceUnavailable('The source returned no usable opportunity records.')
        return items, max(publications) if publications else None, index_available

    def list_opportunities(self):
        with self.lock:
            age = self.clock() - self._loaded_at if self._loaded_at is not None else float('inf')
            if self._items is not None and age < self.ttl:
                return self._items
            if self.clock() < self._next_retry:
                if self._items is not None and age <= self.stale_ttl:
                    return self._items
                raise SourceUnavailable('YouthOpps is temporarily unavailable. Please try again later.', retry_after=max(1, int(self._next_retry - self.clock())))
            try:
                if self.client is not None:
                    items, publication, enriched = self._load(self.client)
                else:
                    with httpx.Client(timeout=httpx.Timeout(12, connect=5), follow_redirects=False) as client:
                        items, publication, enriched = self._load(client)
                self._items = items
                self._latest_publication = publication
                self._index_available = enriched
                self._loaded_at = self.clock()
                self._fetched_at = datetime.now(timezone.utc)
                self._stale = False
                self._next_retry = 0
            except (httpx.HTTPError, ValueError, SourceUnavailable, UnicodeError, ParseError) as error:
                self._next_retry = self.clock() + getattr(error, 'retry_after', 60)
                if self._items is None or age > self.stale_ttl:
                    raise SourceUnavailable('YouthOpps is temporarily unavailable. Please try again later.', retry_after=getattr(error, 'retry_after', 60)) from error
                self._stale = True
            return self._items

    def metadata(self):
        return {'source_url': FEED_URL, 'fetched_at': self._fetched_at,
                'latest_publication_at': self._latest_publication,
                'cache_age_seconds': round(max(0, self.clock() - self._loaded_at), 1) if self._loaded_at is not None else None,
                'cache_ttl_seconds': self.ttl, 'is_stale': self._stale,
                'index_enrichment_available': self._index_available}
