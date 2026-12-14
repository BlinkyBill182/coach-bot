"""Water tracking, and reminders that follow the calendar during the day ."""
import asyncio
import datetime as dt

from coach import domain, eta, planner, reminders
from coach.tools import ToolRunner

D = dt.date(2026, 11, 4)
DS = D.isoformat()


def at(h, m=0):
    return dt.datetime.combine(D, dt.time(h, m), domain.TZ)


def event(title, start, end, eid=None):
    return {"id": eid or title, "title": title, "all_day": False, "start": start, "end": end,
            "location": "", "online": True, "description": ""}


class Cal:
    enabled = True

    def __init__(self, events=()):
        self.events, self.moves = list(events), []

    def events_on(self, d):
        return list(self.events)

    def busy_minutes(self, events, d):
        return [(e["start"].hour * 60 + e["start"].minute, e["end"].hour * 60 + e["end"].minute)
                for e in events if not self.is_gym(e)]

    def is_gym(self, e):
        return "חדר כושר" in e["title"]

    def gym_event(self, events):
        return next((e for e in events if self.is_gym(e) and not e["all_day"]), None)

    def move_gym(self, gym, d, start, dur, *a, **k):
        self.moves.append(start)
        gym["start"] = dt.datetime.combine(d, dt.time(start // 60, start % 60), domain.TZ)
        gym["end"] = gym["start"] + dt.timedelta(minutes=dur)


def meal(t, n, **kw):
    x = {"t": t, "n": n, "d": "100 ג׳ עוף, 250 ג׳ אורז", "kind": "meal", "p": 40, "f": 15, "c": 80}
    x.update(kw)
    return x


def train_plan():
    return [{"t": "08:00", "n": "קימה ושקילה", "d": "", "kind": "wake"},
            meal("12:00", "ארוחת בוקר"), meal("14:30", "ארוחת צהריים"),
            meal("17:30", "לפני האימון", p=2, f=0, c=30),
            {"t": "18:00", "n": "אימון", "d": "חדר הכושר, 18:00–19:30", "kind": "train"},
            meal("19:45", "אחרי האימון"), meal("21:00", "ארוחת ערב")]


def save(store, plan, **kw):
    d = store.day(DS)
    d.update(type="train", cycleDay=1, plan=plan, **kw)
    store.save_day(d)


def plan_of(store):
    return {x["n"]: x for x in domain.day_plan(store.schedule(), store.day(DS))}


# ---------- water ----------

def test_water_targets_pace_and_shake_water():
    assert domain.water_target({"type": "train"}) == 2500 and domain.water_target({"type": "rest"}) == 2000
    domain.PERSON.update(sex="f")
    assert domain.water_target({"type": "train"}) == 2100 and domain.water_target({"type": "rest"}) == 1600
    domain.PERSON.clear()
    assert domain.meal_water({"d": "סקופ חלבון ב-300 מ״ל מים"}) == 300
    assert domain.meal_water({"d": "שייקר: סקופ ב-450 מ\"ל מים קרים"}) == 450
    assert domain.meal_water({"d": "100 ג׳ עוף"}) == 0
    day = {"type": "train", "water": 500}
    assert domain.water_behind(day, 15 * 60, 8 * 60) == 750  # half the day gone: 1.5 L expected, 0.5 L drunk
    assert domain.water_behind({"type": "train", "water": 3000}, 21 * 60, 8 * 60) == 0


def test_water_is_kept_and_counts_as_content(store):
    d = store.day(DS)
    d["water"] = 750
    store.save_day(d)
    assert store.day(DS)["water"] == 750
    assert not domain.is_empty(store.day(DS))


def test_log_water_tool_adds_and_corrects(store):
    r = ToolRunner(store, Cal())
    out = asyncio.run(r.run("log_water", {"date": DS, "ml": 500}))
    assert not out[1], out[0]
    asyncio.run(r.run("log_water", {"date": DS, "ml": 250}))
    asyncio.run(r.run("log_water", {"date": DS, "ml": -1000}))
    assert store.day(DS)["water"] == 0  # never below zero


def test_water_text_and_buttons():
    t = reminders.water_text({"type": "rest", "water": 1000})
    assert "1,000 מתוך 2,000" in t and "חסרים 1,000" in t
    assert ("💧 +500", f"water:{DS}:500") in reminders.water_buttons(DS)
    assert reminders.water_buttons(DS)[-1][1] == f"water:{DS}:-250"  # undo a press


# ---------- meals move out of new meetings ----------

def test_meal_moves_out_of_a_new_meeting_but_pinned_away_and_past_stay():
    plan = train_plan()
    plan[1]["t"] = "12:00"
    plan.append(meal("22:30", "קבועה", pinned=True))
    busy = [(14 * 60, 15 * 60, "שיחה עם יוני"), (11 * 60 + 30, 12 * 60 + 30, "פגישה"), (22 * 60, 23 * 60, "זום")]
    changes = domain.reconcile_busy(plan, busy, 13 * 60, train_start=18 * 60)
    got = {x["n"]: x for x in plan}
    assert got["ארוחת צהריים"]["t"] == "15:00" and "שיחה עם יוני" in got["ארוחת צהריים"]["moved"]
    assert got["ארוחת בוקר"]["t"] == "12:00"  # already past
    assert got["קבועה"]["t"] == "22:30"  # set by hand, even inside a meeting
    assert len(changes) == 1 and "15:00" in changes[0]
    # When after the meeting is too close to the next meal, it moves earlier instead.
    plan2 = [meal("12:00", "ארוחת בוקר"), meal("14:30", "ארוחת צהריים"), meal("16:00", "ביניים", pinned=True)]
    domain.reconcile_busy(plan2, [(14 * 60, 15 * 60, "שיחה")], 13 * 60)
    assert {x["n"]: x["t"] for x in plan2}["ארוחת צהריים"] == "13:45"


def test_moved_meal_reminder_says_why():
    x = meal("15:00", "ארוחת צהריים", moved="מ-14:30, בגלל שיחה עם יוני")
    rs = reminders.day_reminders(domain.blank_day(DS), [x], [])
    assert "הארוחה זזה מ-14:30, בגלל שיחה עם יוני" in rs[0].text


# ---------- a new event on the workout ----------

def test_new_event_on_the_workout_moves_it_once(store, monkeypatch):
    async def no_travel(*a, **k):
        return {}
    monkeypatch.setattr(eta, "live_travel", no_travel)
    save(store, train_plan())
    gym = event("💪🏾 חדר כושר", at(18), at(19, 30), "gym")
    cal = Cal([gym, event("ישיבת צוות", at(18, 30), at(19, 30), "e1")])
    out = asyncio.run(planner.refresh_today(store, cal, D, 12 * 60))
    assert out["clash"]["title"] == "ישיבת צוות" and out["clash"]["moved_to"] not in (None, "18:00")
    new = out["clash"]["moved_to"]
    assert plan_of(store)["אימון"]["t"] == new and cal.moves == [domain.minutes(new)]
    assert "הזזתי את האימון ל-" + new in reminders.clash_text(out["clash"])
    # The user puts it back at 18:00 by hand: the plan follows them and the bot doesn't move it again.
    gym["start"], gym["end"] = at(18), at(19, 30)
    out = asyncio.run(planner.refresh_today(store, cal, D, 12 * 60 + 15))
    assert out["gym_moved"] == "18:00"
    out = asyncio.run(planner.refresh_today(store, cal, D, 12 * 60 + 30))
    assert out["clash"] is None and plan_of(store)["אימון"]["t"] == "18:00" and len(cal.moves) == 1


def test_no_free_slot_asks_instead(store, monkeypatch):
    async def no_travel(*a, **k):
        return {}
    monkeypatch.setattr(eta, "live_travel", no_travel)
    save(store, train_plan())
    cal = Cal([event("💪🏾 חדר כושר", at(18), at(19, 30), "gym"), event("חתונה", at(13), at(23, 59), "w")])
    out = asyncio.run(planner.refresh_today(store, cal, D, 12 * 60))
    assert out["clash"] == {"title": "חתונה", "moved_to": None}
    assert "לא מצאתי" in reminders.clash_text(out["clash"]) and cal.moves == []


def test_a_workout_about_to_start_is_not_moved(store):
    save(store, train_plan())
    cal = Cal([event("💪🏾 חדר כושר", at(18), at(19, 30), "gym"), event("שיחה", at(18), at(18, 30), "c")])
    out = asyncio.run(planner.refresh_today(store, cal, D, 17 * 60 + 45))
    assert out["clash"] is None and cal.moves == []
