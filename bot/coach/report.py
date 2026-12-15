"""/usage: a short usage summary the user can forward to whoever asked them to try the bot.
Counts and dates only (no times of day: they show a routine): no food, weight, answers or message text, and nothing is sent anywhere by itself."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time

from . import domain, onboarding
from .store import Store

L, P, R = "⁦", "⁩", "‏"  # isolate a Latin word; start a line right to left
PHOTOS = re.compile(r"^\[(?:תמונה|\d+ תמונות)\]")
FAILS = {"429": "עומס אצל הבינה המלאכותית", "401": "המפתח של הבינה המלאכותית לא עובד", "billing": "נגמר הקרדיט",
         "connection": "אין חיבור לבינה המלאכותית", "refusal": "הבינה המלאכותית סירבה לענות", "handler": "תקלה בבוט"}


def fail(store: Store, kind: str) -> None:
    """Count an error the user saw that no table keeps (the API, a handler): times and the last time."""
    try:
        d = json.loads(store.get_meta("fails") or "{}")
        d[kind] = [d.get(kind, [0])[0] + 1, time.time()]
        store.set_meta("fails", json.dumps(d))
    except Exception:  # counting must never break the answer
        pass


def tracker_opened(store: Store) -> None:
    """One date per day the tracker read data with a valid sign-in."""
    try:
        today = domain.today().isoformat()
        days = json.loads(store.get_meta("tracker_days") or "[]")
        if today not in days:
            store.set_meta("tracker_days", json.dumps(days + [today]))
    except Exception:  # counting must never break the tracker
        pass


def started(store: Store) -> None:
    """The bot came up: a deploy, or a crash and restart. Many of these mean it keeps falling."""
    try:
        n = json.loads(store.get_meta("starts") or "[0]")[0]
        store.set_meta("starts", json.dumps([n + 1, time.time()]))
    except Exception:
        pass


def _when(ts: float) -> str:
    t = dt.datetime.fromtimestamp(ts, domain.TZ)
    return f"{t.day}.{t.month}"


def summary(store: Store) -> str:
    db = store.db
    said = [(r["content"], r["ts"]) for r in db.execute("SELECT content, ts FROM chat WHERE role='user' ORDER BY ts")
            if not r["content"].startswith("[שאלון פתיחה]")]
    days = {dt.datetime.fromtimestamp(ts, domain.TZ).date() for _, ts in said}
    photos = sum(1 for c, _ in said if PHOTOS.match(c))
    voice = sum(1 for c, _ in said if c.startswith("[קולית]"))
    tools = {r["name"]: r["n"] for r in db.execute("SELECT name, COUNT(*) n FROM toollog WHERE error=0 GROUP BY name")}
    usd = sum(m.get("usd", 0) for r in db.execute("SELECT value FROM meta WHERE key LIKE 'kv:usage:%'")
              for m in json.loads(r["value"]).values())
    first = said[0][1] if said else None
    starts = json.loads(store.get_meta("starts") or "[0]")
    lines = [f"סיכום שימוש · גרסה {L}{os.environ.get('COACH_VERSION', 'dev')}{P}",
             f"הודעה ראשונה: {_when(first)} · אחרונה: {_when(said[-1][1])}" if first else "עוד אין הודעות.",
             "השאלון: " + ("מולא" if onboarding.answers(store) else "עוד לא מולא"),
             "",
             f"ימים עם שימוש: {len(days)}",
             f"הודעות: {len(said)} (תמונות: {photos}, קוליות: {voice})",
             f"רישומי אוכל: {tools.get('add_meals', 0)}",
             f"תפריטים שנקראו: {tools.get('read_menu', 0)}",
             f"ימים שהמעקב נפתח: {len(json.loads(store.get_meta('tracker_days') or '[]'))}",
             f"עלות עד עכשיו: {usd:.2f} דולר",
             f"הפעלות של הבוט: {starts[0]}" + (f" (אחרונה {_when(starts[1])})" if starts[0] else ""),
             ""]
    errs = [(f"{L}{r['name']}{P} נכשל", r["n"], r["last"]) for r in
            db.execute("SELECT name, COUNT(*) n, MAX(ts) last FROM toollog WHERE error=1 GROUP BY name")]
    errs += [(FAILS.get(k, f"שגיאה {k} אצל הבינה המלאכותית"), n, last)
             for k, (n, last) in json.loads(store.get_meta("fails") or "{}").items()]
    errs.sort(key=lambda e: -e[2])
    lines += [f"תקלות: {sum(n for _, n, _ in errs)}"] + [f"{R}• {what}: {n} (אחרונה {_when(last)})" for what, n, last in errs]
    lines += ["", "אין כאן אוכל, משקל או תוכן של הודעות, רק מספרים. אפשר להעביר את ההודעה כמו שהיא."]
    return "\n".join(lines)
