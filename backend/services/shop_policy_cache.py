"""
Per-shop policy cache (in memory, 24 h).

One entry per shop domain holds what we learn about that shop's rules:
  • shipping_url   — link to the shop's shipping/delivery page (found in the footer)
  • return_text    — text of the shop's return policy page (used by the trust score)

Entries expire after 24 h, so a failed lookup is retried the next day instead
of staying empty until the server restarts.
"""
import threading
import time
from typing import Any

TTL_SECONDS = 24 * 60 * 60
MAX_SHOPS = 500

_lock = threading.Lock()
_entries: dict[str, dict[str, Any]] = {}


def _expired(entry: dict[str, Any]) -> bool:
    return time.monotonic() - entry["created_at"] > TTL_SECONDS


def _live_entry(domain: str) -> dict[str, Any] | None:
    """Return the entry for `domain`, dropping it if expired. Caller holds the lock."""
    entry = _entries.get(domain)
    if entry is not None and _expired(entry):
        del _entries[domain]
        return None
    return entry


def _new_entry() -> dict[str, Any]:
    return {
        "created_at": time.monotonic(),
        "shipping_url": None,
        "return_text": None,
    }


def _make_room() -> None:
    """Keep the store bounded: drop the oldest shop. Caller holds the lock."""
    if len(_entries) >= MAX_SHOPS:
        oldest = min(_entries, key=lambda d: _entries[d]["created_at"])
        del _entries[oldest]


def reserve(domain: str) -> bool:
    """
    Claim `domain` for a policy lookup. Returns True for exactly one caller per
    24 h window: that caller must fetch the policy pages and call `put_policy`.
    Everyone else gets False and should just read what's there.
    """
    with _lock:
        if _live_entry(domain) is not None:
            return False
        _make_room()
        _entries[domain] = _new_entry()
        return True


def get(domain: str) -> dict[str, Any]:
    """Return {'shipping_url', 'return_text'} for the shop (None values if unknown)."""
    with _lock:
        entry = _live_entry(domain)
        if entry is None:
            return {"shipping_url": None, "return_text": None}
        return {"shipping_url": entry["shipping_url"], "return_text": entry["return_text"]}


def put_policy(domain: str, shipping_url: str | None, return_text: str | None) -> None:
    """Store the policy link and text found for a shop."""
    with _lock:
        entry = _live_entry(domain)
        if entry is None:
            _make_room()
            entry = _entries[domain] = _new_entry()
        entry["shipping_url"] = shipping_url
        entry["return_text"] = return_text


def clear() -> dict:
    with _lock:
        count = len(_entries)
        _entries.clear()
    return {"shop_policy_entries_cleared": count}
