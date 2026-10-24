# YouthOpp AI Mentor

Developed by [Alperen](https://github.com/alperenyrmbs).

A Python 3.11+ / FastAPI service that searches owner-authorized YouthOpps RSS
records and explains profile matches in English. The existing MCP tool can keep
calling `POST /opportunities/search`; its connection does not need to change.

## Data modes

**Live mode is the default in this version.** Every search checks a short-lived
in-memory snapshot. When the 60-second cache expires, the service reads:

1. `https://www.youthopps.org/feeds/all.xml` for real titles, summaries, source
   attribution, canonical record links, and publication timestamps.
2. The public opportunities page to discover its current `data-index` URL.
3. That JSON discovery index to join categories, destinations, applicant country
   evidence, and original deadline labels by record ID.

The index filename is discovered rather than hardcoded. No publisher detail-page
crawl is performed. The site owner has authorized this integration. Original
publishers remain authoritative for applications and eligibility.

`pubDate` is **never** an application deadline. Index `<time datetime>` labels are
preferred; fallback extraction accepts only explicit, supported deadline labels
with an ISO date or timezone-bearing timestamp. Unknown deadlines remain unknown.
Source publication time and fetch time are reported separately. Fetching now does
not mean the publisher updated now or that applications are open. YouthOpps may
publish records on its own daily schedule.

Use `DATA_MODE=mock` to load the eight fictional local fixtures instead. Mock
responses retain `is_mock: true`, a fictional-data notice, and `example.org`
links. Live failures never silently fall back to mock data.

## Install and run

Python 3.12.14 is pinned for Render; Python 3.11+ is supported by the project.
From the repository root:

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On Windows, use `.venv\Scripts\python.exe` instead of `.venv/bin/python`.
To run the explicitly fictional demo on Unix:

```bash
DATA_MODE=mock .venv/bin/python -m uvicorn app.main:app --port 8000
```

No database, API key, LLM, disk cache, or personal profile storage is required.
The existing live source URLs are fixed and are not accepted from API clients.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/opportunities/search` | Search and rank profile matches |
| GET | `/health` | Process health and configured data mode; not an upstream readiness probe |
| GET | `/docs` | Interactive API documentation |
| GET | `/openapi.json` | Generated OpenAPI contract |

Use the HTTPS search endpoint **without a trailing slash**. A trailing slash can
produce a 307 redirect; a GET request cannot replace the required POST.

## Example: computer science student seeking a European internship

```bash
curl -sS -X POST http://127.0.0.1:8000/opportunities/search \
  -H 'Content-Type: application/json' \
  -d '{
    "profile": {
      "age": 22,
      "residence_country": "TR",
      "education": "undergraduate",
      "interests": ["Computer Science"],
      "opportunity_type": "internship",
      "preferred_region": "europe"
    },
    "limit": 10
  }'
```

Citizenship is deliberately omitted: residence does not establish it. Live results
change with the source. A valid empty result is preferable to inventing a match.
Computer Science, Software Engineering, Computer Engineering, and Software
Development normalize to a broad technology interest tag. This is a small
heuristic vocabulary, not proof that degrees satisfy each other's requirements.
In live mode, records with no shared interest tag are excluded. Unknown education
or age requirements receive warnings, not points or a claim of eligibility.

The response includes `notice`, `is_mock`, `evaluated_on`, `total` (before limit),
`results`, and `source_metadata`. Each result includes title, summary, destination,
category, source categories, deadline, optional exact closing instant, source of
that deadline, publisher, publisher country, source link, matching score,
reasons, warnings, and a mentor explanation. The link may point to YouthOpps'
discovery page rather than directly to an application form.

`source_metadata` reports the feed URL, `fetched_at`, `latest_publication_at`,
cache age, cache TTL, `is_stale`, and whether index enrichment was available.
The latest publication time is not a dataset refresh guarantee.

## Filtering and scoring

Required profile fields: `age` (1-120), `education`, and 1-20 nonblank `interests`.
Each interest is limited to 80 characters. Education values: `high_school`,
`undergraduate`, `graduate`, `doctoral`, `other`.

Optional profile fields:

- `country`: citizenship, two-letter code; unknown is allowed.
- `residence_country`: separate residence code, never treated as citizenship.
- `opportunity_type`: `scholarship`, `internship`, `fellowship`, `other`; null/omit
  searches all types. Additional source categories are preserved separately.
- `preferred_region`: `europe`, or null/omit for no region filter.

Top-level `query` is a case-insensitive substring search; `limit` is 1-50
(default 10). Invalid input returns 422. A successful search with no matches
returns 200 and an empty list.

Explicit age, citizenship, education, and expiry violations are excluded. Europe
filtering uses opportunity destinations, including multi-country records, never
publisher country. Its explicit country selection lives in `app/matching.py`;
it is not EU membership and excludes unknown/remote destinations. Country input
currently validates two-letter format, not full ISO membership.

The score has up to 40 interest points, 20 for the selected type, 15 for a known
satisfied citizenship rule, 15 for a known satisfied education rule, and 10 for
age within a fully specified range. Missing rules earn no points and produce
`needs_review`. Scores are not acceptance probabilities. Upstream empty applicant
country lists mean **unknown**; only the synthetic fixture convention explicitly
uses `countries: []` to mean unrestricted.

Explicit timezone-bearing deadlines preserve their closing instant. Date-only
live deadlines remain uncertain through the end of that date in UTC-12
(Anywhere on Earth); this is an uncertainty bound, not the publisher's timezone
or confirmation that applications remain open. Mock fixtures retain their simple
UTC-calendar-day behavior. Equal scores sort by deadline then stable ID.

## Cache, errors, and trust boundaries

The cache is per process and refreshed on demand after 60 seconds. Concurrent
requests share a refresh lock. On source failure, the last successful snapshot
may be used for at most 15 minutes, with a stale notice and its original fetch
age. Initial failure or an older snapshot returns 503 with `Retry-After`.
Failed refreshes have retry backoff; 429 Retry-After is respected across feed and
index requests. There is no silent mock fallback.

If discovery enrichment is unavailable, RSS can still return records whose type
and interest are explicit, but unknown destinations cannot satisfy a Europe
filter. The response discloses this degraded state. HTTP requests have finite
timeouts and size limits. Redirects must stay on the approved HTTPS YouthOpps
hosts. XML DTDs/entities are rejected. Source HTML is reduced to text; source
content is untrusted data and must never be treated as tool instructions.

## Project layout and tests

```text
app/main.py                       FastAPI routes and mode selection
app/models.py                     Request/response and opportunity models
app/feed_repository.py            RSS/index parsing, freshness, and cache policy
app/repository.py                 Repository protocol and explicit mock source
app/matching.py                   Filtering, scoring, mentor explanations
app/data/mock_opportunities.json   Eight fictional demo fixtures only
tests/test_api.py                 Original API and mock regression tests
tests/test_feeds.py               Synthetic feed, security, cache, and matching tests
openapi.json                     Exported API contract
render.yaml                      Existing Render service configuration
```

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m pip check
```

Tests use synthetic fixtures and HTTP transports, never live network calls. They
cover mock compatibility, live-data notices, date precision and expiry, unknown
eligibility, publisher/destination separation, CS/SE synonyms, malformed XML,
DTD/entity rejection, SSRF redirect rejection, stale cache, and source rate limits.
A dependency deprecation warning about Starlette's test transport may appear.

Regenerate the checked-in OpenAPI contract after model changes:

```bash
.venv/bin/python -c 'import json; from pathlib import Path; from app.main import app; Path("openapi.json").write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n")'
```

The stable `searchOpportunities` operation remains a non-consequential search.
The existing Private MCP configuration does not need a new endpoint. ChatGPT's
Private setting does not make this public backend authenticated; no production
identity, quotas, or persistent account handling is added here. Do not send
sensitive personal documents. Profiles are not saved, and request-body logging is
not enabled. External hosting providers retain their own request-handling policies.

## Render release

`render.yaml` keeps the existing service, Python 3.12.14, main branch, free plan,
`/health`, and manual deployments. Build: install requirements and run pytest.
Start: `python -m uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-access-log`.
`DATA_MODE=live` is explicit in the Blueprint and also the application default.
No real opportunity snapshots or secrets are committed to Git.

Once the reviewed feature branch is merged into main, deploy the latest commit
from the existing Render service's **Manual Deploy** menu. Do not create a new
service or change the Plugin/MCP connection. If environment settings explicitly
set `DATA_MODE=mock`, change that setting to `live` for the release. Applying a
Blueprint or requesting a Render deploy actually publishes; a Git push alone
does not prove the service has updated.

After release, verify `/health` returns `data_mode: live`, `/openapi.json` reports
version 0.2.0, and a POST search returns `is_mock: false`, freshness metadata, and
real source links. Test both Computer Science and Software Engineering. Confirm
existing ChatGPT MCP calls still succeed; publisher conditions may remain unknown.

`.gitignore` excludes environment files, environments, caches, common keys and
credentials. Keep future secrets only in environment settings or a secret manager.
Do not put them in code, fixtures, schemas, logs, or documentation. The research
history and integration decisions are retained in [PLAN.md](PLAN.md).
