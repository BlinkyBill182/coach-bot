"""What to order: the model reads the menu the user photographed, and the code picks what fits the rest of their day.

Nothing is fetched from a restaurant or a delivery app. The dishes stay open for a few hours, because the chat keeps
only text: without them "and something without cheese?" would be answered from a menu nobody can see any more.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from . import diet, domain
from .store import Store

OPEN_FOR = 3 * 3600  # seconds a photographed menu is kept for follow-up questions
MAX_DISHES = 40      # in one call
KEEP = 120           # in the open menu
NOTHING = {"", "no", "none", "n/a", "-", "אין", "לא", "כלום", "false"}  # how a small model fills a field it should leave empty
MEAL_KCAL = 250      # a planned item smaller than this is a snack, not the meal they are ordering
MACROS = (("protein", "p"), ("fat", "f"), ("carbs", "c"))

ALLERGY = r"אלרגי|רגיש|צליאק|טבעונ|צמחונ|כשר|allerg|intoleran"  # the saved facts that are about what they can't eat


def avoids(store: Store, ds: str) -> tuple[set[str], list[str]]:
    """Everything they said they can't or won't eat: the questionnaire, the chat (set_avoid) and the saved facts. Worked out
    again at every message, so an allergy they mention after the menu is open counts right away."""
    from . import onboarding  # it imports the tools, and they import this module
    words = domain.avoided_words(ds)
    facts = [n["text"] for n in store.profile_notes() if re.search(ALLERGY, n["text"])]
    said = (onboarding.answers(store).get("avoid"), *facts)
    out = {g for x in (*said, *words) for g in diet.groups(x)}
    return out, words + [f for x in (*said, *words) for f in diet.foods(x) if f not in words]


def why_not(store: Store, dish: dict, ds: str, known: Optional[tuple] = None) -> str:
    """Why this dish isn't for them, or empty: what the model saw, the words they gave, and what such a dish usually holds."""
    groups, words = known or avoids(store, ds)
    text = f"{dish['n']} {dish['about']}"
    if dish["no"]:
        return dish["no"]
    return diet.why_not(groups, words, text) or ("מה שביקשת להימנע ממנו" if domain.has_avoided(text, ds) else "")


def target(day: dict, plan: list[dict], now_min: int) -> tuple[str, dict]:
    """The planned meal nearest to now that isn't logged, never more than what is left today. Without one: what is left."""
    left = {k: max(0.0, v) for k, v in domain.remaining(day).items()}
    logged = domain.logged_plan_names(day)
    meals = [x for x in plan if x["kind"] == "meal" and "p" in x and x["n"] not in logged and domain.kcal(x) >= MEAL_KCAL]
    if not meals:
        return "", left
    x = min(meals, key=lambda m: abs((domain.minutes(m["t"]) or 0) - now_min))
    want = {"k": domain.kcal(x), **{k: float(x[k]) for k in "pfc"}}
    return x["n"], {k: min(want[k], left[k]) for k in want}


def fit(dish: dict, want: dict, left: dict) -> dict:
    """The share of the dish to eat (all of it, three quarters or half), its macros, and how far it lands from the meal. Lower is better."""
    tk, tp, tf = max(want["k"], 200.0), max(want["p"], 15.0), max(want["f"], 10.0)
    best: dict = {}
    for share in (1.0, 0.75, 0.5):
        m = {k: dish[k] * share for k in "kpfc"}
        off = abs(m["k"] - tk) / tk + 1.2 * max(0.0, tp - m["p"]) / tp + min(0.6, 0.3 * max(0.0, m["f"] - tf) / tf) + (0.0 if share == 1 else 0.2)
        if m["k"] > left["k"]:
            off += 1 + (m["k"] - left["k"]) / tk
        if not best or off < best["off"]:
            best = {"share": share, "off": off, **m}
    return best


def opened(store: Store) -> Optional[dict]:
    m = json.loads(store.get_meta("menu") or "{}")
    return m if m.get("dishes") and time.time() - m["ts"] <= OPEN_FOR else None


def read(store: Store, args: dict) -> dict:
    """Keeps the dishes and returns the ones that fit best, with the numbers already worked out."""
    now = domain.now()
    ds = now.date().isoformat()
    before = opened(store) if args.get("more_of_the_same_menu") else None
    dishes = {(d["n"], d["price"]): d for d in (before or {}).get("dishes", [])}
    for a in args["dishes"]:
        no = str(a.get("not_for_them") or "").strip()
        d = {"n": str(a["name"]).strip(), "price": str(a.get("price") or "").strip(), "about": str(a.get("about") or "").strip(),
             "no": "" if no.lower().strip(".") in NOTHING else no}
        for arg, k in MACROS:
            d[k] = float(a[arg])
            if not 0 <= d[k] <= 400:
                raise ValueError(f"{d['n']}: {arg} out of range")
        if not d["n"]:
            raise ValueError("a dish without a name: copy the names from the menu")
        d["k"] = round(domain.kcal(d))
        same = dishes.get((d["n"], d["price"]))  # the same dish in two screenshots: what ruled it out once still does
        if same and not d["no"]:
            d["no"], d["about"] = same["no"], d["about"] or same["about"]
        dishes[(d["n"], d["price"])] = d
    place = str(args.get("place") or (before or {}).get("place") or "").strip()
    store.set_meta("menu", json.dumps({"ts": time.time(), "at": now.strftime("%H:%M"), "place": place,
                                       "dishes": list(dishes.values())[:KEEP]}, ensure_ascii=False))
    store.set_meta("order_asked", "0")  # the photo /order waited for has come
    known = avoids(store, ds)
    hidden = {d["n"]: w for d in dishes.values() if (w := why_not(store, d, ds, known))}
    day = store.day(ds)
    meal, want = target(day, domain.day_plan(store.schedule(), day), now.hour * 60 + now.minute)
    left = domain.remaining(day)
    rows = sorted(((fit(d, want, left), d) for d in dishes.values() if d["n"] not in hidden), key=lambda r: r[0]["off"])
    r0 = lambda m: {k: round(m[k]) for k in "kpfc"}
    return {"meal": meal or "no planned meal left", "meal_target": r0(want), "left_today": r0(left),
            "best": [{"name": d["n"], "price": d["price"], "about": d["about"], "eat": {1.0: "all of it", 0.75: "three quarters", 0.5: "half"}[f["share"]],
                      **r0(f), "left_after": {k: round(left[k] - f[k]) for k in "kp"}} for f, d in rows[:5]],
            "left_out_because_they_avoid_it": hidden, "estimates": True}


def context_line(store: Store) -> str:
    m = opened(store)
    if not m:
        return ""
    ds = domain.today().isoformat()
    known = avoids(store, ds)
    out = {d["n"]: w for d in m["dishes"] if (w := why_not(store, d, ds, known))}
    fine = [d for d in m["dishes"] if d["n"] not in out]
    return (f"Menu they photographed at {m['at']}{' (' + m['place'] + ')' if m['place'] else ''}, the only dishes you may suggest from it: "
            + ("; ".join(f"{d['n']}{' ' + d['price'] if d['price'] else ''} ~{d['k']:.0f} kcal P{d['p']:.0f}" + (f" [{d['about']}]" if d["about"] else "")
                         for d in fine) or "none of them") + "."
            + (" Never offer these, they avoid what is in them: " + "; ".join(f"{n} ({w})" for n, w in out.items()) + "." if out else ""))
