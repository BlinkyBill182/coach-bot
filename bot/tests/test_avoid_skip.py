"""Foods the user avoids for a while (config/avoid), and a skipped workout leaving the calendar."""
import asyncio
import datetime as dt
import json

from tests.test_store_tools import _FakeCal

DATES = {"items": [{"word": "תמר", "until": "2026-11-30", "why": "דוגמה"}]}


def _sched():
    from coach import domain
    return domain.norm_schedule({"train": [
        {"t": "08:00", "n": "קימה ושקילה", "d": "", "kind": "wake"},
        {"t": "09:00", "n": "אימון", "d": "חדר הכושר", "kind": "train"},
        {"t": "10:45", "n": "אחרי האימון", "d": "סקופ חלבון ב-300 מ״ל מים ו-3 תמרים", "kind": "meal",
         "p": 31, "f": 1, "c": 56, "k": 357},
        {"t": "20:00", "n": "ארוחת ערב", "d": "תבשיל עוף", "kind": "meal", "p": 41, "f": 11, "c": 102},
    ], "rest": []})


def test_dates_are_swapped_until_the_last_day_only():
    from coach import domain
    domain.apply_avoid(DATES)
    sched = _sched()
    day = domain.blank_day("2026-11-30")
    post = next(x for x in domain.day_plan(sched, day) if x["n"] == "אחרי האימון")
    assert "תמר" not in post["d"] and "3 כפות סילאן" in post["d"]
    assert post["c"] == 50 and post["k"] == 318 and post["p"] == 30.4
    assert "3 תמרים" in sched["train"][2]["d"]  # the stored template itself is untouched
    later = next(x for x in domain.day_plan(sched, domain.blank_day("2026-12-01")) if x["n"] == "אחרי האימון")
    assert "3 תמרים" in later["d"] and later["c"] == 56


def test_no_dates_in_top_ups_or_on_the_go_meals():
    from coach import domain
    domain.apply_avoid(DATES)
    day = domain.blank_day("2026-11-27")
    day["type"] = "train"
    plan = [{"t": "20:00", "n": "ארוחת ערב", "d": "תבשיל עוף", "kind": "meal", "p": 41, "f": 11, "c": 102}]
    plan, changes = domain.rebalance(day, domain.norm_schedule({"train": plan})["train"], 9 * 60)
    assert changes and not any("תמר" in c for c in changes) and "תמר" not in plan[0]["d"]
    for k in (200, 350, 410):
        assert "תמר" not in domain.pick_portable(20, k, "2026-11-27")[0]
    assert any("תמר" in domain.pick_portable(p, k, "2026-12-01")[0] for p, k in ((30, 350), (5, 410)))


def test_store_program_loads_the_avoid_list(store):
    from coach import domain
    store.set("config/avoid", DATES)
    store.program()
    assert domain.avoided_words("2026-11-29") == ["תמר"] and domain.avoided_words("2026-12-01") == []


def _gym(day: dt.date):
    from coach import domain
    s = dt.datetime.combine(day, dt.time(9, 0), domain.TZ)
    return {"id": "g1", "title": "💪🏾 חדר כושר", "all_day": False, "start": s, "end": s + dt.timedelta(minutes=90),
            "description": "", "location": "חדר הכושר", "online": False}


def _skip(store, cal, ds, **extra):
    from coach import domain
    from coach.tools import ToolRunner
    d = domain.blank_day(ds)
    d["type"], d["cycleDay"] = "train", 5
    d["plan"] = [{"t": "09:00", "n": "אימון", "d": "חדר הכושר, 09:00–10:30", "kind": "train"},
                 {"t": "12:00", "n": "ארוחת בוקר", "d": "ביצים", "kind": "meal", "p": 27, "f": 30, "c": 35}]
    store.save_day(d)
    out, err = asyncio.run(ToolRunner(store, cal).run("skip_workout", {"date": ds, "reason": "מרגיש חלש", **extra}))
    assert not err, out
    return json.loads(out), store.day(ds)


def test_skip_today_deletes_the_gym_event_and_the_plan_line(store, monkeypatch):
    from coach import domain
    today = dt.date(2026, 11, 26)
    monkeypatch.setattr(domain, "today", lambda: today)
    cal = _FakeCal()
    cal.events = [_gym(today)]
    out, d = _skip(store, cal, "2026-11-26")
    assert cal.deleted == ["g1"] and out["gym_event_deleted"] == "09:00"
    assert d["workout"]["skipped"] and not any(x["kind"] == "train" for x in d["plan"])
    assert d["plan"][0]["d"].startswith("אין אימון היום")


def test_skip_keeps_the_event_when_asked_and_never_touches_a_past_day(store, monkeypatch):
    from coach import domain
    today = dt.date(2026, 11, 26)
    monkeypatch.setattr(domain, "today", lambda: today)
    cal = _FakeCal()
    cal.events = [_gym(today)]
    out, _ = _skip(store, cal, "2026-11-26", keep_event=True)
    assert cal.deleted == [] and "gym_event_deleted" not in out
    out, _ = _skip(store, cal, "2026-11-25")
    assert cal.deleted == []


def test_skip_reports_a_calendar_failure(store, monkeypatch):
    from coach import domain
    monkeypatch.setattr(domain, "today", lambda: dt.date(2026, 11, 26))
    cal = _FakeCal()
    cal.events = [_gym(dt.date(2026, 11, 26))]

    def boom(eid):
        raise RuntimeError("calendar down")
    cal.delete_event = boom
    out, d = _skip(store, cal, "2026-11-26")
    assert d["workout"]["skipped"] and "calendar down" in out["gym_event_error"]


SOFT = {"items": [{"word": w, "until": "2026-11-30"} for w in ("תמר", "בננ", "תפוח", "פריכ", "דבש")]}


def test_soft_food_week_swaps_banana_apple_corn_cakes_and_honey():
    from coach import domain
    domain.apply_avoid(SOFT)
    sched = domain.norm_schedule({"train": [
        {"t": "08:30", "n": "לפני האימון", "d": "בננה", "kind": "meal", "p": 1, "f": 0, "c": 27},
        {"t": "14:30", "n": "ארוחת צהריים", "d": "100 ג׳ עוף, 250 ג׳ אורז", "kind": "meal", "p": 31, "f": 23, "c": 78},
        {"t": "17:30", "n": "ביניים", "d": "תפוח, 2 פריכיות תירס וכף דבש", "kind": "meal", "p": 1.7, "f": 0.7, "c": 55.2},
        {"t": "20:00", "n": "ארוחת ערב", "d": "תבשיל עוף: 500 ג׳ בטטה ותפוחי אדמה", "kind": "meal", "p": 41, "f": 11, "c": 102},
        {"t": "22:00", "n": "לפני השינה", "d": "יוגורט סויה חלבון (200 ג׳), 100 ג׳ פירות יער וכפית דבש", "kind": "meal",
         "p": 20.7, "f": 6.3, "c": 28},
    ], "rest": [
        {"t": "16:30", "n": "ביניים", "d": "תפוח, 4 פריכיות תירס וכף דבש", "kind": "meal", "p": 2.9, "f": 1.1, "c": 68.4},
    ]})
    day = domain.blank_day("2026-11-27")
    day["type"] = "train"
    plan = {x["n"]: x for x in domain.day_plan(sched, day)}
    assert plan["לפני האימון"]["d"] == "2 כפות סילאן" and plan["לפני האימון"]["c"] == 32
    snack = plan["ביניים"]
    assert snack["d"] == "דייסה רכה מ-40 ג׳ שיבולת שועל במים וכף סילאן"
    assert abs(domain.kcal(snack) - 234) < 25
    assert "תפוחי אדמה" in plan["ארוחת ערב"]["d"] and plan["ארוחת ערב"]["c"] == 102  # potatoes are not apples
    assert plan["לפני השינה"]["d"].endswith("וכפית סילאן")
    for x in plan.values():
        assert not domain.has_avoided(x["d"], "2026-11-27"), x["d"]
    rest = domain.blank_day("2026-11-28")
    rest["type"] = "rest"
    assert domain.day_plan(sched, rest)[0]["d"] == "דייסה רכה מ-55 ג׳ שיבולת שועל במים וכף סילאן"
    later = domain.blank_day("2026-12-01")
    later["type"] = "train"
    assert domain.day_plan(sched, later)[0]["d"] == "בננה"


def test_soft_food_week_on_the_go_and_buy_options():
    from coach import domain
    domain.apply_avoid(SOFT)
    for p, k in ((30, 350), (20, 300), (5, 270), (25, 420)):
        assert not domain.has_avoided(domain.pick_portable(p, k, "2026-11-29")[0], "2026-11-29")
    small = domain.buy_text(300, "", "2026-11-29")
    big = domain.buy_text(600, "", "2026-11-29")
    assert "בננה" not in small and "תפוח" not in small and "מיץ" in small
    assert "פריכיות" not in big and "סלט עוף מוכן ומשקה חלבון צמחי" in big
    assert "ובננה" in domain.buy_text(300, "", "2026-12-01")
