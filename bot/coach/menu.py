"""The example menu, sized to one person's targets.

The starter plan was written for one body. Someone with a lower target got meals crossed out to fit it, dinner included
(found 2026-12-14), so the same foods now come in portions: every meal stays, and the amounts move. No model call.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from typing import Optional

from . import diet, domain
from .store import Store

OLD_EXAMPLES = {"9fbbc582eab33f3c"}  # example menus of earlier versions: they follow the targets too
STARTER = os.path.join(os.path.dirname(__file__), "..", "starter", "config", "schedule.json")

# protein, fat, carbs per unit; kcal follows from them. A unit is what the text counts: 1 g, one egg, one scoop.
FOODS = {
    "eggs": (6.3, 5.0, 0.4), "oats": (0.17, 0.069, 0.60), "avocado": (0.7, 5.2, 1.5), "chicken": (0.31, 0.036, 0.0),
    "rice": (0.027, 0.003, 0.28), "oil": (0.0, 4.5, 0.0), "potato": (0.019, 0.001, 0.19), "yogurt": (0.10, 0.03, 0.045),
    "berries": (0.008, 0.004, 0.11), "honey": (0.0, 0.0, 6.0), "scoop": (25.0, 1.5, 3.0), "banana": (1.1, 0.3, 25.0),
    "apple": (0.4, 0.2, 21.0), "cakes": (0.6, 0.2, 6.5), "salad": (1.5, 0.3, 6.0),
}
# (meal, food): (start, step, min, max). Fixed foods have step 0.
DAY = {
    "breakfast": {"eggs": (3, 1, 2, 4), "oats": (50, 10, 20, 120), "avocado": (2, 1, 0, 2)},
    "lunch": {"chicken": (150, 25, 100, 225), "rice": (200, 25, 75, 500), "salad": (1, 0, 1, 1), "oil": (2, 1, 0, 5)},
    "snack": {"apple": (1, 0, 1, 1), "cakes": (2, 1, 0, 6)},
    "dinner": {"chicken": (125, 25, 75, 225), "potato": (350, 50, 100, 700), "salad": (1, 0, 1, 1)},
    "bed": {"yogurt": (200, 0, 200, 200), "berries": (100, 0, 100, 100), "honey": (1, 1, 0, 2)},
}
EXTRA = {"rest": {"shake": {"scoop": (1, 1, 0, 2)}}, "train": {"pre": {"banana": (1, 0, 1, 1)}, "post": {"scoop": (1, 1, 1, 2)}}}
NAMES = {"ארוחת בוקר": "breakfast", "ארוחת צהריים": "lunch", "ביניים": "snack", "ארוחת ערב": "dinner", "לפני השינה": "bed",
         "שייק": "shake", "לפני האימון": "pre", "אחרי האימון": "post"}
OIL = {1: "כפית", 2: "2 כפיות", 3: "כף", 4: "כף וכפית", 5: "כף ו-2 כפיות"}


def _sum(meals: dict) -> tuple[float, float, float, float]:
    p = f = c = 0.0
    for foods in meals.values():
        for food, n in foods.items():
            a, b, d = FOODS[food]
            p, f, c = p + a * n, f + b * n, c + d * n
    return p, f, c, 4 * p + 9 * f + 4 * c


def portions(typ: str, target: dict) -> dict:
    """{meal: {food: amount}} closest to the target, walking one step at a time from the example. Calories and protein
    count most, then fat, then staying near the example so no meal carries the whole change."""
    spec = {**DAY, **EXTRA[typ]}
    cur = {m: {f: v[0] for f, v in foods.items()} for m, foods in spec.items()}

    def off() -> float:
        p, f, c, k = _sum(cur)
        far = sum(((cur[m][x] - v[0]) / (v[3] - v[2])) ** 2 for m, foods in spec.items() for x, v in foods.items() if v[1])
        return ((k - target["k"]) / 40) ** 2 + ((p - target["p"]) / 6) ** 2 + ((f - target["f"]) / 12) ** 2 + far
    moves = [(m, x, s * v[1], v) for m, foods in spec.items() for x, v in foods.items() if v[1] for s in (1, -1)]
    best = off()
    for _ in range(400):
        pick = None
        for m, x, step, v in moves:
            old = cur[m][x]
            if not v[2] <= old + step <= v[3]:
                continue
            cur[m][x] = old + step
            o = off()
            cur[m][x] = old
            if o < best - 1e-9:
                best, pick = o, (m, x, step)
        if pick is None:
            break
        cur[pick[0]][pick[1]] += pick[2]
    return cur


def _text(meal: str, a: dict) -> str:
    n = {k: round(v) for k, v in a.items()}
    if meal == "breakfast":
        parts = [f"{n['eggs']} ביצים", f"{n['oats']} ג׳ שיבולת שועל"] + ({1: ["רבע אבוקדו"], 2: ["חצי אבוקדו"]}.get(n["avocado"], []))
        return ", ".join(parts) + " · יחד עם 5 ג׳ קריאטין"
    if meal == "lunch":
        return f"{n['chicken']} ג׳ עוף, {n['rice']} ג׳ אורז מבושל, סלט" + (f" עם {OIL[n['oil']]} שמן זית" if n["oil"] else "")
    if meal == "snack":
        return "תפוח" + (f", {n['cakes']} פריכיות תירס" if n["cakes"] > 1 else ", פריכית תירס" if n["cakes"] else "")
    if meal == "dinner":
        return f"{n['chicken']} ג׳ עוף, {n['potato']} ג׳ תפוחי אדמה או בטטה, ירקות או סלט"
    if meal == "bed":
        return "יוגורט חלבון (200 ג׳), 100 ג׳ פירות יער" + {0: "", 1: " וכפית דבש", 2: " ו-2 כפיות דבש"}[n["honey"]]
    if meal == "pre":
        return "בננה"
    return ('סקופ' if n['scoop'] == 1 else '2 סקופים של') + ' חלבון ב-300 מ״ל מים'


# A workout later in the day: breakfast and lunch go back to their usual hours; build_plan then clears the workout itself.
LATER = {"ארוחת בוקר": "08:45", "ארוחת צהריים": "12:45", "ביניים": "16:00"}


def avoid_words(text: Optional[str]) -> list[str]:
    """The words to keep out of everything the bot suggests by itself, from the questionnaire's free text (diet.py)."""
    return diet.home_words(text)


def fit(schedule: dict, targets: dict, train_at: int = domain.MORNING_START) -> Optional[dict]:
    """The example schedule with every meal sized to the targets. None when it holds a meal this file doesn't know."""
    out = {}
    for typ in ("train", "rest"):
        size = portions(typ, targets[typ])
        day = []
        for x in schedule.get(typ) or []:
            x = dict(x)
            if x.get("kind") == "meal":
                meal = NAMES.get(x.get("n", ""))
                if meal not in size:
                    return None
                if meal == "shake" and not size[meal]["scoop"]:
                    continue
                p, f, c, k = _sum({meal: size[meal]})
                x.update(d=domain.powder(_text(meal, size[meal]), ""), p=round(p, 1), f=round(f, 1), c=round(c, 1), k=round(k))
                if domain.has_avoided(x["d"], ""):
                    x["d"] = _open_meal(k, p)
                if typ == "train" and train_at >= 11 * 60:
                    x["t"] = LATER.get(x["n"], x["t"])
            day.append(x)
        out[typ] = domain.build_plan(day, train_at, 90, []) if typ == "train" and train_at != domain.MORNING_START else day
    return out


def refit(store: Store) -> bool:
    """Size the menu to the live targets. Only while it is still the example, or this file's last version of it: a menu
    the user changed is theirs."""
    store.program()  # the live targets, hour and foods to avoid
    cur = store.data("config/schedule")
    with open(STARTER, encoding="utf-8") as fh:
        example = json.load(fh)
    flat = json.dumps(cur, sort_keys=True)
    if cur != example and flat != store.get_meta("menu_fit") and hashlib.sha256(flat.encode()).hexdigest()[:16] not in OLD_EXAMPLES:
        return False
    new = fit(example, domain.TARGETS, domain.train_at())
    if new is None or new == cur:
        return False
    store.set("config/schedule", new)
    store.set_meta("menu_fit", json.dumps(new, sort_keys=True))
    return True


def clear_avoided(store: Store) -> list[str]:
    """The plans already written for today and the coming days keep the meals as they were that evening. A food they can't eat
    leaves those too: on 14.12 the bot said "no dairy" and still listed a yogurt for 22:00. Returns the meals it changed.
    Call after refit(), which loads the foods to avoid."""
    now, changed = domain.now(), []
    template = store.schedule()
    for i in range(8):
        ds = (now.date() + dt.timedelta(days=i)).isoformat()
        if not (store.data(f"log/{ds}") or {}).get("plan"):
            continue
        d = store.day(ds)
        logged, hit = domain.logged_plan_names(d), False
        usual = {x["n"]: x for x in template[d["type"]] if x.get("kind") == "meal"}
        for x in d["plan"]:
            if x.get("kind") == "meal" and domain.powder(x.get("d") or "", ds) != (x.get("d") or "") and (i or (domain.minutes(x["t"]) or 0) > now.hour * 60 + now.minute):
                x["d"], hit = domain.powder(x["d"], ds), True
                if x.get("base"):
                    x["base"]["d"] = domain.powder(x["base"].get("d") or "", ds)
                changed.append(f"{ds} {x['t']} {x['n']}")
            if (x.get("kind") != "meal" or "p" not in x or x["n"] not in usual or not domain.has_avoided(x.get("d") or "", ds)
                    or i == 0 and ((domain.minutes(x["t"]) or 0) <= now.hour * 60 + now.minute or x["n"] in logged)):
                continue
            domain.restore(x)
            new = usual[x["n"]]
            if domain.has_avoided(new.get("d") or "", ds):  # their own menu, approved with it: the amounts stay, the food is open
                x["d"] = _open_meal(domain.kcal(x), x["p"])
            else:
                for k in ("d", "p", "f", "c", "k"):
                    x.pop(k, None)
                    if k in new:
                        x[k] = new[k]
            hit = True
            changed.append(f"{ds} {x['t']} {x['n']}")
        if hit:
            store.save_day(d)
    return changed


def _open_meal(k: float, p: float) -> str:
    return f"משהו שמתאים לך, בערך {round(k / 10) * 10} קק״ל ו-{round(p)} ג׳ חלבון"


def is_example(store: Store) -> bool:
    """The menu is still this bot's own example, with nothing they asked to leave out: only then do its shopping list and
    cooking days fit."""
    return not domain.AVOID and json.dumps(store.data("config/schedule"), sort_keys=True) == store.get_meta("menu_fit")


def shopping(store: Store) -> list[str]:
    """A week of the example menu as a shopping list, in what the shop sells (raw chicken, dry rice)."""
    if not is_example(store):
        return []
    need: dict[str, float] = {}
    for cd in domain.WEEKDAY_DAY.values():
        typ = "rest" if cd in domain.REST_DAYS else "train"
        for foods in portions(typ, domain.TARGETS[typ]).values():
            for food, n in foods.items():
                need[food] = need.get(food, 0) + n

    def kg(g: float) -> str:
        return f"{max(0.1, round(g / 100) / 10):g} ק״ג"
    return [f"חלבון: חזה עוף {kg(need['chicken'] * 1.35)}, {round(need['eggs'])} ביצים, {round(need['yogurt'] / 200)} יוגורט חלבון.",
            f"פחמימות: אורז יבש {kg(need['rice'] / 2.8)}, תפוחי אדמה או בטטות {kg(need['potato'])}, שיבולת שועל {kg(need['oats'])}"
            + (f", {round(need['cakes'])} פריכיות תירס." if need.get("cakes") else "."),
            "פירות וירקות: " + ", ".join([f"{round(need['apple'])} תפוחים"] + ([f"{round(need['banana'])} בננות"] if need.get("banana") else [])
                                         + [f"פירות יער {kg(need['berries'])}"] + ([f"{-(-round(need['avocado']) // 4)} אבוקדו"] if need.get("avocado") else [])
                                         + ["ירקות לסלט ולארוחת ערב"]) + ".",
            "לבדוק שיש: אבקת חלבון, שמן זית, דבש."]
