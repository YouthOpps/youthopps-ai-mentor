"""Data access boundary: a future permitted JSON adapter implements this interface."""
import json
from pathlib import Path
from typing import Protocol

from .models import Opportunity


class OpportunityRepository(Protocol):
    def list_opportunities(self) -> list[Opportunity]: ...


class MockRepository:
    mode = 'mock'

    def __init__(self, path: Path | None = None):
        self.path = path or Path(__file__).parent / 'data' / 'mock_opportunities.json'

    def list_opportunities(self) -> list[Opportunity]:
        rows = json.loads(self.path.read_text(encoding='utf-8'))
        opportunities = [Opportunity.model_validate(row) for row in rows]
        if any(not item.is_mock for item in opportunities):
            raise ValueError('MockRepository only accepts mock records.')
        return opportunities
