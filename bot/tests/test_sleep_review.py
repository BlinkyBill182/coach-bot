"""Sleep and the tool log."""
import asyncio
import datetime as dt
import importlib
import json
import os
import sys
from types import SimpleNamespace as NS

import pytest

from coach import domain, reminders
from coach.gcal import Calendar
from coach.tools import ToolRunner

TZ = domain.TZ
TUE = dt.date(2026, 12, 8)  # a training day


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


def tap(bot, data):
    async def noop(*a, **k):
        return None
    q = NS(data=data, answer=noop, edit_message_reply_markup=noop)
    asyncio.run(bot.on_button(NS(callback_query=q, effective_user=NS(id=42)), None))


def at(monkeypatch, d, h, m=0):
    now = dt.datetime.combine(d, dt.time(h, m), TZ)
    monkeypatch.setattr(domain, "now", lambda: now)
    monkeypatch.setattr(domain, "today", lambda: d)


# ---------- sleep ----------

def test_sleep_is_kept_and_a_sleep_only_day_is_not_empty(store):
    d = store.day("2026-12-08")
    d["sleep"] = 7
    store.save_day(d)
    assert store.day("2026-12-08")["sleep"] == 7.0
    assert domain.norm_day("2026-12-08", {"sleep": 30})["sleep"] is None


def test_the_morning_message_and_the_weigh_in_reminder_ask(store):
    d = store.day(TUE.isoformat())
    plan = domain.day_plan(store.schedule(), d)
    rs = {r.key: r for r in reminders.day_reminders(d, plan, []) + reminders.follow_ups(d, plan)}
    for key in ("2026-12-08:wake", "2026-12-08:weigh2"):
        assert "כמה שעות ישנת" in rs[key].text and rs[key].buttons[0] == ("≤4", "sleep:2026-12-08:4")
    d["sleep"] = 7
    rs = {r.key: r for r in reminders.day_reminders(d, plan, [])}
    assert rs["2026-12-08:wake"].buttons == [] and "ישנת" not in rs["2026-12-08:wake"].text


def test_a_short_night_before_a_workout_offers_fewer_sets(bot, store, monkeypatch):
    at(monkeypatch, TUE, 8, 5)
    tap(bot, "sleep:2026-12-08:5")
    assert store.day("2026-12-08")["sleep"] == 5
    assert "2 סטים" in bot.sent[-1][0] and bot.sent[-1][1] == []


def test_a_good_night_says_nothing(bot, store, monkeypatch):
    at(monkeypatch, TUE, 8, 5)
    tap(bot, "sleep:2026-12-08:8")
    assert store.day("2026-12-08")["sleep"] == 8 and bot.sent == []


def test_a_late_tap_offers_to_squeeze_the_day(bot, store, monkeypatch):
    rest = dt.date(2026, 12, 9)
    at(monkeypatch, rest, 13, 50)
    tap(bot, "sleep:2026-12-09:9")
    text, buttons = bot.sent[-1]
    assert "התחיל מאוחר" in text and buttons[0] == ("🔄 לסדר מחדש", "late:2026-12-09")


def test_set_sleep_tool_and_the_weekly_line(store):
    out, err = asyncio.run(ToolRunner(store, None).run("set_sleep", {"date": "2026-12-08", "hours": 6.5}))
    assert not err and store.day("2026-12-08")["sleep"] == 6.5
    for k, h in (("2026-12-09", 5), ("2026-12-10", 7.5)):
        d = store.day(k)
        d["sleep"] = h
        store.save_day(d)
    items, plans = store.library()
    r = domain.weekly_review(store.days(), dt.date(2026, 12, 13), items, plans)
    assert r["sleep"] == {"avg": 6.3, "nights": 3, "short": 1}
    assert "שינה: ממוצע 6.3 שעות ב-3 לילות, 1 מתחת ל-6." in reminders.weekly_text(r)[0]


# ---------- the tool log ----------

def test_every_tool_call_is_logged_and_the_export_leaves_out_location(store, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    from coach import agent
    coach = agent.Coach(store, Calendar(str(tmp_path / "none.json")))
    calls = []

    async def fake_create(**kw):
        calls.append(1)
        if len(calls) == 1:
            return NS(stop_reason="tool_use", content=[
                NS(type="server_tool_use", id="s1", name="web_search", input={"query": "creatine timing"}),
                NS(type="tool_use", id="t1", name="set_weight", input={"date": "2026-10-19", "kg": 72.1}),
                NS(type="tool_use", id="t2", name="get_drive_time", input={"destination": "רחוב הבית 1"})])
        return NS(stop_reason="end_turn", content=[NS(type="text", text="רשמתי")])
    monkeypatch.setattr(coach.client.beta.messages, "create", fake_create)
    asyncio.run(coach.respond(1, "שקלתי 72.1", "שקלתי 72.1"))
    rows = store.db.execute("SELECT name, args, error FROM toollog ORDER BY id").fetchall()
    assert [r["name"] for r in rows] == ["web_search", "set_weight", "get_drive_time"]
    assert json.loads(rows[1]["args"])["kg"] == 72.1
    out = {e["name"]: e for e in store.export()["toollog"]}
    assert out["web_search"]["args"] == {"query": "creatine timing"}
    assert "args" not in out["get_drive_time"] and "result" not in out["get_drive_time"]
    store.add_toollog("x", "get_exercise_history", {"slug": "a", "where": "בית"}, "{}", False)
    assert store.export()["toollog"][-1]["args"] == {"slug": "a"}  # location fields of any tool
    store.db.execute("UPDATE toollog SET ts = ts - 61 * 86400")
    store.prune_toollog()
    assert store.db.execute("SELECT COUNT(*) FROM toollog").fetchone()[0] == 0


def test_the_backup_has_the_tool_log(store):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
    import export
    import io
    import tarfile
    store.add_toollog("t", "set_weight", {"kg": 70}, "{}", False)
    with tarfile.open(fileobj=io.BytesIO(export.build(store))) as tar:
        log = json.load(tar.extractfile("toollog.json"))
    assert log[0]["name"] == "set_weight"
