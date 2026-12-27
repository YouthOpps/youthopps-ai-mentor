"""Opt in with RUN_LIVE=1 in the separate live client environment."""
import os
import pytest


@pytest.mark.skipif(os.getenv("RUN_LIVE") != "1", reason="requires live YouthOpps")
def test_live_search():
    import asyncio
    from live_search import search

    data = asyncio.run(search(destination="DE", category="internships",
                              knownDeadlineOnly=True, limit=5))
    assert data["generated"]
    assert len(data["results"]) <= 5
    for item in data["results"]:
        assert "DE" in item["destinations"]
        assert "internships" in item["categories"]
        assert item["deadline"]
        assert item["url"].startswith("https://youthopps.org/")
    assert asyncio.run(search(query="zzzz-no-listing-453974zzzz"))["results"] == []
