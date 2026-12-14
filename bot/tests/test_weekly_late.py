"""The weekly review (Sunday 21:30), the deload week and the late-day plan ."""
import asyncio
import datetime as dt
import importlib
from types import SimpleNamespace

import pytest

from coach import domain, reminders
from coach.tools import ToolRunner

TZ = domain.TZ
SUNDAY = dt.date(2026, 12, 13)


@pytest.fixture
def bot(store, monkeypatch, tmp_path):
    monkeypatch.setenv("TELEGRAM_TOKEN", "1:x")
    monkeypatch.setenv("OWNER_ID", "42")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "b.db"))
    monkeypatch.setenv("GOOGLE_TOKEN", str(tmp_path / "none.json"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    b = importlib.import_module("coach.bot")
    monkeypatch.setattr(b, "OWNER_ID", 42)
    monkeypatch.setattr(b, "store", store)
    b.sent = []

    async def send(ctx, text, buttons=None, with_app=False):
        b.sent.append((text, buttons or []))
    monkeypatch.setattr(b, "send", send)
    return b


def ate(d: dict, share: float) -> None:
    """Log one item worth share of the day's calorie target (and the full protein)."""
    g = domain.day_target(d)
    d["items"] = [{"n": "אוכל", "p": g["p"], "f": 0, "c": round((share * g["k"] - g["p"] * 4) / 4, 1)}]


@pytest.fixture(autouse=True)
def gaining(store):
    """These were written for someone on a lean bulk who trains five times a week."""
    store.set("config/onboarding", {"status": "done", "answers": {"sex": "m", "goal": "gain", "age": 35, "weight": 70, "height": 180, "activity": "mixed", "gym": 5}})
    store.program()


def weeks_of(store, start_w: float, per_day: float, share=lambda k: 1.0, end=SUNDAY, n=35):
    """n days up to end: a morning weight rising per_day, food at share(date) of the target."""
    for i in range(n, -1, -1):
        d = end - dt.timedelta(days=i)
        day = domain.blank_day(d.isoformat())
        day["weight"] = round(start_w + per_day * (n - i), 2)
        s = share(d.isoformat())
        if s:
            ate(day, s)
        if domain.day_type(day, d) == "train":
            day["workout"]["exercises"] = [{"name": "תרגיל", "muscle": "חזה", "sets": [{"w": 0, "r": 10}]}]
        store.save_day(day)
    return store.days()


# ---------- the weight trend ----------

def test_trend_is_the_slope_over_four_weeks(store):
    days = weeks_of(store, 70.0, 0.02)  # +0.14 kg a week
    t = domain.weight_trend(days, SUNDAY)
    assert t["kg_week"] == pytest.approx(0.14, abs=0.01) and t["weigh_ins"] == 28


def test_a_weigh_in_after_a_day_without_food_is_left_out(store):
    days = weeks_of(store, 70.0, 0.0, share=lambda k: 0 if k == "2026-12-01" else 1.0)
    days["2026-12-02"]["weight"] = 67.9  # the morning after: gut and glycogen, not tissue
    assert domain.weight_trend(days, SUNDAY)["kg_week"] == pytest.approx(0.0, abs=0.01)


def test_no_trend_from_a_few_weigh_ins(store):
    days = weeks_of(store, 70.0, 0.02, n=6)
    assert domain.weight_trend(days, SUNDAY) is None


# ---------- the weekly proposal ----------

def review(store, skip=frozenset()):
    items, plans = store.library()
    return domain.weekly_review(store.days(), SUNDAY, items, plans, skip)


def test_flat_weight_on_target_eating_adds_200(store):
    weeks_of(store, 70.0, 0.0)
    r = review(store)
    assert r["steady"] and r["proposal"]["kind"] == "add" and r["proposal"]["k"] == 200


def test_flat_weight_with_fallen_days_keeps_the_target_and_offers_the_deload(store):
    fallen = {"2026-11-20", "2026-11-25", "2026-12-04", "2026-12-09", "2026-12-10"}
    weeks_of(store, 70.0, 0.0, share=lambda k: 0.3 if k in fallen else 1.0, n=50)
    r = review(store)
    assert not r["steady"] and r["fallen_week"] == ["2026-12-09", "2026-12-10"]
    p = r["proposal"]
    assert p["kind"] == "deload" and p["from"] == "2026-12-14" and p["to"] == "2026-12-20" and p["weeks"] == 7
    text, buttons = reminders.weekly_text(r)
    assert "הפער כנראה בימים שנפלו" in text and "9.12, 10.12" in text
    assert "שבוע הקלה מ-14.12 עד 20.12" in text and buttons[0] == ("✓ כן", "wk:yes:2026-12-13")
    r = review(store, skip=frozenset({"deload"}))
    assert r["proposal"] is None and reminders.weekly_text(r)[1] == []


def test_fast_gain_cuts_150(store):
    weeks_of(store, 70.0, 0.1)  # +0.7 kg a week
    assert review(store)["proposal"]["kind"] == "cut"


def test_no_deload_while_one_is_planned_or_just_ended(store):
    weeks_of(store, 70.0, 0.03)  # in range: no calorie proposal
    domain.apply_program({"deload": {"from": "2026-12-14", "to": "2026-12-20"}})
    assert review(store)["proposal"] is None
    domain.apply_program({"deload": {"from": "2026-11-30", "to": "2026-12-06"}})
    assert review(store)["proposal"] is None and review(store)["deload_weeks"] == 0


# ---------- stalled lifts ----------

def session(store, ds, name, muscle, w, reps, done=True, notes=""):
    d = store.day(ds)
    d["workout"] = {"done": done, "exercises": [{"name": name, "muscle": muscle, "sets": [{"w": w, "r": r} for r in reps]}],
                    "notes": notes, "skipped": False, "fromPlan": False}
    store.save_day(d)


def test_stuck_and_over_the_range_lifts(store):
    items, plans = store.library()
    press = domain.lib_day(items, plans, 1)[0]
    for ds in ("2026-11-23", "2026-11-30", "2026-12-07"):
        session(store, ds, press["name"], press["muscle"], 55, [8, 8, 7])
    out = domain.stalled_lifts(store.days(), items, plans, SUNDAY.isoformat())
    assert out == [{"name": press["name"], "w": 55, "r": 8, "why": "stuck"}]
    hi = press["hi"]
    for i, ds in enumerate(("2026-11-23", "2026-11-30", "2026-12-07")):
        session(store, ds, press["name"], press["muscle"], 55, [hi + i, hi + i, hi + i])
    assert domain.stalled_lifts(store.days(), items, plans, SUNDAY.isoformat())[0]["why"] == "over"


def test_a_workout_filled_in_from_the_plan_is_not_a_session(store):
    items, plans = store.library()
    press = domain.lib_day(items, plans, 1)[0]
    session(store, "2026-11-23", press["name"], press["muscle"], 50, [8, 8, 8])
    session(store, "2026-11-30", press["name"], press["muscle"], 55, [8, 8, 8])
    session(store, "2026-12-07", press["name"], press["muscle"], 55, [8, 8, 8], done=False,
            notes="נרשם אוטומטית לפי התוכנית. לתקן מה שהיה שונה ולסמן שהאימון הושלם.")
    assert domain.stalled_lifts(store.days(), items, plans, SUNDAY.isoformat()) == []  # only two real sessions


# ---------- the deload week ----------

def test_deload_halves_the_planned_sets_and_says_so(store):
    items, plans = store.library()
    domain.apply_program({"deload": {"from": "2026-12-14", "to": "2026-12-20"}})
    assert domain.norm_program({"deload": {"from": "2026-12-14", "to": "2026-12-20"}})["deload"]["to"] == "2026-12-20"
    week = domain.workout_from_plan(store.days(), items, plans, 2, "2026-12-14", False)
    before = domain.workout_from_plan(store.days(), items, plans, 2, "2026-12-07", False)
    assert [len(e["sets"]) for e in week] == [-(-len(e["sets"]) // 2) for e in before]
    assert domain.workout_lines(store.days(), items, plans, 2, "2026-12-14")[0] == domain.DELOAD_LINE
    assert domain.DELOAD_LINE not in domain.workout_lines(store.days(), items, plans, 2, "2026-12-21")


def test_set_targets_keeps_the_deload(store):
    store.set("config/program", {"deload": {"from": "2026-12-14", "to": "2026-12-20"}})
    r = ToolRunner(store, None)
    asyncio.run(r.run("set_targets", {"day_type": "rest", "kcal": 2650}))
    r2 = ToolRunner(store, None)
    asyncio.run(r2.run("set_targets", {"day_type": "rest", "kcal": 2650, "confirm": True}))
    assert store.data("config/program")["deload"] == {"from": "2026-12-14", "to": "2026-12-20"}


# ---------- the weekly message and the answer ----------

def test_sunday_review_then_yes_adds_200_once(bot, store, monkeypatch):
    weeks_of(store, 70.0, 0.0)
    monkeypatch.setattr(domain, "today", lambda: SUNDAY)
    asyncio.run(bot.weekly(None, SUNDAY))
    text, buttons = bot.sent[-1]
    assert "📊 סיכום שבועי" in text and "להוסיף 200" in text and buttons[0][1] == "wk:yes:2026-12-13"
    last = store.db.execute("SELECT role, content FROM chat ORDER BY id DESC LIMIT 1").fetchone()
    assert last["role"] == "assistant" and "📊 סיכום שבועי" in last["content"]  # kept for questions about it
    assert "2,850" not in bot.weekly_answer(True, "2026-12-13") and domain.TARGETS["train"]["k"] == 3050
    assert domain.TARGETS["rest"]["k"] == 2800 and domain.TARGETS["rest"]["c"] == 365
    assert bot.weekly_answer(True, "2026-12-13") == "כבר ענית על ההצעה הזאת."
    assert domain.TARGETS["train"]["k"] == 3050
    assert bot.weekly_skip(store, SUNDAY + dt.timedelta(days=7)) == frozenset({"add", "cut"})


def test_no_now_is_not_asked_again_for_two_weeks(bot, store, monkeypatch):
    weeks_of(store, 70.0, 0.0)
    monkeypatch.setattr(domain, "today", lambda: SUNDAY)
    asyncio.run(bot.weekly(None, SUNDAY))
    assert "שבועיים" in bot.weekly_answer(False, "2026-12-13") and domain.TARGETS["train"]["k"] == 2850
    assert "add" in bot.weekly_skip(store, SUNDAY + dt.timedelta(days=14))
    assert bot.weekly_skip(store, SUNDAY + dt.timedelta(days=21)) == frozenset()


def test_an_old_proposal_is_not_applied(bot, store, monkeypatch):
    weeks_of(store, 70.0, 0.0)
    asyncio.run(bot.weekly(None, SUNDAY))
    monkeypatch.setattr(domain, "today", lambda: SUNDAY + dt.timedelta(days=5))
    assert "ישנה" in bot.weekly_answer(True, "2026-12-13") and domain.TARGETS["train"]["k"] == 2850


def test_yes_to_a_deload_saves_it(bot, store, monkeypatch):
    weeks_of(store, 70.0, 0.03, n=50)
    monkeypatch.setattr(domain, "today", lambda: SUNDAY)
    asyncio.run(bot.weekly(None, SUNDAY))
    assert "שבוע הקלה" in bot.sent[-1][0]
    assert "14.12 עד 20.12" in bot.weekly_answer(True, "2026-12-13")
    assert store.data("config/program")["deload"] == {"from": "2026-12-14", "to": "2026-12-20"}
    assert domain.in_deload("2026-12-16")


# ---------- a day that started late ----------

REST = dt.date(2026, 12, 9)  # a Wednesday: rest day


def rest_plan(store, eaten=()):
    d = store.day(REST.isoformat())
    d["items"] = [{"n": n, "p": 30, "f": 10, "c": 50} for n in eaten]
    return d, domain.day_plan(store.schedule(), d)


def meals(plan):
    return [(x["t"], x["n"]) for x in plan if x["kind"] == "meal" and "p" in x]


def test_late_start_moves_the_missed_meals_into_the_hours_left(store):
    d, plan = rest_plan(store)
    new, moved = domain.late_day(d, plan, 14 * 60)
    assert meals(new) == [("14:00", "ארוחת בוקר"), ("16:00", "ארוחת צהריים"), ("18:00", "ביניים"),
                          ("20:00", "שייק"), ("22:00", "ארוחת ערב")]
    sweet = next(x for x in new if x["n"] == "מתוק מתוכנן")
    assert "p" not in sweet and "מאוחר" in sweet["d"]  # the planned sweet gave way
    assert all(x.get("late") and x.get("pinned") for x in new if x["kind"] == "meal" and "p" in x)
    assert len(moved) == 5


def test_very_late_start_joins_meals_and_keeps_their_food(store):
    d, plan = rest_plan(store)
    kept = sum(domain.kcal(x) for x in plan if x["kind"] == "meal" and "p" in x and x["n"] not in domain.CUTTABLE)
    new, moved = domain.late_day(d, plan, 20 * 60)
    left = [x for x in new if x["kind"] == "meal" and "p" in x]
    assert [x["t"] for x in left] == ["20:00", "22:00"]
    assert sum(domain.kcal(x) for x in left) == pytest.approx(kept, abs=2)
    assert any("צורף" in (x.get("d") or "") for x in new)


def test_meals_already_eaten_stay_and_the_workout_keeps_its_meals(store):
    tue = "2026-12-08"  # a training day
    d = store.day(tue)
    d["items"] = [{"n": "ארוחת בוקר", "p": 30, "f": 10, "c": 50}]
    plan = domain.build_plan(domain.meal_template(store.schedule(), "train", tue), 17 * 60, 90, [], ds=tue)
    new, _ = domain.late_day(d, plan, 13 * 60)
    by = {x["n"]: x["t"] for x in new}
    assert by["לפני האימון"] == "16:30" and by["אחרי האימון"] == "18:45"
    assert "late" not in next(x for x in new if x["n"] == "ארוחת בוקר")
    for x in new:
        if x.get("late"):
            m = domain.minutes(x["t"])
            assert not 15 * 60 + 30 <= m < 18 * 60 + 45  # never inside the workout window


def test_a_late_day_gets_protein_and_one_top_up_not_the_whole_target(store):
    d, plan = rest_plan(store)
    new, _ = domain.late_day(d, plan, 18 * 60)
    out, changes = domain.rebalance(d, new, 18 * 60)
    assert len([c for c in changes if "הוספתי" in c and domain.SCOOP[0] not in c]) <= 1


def test_moved_meals_get_new_reminder_keys(store):
    d, plan = rest_plan(store)
    new, _ = domain.late_day(d, plan, 14 * 60)
    keys = [r.key for r in reminders.day_reminders(d, new, []) if ":meal:" in r.key]
    assert "2026-12-09:late1400:meal:1" in keys
    assert all(int(k.rsplit(":", 1)[1]) < len(new) for k in keys)  # the tick reads the plan index from the end


def test_late_day_tool_saves_the_plan_and_reports_it(store, monkeypatch):
    now = dt.datetime.combine(REST, dt.time(13, 50), TZ)
    monkeypatch.setattr(domain, "now", lambda: now)
    monkeypatch.setattr(domain, "today", lambda: REST)
    store.save_day({**domain.blank_day(REST.isoformat()), "weight": 70.1})
    out = ToolRunner(store, None).late_day(REST.isoformat())
    assert out["ok"] and out["moved"][0] == "14:15 ארוחת בוקר"
    assert any(x.get("late") for x in store.day(REST.isoformat())["plan"])
    text = reminders.late_text(out)
    assert text.startswith("סידרתי מחדש") and "14:15 ארוחת בוקר" in text and "היעד לא השתנה" in text
    with pytest.raises(ValueError):
        ToolRunner(store, None).late_day("2026-12-10")


def test_the_late_button_squeezes_today_once(bot, store, monkeypatch):
    now = dt.datetime.combine(REST, dt.time(16, 5), TZ)
    monkeypatch.setattr(domain, "now", lambda: now)
    monkeypatch.setattr(domain, "today", lambda: REST)
    store.save_day({**domain.blank_day(REST.isoformat()), "weight": 70.1})

    async def noop(*a, **k):
        return None
    q = SimpleNamespace(data=f"late:{REST.isoformat()}", answer=noop, edit_message_reply_markup=noop)
    upd = SimpleNamespace(callback_query=q, effective_user=SimpleNamespace(id=42))
    asyncio.run(bot.on_button(upd, None))
    assert bot.sent[-1][0].startswith("סידרתי מחדש")
    asyncio.run(bot.on_button(upd, None))
    assert bot.sent[-1][0].startswith("כבר סידרתי")


def test_the_16_00_offer(store):
    d, plan = rest_plan(store)
    assert domain.missed_meals(d, plan, 16 * 60) == 2  # 09:30 and 13:00
    gap = domain.behind(d, plan, 16 * 60)
    text = reminders.afternoon_text(gap, [], domain.remaining(d), late=True)
    assert reminders.LATE_OFFER in text
    assert reminders.late_buttons("2026-12-09")[0] == ("🔄 לסדר מחדש", "late:2026-12-09")


# ---------- the review follows the goal ----------

def person(store, goal, **over):
    store.set("config/onboarding", {"status": "done", "answers": {"sex": "f", "goal": goal, "age": 35, "weight": 70, "height": 165, "activity": "sit", "gym": 2, **over}})
    store.set("config/program", {"targets": {t: {"k": k, "p": 140, "f": 50, "c": 150} for t, k in (("train", 1770), ("rest", 1650))}})
    store.program()


def test_losing_at_a_good_pace_is_on_track_and_never_gets_more_food(store):
    person(store, "lose")
    weeks_of(store, 70.0, -0.07)  # half a kilo a week
    r = review(store)
    assert r["proposal"] is None and "(בטווח)" in reminders.weekly_text(r)[0] and "היעד: ירידה" in reminders.weekly_text(r)[0]


def test_losing_too_fast_on_target_gets_more_food(store):
    person(store, "lose")
    weeks_of(store, 75.0, -0.15)  # over a kilo a week
    r = review(store)
    assert r["proposal"]["kind"] == "add" and "הירידה מהירה מדי" in reminders.weekly_text(r)[0]


def test_a_stuck_weight_cuts_only_when_the_log_is_full_and_never_under_the_floor(store):
    person(store, "lose")
    weeks_of(store, 70.0, 0.0)
    assert review(store)["proposal"]["kind"] == "cut"
    r = domain.weekly_review(store.days(), SUNDAY, *store.library(), frozenset(), 1550)
    assert r["proposal"] is None and r["at_floor"] and "לא אוריד אותו עוד" in reminders.weekly_text(r)[0]
    weeks_of(store, 70.0, 0.0, share=lambda k: None if k[-1] in "357" else 1.0)
    r = review(store)
    assert r["proposal"] is None and "נרשום הכול" in reminders.weekly_text(r)[0]


def test_a_new_user_has_no_fallen_days_from_before_and_no_deload(store):
    weeks_of(store, 70.0, 0.0, n=5)
    r = review(store)
    assert r["days"] == 5 and r["fallen"] == [] and r["proposal"] is None
