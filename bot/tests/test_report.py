import asyncio
import json
import re
import time

from coach import domain, report
from coach.web import make_app
from tests.test_reminders_web import _init_data


def _said(store, content, ts):
    store.db.execute("INSERT INTO chat(chat_id,role,content,ts) VALUES(1,'user',?,?)", (content, ts))
    store.db.execute("INSERT INTO chat(chat_id,role,content,ts) VALUES(1,'assistant','תשובה',?)", (ts,))


def test_summary_counts_without_anything_personal(store, monkeypatch):
    monkeypatch.setenv("COACH_VERSION", "2.0.0-rc.9")
    day = 86400
    t0 = time.time() - 3 * day
    _said(store, "[שאלון פתיחה]\nמשקל 81", t0 - 60)
    _said(store, "אכלתי שניצל 200 גרם", t0)
    _said(store, "[תמונה] ארוחת צהריים", t0 + 60)
    _said(store, "[3 תמונות]", t0 + day)
    _said(store, "[קולית] שקלתי 80.4", t0 + day + 60)
    _said(store, "[כפתור: לא התאמנתי]", t0 + 2 * day)
    store.add_toollog("t1", "add_meals", {"meals": [{"name": "שניצל"}]}, "{}", False)
    store.add_toollog("t2", "add_meals", {"meals": [{"name": "אורז"}]}, "{}", False)
    store.add_toollog("t3", "read_menu", {"dishes": [{"name": "המבורגר"}]}, "{}", False)
    store.add_toollog("t4", "set_weight", {"kg": 80.4}, "bad date", True)
    store.set_meta("usage:2026-12-14", json.dumps({"m": {"usd": 0.1234}, "n": {"usd": 0.05}}))
    store.set_meta("usage:2026-12-15", json.dumps({"m": {"usd": 0.02}}))
    report.fail(store, "429")
    report.fail(store, "429")
    report.fail(store, "billing")
    report.fail(store, "529")
    report.tracker_opened(store)
    report.tracker_opened(store)  # the same day counts once
    report.started(store)
    report.started(store)

    s = report.summary(store)
    assert "2.0.0-rc.9" in s and "השאלון: עוד לא מולא" in s
    assert "ימים עם שימוש: 3" in s
    assert "הודעות: 5 (תמונות: 2, קוליות: 1)" in s  # the questionnaire is not a message
    assert "רישומי אוכל: 2" in s and "תפריטים שנקראו: 1" in s
    assert "ימים שהמעקב נפתח: 1" in s and "עלות עד עכשיו: 0.19 דולר" in s
    assert "תקלות: 5" in s and "עומס אצל הבינה המלאכותית: 2" in s and "נגמר הקרדיט: 1" in s
    assert "שגיאה 529" in s and "set_weight" in s and "הפעלות של הבוט: 2" in s
    assert not re.search(r"\d:\d\d", s)  # dates, no times of day
    for private in ("שניצל", "אורז", "המבורגר", "80.4", "81", "ארוחת צהריים", "bad date"):
        assert private not in s


def test_summary_on_a_new_install(store):
    s = report.summary(store)
    assert "עוד אין הודעות." in s and "ימים עם שימוש: 0" in s and "תקלות: 0" in s and "dev" in s and "הפעלות של הבוט: 0" in s


def test_tracker_counts_signed_in_reads_only(store):
    from aiohttp.test_utils import TestClient, TestServer

    async def go():
        tok = "123:abc"
        client = TestClient(TestServer(make_app(store, tok, 42)))
        await client.start_server()
        try:
            await client.get("/")
            await client.get("/api/c/log")  # no sign-in: refused, not counted
            assert store.get_meta("tracker_days") is None
            await client.get("/api/c/log", headers={"X-Telegram-Init-Data": _init_data(tok, 42)})
            assert json.loads(store.get_meta("tracker_days")) == [domain.today().isoformat()]
        finally:
            await client.close()

    asyncio.run(go())
