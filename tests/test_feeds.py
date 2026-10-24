"""Synthetic source fixtures: tests never call the live website."""
from datetime import date, datetime, timezone
import json

from fastapi.testclient import TestClient
import httpx
import pytest

from app.feed_repository import FeedRepository, FEED_URL, LISTING_URL, SourceUnavailable, description_deadline
from app.main import app, get_repository
from app.matching import recommend
from app.models import SearchRequest
from app.repository import MockRepository

FEED = b'''<rss version="2.0"><channel>
<item><title>Software Engineering Internship</title><link>https://youthopps.org/opportunity/sample-1/</link>
<guid>sample-1</guid><pubDate>Fri, 23 Oct 2026 18:00:39 GMT</pubDate>
<source url="https://youthopps.org/feeds/sources/sample.xml">Sample University</source>
<category domain="publisher-country">US</category><description>Fictional parser fixture. Deadline: 2099-11-13. Computer Science.</description></item>
</channel></rss>'''
INDEX = [{'id': 'sample-1', 'category': ['internships'], 'destination': ['DE', 'FR'],
          'eligible': ['unknown'], 'html': '<time datetime="2099-11-13">2099-11-13</time>'}]


def setup_source(feed=FEED, index=None, clock=lambda: 0):
    calls = []
    state = {'fail': False, 'index_fail': False}

    def handler(request):
        calls.append(str(request.url))
        if state['fail']:
            return httpx.Response(503)
        if str(request.url) == FEED_URL:
            return httpx.Response(200, content=feed)
        if state['index_fail']:
            return httpx.Response(503)
        if str(request.url) == LISTING_URL:
            return httpx.Response(200, text='<div data-index="/assets/collection.sample.json"></div>')
        return httpx.Response(200, json=INDEX if index is None else index)

    return FeedRepository(client=httpx.Client(transport=httpx.MockTransport(handler)), clock=clock), calls, state


def search_request(interest='Computer Science', region='europe'):
    return SearchRequest.model_validate({'profile': {'age': 22, 'residence_country': 'TR',
        'education': 'undergraduate', 'interests': [interest], 'opportunity_type': 'internship',
        'preferred_region': region}})


def test_feed_enrichment_preserves_distinct_countries_and_unknown_rules():
    repo, calls, _ = setup_source()
    item = repo.list_opportunities()[0]
    assert item.publisher_country == 'US'
    assert item.host_countries == ['DE', 'FR']
    assert item.country == 'DE'
    assert item.eligibility.countries is None
    assert item.eligibility.education_levels is None
    assert item.deadline == date(2099, 11, 13)
    assert item.deadline_source == 'discovery_index'
    assert item.published_at.year == 2026
    assert not item.is_mock and item.publisher == 'Sample University'
    results = recommend([item], search_request(), date(2026, 10, 24))
    assert results[0].score == 60
    assert results[0].eligibility_status == 'needs_review'
    assert 'mock opportunity' not in results[0].mentor_message
    assert len(calls) == 3


def test_no_index_does_not_invent_destination_from_publisher_country():
    repo, _, state = setup_source()
    state['index_fail'] = True
    item = repo.list_opportunities()[0]
    assert item.country == 'Unknown'
    assert item.publisher_country == 'US'
    assert item.deadline_source == 'rss_description'
    assert not repo.metadata()['index_enrichment_available']
    assert not recommend([item], search_request(), date(2026, 10, 24))


def test_pubdate_is_never_used_as_deadline():
    feed = FEED.replace(b'Deadline: 2099-11-13.', b'Program year 2099.')
    repo, _, _ = setup_source(feed, index=[])
    assert repo.list_opportunities()[0].deadline is None


def test_plain_text_and_duplicate_handling():
    feed = FEED.replace(b'Computer Science.', b'&lt;b&gt;Computer Science&lt;/b&gt;.')
    item_xml = feed.split(b'<channel>')[1].split(b'</channel>')[0]
    feed = feed.replace(b'</channel>', item_xml + b'</channel>')
    repo, _, _ = setup_source(feed)
    items = repo.list_opportunities()
    assert len(items) == 1
    assert '<b>' not in items[0].description


def test_short_cache_refresh_and_bounded_stale_failure():
    tick = [0]
    repo, calls, state = setup_source(clock=lambda: tick[0])
    assert repo.list_opportunities()
    tick[0] = 30
    repo.list_opportunities()
    assert len(calls) == 3
    tick[0] = 61
    state['fail'] = True
    assert repo.list_opportunities()
    assert repo.metadata()['is_stale']
    assert repo.metadata()['cache_age_seconds'] == 61
    failures = len(calls)
    tick[0] = 70
    repo.list_opportunities()
    assert len(calls) == failures
    tick[0] = 901
    with pytest.raises(SourceUnavailable):
        repo.list_opportunities()
    state['fail'] = False
    tick[0] = 1000
    repo.list_opportunities()
    assert not repo.metadata()['is_stale']


def test_initial_failure_returns_503_without_mock_fallback():
    repo, _, state = setup_source()
    state['fail'] = True
    app.dependency_overrides[get_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            result = client.post('/opportunities/search', json=search_request().model_dump(mode='json'))
        assert result.status_code == 503
        assert result.headers['retry-after'] == '60'
        assert 'temporarily unavailable' in result.json()['detail']
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize('feed', [b'<rss><broken', b'<html>not a feed</html>', b'<!DOCTYPE rss [<!ENTITY x "bad">]><rss><channel>&x;</channel></rss>'])
def test_invalid_or_unsafe_xml_is_a_source_error(feed):
    repo, _, _ = setup_source(feed)
    with pytest.raises(SourceUnavailable):
        repo.list_opportunities()


def test_redirect_to_untrusted_host_is_not_requested():
    calls = []
    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={'location': 'http://169.254.169.254/secret'})
    repo = FeedRepository(client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(SourceUnavailable):
        repo.list_opportunities()
    assert calls == [FEED_URL]


def test_rate_limit_honors_retry_after_without_repeated_requests():
    calls, tick = [], [0]
    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(429, headers={'Retry-After': '180'})
    repo = FeedRepository(client=httpx.Client(transport=httpx.MockTransport(handler)), clock=lambda: tick[0])
    with pytest.raises(SourceUnavailable) as error:
        repo.list_opportunities()
    assert error.value.retry_after == 180
    tick[0] = 61
    with pytest.raises(SourceUnavailable):
        repo.list_opportunities()
    assert calls == [FEED_URL]


@pytest.mark.parametrize('interest', ['Computer Science', 'Software Engineering', 'Computer Engineering'])
def test_computing_alias_regression(interest):
    result = recommend(MockRepository().list_opportunities(), search_request(interest), date(2026, 10, 24))
    assert [r.opportunity.id for r in result[:2]] == ['software-internship-de', 'software-internship-fr']
    assert [r.score for r in result[:2]] == [100, 100]


def test_real_unrelated_records_do_not_outrank_relevant_records():
    repo, _, _ = setup_source()
    item = repo.list_opportunities()[0]
    unrelated = item.model_copy(update={'id': 'aaa', 'interests': ['climate']})
    assert [r.opportunity.id for r in recommend([unrelated, item], search_request(), date(2026, 10, 24))] == ['sample-1']


def test_explicit_instant_and_date_only_aoe_expiry():
    repo, _, _ = setup_source()
    item = repo.list_opportunities()[0].model_copy(update={'deadline': date(2026, 10, 24)})
    assert recommend([item], search_request(), date(2026, 10, 25), now=datetime(2026, 10, 25, 11, 59, tzinfo=timezone.utc))
    assert not recommend([item], search_request(), date(2026, 10, 25), now=datetime(2026, 10, 25, 12, tzinfo=timezone.utc))
    item = item.model_copy(update={'deadline_at': datetime(2026, 10, 24, 15, tzinfo=timezone.utc)})
    assert not recommend([item], search_request(), date(2026, 10, 24), now=datetime(2026, 10, 24, 15, tzinfo=timezone.utc))


def test_live_response_discloses_snapshot_and_no_mock_claim():
    repo, _, _ = setup_source()
    app.dependency_overrides[get_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            result = client.post('/opportunities/search', json=search_request().model_dump(mode='json'))
            assert client.get('/health').json()['data_mode'] == 'live'
        assert result.status_code == 200
        data = result.json()
        assert data['is_mock'] is False
        assert data['source_metadata']['cache_ttl_seconds'] == 60
        assert data['source_metadata']['fetched_at']
        assert data['results'][0]['opportunity']['is_mock'] is False
    finally:
        app.dependency_overrides.clear()


def test_description_deadline_preserves_instant_and_rejects_negative_context():
    day, instant = description_deadline('Deadline: 2099-01-01T10:30:00+03:00')
    assert day == date(2099, 1, 1)
    assert instant == datetime(2099, 1, 1, 7, 30, tzinfo=timezone.utc)
    assert description_deadline('No deadline: 2099-01-01 is the programme start date.') == (None, None)
    assert description_deadline('The programme starts on 2099-01-01.') == (None, None)
    assert description_deadline('Deadline: 2099-01-01T10:30:00') == (None, None)


def test_malformed_category_values_do_not_crash_source_mapping():
    repo, _, _ = setup_source(index=[dict(INDEX[0], category=[{}, [], 'internships'])])
    assert repo.list_opportunities()[0].category.value == 'internship'


def test_enrichment_rate_limit_is_honored_host_wide():
    calls, tick = [], [0]
    def handler(request):
        calls.append(str(request.url))
        if str(request.url) == FEED_URL:
            return httpx.Response(200, content=FEED)
        return httpx.Response(429, headers={'Retry-After': '180'})
    repo = FeedRepository(client=httpx.Client(transport=httpx.MockTransport(handler)), clock=lambda: tick[0])
    with pytest.raises(SourceUnavailable) as error:
        repo.list_opportunities()
    assert error.value.retry_after == 180
    tick[0] = 61
    with pytest.raises(SourceUnavailable):
        repo.list_opportunities()
    assert calls == [FEED_URL, LISTING_URL]
