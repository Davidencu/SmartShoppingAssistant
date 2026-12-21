"""
Page-type check: is a downloaded page ONE product, or a listing / other page?

URL shape alone cannot tell (`/casti-telefon/audio-technica` looks like a product).
This module looks at the page content instead:

  "product"  schema.org Product (or ProductGroup) at the top level, og:type
             "product", or Product microdata
  "listing"  ItemList / CollectionPage / OfferCatalog, or the page repeats
             many prices and has no Product data
  "other"    no product data, no price, and og:type says article/website
             (marketing pages, brand landing pages, blog posts)
  "unknown"  not enough signal; treated as a product so nothing is lost

`listing_links` returns product-page links found on a listing page so the
caller can follow them instead of throwing the page away.
"""
from __future__ import annotations

import json
import re
from typing import Callable
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

PRODUCT = "product"
LISTING = "listing"
OTHER = "other"
UNKNOWN = "unknown"

_LISTING_TYPES = {"itemlist", "collectionpage", "offercatalog", "searchresultspage"}
_PRODUCT_TYPES = {"product", "productgroup", "individualproduct", "someproducts"}

_PRICE_RE = re.compile(
    r"\d[\d.,\s]{0,9}\s?(?:lei|ron|eur|€|\$|£|usd|gbp|pln|zł)\b|(?:€|\$|£)\s?\d[\d.,]*",
    re.IGNORECASE,
)
_MANY_PRICES = 15
_MAX_LINKS = 6


def _types_of(item: dict) -> set[str]:
    raw = item.get("@type", "")
    if isinstance(raw, str):
        raw = [raw]
    return {str(t).lower().rsplit("/", 1)[-1] for t in raw if t}


def _jsonld_items(soup: BeautifulSoup) -> list[dict]:
    """Every top-level JSON-LD node, including the members of an @graph."""
    items: list[dict] = []
    for tag in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for node in data if isinstance(data, list) else [data]:
            if not isinstance(node, dict):
                continue
            items.append(node)
            graph = node.get("@graph")
            if isinstance(graph, list):
                items.extend(g for g in graph if isinstance(g, dict))
    return items


def _meta(soup: BeautifulSoup, prop: str) -> str:
    tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
    return (tag.get("content") or "").strip().lower() if tag else ""


def classify_page(html: str, has_price: bool = False) -> str:
    """Return PRODUCT, LISTING, OTHER or UNKNOWN for a downloaded page."""
    if not html:
        return UNKNOWN
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        return UNKNOWN

    types: set[str] = set()
    for node in _jsonld_items(soup):
        types |= _types_of(node)

    if types & _PRODUCT_TYPES:
        return PRODUCT
    if types & _LISTING_TYPES:
        return LISTING

    og_type = _meta(soup, "og:type")
    if og_type.startswith("product") and not og_type.startswith("product.group"):
        return PRODUCT
    if soup.find(attrs={"itemtype": re.compile(r"schema\.org/Product", re.I)}):
        return PRODUCT

    body_text = soup.get_text(" ", strip=True)
    if len(_PRICE_RE.findall(body_text)) >= _MANY_PRICES:
        return LISTING

    if not has_price and og_type in {"website", "article", "blog", "object"}:
        return OTHER
    return UNKNOWN


def listing_links(
    html: str,
    base_url: str,
    is_product_url: Callable[[str], bool],
    limit: int = _MAX_LINKS,
) -> list[str]:
    """
    Product-page links found on a listing page, same shop only, best first.

    JSON-LD ItemList entries come first (the shop says they are products).
    Anchors are used next, but only when the link already looks like a product URL.
    """
    if not html:
        return []
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        return []

    host = (urlparse(base_url).hostname or "").removeprefix("www.")
    found: list[str] = []

    def add(raw: str | None) -> None:
        if not raw or len(found) >= limit:
            return
        url = urljoin(base_url, raw.strip()).split("#")[0]
        if not url.startswith(("http://", "https://")) or url == base_url or url in found:
            return
        if (urlparse(url).hostname or "").removeprefix("www.") != host:
            return
        found.append(url)

    for node in _jsonld_items(soup):
        if "itemlist" not in _types_of(node):
            continue
        for el in node.get("itemListElement") or []:
            if not isinstance(el, dict):
                continue
            inner = el.get("item") if isinstance(el.get("item"), dict) else {}
            add(el.get("url") or inner.get("url") or (el.get("item") if isinstance(el.get("item"), str) else None))

    if len(found) < limit:
        for a in soup.find_all("a", href=True):
            href = urljoin(base_url, a["href"]).split("#")[0]
            if is_product_url(href):
                add(href)
            if len(found) >= limit:
                break
    return found
