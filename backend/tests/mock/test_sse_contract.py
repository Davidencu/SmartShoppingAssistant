"""
Backend ↔ frontend contract for the chat stream.

`POST /search/chat` answers with Server-Sent Events that the website's
`sendChatMessage` (frontend/lib/api.ts) parses. This test records what the real
endpoint emits for a deterministic search and compares it with the fixture the
frontend test (frontend/__tests__/api/sendChatMessage.contract.test.ts) replays
through the real parser. If the backend changes the stream format this fails and
tells you to refresh the fixture:

    UPDATE_SSE_FIXTURE=1 python -m pytest tests/mock/test_sse_contract.py
"""
import json
import os
from pathlib import Path
from unittest.mock import MagicMock

FIXTURE = Path(__file__).resolve().parents[3] / "frontend/__tests__/fixtures/chat_stream.sse"


def _record_stream(client, mock_supabase, auth_token, mocker) -> str:
    profile = MagicMock()
    profile.data = {"city": "Cluj-Napoca", "country": "Romania"}
    (mock_supabase.table.return_value.select.return_value
     .eq.return_value.single.return_value.execute.return_value) = profile

    mocker.patch("services.gemini_service.classify_intent", return_value={
        "intent": "SEARCH", "reply": None,
        "collected_params": {"category": "Frigider", "budget": "sub 2500 lei", "budget_max": 2500.0,
                             "budget_currency": "RON", "preference": "congelator inclus"},
        "localized_search_query": "frigider cu congelator", "local_domains": ["emag.ro"],
        "language_code": "ro",
    })
    mocker.patch("services.gemini_service.generate_embedding", return_value=[0.1] * 768)
    mocker.patch("services.cache_service.lookup_cache", return_value=[{
        "rank": 1, "title": "Frigider Arctic AK60366M40NFMT", "url": "https://emag.ro/frigider-arctic-123456",
        "price": 1999.0, "currency": "RON", "image_url": None,
        "scores": {"cost_efficiency": 90.0, "quality_confidence": 80.0, "logistics": 75.0, "trust": 85.0},
        "value_score": 84.5, "reasoning": "Preț bun, în stoc, livrare rapidă.",
    }])

    resp = client.post(
        "/search/chat",
        json={"messages": [{"role": "user", "content": "frigider sub 2500 lei cu congelator"}]},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    return resp.text


def test_chat_stream_matches_frontend_fixture(client, mock_supabase, auth_token, mocker):
    stream = _record_stream(client, mock_supabase, auth_token, mocker)

    if os.environ.get("UPDATE_SSE_FIXTURE"):
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(stream, encoding="utf-8", newline="")

    assert FIXTURE.exists(), "fixture missing — run with UPDATE_SSE_FIXTURE=1"
    assert stream == FIXTURE.read_text(encoding="utf-8"), (
        "The chat stream changed. If intended, refresh the fixture with "
        "UPDATE_SSE_FIXTURE=1 and make sure frontend/lib/api.ts still parses it."
    )


def test_stream_shape_the_frontend_relies_on(client, mock_supabase, auth_token, mocker):
    stream = _record_stream(client, mock_supabase, auth_token, mocker)

    events = [json.loads(line[6:]) for line in stream.splitlines() if line.startswith("data: ")]
    assert events, "no events"
    # Every event is a status (with a message) except the last, which is the result.
    assert all(e["type"] == "status" and isinstance(e["message"], str) for e in events[:-1])
    last = events[-1]
    assert last["type"] == "result"
    # Fields declared by ChatResponse in frontend/lib/api.ts
    assert set(last["data"]) >= {
        "intent", "reply", "products", "collected_params", "from_cache", "fallback_message",
    }
    assert set(last["data"]["products"][0]) >= {
        "rank", "title", "url", "price", "currency", "image_url", "scores", "value_score", "reasoning",
    }
    assert set(last["data"]["products"][0]["scores"]) == {
        "cost_efficiency", "quality_confidence", "logistics", "trust",
    }
    # Each event is "data: {json}" followed by a blank line.
    assert stream.endswith("\n\n")
