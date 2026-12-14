"""Coaching rules shared by the bot, the reminders and the tracker API.

Mirrors the logic in tracker.html so the page and the bot agree on targets,
cycle days, the day-closing checklist and double progression.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Optional
from zoneinfo import ZoneInfo

from .personal import GYM_HOURS, GYM_NAME, PREP, SHOP_FOR_WEEKDAY  # noqa: F401

TZ = ZoneInfo("Asia/Jerusalem")

# Defaults; the live values are in config/program and are applied with apply_program().
TARGETS_DEFAULT = {
    "train": {"k": 2850, "p": 155, "f": 75, "c": 385},
    "rest": {"k": 2600, "p": 155, "f": 80, "c": 315},
}
TARGETS = {k: dict(v) for k, v in TARGETS_DEFAULT.items()}
ANCHOR = dt.date(2026, 10, 21)  # an older 6-day cycle, used only for days before WEEK_START
WEEK_START = dt.date(2026, 10, 28)  # from here the program follows the calendar week
CYCLE = {1: "דחיפה", 2: "משיכה", 3: "רגליים", 4: "מנוחה", 5: "פלג עליון", 6: "פלג תחתון", 7: "מנוחה"}
REST_DAYS = (4, 7)
# Python weekday() -> program day: Sun push, Mon pull, Tue legs, Wed rest, Thu upper, Fri lower, Sat rest
WEEKDAY_DEFAULT = {6: 1, 0: 2, 1: 3, 2: 4, 3: 5, 4: 6, 5: 7}
WEEKDAY_DAY = dict(WEEKDAY_DEFAULT)
WEEK_KEYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")  # config/program week; Python weekday() = (index - 1) % 7


def norm_program(v: Optional[dict]) -> dict:
    """config/program: {targets: {train|rest: {k,p,f,c}}, week: {sun..sat: program day 1-7}}."""
    v = v or {}
    targets = {}
    for typ, base in (("train", TARGETS_DEFAULT["train"]), ("rest", TARGETS_DEFAULT["rest"])):
        t = (v.get("targets") or {}).get(typ) or {}
        targets[typ] = {k: float(t[k]) if isinstance(t.get(k), (int, float)) and 0 < t[k] < 10000 else base[k]
                        for k in ("k", "p", "f", "c")}
    week = {}
    for i, key in enumerate(WEEK_KEYS):
        n = (v.get("week") or {}).get(key)
        week[key] = int(n) if isinstance(n, (int, float)) and 1 <= n <= 7 else WEEKDAY_DEFAULT[(i - 1) % 7]
    out = {"targets": targets, "week": week}
    deload = norm_deload(v.get("deload"))
    if deload:
        out["deload"] = deload
    if minutes(v.get("trainAt")) is not None:
        out["trainAt"] = v["trainAt"]
    return out


PERSON: dict = {}  # sex ("m"/"f"), goal ("lose"/"keep"/"gain") and weight from the questionnaire; store.program() fills it


_GENDERED = re.compile(r"\[\[([^|\[\]]*)\|([^|\[\]]*)\]\]")


def say(text: str) -> str:
    """Hebrew addressed to the user: "[[שלח|שלחי]]" becomes the form that fits the questionnaire's answer. Texts that go out
    before that answer avoid the question. Resolved before sending and before the chat history keeps it."""
    return _GENDERED.sub(lambda m: m[2] if PERSON.get("sex") == "f" else m[1], text) if text and "[[" in text else text


def goal() -> str:
    return PERSON.get("goal") or "keep"


DELOAD: dict = {}  # {"from", "to"}: a deload week the user approved (config/program): half the sets, same loads


def norm_deload(v: Any) -> Optional[dict]:
    if (isinstance(v, dict) and all(isinstance(v.get(k), str) and DATE_RE.match(v[k]) for k in ("from", "to"))
            and v["from"] <= v["to"]):
        return {"from": v["from"], "to": v["to"]}
    return None


def in_deload(ds: str) -> bool:
    return bool(DELOAD) and DELOAD["from"] <= ds <= DELOAD["to"]


def plan_sets(n: int, ds: str) -> int:
    """Sets to do of an exercise planned for n sets: half (rounded up) in a deload week."""
    return -(-n // 2) if in_deload(ds) else n


DELOAD_LINE = "שבוע הקלה: חצי מהסטים בכל תרגיל, באותם משקלים."


def apply_program(v: Optional[dict]) -> dict:
    """Load config/program into TARGETS, WEEKDAY_DAY and DELOAD (in place, so every module sees it)."""
    p = norm_program(v)
    DELOAD.clear()
    DELOAD.update(p.get("deload") or {})
    PROGRAM["trainAt"] = p.get("trainAt")
    for typ in ("train", "rest"):
        TARGETS[typ].update({k: (int(x) if float(x).is_integer() else x) for k, x in p["targets"][typ].items()})
    for i, key in enumerate(WEEK_KEYS):
        WEEKDAY_DAY[(i - 1) % 7] = p["week"][key]
    return p
MUSCLES = {
    "chest": "חזה", "shoulders": "כתפיים", "triceps": "יד אחורית", "back": "גב",
    "biceps": "יד קדמית", "abs": "בטן", "quads": "ארבע ראשי", "hamstrings": "המסטרינג",
    "glutes": "ישבן", "calves": "תאומים", "adductors": "מקרבים", "other": "אחר",
}
LEGS = {"quads", "hamstrings", "glutes", "calves", "adductors"}
VOL_TARGET = {"quads": 10, "hamstrings": 9, "calves": 8}
DAYN = ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------- dates and times ----------

def now() -> dt.datetime:
    return dt.datetime.now(TZ)


def today() -> dt.date:
    return now().date()


def parse_date(s: str) -> dt.date:
    if not DATE_RE.match(s or ""):
        raise ValueError(f"bad date {s!r}, expected YYYY-MM-DD")
    return dt.date.fromisoformat(s)


def minutes(t: str) -> Optional[int]:
    m = re.match(r"^(\d{1,2}):(\d{2})$", t or "")
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def hm(mins: int) -> str:
    mins = max(0, min(mins, 23 * 60 + 59))
    return f"{mins // 60:02d}:{mins % 60:02d}"


def day_label(d: dt.date) -> str:
    return f"יום {DAYN[d.weekday()]} {d.day:02d}.{d.month:02d}"


# ---------- cycle ----------

def planned_cycle(d: dt.date) -> int:
    if d >= WEEK_START:
        return WEEKDAY_DAY[d.weekday()]
    return (d - ANCHOR).days % 6 + 1


def cycle_day(day: Optional[dict], d: dt.date) -> int:
    if day and day.get("cycleDay"):
        return day["cycleDay"]
    return planned_cycle(d)


def day_type(day: Optional[dict], d: dt.date) -> str:
    if day and day.get("type") in ("train", "rest"):
        return day["type"]
    return "rest" if planned_cycle(d) in REST_DAYS else "train"


# ---------- day documents ----------

def _num(v: Any) -> Optional[float]:
    try:
        x = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def blank_day(date_str: str) -> dict:
    d = parse_date(date_str)
    cd = planned_cycle(d)
    return {
        "date": date_str, "type": "rest" if cd in REST_DAYS else "train", "cycleDay": cd,
        "weight": None, "cr": [False, False], "items": [],
        "workout": {"done": False, "exercises": [], "notes": ""},
        "notes": "", "closed": False, "atHome": False, "targetAdj": None, "plan": None, "water": 0,
    }


def norm_item(i: dict) -> dict:
    o = {"n": str(i.get("n") or ""), "p": float(i.get("p") or 0), "f": float(i.get("f") or 0), "c": float(i.get("c") or 0)}
    if isinstance(i.get("k"), (int, float)):
        o["k"] = i["k"]
    return o


def norm_set(s: dict) -> dict:
    o = {"w": _num(s.get("w")) if s else None, "r": _num(s.get("r")) if s else None}
    if s and isinstance(s.get("rir"), (int, float)):
        o["rir"] = s["rir"]
    return o


def norm_adj(v: Any) -> Optional[dict]:
    """A one-day change to the target: {k, c, why, meal}. Calories and carbs only; protein and fat never move.
    meal: the one planned meal it comes off."""
    if not isinstance(v, dict) or not isinstance(v.get("k"), (int, float)) or not isinstance(v.get("c"), (int, float)):
        return None
    return {"k": v["k"], "c": v["c"], "why": str(v.get("why") or ""), "meal": str(v.get("meal") or "")}


def norm_day(date_str: str, v: Optional[dict]) -> dict:
    """Normalize a stored day document; the same shape tracker.html writes."""
    if not v:
        return blank_day(date_str)
    w = v.get("workout") or {}
    exs = []
    for e in w.get("exercises") or []:
        ex = {"name": str(e.get("name") or ""), "muscle": e.get("muscle") if e.get("muscle") in MUSCLES else "other",
              "sets": [norm_set(s) for s in e.get("sets") or []]}
        if isinstance(e.get("ss"), str) and e["ss"]:
            ex["ss"] = e["ss"]
        exs.append(ex)
    cd = v.get("cycleDay")
    return {
        "date": date_str,
        "type": "rest" if v.get("type") == "rest" else "train",
        "cycleDay": int(cd) if isinstance(cd, (int, float)) and 1 <= cd <= 7 else None,
        "weight": v["weight"] if isinstance(v.get("weight"), (int, float)) else None,
        "cr": [bool((v.get("cr") or [False, False])[0]), bool((v.get("cr") or [False, False])[1])] if isinstance(v.get("cr"), list) and len(v["cr"]) >= 2 else [False, False],
        "items": [norm_item(i) for i in v.get("items") or []],
        "workout": {"done": bool(w.get("done")), "exercises": exs, "notes": w.get("notes") if isinstance(w.get("notes"), str) else "",
                    # skipped: the user decided not to train; fromPlan: logged automatically from the plan, not confirmed yet
                    "skipped": bool(w.get("skipped")), "fromPlan": bool(w.get("fromPlan"))},
        "notes": v.get("notes") if isinstance(v.get("notes"), str) else "",
        "closed": bool(v.get("closed")),
        "atHome": bool(v.get("atHome")),  # the user said they stay home today, whatever the calendar says
        "targetAdj": norm_adj(v.get("targetAdj")),  # one-day target change the user approved (still day)
        "plan": v["plan"] if isinstance(v.get("plan"), list) and v["plan"] else None,
        "water": max(0, int(v["water"])) if isinstance(v.get("water"), (int, float)) else 0,  # ml drunk today
        # hours slept the night before (a tap on the morning buttons, or set_sleep)
        "sleep": float(v["sleep"]) if isinstance(v.get("sleep"), (int, float)) and 0 <= v["sleep"] <= 16 else None,
    }


def is_empty(d: dict) -> bool:
    w = d["workout"]
    cd = planned_cycle(parse_date(d["date"]))
    overridden = d.get("cycleDay") not in (None, cd) or d.get("type") != ("rest" if cd in REST_DAYS else "train")
    return (not overridden and not d.get("plan") and d["weight"] is None and not any(d["cr"]) and not d["items"]
            and not d["notes"] and not w["done"] and not w["exercises"] and not w["notes"] and not w.get("skipped")
            and not d.get("targetAdj") and not d.get("water") and d.get("sleep") is None)


def creatine_taken(d: dict) -> bool:
    """One 5 g dose a day (since 2026-10-19). cr keeps two slots for old days; either counts."""
    return any(d["cr"])


def kcal(i: dict) -> float:
    return round(i["k"]) if i.get("k") is not None else round(4 * i["p"] + 9 * i["f"] + 4 * i["c"])


def totals(d: dict) -> dict:
    t = {"k": 0.0, "p": 0.0, "f": 0.0, "c": 0.0}
    for i in d["items"]:
        t["k"] += kcal(i)
        t["p"] += i["p"]
        t["f"] += i["f"]
        t["c"] += i["c"]
    return t


def day_target(d: dict) -> dict:
    """The day's target: the live one, plus a one-day change the user approved (targetAdj, rest days only:
    a day turned into a training day is back to the training target)."""
    g = dict(TARGETS[d["type"]])
    adj = d.get("targetAdj")
    if adj and d["type"] == "rest":
        g["k"], g["c"] = g["k"] + adj["k"], g["c"] + adj["c"]
    return g


def remaining(d: dict) -> dict:
    t, g = totals(d), day_target(d)
    return {k: g[k] - t[k] for k in g}


def done_sets(ex: dict) -> list:
    return [s for s in ex["sets"] if (s.get("r") or 0) > 0]


def has_workout(d: dict) -> bool:
    """A workout the user actually did: marked done, or sets they reported. Not a skipped day, and not one
    logged automatically from the plan until they confirm it."""
    w = d["workout"]
    if w["done"]:
        return True
    if w.get("skipped"):
        return False
    return not w.get("fromPlan") and any(done_sets(e) for e in w["exercises"])


def checklist(d: dict) -> list[dict]:
    """The same checks the tracker shows before closing a day."""
    t, g = totals(d), day_target(d)
    out = [
        {"ok": d["weight"] is not None, "label": "שקילת בוקר",
         "det": f"{d['weight']:g} ק״ג" if d["weight"] is not None else "לא נרשם משקל"},
        {"ok": creatine_taken(d), "label": "קריאטין", "det": "5 / 5 ג׳" if creatine_taken(d) else "0 / 5 ג׳"},
    ]
    k_ok = abs(t["k"] - g["k"]) <= g["k"] * 0.05
    p_ok = t["p"] >= g["p"] * 0.95
    det = f"{t['k']:,.0f} / {g['k']:,} קק״ל · {t['p']:.0f} / {g['p']} ג׳ חלבון"
    if not k_ok:
        det += f" · חסרות {g['k'] - t['k']:,.0f} קק״ל" if t["k"] < g["k"] else f" · {t['k'] - g['k']:,.0f} קק״ל מעל היעד"
    out.append({"ok": k_ok and p_ok, "label": "אוכל ביעד", "det": det + ("" if p_ok else " · חסר חלבון")})
    if d["type"] == "train" and d["workout"].get("skipped") and not d["workout"]["done"]:
        out.append({"ok": True, "label": "אימון", "det": "דילגת היום (החלטה שלך)"})
    elif d["type"] == "train":
        exs = d["workout"]["exercises"]
        n = sum(len(e["sets"]) for e in exs)
        empty = sum(1 for e in exs for s in e["sets"] if not (s.get("r") or 0) > 0 or s.get("w") is None)
        if not exs:
            det = "לא נרשמו תרגילים"
        elif empty:
            det = f"{empty} סטים בלי משקל או חזרות"
        elif not d["workout"]["done"]:
            det = "לא סומן שהאימון הושלם"
        else:
            det = f"{len(exs)} תרגילים, {n} סטים"
        out.append({"ok": bool(exs) and not empty and d["workout"]["done"], "label": "אימון", "det": det})
    else:
        out.append({"ok": True, "label": "אימון", "det": "יום מנוחה"})
    return out


# ---------- exercises and progression ----------

def norm_library(v: Optional[dict]) -> tuple[list[dict], dict[int, list[dict]]]:
    v = v or {}
    items = []
    for i, x in enumerate(v.get("items") or []):
        if not x.get("name"):
            continue
        items.append({
            "id": str(x.get("id") or f"x{i}"), "name": str(x["name"]),
            "muscle": x.get("muscle") if x.get("muscle") in MUSCLES else "other",
            "days": [n for n in x.get("days") or [] if 1 <= n <= 7],
            "sets": int(x.get("sets") or 3), "lo": int(x.get("lo") or 8), "hi": int(x.get("hi") or 12),
        })
        if x.get("max"):
            items[-1]["max"] = float(x["max"])  # heaviest load the gym has, e.g. the 24 kg kettlebell
    plans: dict[int, list[dict]] = {}
    for k, arr in (v.get("plans") or {}).items():
        try:
            n = int(k)
        except ValueError:
            continue
        if 1 <= n <= 7 and isinstance(arr, list):
            plans[n] = [{"name": str(e.get("name")), "ss": e.get("ss") or None} for e in arr if e.get("name")]
    return items, plans


def lib_for(items: list[dict], name: str) -> Optional[dict]:
    return next((x for x in items if x["name"] == name), None)


def lib_day(items: list[dict], plans: dict[int, list[dict]], cd: int) -> list[dict]:
    """Ordered exercises for a cycle day, with superset letters."""
    if plans:
        out = []
        for p in plans.get(cd, []):
            L = lib_for(items, p["name"]) or {"name": p["name"], "muscle": "other", "sets": 3, "lo": 8, "hi": 12}
            out.append({**L, "ss": p["ss"]})
        return out
    return [{**x, "ss": None} for x in items if cd in x["days"]]


def history(days: dict[str, dict], name: str, before: str) -> list[dict]:
    """Earlier sessions of an exercise, newest first: [{date, sets}]."""
    out = []
    for k in sorted(days, reverse=True):
        if k >= before:
            continue
        for e in days[k]["workout"]["exercises"]:
            if e["name"] != name:
                continue
            s = [x for x in e["sets"] if (x.get("r") or 0) > 0 and x.get("w") is not None]
            if s:
                out.append({"date": k, "sets": s})
    return out


def e1rm(s: dict) -> float:
    return s["w"] * (1 + s["r"] / 30) if s["w"] > 0 else s["r"]


def work_weight(sets: list[dict]) -> float:
    """The load used in most sets (heavier on a tie), so one too-heavy or warm-up set doesn't set the target."""
    ws = [s["w"] for s in sets]
    return max(set(ws), key=lambda w: (ws.count(w), w))


def suggest(name: str, muscle: str, lib_item: Optional[dict], prev: Optional[dict]) -> Optional[dict]:
    """Double progression from the previous session: {w, r, up, bw, cap}."""
    if not prev:
        return None
    lo = lib_item["lo"] if lib_item else 8
    hi = lib_item["hi"] if lib_item else 12
    n = lib_item["sets"] if lib_item else 3
    top = work_weight(prev["sets"])
    at_top = [s for s in prev["sets"] if s["w"] == top]
    min_r = min(s["r"] for s in at_top)
    all_top = len(at_top) >= min(n, len(prev["sets"])) and min_r >= hi
    if top <= 0:
        return {"w": 0, "r": hi + 2 if all_top else min(hi, min_r + 1), "up": False, "bw": True}
    if all_top:
        nxt = top + (5 if muscle in LEGS else 2.5)
        cap = (lib_item or {}).get("max")
        if cap and nxt > cap:  # no heavier load: keep the weight, slow the tempo
            return {"w": top, "r": hi, "up": False, "bw": False, "cap": True}
        return {"w": nxt, "r": lo, "up": True, "bw": False}
    return {"w": top, "r": min(hi, min_r + 1), "up": False, "bw": False}


def workout_from_plan(days: dict[str, dict], items: list[dict], plans: dict, cd: int, date_str: str, with_reps: bool) -> list[dict]:
    """Exercises for a day from the plan, pre-filled with suggested loads."""
    out = []
    for L in lib_day(items, plans, cd):
        prev = (history(days, L["name"], date_str) or [None])[0]
        sg = suggest(L["name"], L["muscle"], lib_for(items, L["name"]), prev)
        ex = {"name": L["name"], "muscle": L["muscle"], "sets": [
            {"w": sg["w"] if sg else None, "r": (sg["r"] if sg and with_reps else None)} for _ in range(plan_sets(L["sets"], date_str))
        ]}
        if L.get("ss"):
            ex["ss"] = L["ss"]
        out.append(ex)
    return out


def workout_lines(days: dict[str, dict], items: list[dict], plans: dict, cd: int, date_str: str) -> list[str]:
    """Human lines for a day's workout, grouped by superset, with next loads."""
    xs = lib_day(items, plans, cd)
    lines: list[str] = []
    i = 0
    while i < len(xs):
        j = i
        while xs[i].get("ss") and j + 1 < len(xs) and xs[j + 1].get("ss") == xs[i]["ss"]:
            j += 1
        group = xs[i:j + 1]
        parts = []
        for L in group:
            prev = (history(days, L["name"], date_str) or [None])[0]
            sg = suggest(L["name"], L["muscle"], lib_for(items, L["name"]), prev)
            load = (f"{sg['r']:g} חזרות" if sg["bw"] else f"{sg['w']:g}×{sg['r']:g}" + (", טמפו איטי" if sg.get("cap") else "")) if sg else "בלי משקל קודם"
            parts.append(f"{L['name']} ({load})")
        prefix = f"{group[0]['ss']}: " if j > i else "• "
        lines.append(prefix + " + ".join(parts))
        i = j + 1
    return ([DELOAD_LINE] if in_deload(date_str) and lines else []) + lines


def volume(days: dict[str, dict], end: dt.date) -> dict[str, int]:
    start = (end - dt.timedelta(days=5)).isoformat()
    v: dict[str, int] = {}
    for k, d in days.items():
        if start <= k <= end.isoformat():
            for e in d["workout"]["exercises"]:
                v[e["muscle"]] = v.get(e["muscle"], 0) + len(done_sets(e))
    return v


# ---------- schedule and plans ----------

def norm_schedule(v: Optional[dict]) -> dict[str, list[dict]]:
    def f(arr):
        out = []
        for x in arr or []:
            if not x.get("n"):
                continue
            o = {"t": str(x.get("t") or ""), "n": str(x["n"]), "d": str(x.get("d") or ""), "kind": str(x.get("kind") or "other")}
            if isinstance(x.get("p"), (int, float)):
                o.update(p=x["p"], f=x.get("f") or 0, c=x.get("c") or 0)
                if isinstance(x.get("k"), (int, float)):
                    o["k"] = x["k"]
            for key in ("away", "where", "leave", "buy", "home", "moved"):  # on-the-go meals; moved: why it moved today
                if isinstance(x.get(key), str) and x[key]:
                    o[key] = x[key]
            if isinstance(x.get("home_m"), dict):
                o["home_m"] = x["home_m"]
            if x.get("pinned"):  # time set by the user; the planner keeps it
                o["pinned"] = True
            if x.get("late"):  # moved by late_day: the day started late (fewer top-ups, its own reminder key)
                o["late"] = True
            if isinstance(x.get("base"), dict):  # template version before automatic top-ups or skips
                o["base"] = {k: x["base"][k] for k in BASE_KEYS if k in x["base"]}
            if x.get("auto"):
                o["auto"] = True
            out.append(o)
        return out
    v = v or {}
    return {"train": f(v.get("train")), "rest": f(v.get("rest"))}


def day_plan(schedule: dict, day: dict) -> list[dict]:
    if day.get("plan"):
        return norm_schedule({"train": day["plan"]})["train"]
    return meal_template(schedule, day["type"], day.get("date") or "")


# ---------- foods the user can't eat for a while (config/avoid) ----------
# {items: [{word, until, why?}]}: no plan, top-up or on-the-go meal the bot builds carries the word until
# that day (inclusive). Loaded by store.program() with the targets.
AVOID: list[dict] = []
# A word matches at the start of a Hebrew word, after an optional one-letter prefix (ובננה, ותפוח).
_PREFIX = r"(?<![א-ת])[ובלהמכש]?"
# Foods whose word needs a tighter match (תפוח, not תפוחי אדמה).
AVOID_MATCH = {"חלב": re.compile(_PREFIX + r"חלב(?![א-ת])"), "דג": re.compile(_PREFIX + r"דג(?:ים|י)?(?![א-ת])"),  # not חלבון, not דגנים
               "תפוח": re.compile(_PREFIX + r"תפוח(?:ים)?(?![א-ת])(?!\s*אדמה)")}


def _swap_dates(m):  # a date ~0.2 g protein, 18 g carbs, 73 kcal; a tablespoon of silan (20 g) ~16 g carbs, 60 kcal
    n = int(m.group(1))
    return f"{n} כפות סילאן", (-0.2 * n, 0.0, -2.0 * n, -13.0 * n)


def _swap_apple_cakes(m):  # an apple and corn cakes → soft oat porridge with about the same calories
    n = int(m.group(1))
    p, f, c, k = 0.5 + 0.6 * n, 0.3 + 0.2 * n, 25 + 6.6 * n, 95 + 31 * n
    g = max(30, int(round(k / 3.89 / 5)) * 5)  # oats per gram: 0.17 p, 0.069 f, 0.66 c, 3.89 kcal
    return f"דייסה רכה מ-{g} ג׳ שיבולת שועל במים", (0.17 * g - p, 0.069 * g - f, 0.66 * g - c, 3.89 * g - k)


_APPLE_CAKES = re.compile(r"(?<![א-ת])תפוח,\s*(\d+)\s*פריכיות תירס")
# How a template meal drops an avoided food: [(pattern, match -> (replacement, (p, f, c, kcal) change))], in order.
# A banana is about 1.1 g protein, 0.3 g fat, 27 g carbs, 105 kcal; a tablespoon of honey 17 g carbs, 64 kcal.
AVOID_SWAPS = {
    "תמר": [(re.compile(r"(\d+)\s*תמרים"), _swap_dates)],
    "בננ": [(re.compile(r"(?<![א-ת])([ובלהמכש]?)בננה(?![א-ת])"),
             lambda m: (m.group(1) + "2 כפות סילאן", (-1.1, -0.3, 5.0, 15.0)))],
    "תפוח": [(_APPLE_CAKES, _swap_apple_cakes)],
    "פריכ": [(_APPLE_CAKES, _swap_apple_cakes)],
    "דבש": [(re.compile(r"כף דבש"), lambda m: ("כף סילאן", (0.0, 0.0, -1.0, -4.0))),
            (re.compile(r"דבש"), lambda m: ("סילאן", (0.0, 0.0, 0.0, 0.0)))],
}


def apply_avoid(v: Optional[dict]) -> list[dict]:
    AVOID[:] = [{"word": str(x.get("word") or "").strip(), "until": str(x.get("until") or "").strip(),
                 "why": str(x.get("why") or "").strip()}
                for x in (v or {}).get("items") or [] if str(x.get("word") or "").strip()]
    return list(AVOID)


def avoided_words(ds: str) -> list[str]:
    ds = ds or today().isoformat()
    return [a["word"] for a in AVOID if not a["until"] or ds <= a["until"]]


def has_avoided(text: str, ds: str) -> bool:
    """The text names a food the user avoids on that day (the word at the start of a Hebrew word: תמר → תמרים)."""
    return any((AVOID_MATCH.get(w) or re.compile(_PREFIX + re.escape(w))).search(text or "")
               for w in avoided_words(ds))


WHEY = "מי גבינה"  # in the list of whoever avoids milk (diet.py): most protein powders are whey, which is milk


def powder(text: str, ds: str) -> str:
    """For someone without milk a protein scoop is a plant one, everywhere the bot writes it."""
    if WHEY not in avoided_words(ds):
        return text
    return re.sub(r"(סקופ(?:ים של)? חלבון)(?! צמחי)", r"\1 צמחי", text or "")


def avoid_swap(x: dict, words: list[str]) -> dict:
    """A template meal without the avoided foods that have a known swap (3 dates → 3 tablespoons of silan)."""
    if "p" not in x:
        return x
    if WHEY in words and x.get("d"):
        x["d"] = re.sub(r"(סקופ(?:ים של)? חלבון)(?! צמחי)", r"\1 צמחי", x["d"])
    for w in words:
        for pat, fn in AVOID_SWAPS.get(w, []):
            for _ in range(3):
                m = pat.search(x.get("d") or "")
                if not m:
                    break
                text, deltas = fn(m)
                x["d"] = x["d"][:m.start()] + text + x["d"][m.end():]
                for key, delta in zip(("p", "f", "c", "k"), deltas):
                    if key in x:
                        x[key] = round(max(0.0, x[key] + delta), 1)
    return x


def meal_template(schedule: dict, typ: str, ds: str) -> list[dict]:
    """The meal template for a day type, with the foods the user avoids on that date swapped out."""
    words = avoided_words(ds)
    if not words:
        return schedule[typ]
    return [avoid_swap(dict(x), words) if x.get("kind") == "meal" else x for x in schedule[typ]]


MORNING_START = 9 * 60
PROGRAM: dict = {}  # trainAt: "HH:MM", when they usually train (the questionnaire, or set_week)


def train_at() -> int:
    return minutes(PROGRAM.get("trainAt")) or MORNING_START


# ---------- water ----------
# Drinks a day, ml. EFSA 2010: adequate total water is 2.5 L a day for men and 2.0 L for women, about 80% of it from
# drinks; training adds the sweat to replace. Creatine needs no extra water: it works through saturation,
# and the water it pulls into the muscle is not dehydration (nutrition.md).
WATER_REST, WATER_TRAINING = {"m": 2000, "f": 1600}, 500
WATER_DAY_END = 22 * 60  # the target should be reached by about 22:00
_WATER_RE = re.compile(r"(\d{2,4})\s*מ[״\"']?ל\s+מים")


def water_target(day: dict) -> int:
    return WATER_REST.get(PERSON.get("sex"), 2000) + (0 if day.get("type") == "rest" else WATER_TRAINING)


def meal_water(x: dict) -> int:
    """Water mixed into a planned meal, e.g. a shake "ב-300 מ״ל מים" (counts toward the day's water)."""
    m = _WATER_RE.search(x.get("d") or "")
    return int(m.group(1)) if m else 0


def water_behind(day: dict, now_min: int, wake_min: int) -> int:
    """How many ml the day trails an even pace from waking to WATER_DAY_END (0 when on pace)."""
    span = max(60, WATER_DAY_END - wake_min)
    frac = min(1.0, max(0.0, (now_min - wake_min) / span))
    return max(0, round(water_target(day) * frac) - (day.get("water") or 0))


# ---------- following the calendar during the day ----------

def clash(busy: list[tuple], s: int, e: int, travel: int = 0) -> Optional[tuple]:
    """The first busy (start, end, title) that overlaps s-e (with travel on both sides), or None."""
    return next((b for b in busy if b[0] < e + travel and s - travel < b[1]), None)


def reconcile_busy(plan: list[dict], busy: list[tuple], now_min: int, train_start: Optional[int] = None,
                   duration: int = 90) -> list[str]:
    """A coming meal that now falls inside a meeting moves to the nearest free time (in place).

    busy: (start, end, title) of today's events, the gym excluded. Meals the user pinned, eaten-out (away)
    meals, skipped meals and the pre/post-workout shakes stay. Returns Hebrew lines of what moved.
    """
    fixed = {"לפני האימון", "אחרי האימון"}
    wake = next((minutes(x["t"]) for x in plan if x["kind"] == "wake"), 0) or 0
    blocked = [(b[0], b[1]) for b in busy]
    if train_start is not None:
        blocked.append((train_start - 90, train_start + duration + 15))
    changes = []
    for x in sorted((x for x in plan if x["kind"] == "meal"), key=lambda x: minutes(x["t"]) or 0):
        m = minutes(x["t"])
        if (m is None or m <= now_min or "p" not in x or x.get("pinned") or x.get("away") or x["n"] in fixed):
            continue
        hit = next((b for b in busy if b[0] <= m < b[1]), None)
        if hit is None:
            continue
        others = [minutes(y["t"]) for y in plan if y is not x and y["kind"] == "meal" and "p" in y and minutes(y["t"]) is not None]
        shakes = [minutes(y["t"]) for y in plan if y["kind"] == "meal" and y["n"] in fixed]

        def ok(t: int) -> bool:
            return (max(wake + 15, now_min + 15) <= t <= 23 * 60 and not any(b0 <= t < b1 for b0, b1 in blocked)
                    and all(abs(t - o) >= 75 for o in others if o not in shakes) and all(abs(t - o) >= 45 for o in shakes))
        # After the meeting first (food can wait), then earlier if that is still ahead of us.
        cands = [hit[1] + d for d in range(0, 121, 15)] + [hit[0] - d for d in range(15, 121, 15)]
        best = next((t for t in cands if ok(t)), None)
        if best is None:
            continue
        old = x["t"]
        x["t"] = hm(best)
        x["moved"] = f"מ-{old}, בגלל {hit[2]}" if hit[2] else f"מ-{old}"
        changes.append(f"{old} {x['n']}: זז ל-{x['t']} ({hit[2] or 'פגישה'})")
    plan.sort(key=lambda x: minutes(x["t"]) if minutes(x["t"]) is not None else 9999)
    return changes


def find_slot(busy: list[tuple[int, int]], d: dt.date, preferred: int = MORNING_START, duration: int = 90,
              travel: int = 10, earliest: int = MORNING_START, latest: int = 1200) -> Optional[int]:
    """Start minute for a workout that clears every busy interval (with travel) and the gym's hours."""
    open_m, close_m = GYM_HOURS[d.weekday()]

    def fits(s: int) -> bool:
        e = s + duration
        if s < max(open_m, earliest) or e > close_m:
            return False
        return all(e + travel <= b0 or s - travel >= b1 for b0, b1 in busy)

    candidates = [preferred] + list(range(preferred + 30, latest + 1, 30)) + list(range(preferred - 30, earliest - 1, -30))
    return next((s for s in candidates if fits(s)), None)


def build_plan(template: list[dict], train_start: Optional[int], duration: int,
               busy: list[tuple[int, int]], away: Optional[list[dict]] = None,
               pins: Optional[list[dict]] = None, ds: str = "") -> list[dict]:
    """Template for the day, with the workout moved and meals kept out of busy blocks.

    pins: plan items the user set by hand; they keep their time and content and the rest fits around them.
    """
    plan = [dict(x) for x in template]
    pinned = {p["n"]: p for p in pins or [] if p.get("pinned")}
    for i, x in enumerate(plan):
        if x["n"] in pinned:
            plan[i] = dict(pinned[x["n"]])
    if train_start is not None:
        end = train_start + duration
        for x in plan:
            if x["kind"] == "train":
                x["t"] = hm(train_start)
                x["d"] = f"{GYM_NAME}, {hm(train_start)}–{hm(end)}"
            elif x["n"] == "לפני האימון":
                x["t"] = hm(train_start - 30)
            elif x["n"] == "אחרי האימון":
                x["t"] = hm(end + 15)
            elif x["kind"] == "wake" and (minutes(x["t"]) or 0) > train_start - 60:
                x["t"] = hm(train_start - 60)
    fixed = {"לפני האימון", "אחרי האימון"}
    # Full meals stay out of meetings and out of the window from 90 min before training
    # to 15 min after it, and keep at least 75 min from other meals (45 min from the
    # light pre/post-workout snacks).
    blocked = list(busy)
    if train_start is not None:
        blocked.append((train_start - 90, train_start + duration + 15))
    wake = next((minutes(x["t"]) for x in plan if x["kind"] == "wake"), 0) or 0
    shakes = [minutes(x["t"]) for x in plan if x["kind"] == "meal" and x["n"] in fixed]
    placed: list[int] = [minutes(x["t"]) for x in plan if x.get("pinned") and x["kind"] == "meal" and minutes(x["t"]) is not None]
    movable = sorted((x for x in plan if x["kind"] == "meal" and x["n"] not in fixed and not x.get("pinned")
                      and minutes(x["t"]) is not None), key=lambda x: minutes(x["t"]))

    def ok(t: int) -> bool:
        return (wake + 15 <= t <= 23 * 60 and not any(b0 <= t < b1 for b0, b1 in blocked)
                and all(abs(t - p) >= 75 for p in placed) and all(abs(t - p) >= 45 for p in shakes))

    away = away or []

    def out(t: int) -> Optional[dict]:
        return next((a for a in away if a["s"] <= t < a["e"]), None)

    for x in movable:
        m = minutes(x["t"])
        win = out(m)
        if win:
            # Out of the house at meal time: eat at home up to 45 min earlier or later, else on the go.
            best = next((t for d in range(0, 46, 15) for t in (m - d, m + d) if ok(t) and not out(t)), None)
            if best is None:
                # Eaten on the go: still keep the spacing from other meals.
                def spaced(t: int) -> bool:
                    return (wake + 15 <= t <= 23 * 60 and all(abs(t - p) >= 75 for p in placed)
                            and all(abs(t - p) >= 45 for p in shakes))
                at = next((t for d in range(0, 121, 15) for t in (m - d, m + d) if spaced(t)), m)
                x["t"] = hm(at)
                make_away(x, out(at) or win, ds)
                placed.append(at)
                continue
        else:
            best = next((t for d in range(0, 241, 15) for t in (m - d, m + d) if ok(t)), m)
        x["t"] = hm(best)
        placed.append(best)
    plan.sort(key=lambda x: minutes(x["t"]) if minutes(x["t"]) is not None else 9999)
    return plan


# ---------- rebalancing the rest of the day ----------

TOPUPS = [  # (name, p, f, c, kcal) — simple carb-heavy additions that need no cooking
    ("3 תמרים", 0.6, 0.0, 54.0, 220),
    ("50 ג׳ שיבולת שועל", 8.5, 3.5, 33.0, 195),
    ("150 ג׳ אורז מבושל", 4.0, 0.5, 42.0, 190),
    ("כף דבש", 0.0, 0.0, 17.0, 64),
]
SCOOP = ("סקופ חלבון", 29.8, 0.5, 1.5, 130)  # a typical 34 g scoop
CUTTABLE = ["מתוק מתוכנן", "ביניים", "שייק"]  # dropped first when the day is already over target


def logged_plan_names(day: dict) -> set[str]:
    return {i["n"].split(":")[0].strip() for i in day["items"]}


def _future_meals(plan: list[dict], day: dict, now_min: int) -> list[dict]:
    done = logged_plan_names(day)
    return [x for x in plan if x["kind"] == "meal" and "p" in x and (minutes(x["t"]) or 0) > now_min
            and x["n"] not in done]


BASE_KEYS = ("d", "p", "f", "c", "k", "kind")


def _keep_base(x: dict) -> None:
    """Remember the template version of a meal before the first automatic change."""
    if "base" not in x:
        x["base"] = {k: x[k] for k in BASE_KEYS if k in x}


def restore(x: dict) -> None:
    """Undo automatic changes (top-ups, auto-skips) so a rebalance starts from the template meal."""
    b = x.pop("base", None)
    if b:
        for k in BASE_KEYS:
            x.pop(k, None)
        x.update(b)
    x.pop("auto", None)


def _add(x: dict, name: str, p: float, f: float, c: float, k: float) -> None:
    _keep_base(x)
    cur = kcal(x)
    x["d"] = (x["d"] + " + " if x.get("d") else "") + name
    x["p"], x["f"], x["c"] = round(x["p"] + p, 1), round(x["f"] + f, 1), round(x["c"] + c, 1)
    x["k"] = round(cur + k)


def mark_skipped(x: dict, why: str, auto: bool = False) -> None:
    """Turn a planned meal into a note line: no macros, so it no longer counts.

    auto=True: the rebalance did it, and a later rebalance may bring the meal back.
    auto=False: the user skipped or replaced it, so it stays skipped.
    """
    if auto:
        _keep_base(x)
        x["auto"] = True
    else:
        x.pop("base", None)
        x.pop("auto", None)
    for key in ("p", "f", "c", "k"):
        x.pop(key, None)
    x["kind"] = "other"
    x["d"] = why


TRIM_MARK = "פחות היום"


def trim_candidate(day: dict, plan: list[dict], now_min: int) -> Optional[dict]:
    """The home meal still ahead with the most carbs, as the template has it (without automatic top-ups)."""
    plan = [dict(x) for x in plan]
    for x in plan:
        if (minutes(x["t"]) or 0) > now_min and (x.get("base") or x.get("auto")):
            restore(x)
    meals = [x for x in _future_meals(plan, day, now_min) if x.get("c", 0) > 0 and not x.get("away")]
    return max(meals, key=lambda y: y["c"]) if meals else None


def trim_for_target(day: dict, plan: list[dict], now_min: int) -> Optional[dict]:
    """A one-day lower target comes off the one meal chosen when the user approved it, once. Runs inside rebalance,
    so restoring the template can't undo it; once that meal is eaten or past, nothing else is cut."""
    adj = day.get("targetAdj")
    if not adj or adj["c"] >= 0 or not adj.get("meal") or day["type"] != "rest":
        return None
    x = next((y for y in _future_meals(plan, day, now_min) if y["n"] == adj["meal"]), None)
    if x is None or x.get("away") or TRIM_MARK in x.get("d", ""):
        return None
    cut = min(-adj["c"], x["c"])
    _keep_base(x)
    k = kcal(x)
    x["c"], x["k"] = round(x["c"] - cut, 1), round(k - cut * 4)
    x["d"] = (x["d"] + " · " if x.get("d") else "") + f"{cut:g} ג׳ פחמימות {TRIM_MARK}"
    return x


def rebalance(day: dict, plan: list[dict], now_min: int, kcal_tol: int = 150, p_tol: int = 15) -> tuple[list[dict], list[str]]:
    """Adjust the meals still ahead so the day lands on target. Returns (plan, changes in Hebrew)."""
    plan = [dict(x) for x in plan]
    for x in plan:
        if (minutes(x["t"]) or 0) > now_min and (x.get("base") or x.get("auto")):
            restore(x)  # start again from the template, so top-ups never pile up
    trim_for_target(day, plan, now_min)
    future = _future_meals(plan, day, now_min)
    if not future:
        return plan, []
    g, eaten = day_target(day), totals(day)
    gap_k = g["k"] - eaten["k"] - sum(kcal(x) for x in future)
    gap_p = g["p"] - eaten["p"] - sum(x["p"] for x in future)
    changes: list[str] = []
    scoop_to = next((x for x in future if "p" in x and SCOOP[0] not in x.get("d", "") and "חלבון" not in x.get("d", "")), None)
    if gap_p > p_tol and scoop_to is not None:
        x = scoop_to
        scoop = powder(SCOOP[0], day.get("date") or "")
        _add(x, scoop, *SCOOP[1:])
        gap_k -= SCOOP[4]
        gap_p -= SCOOP[1]
        changes.append(f"{x['t']} {x['n']}: הוספתי {scoop} (חסר חלבון)")
    late = any(x.get("late") for x in plan)  # a squeezed day: protein first, at most one top-up (no chasing the target)
    if goal() == "lose":
        kcal_tol = 300  # someone losing weight isn't pushed to fill a small gap
    for _ in range(1 if late or goal() == "lose" else 3):
        if gap_k <= kcal_tol:
            break
        def free(t):  # meals that don't have this top-up yet: never two of the same on one meal
            return [x for x in future if "p" in x and t[0] not in x.get("d", "")]
        tops = [t for t in TOPUPS if not has_avoided(t[0], day.get("date") or "")]
        fits = [t for t in tops if t[4] <= gap_k + 100 and free(t)] or [t for t in tops[::-1] if free(t)][:1]
        if not fits:
            break
        name, p, f, c, k = max(fits, key=lambda t: t[4])
        target = min(free((name,)), key=kcal)
        _add(target, name, p, f, c, k)
        gap_k -= k
        changes.append(f"{target['t']} {target['n']}: הוספתי {name}")
    if gap_k < -kcal_tol:
        for n in CUTTABLE:
            x = next((y for y in future if y["n"] == n and "p" in y), None)
            if x is None or gap_k >= -kcal_tol:
                continue
            if gap_p + x["p"] > p_tol:  # dropping it would leave protein short
                continue
            gap_k += kcal(x)
            gap_p += x["p"]
            mark_skipped(x, "מדלגים היום: כבר עברת את יעד הקלוריות", auto=True)
            changes.append(f"{x['t']} {x['n']}: מדלגים")
    # A main meal that no longer fits: less than half of it is left for the day (they likely already ate it).
    left = g["k"] - eaten["k"]
    for x in [y for y in future if "p" in y]:
        if left < kcal(x) / 2:
            mark_skipped(x, f"מדלגים: נשארו היום רק {max(0, left):.0f} קק״ל", auto=True)
            changes.append(f"{x['t']} {x['n']}: מדלגים (היום כבר כמעט ביעד)")
        else:
            left -= kcal(x)
    return plan, changes


def meal_still_needed(day: dict, x: dict) -> bool:
    """False when the day has less than half of this meal's calories left: no reminder for it."""
    return "p" in x and remaining(day)["k"] >= kcal(x) / 2


def behind(day: dict, plan: list[dict], now_min: int) -> dict:
    """How far the logged food trails what the plan expected by now."""
    due = [x for x in plan if x["kind"] == "meal" and "p" in x and (minutes(x["t"]) or 0) <= now_min]
    t = totals(day)
    return {"k": sum(kcal(x) for x in due) - t["k"], "p": sum(x["p"] for x in due) - t["p"], "logged": len(day["items"])}


# ---------- a day that started late or fell apart ----------

LATE_GAP = 120  # minutes between meals on a squeezed day
LATE_LAST = 23 * 60 + 30  # the plan never runs past midnight
LATE_HOURS = 6 * 60  # the default bedtime is at least this long after the first meal
WORKOUT_MEALS = ("לפני האימון", "אחרי האימון")


def missed_meals(day: dict, plan: list[dict], now_min: int) -> int:
    """Planned meals whose time has passed and that nothing logged matches."""
    done = logged_plan_names(day)
    return sum(1 for x in plan if x["kind"] == "meal" and "p" in x and (minutes(x["t"]) or 0) <= now_min
               and x["n"] not in done)


def late_day(day: dict, plan: list[dict], start_min: int, bed_min: Optional[int] = None) -> tuple[list[dict], list[str]]:
    """Fit the meals not eaten yet, missed ones too, into the hours left: one every LATE_GAP minutes from start_min
    to bed. The planned snacks go first when they don't fit, then the smallest meal joins its neighbour. Meals
    around a workout still ahead, on-the-go meals and meals the user pinned ahead stay. The target stays: rebalance
    then adds protein and at most one top-up. Returns (plan, ["HH:MM name", ...])."""
    plan = [dict(x) for x in plan]
    for x in plan:
        if x.get("base") or x.get("auto"):
            restore(x)  # back to the template meal: rebalance re-fits it afterwards
    done = logged_plan_names(day)
    start = -(-start_min // 15) * 15
    train = next((x for x in plan if x["kind"] == "train"), None) if day["type"] == "train" else None
    t0 = minutes(train["t"]) if train else None
    ahead = t0 is not None and t0 > start
    blocked = [(t0 - 90, t0 + 105)] if ahead else []

    def stays(x: dict) -> bool:
        m = minutes(x["t"]) or 0
        return bool(x.get("away")) or (ahead and x["n"] in WORKOUT_MEALS) or (bool(x.get("pinned")) and m >= start)

    meals = [x for x in plan if x["kind"] == "meal" and "p" in x and x["n"] not in done]
    fixed = [minutes(x["t"]) or 0 for x in meals if stays(x)]
    movable = [x for x in meals if not stays(x)]
    last = max((minutes(x["t"]) or 0 for x in plan if x["kind"] == "meal"), default=22 * 60)
    bed = min(LATE_LAST, bed_min if bed_min is not None else max(last, start + LATE_HOURS))
    slots, t = [], start
    while t <= bed:
        if any(b0 <= t < b1 for b0, b1 in blocked) or any(abs(t - f) < 60 for f in fixed):
            t += 15
            continue
        slots.append(t)
        t += LATE_GAP
    if not slots:
        return plan, []
    for n in CUTTABLE:  # the planned snacks give way first
        if len(movable) <= len(slots):
            break
        x = next((y for y in movable if y["n"] == n), None)
        if x is not None:
            mark_skipped(x, "מדלגים היום: היום התחיל מאוחר")
            movable.remove(x)
    while len(movable) > len(slots):  # still too many: the smallest meal joins its neighbour
        i = min(range(len(movable)), key=lambda j: kcal(movable[j]))
        a = movable.pop(i)
        b = movable[min(i, len(movable) - 1)]
        k = kcal(a) + kcal(b)
        b.pop("base", None)
        b["d"] = f"{b.get('d') or b['n']} + {a['n']}: {a.get('d') or ''}".rstrip(": ")
        b["p"], b["f"], b["c"], b["k"] = (round(b["p"] + a["p"], 1), round(b["f"] + a["f"], 1),
                                          round(b["c"] + a["c"], 1), round(k))
        mark_skipped(a, f"צורף ל{b['n']}")
    if len(movable) > 1 and len(movable) < len(slots):  # spread them over the hours left
        slots = [slots[round(i * (len(slots) - 1) / (len(movable) - 1))] for i in range(len(movable))]
    moved = []
    for x, at in zip(movable, slots):
        x["t"], x["pinned"], x["late"] = hm(at), True, True
        moved.append(f"{x['t']} {x['n']}")
    plan.sort(key=lambda x: minutes(x["t"]) if minutes(x["t"]) is not None else 9999)
    return plan, moved


# ---------- the weekly review ----------

TREND_DAYS = 28
FALLEN = 0.8  # a day under 80% of its calorie target, or with nothing logged, counts as fallen
SLEEP_SHORT = 6  # hours: under this is a short night (the bot offers a lighter workout)
DELOAD_WEEKS = 6  # SKILL.md: a deload every 6-8 weeks
AUTO_LOGGED = "נרשם אוטומטית"  # the 21:30 job's note on a workout filled in from the plan


def fallen_day(d: dict) -> bool:
    return not d["items"] or totals(d)["k"] < FALLEN * day_target(d)["k"]


def weight_trend(days: dict[str, dict], end: dt.date, n_days: int = TREND_DAYS) -> Optional[dict]:
    """Least-squares slope of the morning weights over the last n_days (end included), in kg a week.
    A weigh-in the morning after a day with under half the target eaten is left out: that drop is food and water.
    None with fewer than 10 weigh-ins or under two weeks between the first and the last."""
    lo = end - dt.timedelta(days=n_days - 1)
    pts = []
    for k in sorted(days):
        d = parse_date(k)
        if not lo <= d <= end or days[k]["weight"] is None:
            continue
        prev = days.get((d - dt.timedelta(days=1)).isoformat())
        if prev is not None and (not prev["items"] or totals(prev)["k"] < 0.5 * day_target(prev)["k"]):
            continue
        pts.append((d.toordinal(), days[k]["weight"]))
    if len(pts) < 10 or pts[-1][0] - pts[0][0] < 14:
        return None
    mx = sum(x for x, _ in pts) / len(pts)
    my = sum(y for _, y in pts) / len(pts)
    slope = sum((x - mx) * (y - my) for x, y in pts) / sum((x - mx) ** 2 for x, _ in pts)
    return {"kg_week": round(slope * 7, 2), "weigh_ins": len(pts), "avg": round(my, 1)}


def real_sessions(days: dict[str, dict], name: str, before: str) -> list[dict]:
    """Sessions of an exercise the user did, newest first: not filled in from the plan and left unconfirmed (a tap on
    "done as planned" counts), and not in a deload week."""
    out = []
    for h in history(days, name, before):
        w = days[h["date"]]["workout"]
        if (not w["done"] and (w.get("fromPlan") or AUTO_LOGGED in (w.get("notes") or ""))) or in_deload(h["date"]):
            continue
        out.append(h)
    return out


def stalled_lifts(days: dict[str, dict], items: list[dict], plans: dict, before: str) -> list[dict]:
    """Exercises in the plan whose last 3 reported sessions show no progress ("stuck"), or that are 2+ reps over
    the range at the same load as 3 sessions ago ("over": the next load may be a big jump on that machine)."""
    names: list[str] = []
    for cd in sorted(plans):
        for L in lib_day(items, plans, cd):
            if L["name"] not in names:
                names.append(L["name"])
    out = []
    for n in names:
        s = real_sessions(days, n, before)[:3]
        if len(s) < 3:
            continue
        new, old = s[0]["sets"], s[-1]["sets"]
        wn, wo = work_weight(new), work_weight(old)
        if wn <= 0:
            continue
        rn = max(x["r"] for x in new if x["w"] == wn)
        ro = max(x["r"] for x in old if x["w"] == wo)
        hi = (lib_for(items, n) or {}).get("hi", 12)
        if wn == wo and rn >= hi + 2:  # reps keep piling up at one load: the jump to the next one is the problem
            out.append({"name": n, "w": wn, "r": rn, "why": "over"})
        elif wn < wo or (wn == wo and rn <= ro):
            out.append({"name": n, "w": wn, "r": rn, "why": "stuck"})
    return out


def week_band(kg: float) -> tuple[float, float]:
    """The weekly weight change that counts as on track, in kg. Losing: 0.25% to 1% of body weight a week, the pace
    that keeps muscle; gaining: a lean bulk's 0.1 to 0.4; keeping: up to 0.2 either way."""
    return {"gain": (0.1, 0.4), "keep": (-0.2, 0.2)}.get(goal()) or (round(-0.01 * kg, 2), round(-0.0025 * kg, 2))


def weekly_review(days: dict[str, dict], today_d: dt.date, items: list[dict], plans: dict,
                  skip: frozenset = frozenset(), floor: float = 0) -> dict:
    """Sunday's review: the 4-week weight trend against the user's goal, how the eating went, stalled lifts, and one
    proposal at most.

    Over the band: 150 kcal less (when losing or keeping, only if they logged and ate close to the target: otherwise the
    extra is in what wasn't logged, not in the target), and never under floor. Under the band: 200 kcal more if they ate
    close to the target. A deload after 6 weeks of steady training. skip: kinds not to offer now (declined lately, or a
    calorie change too recent to judge)."""
    ds = today_d.isoformat()
    trend = weight_trend(days, today_d)
    start = parse_date(min((k for k, d in days.items() if k <= ds and not is_empty(d)), default=ds))  # their first day here
    past = [(today_d - dt.timedelta(days=i)).isoformat() for i in range(1, TREND_DAYS + 1)]
    past = [k for k in past if parse_date(k) >= start]
    logged = [days[k] for k in past if k in days and days[k]["items"]]
    eat = round(100 * sum(totals(d)["k"] / day_target(d)["k"] for d in logged) / len(logged)) if logged else None
    fallen = [k for k in past if fallen_day(days.get(k) or blank_day(k))]
    week = past[:7]
    steady = eat is not None and eat >= 95 and len(fallen) <= 2
    on_target = eat is not None and eat <= 105 and len(logged) >= 0.85 * len(past)
    last = DELOAD.get("to")
    since = max(start, parse_date(last) + dt.timedelta(days=1)) if last else start
    weeks = max(0, (today_d - since).days // 7)
    trained = sum(1 for k in days if since.isoformat() <= k <= ds and has_workout(days[k]))
    deload_due = weeks >= DELOAD_WEEKS and trained >= 2 * weeks and not in_deload(ds) and not (DELOAD and DELOAD["from"] > ds)
    tomorrow = today_d + dt.timedelta(days=1)
    lo, hi = week_band(trend["avg"] if trend else 70)
    options, at_floor = [], False
    if trend and trend["kg_week"] > hi and (goal() == "gain" or on_target):
        if min(TARGETS[t]["k"] for t in ("train", "rest")) - 150 >= floor:
            options.append({"kind": "cut", "k": -150, "c": -38})
        else:
            at_floor = True
    if trend and trend["kg_week"] < lo and steady:
        options.append({"kind": "add", "k": 200, "c": 50})
    if deload_due:
        options.append({"kind": "deload", "from": tomorrow.isoformat(),
                        "to": (tomorrow + dt.timedelta(days=6)).isoformat(), "weeks": weeks,
                        "first": not last})
    proposal = next((o for o in options if o["kind"] not in skip), None)
    nights = [days[k]["sleep"] for k in [ds] + past[:6] if k in days and days[k].get("sleep") is not None]
    sleep = ({"avg": round(sum(nights) / len(nights), 1), "nights": len(nights),
              "short": sum(1 for h in nights if h < SLEEP_SHORT)} if nights else None)
    return {"date": ds, "goal": goal(), "band": (lo, hi), "trend": trend, "eat_pct": eat, "logged_days": len(logged),
            "days": len(past), "fallen": sorted(fallen), "fallen_week": sorted(k for k in fallen if k in week),
            "steady": steady, "on_target": on_target, "at_floor": at_floor,
            "stalled": stalled_lifts(days, items, plans, ds)[:3], "deload_weeks": weeks, "proposal": proposal,
            "sleep": sleep}


# ---------- motivation: streaks, the day's key lift, progress ----------

def protein_hit(d: dict) -> bool:
    return bool(d["items"]) and totals(d)["p"] >= TARGETS[d["type"]]["p"] * 0.95


def streaks(days: dict[str, dict], today_d: dt.date) -> dict[str, int]:
    """Consecutive days ending today (if it already counts) or yesterday.

    closed: days closed from the checklist; train: training days with a logged workout
    (rest days don't break it); protein: days at 95%+ of the protein target.
    """
    def run(ok, skip=lambda d, day: False) -> int:
        n, d = 0, today_d
        today_doc = days.get(d.isoformat())
        if not (today_doc and ok(today_doc)):
            d -= dt.timedelta(days=1)
        for _ in range(366):
            doc = days.get(d.isoformat())
            if doc is not None and ok(doc):
                n += 1
            elif not skip(d, doc):
                break
            d -= dt.timedelta(days=1)
        return n

    return {
        "closed": run(lambda x: x["closed"]),
        "train": run(lambda x: x["type"] == "train" and has_workout(x),
                     skip=lambda d, doc: day_type(doc, d) == "rest"),
        "protein": run(protein_hit),
    }


def streak_line(st: dict[str, int]) -> Optional[str]:
    parts = []
    if st["closed"] >= 2:
        parts.append(f"{st['closed']} ימים סגורים")
    if st["train"] >= 2:
        parts.append(f"{st['train']} אימונים בלי פספוס")
    if st["protein"] >= 3:
        parts.append(f"{st['protein']} ימים ביעד חלבון")
    return "רצף: " + " · ".join(parts) + ". שומרים עליו." if parts else None


def key_lift(days: dict[str, dict], items: list[dict], plans: dict, cd: int, ds: str) -> Optional[dict]:
    """The day's headline lift: the first planned exercise that goes up in weight, else the first with history."""
    first = None
    for L in lib_day(items, plans, cd):
        hist = history(days, L["name"], ds)
        if not hist:
            continue
        sg = suggest(L["name"], L["muscle"], lib_for(items, L["name"]), hist[0])
        if not sg or sg["bw"]:
            continue
        hit = {"name": L["name"], "w": sg["w"], "r": sg["r"], "up": sg["up"],
               "prev": ", ".join(f"{s['w']:g}×{s['r']:g}" for s in hist[0]["sets"])}
        if sg["up"]:
            return hit
        first = first or hit
    return first


def best_set(hist: list[dict]) -> Optional[dict]:
    sets = [s for h in hist for s in h["sets"]]
    return max(sets, key=e1rm) if sets else None


def prs_on(days: dict[str, dict], ds: str) -> list[str]:
    """Personal records set on a day: 'name w×r (קודם w×r)'."""
    out, seen = [], set()
    for e in days.get(ds, {"workout": {"exercises": []}})["workout"]["exercises"]:
        if e["name"] in seen:
            continue
        sets = [s for s in e["sets"] if (s.get("r") or 0) > 0 and s.get("w") is not None]
        prev = best_set(history(days, e["name"], ds))
        if not sets or prev is None:
            continue
        top = max(sets, key=e1rm)
        if e1rm(top) > e1rm(prev) + 1e-9:
            seen.add(e["name"])
            out.append(f"{e['name']} {top['w']:g}×{top['r']:g} (קודם {prev['w']:g}×{prev['r']:g})")
    return out


def progress_since_start(days: dict[str, dict]) -> list[str]:
    """Top working weight: first logged session vs latest, biggest gains first."""
    first: dict[str, float] = {}
    last: dict[str, float] = {}
    for k in sorted(days):
        for e in days[k]["workout"]["exercises"]:
            ws = [s["w"] for s in e["sets"] if (s.get("r") or 0) > 0 and s.get("w")]
            if ws:
                first.setdefault(e["name"], max(ws))
                last[e["name"]] = max(ws)
    gains = sorted(((last[n] - first[n], n) for n in first if last[n] != first[n]), reverse=True)
    return [f"{n} {first[n]:g}→{last[n]:g} ({d:+g})" for d, n in gains if d > 0][:4]


# ---------- tidying a finished workout ----------

def tidy_done_workout(w: dict) -> int:
    """Drop sets with no reps and rows left empty, and keep each superset's rows together.

    Run when a workout is marked done. Returns how many exercise rows were removed.
    """
    for e in w["exercises"]:
        e["sets"] = [s for s in e["sets"] if (s.get("r") or 0) > 0]
    keep = [e for e in w["exercises"] if e["sets"]]
    removed = len(w["exercises"]) - len(keep)
    order: list = []
    groups: dict = {}
    for i, e in enumerate(keep):
        k = e.get("ss") or f"#{i}"
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(e)
    w["exercises"] = [e for k in order for e in groups[k]]
    return removed


def find_exercise(exs: list[dict], name: str, superset: Optional[str]) -> Optional[int]:
    """Index of the row to act on. superset: a letter, '-' for rows without one, or None for any.

    Among matches, an empty row (no logged reps) is preferred.
    """
    def ok(e):
        if e["name"] != name:
            return False
        if superset is None:
            return True
        return (e.get("ss") or "-") == superset

    hits = [i for i, e in enumerate(exs) if ok(e)]
    empty = [i for i in hits if not done_sets(exs[i])]
    return (empty or hits or [None])[0]


# ---------- meals away from home ----------

TRAVEL_MIN = 20  # assumed travel each way to an away event
AWAY_WORDS = ("הופעה", "אירוע", "חתונה", "מסעד", "סידור", "נסיעה", "טיסה", "פגישה")
NOT_A_PLACE = ("http", "zoom", "meet.google", "teams", "פגישת")
# Easy to carry, from food the user has at home: (name, p, f, c, kcal)
PORTABLE = [
    ("שייקר: סקופ חלבון במים + 3 תמרים", 30.4, 0.5, 55.5, 350),
    ("יוגורט חלבון (200 ג׳) + בננה", 21.3, 6.4, 39.0, 295),
    ("חטיף חלבון + תפוח", 20.0, 7.0, 42.0, 310),
    ("3 תמרים + 30 ג׳ אגוזים", 5.0, 18.0, 58.0, 410),
    ("2 פריכיות עם שקיק חמאת בוטנים + בננה", 5.0, 8.5, 43.0, 270),
    ("שייקר: סקופ חלבון במים + בקבוק מיץ 330 מ״ל", 31.3, 1.0, 35.5, 280),  # orange juice ~1.5/0.5/34/150
    ("יוגורט סויה חלבון (200 ג׳) + בקבוק מיץ 330 מ״ל", 21.7, 6.6, 46.0, 340),
]


def is_away(e: dict) -> bool:
    """An event that takes the user out of the house: a physical address, 3+ hours, or an outing word."""
    if e.get("all_day") or not e.get("start") or not e.get("end"):
        return False
    loc = (e.get("location") or "").strip().lower()
    physical = bool(loc) and not any(w in loc for w in NOT_A_PLACE)
    long = (e["end"] - e["start"]).total_seconds() >= 3 * 3600
    title = (e.get("title") or "").lower()
    return physical or long or any(w in title for w in AWAY_WORDS)


def away_events(events: list[dict]) -> list[dict]:
    """The events that take the user out, by start time. The gym has its own leave reminder."""
    return sorted((e for e in events if is_away(e) and "חדר כושר" not in (e.get("title") or "")),
                  key=lambda e: e["start"])


def place_of(e: dict) -> str:
    """The event's full location when it is a real place, else ""."""
    loc = (e.get("location") or "").strip()
    return "" if any(w in loc.lower() for w in NOT_A_PLACE) else loc


def norm_travel(v: Optional[dict]) -> dict:
    """config/travel: {default: minutes, places: [{match, minutes}]}; match is found in an event's location or title.

    live: {location: minutes} from Waze for this planning run (never saved); it wins over places and default.
    """
    v = v or {}
    places = [{"match": str(p.get("match") or "").strip(), "minutes": int(p.get("minutes") or TRAVEL_MIN)}
              for p in v.get("places") or [] if str(p.get("match") or "").strip()]
    out = {"default": int(v.get("default") or TRAVEL_MIN), "places": places}
    if v.get("live"):
        out["live"] = {str(k): int(m) for k, m in v["live"].items()}
    return out


def travel_for(e: dict, travel: dict) -> int:
    """Minutes to the event: Waze's live answer, else the manual place match, else the default."""
    live = (travel.get("live") or {}).get(place_of(e))
    if live is not None:
        return live
    hay = f"{e.get('location') or ''} {e.get('title') or ''}".lower()
    hit = next((p for p in travel["places"] if p["match"].lower() in hay), None)
    return hit["minutes"] if hit else travel["default"]


def away_windows(events: list[dict], d: dt.date, travel: Optional[dict] = None, join_gap: int = 60) -> list[dict]:
    """Minutes from midnight when the user is out, travel included: [{s, e, title, location}].

    Away events less than an hour apart are one outing (they go from one to the next). Travel time
    comes from travel_for: Waze live minutes, else config/travel per place, else the default (20 min).
    """
    travel = travel or norm_travel(None)
    raw = []
    for e in away_events(events):
        s_ = e["start"].hour * 60 + e["start"].minute if e["start"].date() == d else 0
        en = e["end"].hour * 60 + e["end"].minute if e["end"].date() == d else 24 * 60 - 1
        title = re.sub(r"\s+", " ", re.sub(r"[^\w\s׳״'\-.,:()]", "", e.get("title") or "")).strip()
        loc = place_of(e).split(",")[0].strip()
        mins = travel_for(e, travel)
        if raw and s_ - raw[-1]["end"] < join_gap:
            last = raw[-1]
            last["end"] = max(last["end"], en)
            last["titles"].append(title)
            last["location"] = loc or last["location"]
            last["back"] = mins  # travel home is from the last place
        else:
            raw.append({"start": s_, "end": en, "titles": [title], "location": loc, "to": mins, "back": mins})
    return [{"s": max(0, w["start"] - w["to"]), "e": min(24 * 60 - 1, w["end"] + w["back"]),
             "title": " ואז ".join(w["titles"]), "location": w["location"]} for w in raw]


def pick_portable(p: float, k: float, ds: str = "") -> tuple:
    opts = [o for o in PORTABLE if not has_avoided(o[0], ds)] or [("משהו קל לקחת שמתאים לך", 20.0, 8.0, 35.0, 290)]
    best = min(opts, key=lambda o: abs(o[4] - k) / 100 + abs(o[1] - p) / 8)
    return (powder(best[0], ds), *best[1:])


def buy_text(kcal_: float, location: str, ds: str = "") -> str:
    where = f" באזור {location}" if location else ""
    if kcal_ >= 450:
        shop = [w for w in ("סלט עוף מוכן", "פריכיות", "משקה חלבון צמחי") if not has_avoided(w, ds)]
        return (f"או לקנות{where}: שווארמה עוף בצלחת עם אורז, חזה עוף על הגריל עם אורז או תפוחי אדמה, "
                f"או סושי סלמון (12–16 יחידות). מסופר: {', '.join(shop[:-1])} ו{shop[-1]}.")
    small = [o for o in ("משקה חלבון צמחי ובננה", "חטיף חלבון ותפוח", "משקה חלבון צמחי ובקבוק מיץ")
             if not has_avoided(o, ds)]
    return f"או לקנות{where} בסופר או בקיוסק: {', או '.join(small[:2])}."


def retime_away(plan: list[dict], windows: list[dict], min_shift: int = 0, only: Optional[set] = None) -> dict[str, str]:
    """Set each away item's 'leave' from the matching window (same outing title, else the window
    that contains the item's time), when it moves by at least min_shift minutes.
    only: outing titles to touch (the traffic check passes the departures that are due).
    Changes plan in place; returns {title: leave} for what moved."""
    moved = {}
    for x in plan:
        if not x.get("away") or (only is not None and x["away"] not in only):
            continue
        m = minutes(x["t"])
        win = next((w for w in windows if w["title"] == x["away"]), None) or \
            next((w for w in windows if m is not None and w["s"] <= m <= w["e"]), None)
        old = minutes(x.get("leave") or "")
        if win and x.get("leave") != hm(win["s"]) and (old is None or abs(win["s"] - old) >= min_shift):
            x["leave"] = hm(win["s"])
            moved[x["away"]] = x["leave"]
    return moved


AWAY_KEYS = ("away", "where", "leave", "buy", "home", "home_m")


def reconcile_away(plan: list[dict], windows: list[dict], now_min: int, template: Optional[list[dict]] = None,
                   ds: str = "") -> list[str]:
    """Bring a saved plan in line with today's calendar, in place. Returns what changed (Hebrew).

    An on-the-go meal whose outing is gone goes back to its home version, even if its time has
    passed and it wasn't eaten yet. A coming meal that now falls inside an outing goes on the road.
    The meals around the workout and anything the user set by hand stay as they are.
    """
    by_name = {t["n"]: t for t in template or []}
    changes: list[str] = []
    for x in plan:
        m = minutes(x["t"])
        win = next((w for w in windows if m is not None and w["s"] <= m <= w["e"]), None)
        if x.get("away"):
            if win is not None:
                if win["title"] != x["away"]:  # another outing at this time
                    x["d"] = (x.get("d") or "").replace(f"({x['away']})", f"({win['title']})")
                    x["away"], x["where"], x["leave"] = win["title"], win["location"], hm(win["s"])
                continue
            if x["kind"] == "meal" and "p" in x:
                t = by_name.get(x["n"]) or {}
                macros = x.get("home_m") or {k: t[k] for k in ("p", "f", "c", "k") if k in t}
                if macros:
                    x.pop("k", None)
                    x.update(macros)
                x["d"] = x.get("home") or t.get("d") or x.get("d", "")
                x.pop("base", None)
                x.pop("auto", None)
                changes.append(f"{x['t']} {x['n']}: חזר לגרסה של הבית")
            for k in AWAY_KEYS:
                x.pop(k, None)
        elif (win is not None and m > now_min and x["kind"] == "meal" and "p" in x
              and not x.get("pinned") and x["n"] not in ("לפני האימון", "אחרי האימון")):
            make_away(x, win, ds)
            changes.append(f"{x['t']} {x['n']}: בדרך ({win['title']})")
    return changes


def make_away(x: dict, win: dict, ds: str = "") -> None:
    """Turn a planned meal into its on-the-go version, keeping what it replaced."""
    k0, p0 = kcal(x), x["p"]
    name, p, f, c, k = pick_portable(p0, k0, ds)
    x["home_m"] = {key: x[key] for key in ("p", "f", "c", "k") if key in x}
    x["home"] = x.get("d", "")
    x["d"] = f"בדרך ({win['title']}): {name}"
    x["p"], x["f"], x["c"], x["k"] = p, f, c, k
    x["away"], x["where"], x["leave"] = win["title"], win["location"], hm(win["s"])
    x["buy"] = buy_text(k0, win["location"], ds)


# ---------- recipes (config/recipes) ----------

RECIPE_PORTIONS = (0.5, 1, 1.5, 2, 2.5, 3)  # servings offered for one meal


def norm_recipes(v: Optional[dict]) -> list[dict]:
    """config/recipes: {items: [{id, name, servings, p, f, c, k?, minutes?, tags, ingredients, steps, url?, note?, rating?, added}]}.

    The user's recipe book. p, f, c (and k, when it comes from a source) are for one serving; servings is how many
    the whole recipe makes; ingredients carry the amounts for the whole recipe.
    """
    out: list[dict] = []
    for r in (v or {}).get("items") or []:
        name = str(r.get("name") or "").strip()
        if not name:
            continue
        o = {"id": int(r.get("id") or 0), "name": name, "servings": float(r.get("servings") or 1) or 1.0,
             "p": float(r.get("p") or 0), "f": float(r.get("f") or 0), "c": float(r.get("c") or 0),
             "tags": [str(t).strip() for t in r.get("tags") or [] if str(t).strip()],
             "ingredients": [str(t).strip() for t in r.get("ingredients") or [] if str(t).strip()],
             "steps": [str(t).strip() for t in r.get("steps") or [] if str(t).strip()],
             "added": str(r.get("added") or "")}
        if r.get("k") is not None:
            o["k"] = float(r["k"])
        if r.get("minutes"):
            o["minutes"] = int(r["minutes"])
        if r.get("rating"):
            o["rating"] = max(1, min(5, int(r["rating"])))
        for key in ("url", "note"):
            if str(r.get(key) or "").strip():
                o[key] = str(r[key]).strip()
        out.append(o)
    return out


def recipe_portion(r: dict, budget: dict) -> dict:
    """How much of a recipe fits a meal: the number of servings (halves, 0.5 to 3) whose calories land closest
    to the budget without passing it by more than 10%, with that portion's macros and what the budget still
    lacks after it (negative = over)."""
    k1 = kcal(r)
    ok = [n for n in RECIPE_PORTIONS if n * k1 <= budget["k"] * 1.1] or [RECIPE_PORTIONS[0]]
    n = min(ok, key=lambda x: abs(x * k1 - budget["k"]))
    got = {"k": round(n * k1), "p": round(n * r["p"]), "f": round(n * r["f"]), "c": round(n * r["c"])}
    return {"servings": n, **got, "short": {key: round(budget[key] - got[key]) for key in ("k", "p", "f", "c")}}


def recipe_miss(portion: dict, budget: dict) -> float:
    """Lower is a better fit: the calorie and protein gaps as shares of the budget, and fat over the budget
    counted too (the fat target is the one that is easy to pass)."""
    def share(key: str) -> float:
        return abs(portion["short"][key]) / budget[key] if budget[key] > 0 else 1.0
    over_fat = max(0, -portion["short"]["f"]) / budget["f"] if budget["f"] > 0 else (1.0 if portion["f"] else 0.0)
    return round(share("k") + share("p") + over_fat, 3)


def meal_budget(day: dict, plan: list[dict], meal: Optional[str] = None) -> dict:
    """What a recipe should cover: the named planned meal's macros when it is still in the plan, never more
    than what is left today; without a meal, everything that is left today."""
    left = {k: max(0.0, v) for k, v in remaining(day).items()}
    hit = next((x for x in plan if meal and x["n"] == meal and x["kind"] == "meal" and "p" in x), None)
    if hit is None:
        return {"for": "left today", **{k: round(v) for k, v in left.items()}}
    want = {"k": kcal(hit), "p": hit["p"], "f": hit["f"], "c": hit["c"]}
    return {"for": f"{hit['t']} {hit['n']}", **{k: round(min(want[k], left[k]) if left["k"] > 0 else want[k]) for k in want}}
