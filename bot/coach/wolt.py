"""Wolt: restaurants that deliver to the user now, and their menus, so the bot can suggest what to order.

Read-only, from Wolt's public web endpoints (the same data wolt.com shows): no login, no ordering.
Unofficial, so it may change; every call fails soft. A few requests when the user asks, cached 15 minutes.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Optional

import aiohttp

from .personal import FOOD_AVOID_WORDS

log = logging.getLogger(__name__)
VENUES_URL = "https://consumer-api.wolt.com/v1/pages/restaurants"
MENU_URL = "https://consumer-api.wolt.com/consumer-api/consumer-assortment/v1/venues/slug/{slug}/assortment"
GEOCODE_URL = "https://nominatim.openstreetmap.org/search"
HEADERS = {"User-Agent": "Mozilla/5.0 (CoachBot personal use)", "Accept-Language": "he"}
CACHE_S = 15 * 60
_cache: dict[str, tuple[float, Any]] = {}

# Dishes to hide (personal.FOOD_AVOID_WORDS). None: nothing is hidden.
NOT_WANTED = re.compile("|".join(map(re.escape, FOOD_AVOID_WORDS)), re.IGNORECASE) if FOOD_AVOID_WORDS else None
# A place is judged by its main thing: Wolt lists a venue's tags with its specialty first.
# Word stems, matched inside a tag ("בורגר" catches "המבורגר", "מאפ" catches "מאפה" and "מאפייה").
NOT_A_MEAL = ("גלידה", "קינוח", "מילקשייק", "משקא", "שתיי", "קפה", "עוג", "שוקולד", "סופרמרקט", "מכולת", "פרחים",
              "פארם", "אלכוהול", "יין", "בירה", "ממתק", "חטיפ", "מתוק", "ice cream", "dessert", "coffee", "drink", "grocery", "sweet")


def _is(tag: str, stems: tuple) -> bool:
    return any(x in tag for x in stems)


def skip_place(spec: list[str]) -> bool:
    """The place's main thing is a dessert, a drink or a food on the hidden list. Its first two tags decide
    ("איטלקי, פיצה" is a pizzeria)."""
    return any(_is(t, NOT_A_MEAL) or (NOT_WANTED is not None and bool(NOT_WANTED.search(t))) for t in spec[:2])


GENERIC_TAGS = {"כשר", "kosher", "אוכל רחוב", "street food", "טבעוני", "vegan", "צמחוני", "vegetarian", "בריאות", "healthy"}
MIN_SCORE, FALLBACK_SCORE, MIN_GOOD = 8.5, 8.0, 5  # "highly rated" when at least 5 places reach it
PRIOR_SCORE, PRIOR_VOLUME = 8.0, 30  # a 9.8 from 5 ratings shouldn't beat a 9.0 from 1,000
_venues: dict[str, dict] = {}  # slug -> specialty and signature dishes from the last search, for wolt_menu

SKIP_CATEGORY = re.compile(r"שימו לב|סכו|ופסטיק|cutlery|chopstick|שתי|משקאות|קינוח|אלכוהול|יין|בירה|אלרג|לתשומת|הודעה|רטבים|תוספות למנה|"
                           r"drink|dessert|alcohol|sauce", re.IGNORECASE)
# Not a place's own thing: sides, extras, kids' meals, deals and notices.
SIDE_CATEGORY = re.compile(r"תוספ|ילדים|דיל|מבצע|הודעה|סועדים|רטב|extras|sides|kids|deal", re.IGNORECASE)


def enabled() -> bool:
    """Off unless WOLT_ENABLED=1: the endpoints are unofficial, so turning this on is a choice."""
    return os.environ.get("WOLT_ENABLED", "") == "1"


async def _get(url: str, params: Optional[dict] = None) -> Any:
    key = url + json.dumps(params or {}, sort_keys=True)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1]
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20), headers=HEADERS) as s:
        async with s.get(url, params=params) as r:
            if r.status != 200:
                raise RuntimeError(f"HTTP {r.status}")
            data = await r.json(content_type=None)
    _cache[key] = (time.time(), data)
    return data


async def geocode(place: str) -> Optional[tuple[float, float, str]]:
    """An address or place name in Israel -> (lat, lon, display name), via OpenStreetMap."""
    data = await _get(GEOCODE_URL, {"q": place, "format": "json", "limit": "1", "countrycodes": "il", "accept-language": "he"})
    if not data:
        return None
    return float(data[0]["lat"]), float(data[0]["lon"]), data[0].get("display_name", place)


def _clean(tag: str) -> str:
    return re.sub(r"[\u200e\u200f\u202a-\u202e]", "", tag or "").strip().lower()


def specialty(tags: list) -> list[str]:
    """The venue's tags without generic ones (kosher, street food), its main thing first."""
    return [t for t in (_clean(x) for x in tags or []) if t and t not in GENERIC_TAGS]


def weighted_score(score: Optional[float], volume: Optional[int]) -> float:
    """The rating pulled toward 8.0 when few people rated the place."""
    if not score:
        return 0.0
    n = volume or 0
    return (score * n + PRIOR_SCORE * PRIOR_VOLUME) / (n + PRIOR_VOLUME)


def parse_venues(data: dict, query: str = "", max_minutes: int = 0, limit: int = 12) -> list[dict]:
    """Open venues that deliver, best rated first (rating weighted by how many rated it), only the highly rated
    ones when there are enough. A place whose main thing is dessert, drinks or a hidden food is left out unless the
    query asks for it. With a query, places whose specialty matches come first."""
    city = data.get("city") or ""
    q = _clean(query or "")
    out = []
    for sec in data.get("sections") or []:
        for it in sec.get("items") or []:
            v = it.get("venue")
            if not v or not v.get("online") or not v.get("delivers"):
                continue
            spec = specialty(v.get("tags"))
            text = " ".join([v.get("name") or "", v.get("short_description") or "", " ".join(spec)]).lower()
            if q and q not in text:
                continue
            rank = next((i for i, t in enumerate(spec) if q and q in t), None)  # where the query sits in its specialty
            # A query lets a place in only when it is that place's main thing, or the user asked for the very thing they skip.
            if skip_place(spec) and not (rank == 0 or (q and (_is(q, NOT_A_MEAL) or (NOT_WANTED and NOT_WANTED.search(q))))):
                continue
            if max_minutes and (v.get("estimate") or 999) > max_minutes:
                continue
            r = v.get("rating") or {}
            sig = [x.get("name") for x in v.get("venue_preview_items") or [] if x.get("name")][:4]
            out.append({
                "name": v.get("name"), "slug": v.get("slug"), "minutes": v.get("estimate_range") or v.get("estimate"),
                "rating": r.get("score"), "ratings": r.get("volume"), "price_level": v.get("price_range"),
                "specialty": spec, "signature": sig, "about": v.get("short_description") or "", "address": v.get("address") or "",
                "link": f"https://wolt.com/he/isr/{city}/restaurant/{v.get('slug')}" if city else f"https://wolt.com/he/search?q={v.get('slug')}",
                "_w": weighted_score(r.get("score"), r.get("volume")), "_rank": 9 if rank is None else rank,
                "_preview": {x.get("id") for x in v.get("venue_preview_items") or [] if x.get("id")},
            })
    for floor in (MIN_SCORE, FALLBACK_SCORE, 0):  # highly rated only, when enough places reach it
        good = [v for v in out if (v["rating"] or 0) >= floor]
        if len(good) >= MIN_GOOD or floor == 0:
            out = good
            break
    seen, uniq = set(), []
    for v in sorted(out, key=lambda x: (x["_rank"], -x["_w"])):
        if v["slug"] not in seen:
            seen.add(v["slug"])
            _venues[v["slug"]] = {"specialty": v["specialty"], "signature": v["signature"], "preview": v["_preview"]}
            uniq.append({k: x for k, x in v.items() if not k.startswith("_")})
    return uniq[:limit]


def main_categories(data: dict, venue: Optional[dict] = None) -> set[str]:
    """The categories that are the place's own thing: those holding its signature dishes (the ones Wolt shows on the
    venue card), else the two biggest food categories."""
    venue = venue or {}
    ids, names = venue.get("preview") or set(), set(venue.get("signature") or [])
    items = {i["id"]: i for i in data.get("items") or []}
    food = [c for c in data.get("categories") or [] if not SKIP_CATEGORY.search(c.get("name") or "")
            and not SIDE_CATEGORY.search(c.get("name") or "")]
    main = {c["name"] for c in food if any(i in ids or (items.get(i) or {}).get("name") in names for i in c.get("item_ids") or [])}
    if not main:
        main = {c["name"] for c in sorted(food, key=lambda c: -len(c.get("item_ids") or []))[:2]}
    return main


def parse_menu(data: dict, max_items: int = 60, venue: Optional[dict] = None) -> dict:
    """Dishes by category, without drinks/desserts and without the hidden foods. Main categories (the place's
    specialty) come first and are marked; signature dishes are marked too."""
    venue = venue or {}
    items = {i["id"]: i for i in data.get("items") or []}
    main = main_categories(data, venue)
    ids, sig_names = venue.get("preview") or set(), set(venue.get("signature") or [])
    ordered = sorted(data.get("categories") or [], key=lambda c: c.get("name") not in main)
    cats, dropped, n = [], 0, 0
    for c in ordered:
        if SKIP_CATEGORY.search(c.get("name") or ""):
            continue
        dishes = []
        for iid in c.get("item_ids") or []:
            it = items.get(iid)
            if not it or it.get("disabled_info"):
                continue
            desc = re.sub(r"\s+", " ", it.get("description") or "").strip()
            if NOT_WANTED and NOT_WANTED.search((it.get("name") or "") + " " + desc):
                dropped += 1
                continue
            if n >= max_items:
                break
            dish = {"name": it.get("name"), "price": round((it.get("price") or 0) / 100), "about": desc[:160]}
            if iid in ids or it.get("name") in sig_names:
                dish["signature"] = True
            dishes.append(dish)
            n += 1
        if dishes:
            cats.append({"category": c.get("name"), "main": c.get("name") in main, "dishes": dishes})
    return {"specialty": venue.get("specialty") or [], "signature": venue.get("signature") or [],
            "categories": cats, "dishes": n, "left_out": dropped}


async def search(lat: float, lon: float, query: str = "", max_minutes: int = 0, limit: int = 12) -> list[dict]:
    return parse_venues(await _get(VENUES_URL, {"lat": f"{lat:.5f}", "lon": f"{lon:.5f}"}), query, max_minutes, limit)


async def menu(slug: str, max_items: int = 60) -> dict:
    if not re.fullmatch(r"[a-z0-9\-]{2,120}", slug or ""):
        raise ValueError("slug must be the Wolt venue slug from wolt_search")
    return parse_menu(await _get(MENU_URL.format(slug=slug), {"language": "he"}), max_items, _venues.get(slug))
