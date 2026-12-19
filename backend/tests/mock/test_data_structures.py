"""
Unit tests for the scraper's scheduling primitives:
  Priority         — ordering of the scrape priority levels
  ScraperScheduler — priority-queue dispatcher

(Caching is covered in test_caching.py.)
"""
import asyncio
import pytest

from services.scraper_service import Priority, ScraperScheduler


# Priority enum

class TestPriority:

    def test_ordering(self):
        assert Priority.P1_USER_REQUEST < Priority.P2_RETRY
        assert Priority.P2_RETRY < Priority.P3_PREFETCH
        assert Priority.P3_PREFETCH < Priority.P4_CACHE_REFRESH
        assert Priority.P4_CACHE_REFRESH < Priority.P5_BACKGROUND

    def test_p1_is_min(self):
        all_p = [Priority.P1_USER_REQUEST, Priority.P2_RETRY,
                 Priority.P3_PREFETCH, Priority.P4_CACHE_REFRESH, Priority.P5_BACKGROUND]
        assert min(all_p) == Priority.P1_USER_REQUEST

    def test_p5_is_max(self):
        all_p = [Priority.P1_USER_REQUEST, Priority.P2_RETRY,
                 Priority.P3_PREFETCH, Priority.P4_CACHE_REFRESH, Priority.P5_BACKGROUND]
        assert max(all_p) == Priority.P5_BACKGROUND

    def test_heap_ordering(self):
        """Items placed in a heap should come out P1-first."""
        import heapq
        items = [
            (Priority.P5_BACKGROUND, 5, "low"),
            (Priority.P1_USER_REQUEST, 1, "high"),
            (Priority.P3_PREFETCH, 3, "mid"),
        ]
        heap = items[:]
        heapq.heapify(heap)
        assert heapq.heappop(heap)[2] == "high"
        assert heapq.heappop(heap)[2] == "mid"
        assert heapq.heappop(heap)[2] == "low"


# ScraperScheduler (async)

class TestScraperScheduler:

    @pytest.mark.asyncio
    async def test_submit_resolves_future(self):
        from unittest.mock import patch
        scheduler = ScraperScheduler(num_workers=1)
        fake_result = {"url": "https://example.com", "markdown": "hello", "jsonld": {}}

        with patch("services.scraper_service._fetch_one_sync", return_value=fake_result):
            future = await scheduler.submit("https://example.com", Priority.P1_USER_REQUEST)
            result = await asyncio.wait_for(future, timeout=5.0)

        assert result["markdown"] == "hello"

    @pytest.mark.asyncio
    async def test_worker_failure_resolves_with_empty_result(self):
        """A crashing fetch must not leave the caller waiting forever."""
        from unittest.mock import patch
        scheduler = ScraperScheduler(num_workers=1)

        with patch("services.scraper_service._fetch_one_sync", side_effect=RuntimeError("boom")):
            future = await scheduler.submit("https://broken.example/p-123456", Priority.P1_USER_REQUEST)
            result = await asyncio.wait_for(future, timeout=5.0)

        assert result["markdown"] == ""

    @pytest.mark.asyncio
    async def test_p1_processed_before_p5(self):
        """P1 items enqueued after P5 items must emerge first from the min-heap."""
        import heapq
        # Simulate the heap ordering directly (without running real workers)
        heap = []
        heapq.heappush(heap, (Priority.P5_BACKGROUND, 1, "background-url"))
        heapq.heappush(heap, (Priority.P1_USER_REQUEST, 2, "user-url"))
        first = heapq.heappop(heap)
        assert first[2] == "user-url"
