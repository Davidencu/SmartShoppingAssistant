"""Page-type check, listing expansion, URL shape rule and proxy URL building (no network)."""
import json
from urllib.parse import unquote, urlparse

import pytest

from routers.search import _listing_expansion_urls, _pick_contenders
from services import page_type, scraper_service as sc
from services.scoring_service import is_purchasable


def _page(body: str = "", head: str = "", ld=None) -> str:
    script = f'<script type="application/ld+json">{json.dumps(ld)}</script>' if ld else ""
    return f"<html><head>{head}{script}</head><body>{body}</body></html>"


# ── classify_page ────────────────────────────────────────────────────────────

def test_product_jsonld_is_product():
    html = _page(ld={"@type": "Product", "name": "X", "offers": {"price": "10"}})
    assert page_type.classify_page(html) == page_type.PRODUCT


def test_product_inside_graph_is_product():
    html = _page(ld={"@graph": [{"@type": "WebSite"}, {"@type": "Product", "name": "X"}]})
    assert page_type.classify_page(html) == page_type.PRODUCT


def test_itemlist_is_listing():
    html = _page(ld={"@type": "ItemList", "itemListElement": []})
    assert page_type.classify_page(html) == page_type.LISTING


def test_collection_page_is_listing():
    html = _page(ld={"@type": "CollectionPage"})
    assert page_type.classify_page(html) == page_type.LISTING


def test_og_product_is_product():
    html = _page(head='<meta property="og:type" content="product">')
    assert page_type.classify_page(html) == page_type.PRODUCT


def test_many_prices_without_product_data_is_listing():
    body = " ".join(f"Casti {i} {100 + i} lei" for i in range(20))
    assert page_type.classify_page(_page(body=body)) == page_type.LISTING


def test_marketing_page_without_price_is_other():
    html = _page(body="Find your perfect Galaxy", head='<meta property="og:type" content="website">')
    assert page_type.classify_page(html) == page_type.OTHER


def test_website_page_with_price_is_not_other():
    html = _page(body="Casti 199 lei", head='<meta property="og:type" content="website">')
    assert page_type.classify_page(html, has_price=True) == page_type.UNKNOWN


def test_no_signal_is_unknown_and_empty_is_unknown():
    assert page_type.classify_page(_page(body="hello")) == page_type.UNKNOWN
    assert page_type.classify_page("") == page_type.UNKNOWN


# ── listing_links ────────────────────────────────────────────────────────────

def test_listing_links_prefers_itemlist_and_stays_on_shop():
    ld = {"@type": "ItemList", "itemListElement": [
        {"@type": "ListItem", "url": "https://shop.ro/p1"},
        {"@type": "ListItem", "item": {"url": "/p2"}},
        {"@type": "ListItem", "url": "https://other.com/p3"},
    ]}
    html = _page(ld=ld)
    links = page_type.listing_links(html, "https://www.shop.ro/casti", lambda u: False)
    assert links == ["https://shop.ro/p1", "https://www.shop.ro/p2"]


def test_listing_links_uses_anchors_with_predicate_and_limit():
    body = "".join(f'<a href="/pd/CODE{i}">x</a>' for i in range(10)) + '<a href="/about">a</a>'
    links = page_type.listing_links(
        _page(body=body), "https://shop.ro/casti", sc._is_strong_product_url, limit=4
    )
    assert len(links) == 4
    assert all("/pd/" in u for u in links)


# ── scrape result carries the page type ──────────────────────────────────────

def test_parse_html_marks_listing_and_keeps_links(monkeypatch):
    monkeypatch.setattr(sc.shop_policy_cache, "reserve", lambda d: False)
    body = "".join(f'<a href="/pd/CODE{i}">x</a> {100 + i} lei ' for i in range(20))
    result = sc._parse_html("https://shop.ro/casti", _page(body=body))
    assert result["jsonld"]["page_type"] == "listing"
    assert result["jsonld"]["listing_links"]


# ── contender filter + purchasable ───────────────────────────────────────────

def _rec(url, page_type_value, price=100):
    return {
        "url": url,
        "markdown": "x" * 300,
        "jsonld": {"page_type": page_type_value, "price": price, "availability": "In Stock"},
    }


def test_pick_contenders_drops_listing_and_other_pages():
    scraped = [_rec("a", "product"), _rec("b", "listing"), _rec("c", "other"), _rec("d", "unknown")]
    kept = {s["url"] for s in _pick_contenders(scraped, None)}
    assert kept == {"a", "d"}


def test_is_purchasable_rejects_listing():
    assert not is_purchasable({"jsonld": {"page_type": "listing", "availability": "In Stock"}})
    assert is_purchasable({"jsonld": {"page_type": "product", "availability": "In Stock"}})


def test_listing_expansion_caps_and_skips_known_urls():
    scraped = [
        {"jsonld": {"page_type": "listing", "listing_links": [f"https://s.ro/pd/{i}" for i in range(6)]}},
        {"jsonld": {"page_type": "product"}},
    ]
    urls = _listing_expansion_urls(scraped, exclude={"https://s.ro/pd/0"})
    assert urls == ["https://s.ro/pd/1", "https://s.ro/pd/2", "https://s.ro/pd/3"]


# ── URL shape rule ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "https://www.avstore.ro/casti-telefon/audio-technica",
    "https://shop.ro/audio/laptop-gaming",
])
def test_two_word_slug_without_digit_is_not_a_product(url):
    assert not sc.is_likely_product_url(url)


@pytest.mark.parametrize("url", [
    "https://www.avstore.ro/casti/sony-wh-1000xm5",
    "https://shop.ro/casti/jbl-tune-770nc",
    "https://shop.ro/casti/casti-over-ear-sony",
    "https://jewelry-store.com/rings/pearl",
    "https://emag.ro/casti-sony/pd/DM2VY9BBM/",
])
def test_model_like_slugs_still_pass(url):
    assert sc.is_likely_product_url(url)


# ── proxy credentials ────────────────────────────────────────────────────────

@pytest.fixture
def proxy(monkeypatch):
    monkeypatch.setattr(sc, "_proxy_host", "geo.iproyal.com")
    monkeypatch.setattr(sc, "_proxy_port", "12321")
    monkeypatch.setattr(sc, "_proxy_username", "user")
    monkeypatch.setattr(sc, "_proxy_password", "secret_country-ro_session-abc_lifetime-10m")


def test_proxy_url_puts_params_in_password_on_configured_port(proxy):
    parsed = urlparse(sc._build_proxy_url("de"))
    assert parsed.username == "user"
    assert parsed.port == 12321
    password = unquote(parsed.password)
    assert password.startswith("secret_country-de_session-")
    assert password.endswith("_lifetime-10m")
    assert password.count("_country-") == 1  # the stored country was replaced, not appended


def test_proxy_url_has_fresh_session_each_time(proxy):
    assert len({sc._build_proxy_url("ro") for _ in range(20)}) > 1


def test_proxy_not_configured_reports_reason(monkeypatch):
    monkeypatch.setattr(sc, "_proxy_host", "")
    assert sc._proxy_fetch("https://x.ro", "ro") == (None, "not_configured")


@pytest.mark.parametrize("url,country", [
    ("https://www.emag.ro/x", "ro"),
    ("https://www.amazon.co.uk/x", "gb"),
    ("https://www.amazon.com/x", "us"),
    ("https://www.amazon.de/x", "de"),
])
def test_country_for_url(url, country):
    assert sc._country_for_url(url) == country
