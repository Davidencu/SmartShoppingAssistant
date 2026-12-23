"""Rejected picks are replaced by the next best approved candidates (no network)."""
import json
from types import SimpleNamespace

from services import openai_router, scoring_service


def _products(n):
    return [{"rank": i, "title": f"Product {i}", "url": f"https://shop.ro/p/{i}"} for i in range(1, n + 1)]


def _fake_client(denied: set[int], total: int):
    verdicts = [
        {"index": i, "verdict": "denied" if i in denied else "approved"} for i in range(1, total + 1)
    ]
    message = SimpleNamespace(content=json.dumps({"verdicts": verdicts}))
    response = SimpleNamespace(choices=[SimpleNamespace(message=message)])
    create = lambda **kwargs: response  # noqa: E731
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def test_denied_picks_are_replaced_by_next_best(monkeypatch):
    monkeypatch.setattr(openai_router, "_openai_client", _fake_client({1, 2}, 8))
    result = openai_router.sanity_check_products(_products(8), "headphones", None, limit=3)
    assert [p["title"] for p in result] == ["Product 3", "Product 4", "Product 5"]
    assert [p["rank"] for p in result] == [1, 2, 3]  # renumbered after replacement


def test_fewer_approved_than_limit_returns_what_is_left(monkeypatch):
    monkeypatch.setattr(openai_router, "_openai_client", _fake_client(set(range(1, 7)), 8))
    result = openai_router.sanity_check_products(_products(8), "headphones", None, limit=3)
    assert [p["title"] for p in result] == ["Product 7", "Product 8"]


def test_all_denied_returns_empty(monkeypatch):
    monkeypatch.setattr(openai_router, "_openai_client", _fake_client(set(range(1, 9)), 8))
    assert openai_router.sanity_check_products(_products(8), "headphones", None, limit=3) == []


def test_without_openai_returns_first_limit_unchanged(monkeypatch):
    monkeypatch.setattr(openai_router, "_openai_client", None)
    result = openai_router.sanity_check_products(_products(8), "headphones", None, limit=3)
    assert [p["title"] for p in result] == ["Product 1", "Product 2", "Product 3"]


def test_no_limit_keeps_old_behaviour(monkeypatch):
    monkeypatch.setattr(openai_router, "_openai_client", _fake_client({2}, 3))
    result = openai_router.sanity_check_products(_products(3), "headphones", None)
    assert [p["title"] for p in result] == ["Product 1", "Product 3"]


def test_scorer_returns_more_candidates_when_asked():
    records = [
        {"url": f"https://shop.ro/pd/{i}", "markdown": "x" * 300, "has_buy_button": True,
         "jsonld": {"name": f"P{i}", "price": 100 + i, "currency": "RON", "availability": "In Stock"}}
        for i in range(8)
    ]
    assert len(scoring_service.score_and_rank_products(records, "t", 1000.0, "RON")) == 3
    assert len(scoring_service.score_and_rank_products(records, "t", 1000.0, "RON", limit=8)) == 8
