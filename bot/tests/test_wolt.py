import json
import os
import re

from coach import wolt

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "wolt")


def load(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return json.load(f)


def test_parse_venues_open_best_rated_with_links():
    out = wolt.parse_venues(load("nearby.json"))
    assert out and all(v["link"].startswith("https://wolt.com/he/isr/example-area/restaurant/") for v in out)
    w = [wolt.weighted_score(v["rating"], v["ratings"]) for v in out]
    assert w == sorted(w, reverse=True)
    sushi = wolt.parse_venues(load("nearby.json"), query="sushi")
    assert sushi and all("sushi" in (v["name"] + " ".join(v["specialty"]) + v["about"]).lower() for v in sushi)


def test_parse_menu_drops_what_the_user_avoids(monkeypatch):
    monkeypatch.setattr(wolt, "NOT_WANTED", re.compile("סנדוויץ|טמפורה"))
    m = wolt.parse_menu(load("menu.json"))
    names = [d["name"] for c in m["categories"] for d in c["dishes"]]
    cats = [c["category"] for c in m["categories"]]
    assert names and not any("אלרג" in c or "לתשומת" in c for c in cats)
    assert not any(wolt.NOT_WANTED.search(n) for n in names)
    assert all(isinstance(d["price"], int) for c in m["categories"] for d in c["dishes"])


def test_nothing_is_hidden_by_default():
    assert wolt.NOT_WANTED is None
    assert wolt.parse_menu(load("menu.json"))["categories"]


def test_menu_rejects_a_bad_slug():
    import asyncio
    import pytest
    with pytest.raises(ValueError):
        asyncio.run(wolt.menu("../etc"))


def venue(slug, tags, score, volume=500, preview=()):
    return {"venue": {"slug": slug, "name": slug, "online": True, "delivers": True, "estimate": 30, "tags": tags,
                      "rating": {"score": score, "volume": volume},
                      "venue_preview_items": [{"id": i, "name": n} for i, n in preview]}}


def nearby(*venues):
    return {"city": "example-area", "sections": [{"items": list(venues)}]}


def test_high_rated_first_and_few_ratings_count_less():
    data = nearby(venue("a", ["סושי"], 8.6), venue("b", ["גריל"], 9.4), venue("c", ["פוקי"], 9.8, volume=4),
                  venue("d", ["סלטים"], 8.9), venue("e", ["ים תיכוני"], 9.0), venue("f", ["תאילנדי"], 7.2))
    out = [v["slug"] for v in wolt.parse_venues(data)]
    assert out[:3] == ["b", "e", "d"]  # 9.8 from 4 ratings is not the best place
    assert "f" not in out  # five places are rated 8.5+, so the 7.2 is left out
    few = nearby(venue("a", ["סושי"], 8.6), venue("f", ["תאילנדי"], 7.2))
    assert [v["slug"] for v in wolt.parse_venues(few)] == ["a", "f"]  # not enough good ones: keep all, best first


HIDDEN = re.compile("בורגר|פיצה|פאי|דאמפלינג|מאפה|סטייק|טורטי|סנדוויץ")  # someone's FOOD_AVOID_WORDS


def test_places_whose_main_thing_is_dessert_or_a_hidden_food_are_left_out(monkeypatch):
    monkeypatch.setattr(wolt, "NOT_WANTED", HIDDEN)
    data = nearby(venue("burger", ["המבורגר", "\u202bסנדוויץ'", "אוכל רחוב"], 9.5), venue("ice", ["גלידה", "קינוח"], 9.6),
                  venue("pizza", ["פיצה", "איטלקי"], 9.2), venue("grill", ["גריל", "כשר"], 8.0))
    assert [v["slug"] for v in wolt.parse_venues(data)] == ["grill"]
    assert wolt.parse_venues(data)[0]["specialty"] == ["גריל"]  # kosher is not a specialty
    assert [v["slug"] for v in wolt.parse_venues(data, query="המבורגר")] == ["burger"]  # they asked for it


def test_query_prefers_places_where_it_is_the_specialty():
    data = nearby(venue("thai", ["תאילנדי"], 9.5), venue("sushi", ["סושי", "אסיאתי"], 8.6))
    data["sections"][0]["items"][0]["venue"]["short_description"] = "אוכל תאילנדי, גם סושי"
    assert [v["slug"] for v in wolt.parse_venues(data, query="סושי")] == ["sushi", "thai"]
    noodles = nearby(venue("wok", ["אסיאתי", "אטריות", "סושי"], 9.4), venue("bar", ["סושי", "יפני"], 8.6))
    assert [v["slug"] for v in wolt.parse_venues(noodles, query="סושי")] == ["bar", "wok"]  # sushi as the main thing first


def test_tags_from_live_wolt(monkeypatch):
    monkeypatch.setattr(wolt, "NOT_WANTED", HIDDEN)
    data = nearby(venue("tal", ["בורגר", "סלט"], 9.2), venue("micnic", ["איטלקי", "פיצה", "סלט"], 9.4),
                  venue("pie", ["פאי", "קינוח"], 9.6), venue("dump", ["דאמפלינג"], 9.4), venue("hach", ["גאורגי", "מאפה"], 9.2),
                  venue("deda", ["גאורגי", "גריל"], 9.2), venue("shawarma", ["ים תיכוני", "\u202bסנדוויץ'"], 8.6),
                  venue("toast", ["\u202bסנדוויץ'", "אוכל רחוב"], 9.0))
    assert [v["slug"] for v in wolt.parse_venues(data)] == ["deda"]
    chicken = nearby(venue("mc", ["בורגר", "המבורגר", "עוף"], 9.0), venue("farm", ["עוף", "המבורגר"], 8.6),
                     venue("steak", ["סטייק"], 9.5), venue("cookie", ["חטיפים", "מתוקים"], 9.5), venue("tortilla", ["מקסיקני", "טורטיות"], 9.5))
    assert [v["slug"] for v in wolt.parse_venues(chicken, query="עוף")] == ["farm"]  # chicken is the farm's thing, not McDonald's
    assert wolt.parse_venues(chicken) == []


def test_menu_marks_the_specialty_and_signature_dishes():
    data = nearby(venue("sushi-bar", ["סושי", "אסיאתי"], 9.0, preview=[("r1", "ספיידר רול")]))
    wolt.parse_venues(data)
    menu = {"categories": [{"name": "סלטים", "item_ids": ["s1", "s2", "s3", "s4"]},
                           {"name": "תוספות", "item_ids": ["x1", "x2", "x3", "x4", "x5"]},
                           {"name": "רולים", "item_ids": ["r1", "r2"]}],
            "items": [{"id": i, "name": n, "price": 5000} for i, n in
                      [("s1", "סלט עוף"), ("s2", "סלט ירוק"), ("s3", "סלט טונה"), ("s4", "סלט קינואה"), ("r1", "ספיידר רול"),
                       ("r2", "רול סלמון"), ("x1", "אורז"), ("x2", "אדממה"), ("x3", "ג'ינג'ר"), ("x4", "וואסבי"), ("x5", "צ'יפס")]]}
    m = wolt.parse_menu(menu, venue=wolt._venues["sushi-bar"])
    assert m["specialty"] == ["סושי", "אסיאתי"] and m["signature"] == ["ספיידר רול"]
    assert m["categories"][0]["category"] == "רולים" and m["categories"][0]["main"]
    assert not any(c["main"] for c in m["categories"][1:])  # the salads are there, but not as the place's thing
    assert m["categories"][0]["dishes"][0].get("signature")
    # Without venue data: the biggest food categories, never sides
    assert {c["category"] for c in wolt.parse_menu(menu)["categories"] if c["main"]} == {"סלטים", "רולים"}
