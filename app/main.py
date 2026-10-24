from datetime import date, datetime, timezone

from fastapi import Depends, FastAPI, HTTPException
from functools import lru_cache
import os

from .feed_repository import FeedRepository, SourceUnavailable

from .matching import recommend
from .models import SearchRequest, SearchResponse
from .repository import MockRepository, OpportunityRepository

MOCK_NOTICE = 'DEMO: All opportunities are fictional mock records, not real listings or application links.'
LIVE_NOTICE = 'Live YouthOpps RSS discovery records, refreshed on demand with a short cache. Verify deadlines and eligibility with the publisher; a recent fetch does not guarantee applications are open.'
app = FastAPI(
    title='YouthOpp AI Mentor', version='0.2.0',
    description='Search YouthOpps RSS or explicitly configured mock data. Profiles are not stored. Scores are not acceptance probabilities.',
)


@lru_cache
def get_repository() -> OpportunityRepository:
    mode = os.getenv('DATA_MODE', 'live')
    if mode == 'mock':
        return MockRepository()
    if mode != 'live':
        raise RuntimeError('DATA_MODE must be live or mock.')
    return FeedRepository()


def get_today() -> date:
    return datetime.now(timezone.utc).date()


@app.get('/health', operation_id='getHealth')
def health(repository: OpportunityRepository = Depends(get_repository)) -> dict[str, str]:
    return {'status': 'ok', 'data_mode': getattr(repository, 'mode', 'mock')}


@app.post('/opportunities/search', response_model=SearchResponse,
          operation_id='searchOpportunities', summary='Rank opportunities for a profile',
          description=LIVE_NOTICE, openapi_extra={'x-openai-isConsequential': False})
def search_opportunities(
    request: SearchRequest,
    repository: OpportunityRepository = Depends(get_repository),
    today: date = Depends(get_today),
) -> SearchResponse:
    try:
        items = repository.list_opportunities()
    except SourceUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error), headers={'Retry-After': str(error.retry_after)}) from error
    results = recommend(items, request, today)
    mock = getattr(repository, 'mode', 'mock') == 'mock'
    metadata = repository.metadata() if hasattr(repository, 'metadata') else {}
    notice = MOCK_NOTICE if mock else LIVE_NOTICE
    if metadata.get('is_stale'):
        notice += ' The source refresh failed; this response uses a previous snapshot.'
    if not mock and not metadata.get('index_enrichment_available'):
        notice += ' Discovery enrichment is unavailable; missing destinations, types and eligibility remain unknown.'
    return SearchResponse(notice=notice, is_mock=mock, evaluated_on=today,
                          total=len(results), results=results[:request.limit], source_metadata=metadata)
