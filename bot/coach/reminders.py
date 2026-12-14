"""What to remind the user about, and when. Pure functions; bot.py sends them."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Optional

from . import domain

MEAL_LEAD = 20       # minutes before a meal: start preparing
LEAVE_LEAD = 25      # minutes before training: get ready, leave at -20
CHECK_AFTER = 45     # minutes after training ends: ask for the sets
EVENING = 21 * 60 + 30


@dataclass
class Reminder:
    key: str                      # unique per day, used to send once
    at: int                       # minute of the day
    text: str
    buttons: list[tuple[str, str]] = field(default_factory=list)  # (label, callback data)


def _meal_line(x: dict) -> str:
    return f"{x['n']}: {x['d']}" if x.get("d") else x["n"]


def morning_text(day: dict, plan: list[dict], mission: Optional[dict], streak: Optional[str]) -> str:
    """Wake-up message in the coach voice: the day, the mission, the streak."""
    train = next((x for x in plan if x["kind"] == "train"), None)
    first_meal = next((y for y in plan if y["kind"] == "meal" and "p" in y), None)
    cd = day["cycleDay"] or 1
    if day["type"] == "train" and train:
        lines = [f"בוקר. היום {domain.CYCLE[cd]}."]
        pre = next((y for y in plan if y["n"] == "לפני האימון"), None)
        lines.append("שקילה [[ותשלח|ותשלחי]] לי את המספר" + (f", {pre['d']} ב-{pre['t']}" if pre and pre.get("d") else "")
                     + f", וב-{train['t']} ב{domain.GYM_NAME}.")
        lines.append("")
        if mission:
            lines.append(f"המשימה: {mission['name']} {mission['w']:g} ק״ג × {mission['r']:g}.")
            lines.append(f"פעם קודמת: {mission['prev']}. " + ("מעלים." if mission["up"] else "אותו משקל, עוד חזרה."))
        else:
            lines.append("המשימה: משקל × חזרות לכל סט. היום קובעים את נקודת ההתחלה.")
    else:
        lines = ["בוקר. יום מנוחה.", "שקילה [[ותשלח|ותשלחי]] לי את המספר. ההתאוששות היא חלק מהתוכנית."]
        if first_meal:
            lines.append(f"ארוחה ראשונה ב-{first_meal['t']}: {first_meal['d'] or first_meal['n']}.")
    if streak:
        lines += ["", streak]
    return "\n".join(lines)


def meal_key(ds: str, i: int, x: dict) -> str:
    """The sent-key of a meal reminder. A meal moved on a late day gets a new one, so it goes out at its new time
    even though the reminder for its old time was sent."""
    return f"{ds}:late{x['t'].replace(':', '')}:meal:{i}" if x.get("late") else f"{ds}:meal:{i}"


def day_reminders(day: dict, plan: list[dict], workout_lines: list[str], mission: Optional[dict] = None,
                  streak: Optional[str] = None) -> list[Reminder]:
    """Reminders for one day from its plan."""
    ds = day["date"]
    out: list[Reminder] = []
    train = next((x for x in plan if x["kind"] == "train"), None)
    for i, x in enumerate(plan):
        m = domain.minutes(x["t"])
        if m is None:
            continue
        if x["kind"] == "wake":
            out.append(Reminder(f"{ds}:wake", m, morning_text(day, plan, mission, streak) + sleep_ask(day),
                                sleep_buttons(ds) if day.get("sleep") is None else []))
        elif x["kind"] == "meal" and "p" in x and x.get("away"):
            text = "\n".join([f"{x['n']}, בדרך: {x['d'].split(': ', 1)[-1]}",
                               f"{domain.kcal(x):.0f} קק״ל, {x['p']:g} ג׳ חלבון.", x.get("buy", "")]).strip()
            out.append(Reminder(f"{ds}:meal:{i}", m, text,
                                [("✓ אכלתי", f"meal:{ds}:{i}"), ("⏰ עוד 15 דק׳", f"snooze:{ds}:meal:{i}"), ("🏠 אני בבית", f"home:{ds}")]))
        elif x["kind"] == "meal" and "p" in x:
            lead = 0 if x["n"] in ("לפני האימון", "מתוק מתוכנן") or x.get("p", 0) < 10 else MEAL_LEAD
            when = "עכשיו" if lead == 0 else f"בעוד {lead} דק׳ ({x['t']})"
            text = f"{when}: {_meal_line(x)}\n{domain.kcal(x):.0f} קק״ל, {x['p']:g} ג׳ חלבון."
            if x.get("moved"):
                text += f"\nהארוחה זזה {x['moved']}."
            out.append(Reminder(meal_key(ds, i, x), m - lead, text,
                                [("✓ אכלתי", f"meal:{ds}:{i}"), ("⏰ עוד 15 דק׳", f"snooze:{ds}:meal:{i}")]))
        elif x["kind"] == "train" and day["type"] == "train":
            text = "\n".join([f"יוצאים ב-{domain.hm(m - 20)}. אימון ב-{x['t']}.", "", *workout_lines])
            out.append(Reminder(f"{ds}:leave", m - LEAVE_LEAD, text, [("⏰ עוד 15 דק׳", f"snooze:{ds}:leave")]))
            end = m + 90
            out.append(Reminder(f"{ds}:sets", end + CHECK_AFTER,
                                "האימון מאחוריך. [[שלח|שלחי]] משקל × חזרות לכל תרגיל, או [[לחץ|לחצי]] אם עשית בדיוק לפי התוכנית.",
                                [("✓ עשיתי לפי התוכנית", f"asplan:{ds}")]))
    # Before leaving for an away event: what to take for the meals that fall outside.
    packs: dict[str, list[dict]] = {}
    for x in plan:
        if x.get("away") and x.get("leave"):
            packs.setdefault(x["leave"], []).append(x)
    for leave, meals in packs.items():
        lm = domain.minutes(leave)
        if lm is None:
            continue
        items = [f"• {y['t']} {y['n']}: {y['d'].split(': ', 1)[-1]}" for y in meals]
        title = meals[0]["away"]
        out.append(Reminder(f"{ds}:pack:{leave}", lm - 15,
                            "\n".join([f"יוצאים ב-{leave} ל{title}. לוקחים לדרך:", *items,
                                        "שקית קטנה ובקבוק מים, וזה מסודר."])))
    return out


def due(reminders: list[Reminder], now_min: int, window: int = 3) -> list[Reminder]:
    """Reminders whose time arrived in the last `window` minutes."""
    return [r for r in reminders if now_min - window < r.at <= now_min]


def evening_text(day: dict, result: Optional[dict], tomorrow: dt.date, logged_plan: bool,
                 week: Optional[dict], extras: Optional[dict] = None) -> str:
    """The 21:30 message: today's result, records and streak, then tomorrow's shape."""
    extras = extras or {}
    lines = []
    for pr in extras.get("prs") or []:
        lines.append(f"🏆 שיא: {pr}")
    missing = [c for c in domain.checklist(day) if not c["ok"]]
    if day["closed"]:
        lines.append("היום סגור ✓")
    elif not missing:
        lines.append("יום מלא ✓ אפשר לסגור אותו.")
    else:
        lines.append("חסר להיום:")
        lines += [f"• {c['label']}: {c['det']}" for c in missing]
    if extras.get("streak"):
        lines.append(extras["streak"])
    lines.append(f"💧 מים: {day.get('water') or 0:,} מתוך {domain.water_target(day):,} מ״ל.")
    if logged_plan:
        lines.append("רשמתי את האימון לפי התוכנית. אם משהו היה שונה, [[תכתוב|תכתבי]] לי.")
    if result:
        cd = result["cycleDay"]
        head = f"מחר, {domain.day_label(tomorrow)}: {domain.CYCLE[cd]}."
        if result["type"] == "train" and result["start"] is not None:
            head += f" אימון ב-{domain.hm(result['start'])}, לצאת ב-{domain.hm(result['start'] - 20)}."
            if result["conflict"]:
                head += " לא מצאתי חלון פנוי ביומן, השארתי את השעה הרגילה."
            elif result["moved"]:
                head += " הזזתי את האירוע ביומן."
        lines += ["", head]
        wake = next((x for x in result["plan"] if x["kind"] == "wake"), None)
        if wake:
            lines.append(f"קימה ושקילה ב-{wake['t']}.")
        prep = domain.PREP.get(tomorrow.weekday())
        if prep and extras.get("shopping"):  # the cooking days belong to the example menu
            lines.append(f"יום בישול: {prep}")
    if tomorrow.weekday() == domain.SHOP_FOR_WEEKDAY and extras.get("shopping"):
        lines += ["", "קניות לשבוע:", *extras["shopping"]]
    # Sunday: the weight trend and its verdict come in the weekly review message (weekly_text), not week vs week.
    if week and extras.get("progress"):
        lines.append("מההתחלה: " + " · ".join(extras["progress"]))
    return "\n".join(lines)


# ---------- follow-ups that depend on what was logged ----------

CHECK_AT = 16 * 60
WATER_CHECKS = (13 * 60, 17 * 60 + 30)
WATER_BEHIND = 500  # ml behind an even pace before a nudge goes out


def water_text(day: dict) -> str:
    got, target = day.get("water") or 0, domain.water_target(day)
    left = max(0, target - got)
    tail = "היעד הושג ✓" if left == 0 else f"חסרים {left:,} מ״ל. כוס עכשיו, ועוד אחת עם הארוחה הבאה."
    return f"💧 מים היום: {got:,} מתוך {target:,} מ״ל.\n{tail}"


def water_buttons(ds: str) -> list[tuple[str, str]]:
    return [("💧 +250", f"water:{ds}:250"), ("💧 +500", f"water:{ds}:500"), ("↩️ ‎−250", f"water:{ds}:-250")]


def clash_text(c: dict) -> str:
    """A new calendar event sits on today's workout."""
    if c.get("moved_to"):
        h, m = map(int, c["moved_to"].split(":"))
        return (f"ביומן נכנס \"{c['title']}\" בזמן האימון. הזזתי את האימון ל-{c['moved_to']} "
                f"(יוצאים ב-{domain.hm(h * 60 + m - 20)}), ועדכנתי את הארוחות סביבו. אם נוח לך שעה אחרת, [[תגיד|תגידי]] לי.")
    return (f"ביומן נכנס \"{c['title']}\" בזמן האימון, ולא מצאתי היום חלון פנוי אחר. "
            "מה עושים: שעה אחרת, או לדלג היום?")
BEHIND_K, BEHIND_P = 500, 40


def follow_ups(day: dict, plan: list[dict]) -> list[Reminder]:
    """Second reminder: weigh-in an hour after waking, only when still missing. (Creatine is one dose with breakfast.)"""
    ds = day["date"]
    out = []
    wake = next((domain.minutes(x["t"]) for x in plan if x["kind"] == "wake"), None)
    if day["weight"] is None and wake is not None:
        out.append(Reminder(f"{ds}:weigh2", wake + 60,
                            "עוד לא נרשם משקל היום. אם עוד לא אכלת, זה הזמן להישקל ולשלוח לי את המספר. אם כבר אכלת, מדלגים היום."
                            + sleep_ask(day), sleep_buttons(ds) if day.get("sleep") is None else []))
    return out


# ---------- sleep ----------

SLEEP_OPTS = (("≤4", 4), ("5", 5), ("6", 6), ("7", 7), ("8", 8), ("9+", 9))


def sleep_ask(day: dict) -> str:
    return "" if day.get("sleep") is not None else "\n\n😴 כמה שעות ישנת?"


def sleep_buttons(ds: str) -> list[tuple[str, str]]:
    return [(label, f"sleep:{ds}:{h}") for label, h in SLEEP_OPTS]


def sleep_reply(day: dict, plan: list[dict], now_min: int, today: bool) -> tuple[str, list[tuple[str, str]]]:
    """After the sleep tap: a short night before a workout, or a day that started late. ("", []) when all is well."""
    lines, buttons = [], []
    h = day.get("sleep")
    if (h is not None and h < domain.SLEEP_SHORT and day["type"] == "train" and today
            and not day["workout"]["done"] and not day["workout"].get("skipped")):
        lines.append("פחות מ-6 שעות זה לילה קצר. אפשר להתאמן היום עם 2 סטים לתרגיל במקום 3, או לדלג. [[תכתוב|תכתבי]] לי מה מתאים.")
    if today and now_min >= 11 * 60 and domain.missed_meals(day, plan, now_min) >= 2 and not any(x.get("late") for x in plan):
        lines.append("היום התחיל מאוחר. " + LATE_OFFER)
        buttons = late_buttons(day["date"])
    return "\n".join(lines), buttons


LATE_OFFER = ("אם היום התחיל מאוחר, אסדר את הארוחות שלא אכלת בשעות שנשארו, אחת כל שעתיים: "
              "חלבון קודם, בלי לרדוף אחרי כל היעד.")


def afternoon_text(gap: dict, changes: list[str], left: dict, late: bool = False) -> str:
    """The 16:00 nudge when the day trails the plan. late: offer to squeeze the rest of the day (buttons in bot.py)."""
    if gap["logged"] == 0:
        txt = "עוד לא נרשם אוכל היום. מה אכלת עד עכשיו? [[תכתוב|תכתבי]] לי או [[תשלח|תשלחי]] תמונה, ואסדר את שאר היום."
        return txt + ("\n" + LATE_OFFER if late else "")
    lines = [f"בדיקת 16:00: [[אתה|את]] מאחור בכ-{max(0, gap['k']):,.0f} קק״ל ו-{max(0, gap['p']):.0f} ג׳ חלבון לעומת התוכנית."]
    if changes:
        lines.append("עדכנתי את שאר היום:")
        lines += [f"• {c}" for c in changes]
    lines.append(f"נשאר להיום: {max(0, left['k']):,.0f} קק״ל, {max(0, left['p']):.0f} ג׳ חלבון.")
    if late:
        lines.append(LATE_OFFER)
    return "\n".join(lines)


def trial_ends(day: dt.date) -> str:
    return f"""אם פתחתם חשבון ב-Railway כשהתקנתם אותי, חודש הניסיון שם נגמר בערך ב-{day.day}.{day.month}. ביום הזה אפסיק לענות. זה צפוי, וממשיכים בחינם ובלי כרטיס אשראי.

ביום שאני מפסיק לענות:
1. נכנסים לדף התוכניות: https://railway.com/workspace/plans
2. גוללים אל מתחת לתוכניות בתשלום, ולוחצים Downgrade to Free.
3. פותחים שם את הפרויקט שלי. ליד ההפעלה האחרונה לוחצים על שלוש הנקודות, ואז Redeploy.

כדאי לעשות את זה באותו שבוע: מי שנשאר 30 יום בלי תוכנית, Railway מוחקת את המעקב שלו.

כבר עברתם לתוכנית חינמית או בתשלום? אין מה לעשות."""


def late_buttons(ds: str) -> list[tuple[str, str]]:
    return [("🔄 לסדר מחדש", f"late:{ds}"), ("אכלתי, ארשום", f"lateno:{ds}")]


def late_text(out: dict) -> str:
    """The answer after the rest of the day was squeezed (ToolRunner.late_day)."""
    if not out.get("ok"):
        return "לא נשאר מה להזיז היום. [[תכתוב|תכתבי]] לי מה אכלת ונראה מה עוד אפשר."
    lines = ["סידרתי מחדש את שאר היום:"]
    first = min(m[:5] for m in out["moved"])
    for x in out["plan"]:
        if x.get("kcal") is not None and x["t"] >= first:
            lines.append(f"• {x['t']} {x['n']}: {x['d']} ({x['kcal']:,} קק״ל, {x['p']:g} ג׳ חלבון)")
    lines.append("היעד לא השתנה. מה שלא ייכנס היום, נראה בסיכום השבועי.")
    return "\n".join(lines)


def _dm(ds: str) -> str:
    d = domain.parse_date(ds)
    return f"{d.day}.{d.month}"


def weekly_text(r: dict) -> tuple[str, list[tuple[str, str]]]:
    """Sunday 21:30, after the evening message: the 4-week trend, the fallen days, stalled lifts and one proposal."""
    lines = ["📊 סיכום שבועי"]
    t, (lo, hi), goal = r["trend"], r["band"], r["goal"]
    if t:
        kw = t["kg_week"]
        side = 0 if lo <= kw <= hi else (1 if kw > hi else -1)
        verdict = {"gain": ("בטווח", "מהר מדי", "כמעט לא עולה"), "keep": ("יציב", "עולה", "יורד"),
                   "lose": ("בטווח", "כמעט לא יורד", "מהר מדי")}[goal][side]
        aim = {"gain": "היעד: עלייה של 0.1 עד 0.4", "keep": "היעד: להישאר יציב, עד 0.2 לכאן או לכאן",
               "lose": f"היעד: ירידה של {-hi:.1f} עד {-lo:.1f} ק״ג"}[goal]
        lines.append(f"משקל: \u2066{kw:+.2f}\u2069 ק״ג לשבוע לפי 4 השבועות האחרונים ({verdict}). {aim}.")
    else:
        side = 0
        lines.append("משקל: אין מספיק שקילות ב-4 השבועות האחרונים כדי לראות מגמה.")
    if r["eat_pct"] is not None:
        lines.append(f"אוכל: בימים שנרשמו אכלת בממוצע {r['eat_pct']}% מהיעד.")
    if r["fallen_week"]:
        lines.append(f"ימים שנפלו השבוע (פחות מ-80% מהיעד, או בלי רישום): {', '.join(_dm(k) for k in r['fallen_week'])}. "
                     f"ב-4 שבועות: {len(r['fallen'])}.")
    if side < 0 and not r["steady"]:
        lines.append("הירידה מהירה כי אכלת פחות מהיעד, אז היעד נשאר. כדאי להגיע אליו." if goal == "lose" else
                     "הפער כנראה בימים שנפלו ולא ביעד, אז היעד נשאר. ביום שמתחיל מאוחר אציע לסדר אותו מחדש.")
    if side > 0 and goal != "gain" and not r["on_target"]:
        lines.append("לפני שמורידים מהיעד: השבוע נרשום הכול, גם נשנושים ושתייה. בלי זה אי אפשר לדעת אם היעד גבוה מדי.")
    if r["at_floor"]:
        lines.append("היעד כבר נמוך, ולא אוריד אותו עוד. אפשר להוסיף הליכה יומית, ואם זה לא זז, להתייעץ עם דיאטנית או דיאטן.")
    for x in r["stalled"]:
        if x["why"] == "stuck":
            lines.append(f"תקוע: {x['name']}, {x['w']:g}×{x['r']:g} בלי התקדמות בשלושה אימונים.")
        else:
            lines.append(f"מעל הטווח: {x['name']}, {x['w']:g}×{x['r']:g}. החזרות עולות והמשקל לא.")
    if r["stalled"]:
        lines.append("[[תכתוב|תכתבי]] לי על אחד מהם ונחליט מה לשנות.")
    sl = r.get("sleep")
    if sl and sl["nights"] >= 3:
        lines.append(f"שינה: ממוצע {sl['avg']:g} שעות ב-{sl['nights']} לילות" + (f", {sl['short']} מתחת ל-6." if sl["short"] else "."))
    p = r["proposal"]
    if not p:
        lines.append("אין שינוי השבוע.")
        return "\n".join(lines), []
    if p["kind"] == "add":
        lines.append("ההצעה: להוסיף 200 קק״ל ליום (50 ג׳ פחמימות). אכלת קרוב ליעד, "
                     + {"gain": "והמשקל כמעט לא עלה", "keep": "והמשקל יורד", "lose": "והירידה מהירה מדי"}[goal] + ", אז היעד כנראה נמוך מדי.")
    elif p["kind"] == "cut":
        lines.append("ההצעה: להוריד 150 קק״ל ליום (38 ג׳ פחמימות). "
                     + {"gain": "העלייה מהירה מ-0.4 ק״ג לשבוע.", "keep": "אכלת לפי היעד והמשקל עולה.", "lose": "אכלת לפי היעד והמשקל כמעט לא יורד."}[goal])
    else:
        since = "מתחילת התוכנית" if p.get("first") else "מההקלה הקודמת"
        lines.append(f"ההצעה: שבוע הקלה מ-{_dm(p['from'])} עד {_dm(p['to'])}: חצי מהסטים בכל תרגיל, באותם משקלים. "
                     f"עברו {p['weeks']} שבועות {since}, והכלל הוא הקלה כל 6 עד 8 שבועות.")
    return "\n".join(lines), [("✓ כן", f"wk:yes:{r['date']}"), ("לא עכשיו", f"wk:no:{r['date']}")]
