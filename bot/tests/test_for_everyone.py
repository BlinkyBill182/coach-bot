"""The bot belongs to whoever installed it: their goal, their sex, their menu. Found in the first real install, 2026-12-14."""
import asyncio
import datetime as dt
import glob
import importlib
import json
import os
import re
from types import SimpleNamespace as NS

import pytest

from coach import domain, menu, onboarding as ob, reminders
from coach.store import Store

HERE = os.path.dirname(__file__)
STARTER = os.path.join(HERE, "..", "starter")
PEOPLE = {
    "losing": {"sex": "f", "goal": "lose", "age": 35, "weight": 65, "height": 165, "activity": "sit", "gym": 2},
    "gaining": {"sex": "m", "goal": "gain", "age": 25, "weight": 70, "height": 182, "activity": "mixed", "gym": 5},
    "keeping, no gym": {"sex": "f", "goal": "keep", "age": 52, "weight": 80, "height": 170, "activity": "active", "gym": 0},
    "heavy, losing": {"sex": "m", "goal": "lose", "age": 45, "weight": 118, "height": 180, "activity": "sit", "gym": 3},
}


@pytest.fixture(params=PEOPLE, ids=list(PEOPLE))
def new(request, tmp_path):
    s = Store(str(tmp_path / "n.db"))
    s.load_starter(STARTER)
    s.program()
    ob.save_draft(s, PEOPLE[request.param])
    ob.review(s)
    s.reply = ob.finish(s, True, 42)
    return s


def test_the_menu_fits_the_targets_and_no_meal_is_crossed_out(new):
    for typ in ("train", "rest"):
        meals = [x for x in new.schedule()[typ] if x["kind"] == "meal"]
        g = domain.TARGETS[typ]
        assert sum(domain.kcal(x) for x in meals) == pytest.approx(g["k"], rel=0.08)
        assert sum(x["p"] for x in meals) >= 0.85 * g["p"]
        assert {"ארוחת בוקר", "ארוחת צהריים", "ארוחת ערב"} <= {x["n"] for x in meals}
        day = domain.blank_day("2026-12-15")
        day["type"] = typ
        plan, _ = domain.rebalance(day, [dict(x) for x in new.schedule()[typ]], 7 * 60)
        assert not [x for x in plan if "מדלגים" in (x.get("d") or "")]
    assert "התאמתי גם את הכמויות" in new.reply


def test_a_menu_the_user_changed_is_left_alone(new):
    mine = new.data("config/schedule")
    mine["rest"][1]["d"] = "שקשוקה"
    new.set("config/schedule", mine)
    assert menu.refit(new) is False and new.data("config/schedule") == mine


def test_a_new_target_moves_the_portions(new):
    before = new.data("config/schedule")
    cur = domain.norm_program(new.data("config/program"))
    for t in ("train", "rest"):
        cur["targets"][t]["k"] += 200
    new.set("config/program", cur)
    new.program()
    assert menu.refit(new) is True and new.data("config/schedule") != before
    assert menu.refit(new) is False  # nothing left to move


def test_the_week_has_the_workouts_they_said(new):
    gym = ob.answers(new)["gym"]
    assert ob.planned_workouts() == gym
    assert ("אין אימוני חדר כושר" if gym == 0 else "ימי האימון") in new.reply


# ---------- he or she ----------

def test_say_picks_the_form():
    assert domain.say("[[שלח|שלחי]] לי") == "שלח לי"  # before the questionnaire
    domain.PERSON.update(sex="f")
    assert domain.say("[[שלח|שלחי]] לי, [[אתה|את]] כאן") == "שלחי לי, את כאן"
    assert domain.say("") == "" and domain.say("רגיל") == "רגיל"


def test_what_goes_out_and_what_is_kept_have_no_marks(new, monkeypatch, tmp_path):
    for k, v in (("TELEGRAM_TOKEN", "1:x"), ("OWNER_ID", "42"), ("DB_PATH", str(tmp_path / "b.db")), ("ANTHROPIC_API_KEY", "t")):
        monkeypatch.setenv(k, v)
    b = importlib.import_module("coach.bot")
    new.program()  # importing the bot loads its own empty store
    monkeypatch.setattr(b, "OWNER_ID", 42)
    monkeypatch.setattr(b, "store", new)
    out = []

    async def send_message(chat, text, reply_markup=None):
        out.append(text + " ".join(x.text for row in (reply_markup.inline_keyboard if reply_markup else []) for x in row))
    ctx = NS(bot=NS(send_message=send_message))
    day = domain.blank_day("2026-12-15")
    asyncio.run(b.notify(ctx, reminders.afternoon_text({"k": 900, "p": 60, "logged": 1}, [], domain.remaining(day)), b.build_offers()))
    asyncio.run(b.notify(ctx, b.build_ask("menu") + b.build_ask("week")))
    woman = domain.PERSON["sex"] == "f"
    assert ("את מאחור" in out[0]) == woman and ("אוהבת" in out[0]) == woman and ("מתאמנת" in out[1]) == woman
    assert not [x for x in out + [r["content"] for r in new.recent_chat(42)] if "[[" in x or "]]" in x]


def test_no_fixed_text_speaks_only_to_men():
    """A new text in the masculine needs both forms: [[תכתוב|תכתבי]], or a wording that fits everyone."""
    words = r"תתקן|תסמן|הוסף|הורד|הסר|סגור את|סגור אותו|אתה|תכתוב|תשלח|תגיד|נסה|תעשה|תאכל|תשתה|תמשיך|תבחר|תלחץ|תבדוק|מתאמן"
    for p in glob.glob(os.path.join(HERE, "..", "coach", "*.py")) + glob.glob(os.path.join(HERE, "..", "web", "*.html")) + [os.path.join(HERE, "..", "..", "tracker.html")]:
        with open(p, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if line.lstrip().startswith(("- ", "#", "/*")) or '"description"' in line or "Address the user" in line or "masculine forms" in line:
                    continue
                left = re.sub(r"\[\[[^\]]*\]\]", "", line)
                assert not re.search(rf"(?<![א-ת])(?:{words})(?![א-ת])", left), f"{os.path.basename(p)}:{n}: {line.strip()[:120]}"


def test_an_install_from_an_earlier_version_gets_the_fitted_menu(new):
    """rc.3 stored its own example. Its menu must start following the targets after an update."""
    import json
    with open(os.path.join(HERE, "fixtures", "old_example_schedule.json"), encoding="utf-8") as f:
        new.set("config/schedule", json.load(f))
    new.set_meta("menu_fit", "")
    assert menu.refit(new) is True


# ---------- what the independent review found ----------

def person(tmp_path, **a):
    s = Store(str(tmp_path / "p.db"))
    s.load_starter(STARTER)
    s.program()
    ob.save_draft(s, {**PEOPLE["losing"], **a})
    ob.review(s)
    s.reply = ob.finish(s, True, 42)
    return s


def menu_text(s):
    return " ".join(x.get("d") or "" for rows in s.schedule().values() for x in rows if x["kind"] == "meal")


def test_a_restart_keeps_the_fitted_menu(new):
    mine = new.data("config/schedule")
    domain.apply_program(None)  # a fresh process starts from the defaults
    domain.PERSON.clear()
    assert menu.refit(new) is False and new.data("config/schedule") == mine


@pytest.mark.parametrize("text,gone", [
    ("אלרגיה לאגוזים ולביצים", ("ביצים", "אגוז")), ("צמחוני", ("עוף",)), ("טבעונית", ("עוף", "ביצים", "יוגורט", "דבש")), ("רגיש ללקטוז", ("יוגורט",)),
])
def test_food_they_cant_eat_is_not_suggested_anywhere(tmp_path, text, gone):
    s = person(tmp_path, avoid=text)
    assert not [w for w in gone if w in menu_text(s)] and "לבדוק כל ארוחה" in s.reply
    assert menu.shopping(s) == [] and not menu.is_example(s)
    s.program()
    for w in gone:
        assert w not in domain.pick_portable(20, 350)[0] and w not in domain.pick_portable(5, 400)[0]


def test_the_example_has_no_nuts_and_its_shopping_list_matches_it(new):
    assert "אגוז" not in menu_text(new)
    lines = " ".join(menu.shopping(new))
    assert "חזה עוף" in lines and "ביצים" in lines and "סלמון" not in lines


def test_underweight_gets_no_deficit_and_no_cut(tmp_path):
    s = person(tmp_path, weight=47, height=166)
    est = ob.review(s)["estimate"]
    assert est["targets"]["rest"]["k"] >= est["burn"]["rest"] - 10 and est["thin"] and "תת-משקל" in s.reply
    assert ob.calorie_floor(s) == float("inf")


def test_protein_follows_a_lean_reference_weight():
    t = ob.estimate({**PEOPLE["losing"], "weight": 100, "height": 162})["targets"]["rest"]
    assert t["p"] < 180 and t["c"] >= 50
    big = ob.estimate({**PEOPLE["losing"], "weight": 160, "height": 160})["targets"]["rest"]
    assert big["c"] >= 50 and big["p"] * 4 + big["f"] * 9 < big["k"]


def test_the_still_day_never_goes_under_the_floor(tmp_path, monkeypatch):
    from coach.tools import ToolRunner
    s = person(tmp_path, weight=52, height=160, gym=0)
    now = dt.datetime(2026, 12, 14, 17, 0, tzinfo=domain.TZ)
    monkeypatch.setattr(domain, "now", lambda: now)
    monkeypatch.setattr(domain, "today", lambda: now.date())
    out, err = asyncio.run(ToolRunner(s, None).run("still_day", {"date": "2026-12-14", "confirm": False}))
    import json
    out = json.loads(out)
    assert not err and (out.get("nothing_left") or out["preview"]["after"] >= ob.calorie_floor(s) - 1)


def test_the_review_in_the_chat_has_the_same_floor_as_sunday(tmp_path, monkeypatch):
    from coach import tools
    s = person(tmp_path)
    seen = {}
    monkeypatch.setattr(domain, "weekly_review", lambda days, d, i, p, skip, floor: seen.update(floor=floor, skip=skip) or {})
    asyncio.run(tools.ToolRunner(s, None).t_week_summary({}))
    assert seen["floor"] == ob.calorie_floor(s) and seen["skip"] == frozenset()


def test_an_evening_workout_moves_the_day_around_it(tmp_path):
    s = person(tmp_path, when="evening")
    at = {x["n"]: x["t"] for x in s.schedule()["train"]}
    assert at["אימון"] == "18:30" and at["ארוחת בוקר"] < "10:00" and at["ארוחת צהריים"] < "14:00" and at["ארוחת ערב"] >= "20:00"
    assert "בשעה 18:30" in s.reply and domain.train_at() == 18 * 60 + 30
    slot = domain.find_slot([], dt.date(2026, 12, 14), preferred=domain.train_at())
    assert slot == 18 * 60 + 30


def test_set_avoid_and_the_usual_hour_from_the_chat(tmp_path):
    import json
    from coach.tools import ToolRunner
    s = person(tmp_path)
    r = ToolRunner(s, None)
    out, err = asyncio.run(r.run("set_avoid", {"items": [{"word": "אבוקדו", "why": "לא אוהבת"}]}))
    assert not err and "אבוקדו" not in menu_text(s)
    out, err = asyncio.run(r.run("set_week", {"train_at": "19:00", "confirm": False}))
    assert not err and json.loads(out)["preview"]["train_at"] == "19:00"


def test_coming_back_to_the_questionnaire_can_move_the_hour(tmp_path):
    s = person(tmp_path)
    ob.save_draft(s, {"when": "evening"})
    assert "18:30" in ob.finish(s, False, 42) and domain.train_at() == 18 * 60 + 30
    assert "שעת האימון" not in ob.finish(s, False, 42)


def test_a_dropped_connection_to_telegram_is_tried_again(tmp_path, monkeypatch):
    """Seen on Railway: the questionnaire's summary and its buttons never arrived after a one-second drop."""
    import socket
    from aiohttp import web
    for k, v in (("TELEGRAM_TOKEN", "1:x"), ("OWNER_ID", "42"), ("DB_PATH", str(tmp_path / "b.db")), ("ANTHROPIC_API_KEY", "t")):
        monkeypatch.setenv(k, v)
    b = importlib.import_module("coach.bot")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    hits = []

    async def go():
        async def ok(request):
            hits.append(1)
            return web.json_response({"ok": True, "result": True})
        app = web.Application()
        app.router.add_post("/x", ok)
        runner = web.AppRunner(app)
        await runner.setup()

        async def late():
            await asyncio.sleep(0.8)  # nobody is listening until now
            await web.TCPSite(runner, "127.0.0.1", port).start()
        up = asyncio.create_task(late())
        r = b.telegram_request()
        await r.initialize()
        assert await r.post(f"http://127.0.0.1:{port}/x") is True
        await up
        await r.shutdown()
        await runner.cleanup()
    asyncio.run(go())
    assert hits == [1]


def test_an_answer_from_an_earlier_version_is_read_again(tmp_path):
    """rc.4 didn't know "בלי חלב": the menu kept its yogurt, and the bot told the user it wouldn't offer it (14.12)."""
    from coach import onboarding
    s = person(tmp_path, avoid="בלי חלב")
    s.set("config/avoid", {"items": [{"word": "כוסבר", "until": "", "why": "לא טעים"}]})  # as it was saved then, and a word from the chat
    s.db.execute("DELETE FROM meta WHERE key='kv:avoid_known'")  # that version didn't keep it
    s.db.commit()
    s.set_meta("menu_fit", "")
    s.set("config/schedule", json.load(open(menu.STARTER, encoding="utf-8")))
    assert menu.refit(s) and "יוגורט" in menu_text(s)
    assert "יוגורט" in onboarding.learn_avoid(s) and menu.refit(s) and "יוגורט" not in menu_text(s)
    assert [x["word"] for x in s.data("config/avoid")["items"]][0] == "כוסבר"
    s.set("config/avoid", {"items": []})  # later they ask for the yogurt back
    assert onboarding.learn_avoid(s) == [] and s.data("config/avoid") == {"items": []}


def test_a_food_they_stop_eating_leaves_the_plans_already_written(tmp_path, monkeypatch):
    """14.12: "no dairy", and a yogurt still planned for 22:00, because that evening's plan was already written."""
    from coach.tools import ToolRunner
    s = person(tmp_path)
    now = dt.datetime.combine(domain.today(), dt.time(18, 0), tzinfo=domain.TZ)
    monkeypatch.setattr(domain, "now", lambda: now)
    today, tomorrow = now.date().isoformat(), (now.date() + dt.timedelta(days=1)).isoformat()
    r = ToolRunner(s, None)
    asyncio.run(r.run("add_meals", {"date": today, "items": [{"name": "סלט", "protein": 10, "fat": 5, "carbs": 10}]}))
    for ds in (today, tomorrow):
        d = s.day(ds)
        d["plan"] = [dict(x) for x in domain.day_plan(s.schedule(), d)]
        s.save_day(d)
    text = lambda ds: " | ".join(f"{x['t']} {x.get('d', '')}" for x in s.day(ds)["plan"])
    assert "יוגורט" in text(today) and "יוגורט" in text(tomorrow)
    kcal = sum(domain.kcal(x) for x in s.day(tomorrow)["plan"] if "p" in x)
    out, err = asyncio.run(r.run("set_avoid", {"items": [{"word": "חלב"}]}))
    assert not err and len(json.loads(out)["planned_meals_changed"]) >= 2
    assert "יוגורט" not in text(today) and "יוגורט" not in text(tomorrow) and "משהו שמתאים לך" in text(tomorrow)
    assert abs(sum(domain.kcal(x) for x in s.day(tomorrow)["plan"] if "p" in x) - kcal) < 60  # the day keeps its size
    assert menu.clear_avoided(s) == []  # nothing left to do at the next start


def test_what_was_eaten_stays_in_the_plan(tmp_path, monkeypatch):
    s = person(tmp_path)
    now = dt.datetime.combine(domain.today(), dt.time(23, 0), tzinfo=domain.TZ)
    monkeypatch.setattr(domain, "now", lambda: now)
    d = s.day(now.date().isoformat())
    d["plan"] = [dict(x) for x in domain.day_plan(s.schedule(), d)]
    s.save_day(d)
    s.set("config/avoid", {"items": [{"word": "יוגורט", "until": "", "why": ""}]})
    menu.refit(s)
    assert menu.clear_avoided(s) == [] and "יוגורט" in json.dumps(s.day(now.date().isoformat())["plan"], ensure_ascii=False)  # 22:00 has passed


@pytest.mark.parametrize("text", ["אלרגיה לחלב", "טבעונית", "בלי חלב"])
def test_protein_powder_is_milk_too(tmp_path, text):
    """Most powders are whey. Whoever avoids milk gets a plant scoop in the menu, the top-ups and the shake to go."""
    from coach import agent
    s = person(tmp_path, avoid=text)
    s.program()
    day = s.day(domain.today().isoformat())
    day["items"] = [{"n": "סלט", "p": 5, "f": 5, "c": 40}]
    plan, changes = domain.rebalance(day, domain.day_plan(s.schedule(), day), 12 * 60)
    texts = [x.get("d") or "" for rows in s.schedule().values() for x in rows] + [x.get("d") or "" for x in plan] + changes + [domain.pick_portable(30, 350)[0], domain.pick_portable(31, 280)[0]]
    scoops = [t for t in texts if "סקופ" in t]
    assert len(scoops) >= 3 and domain.powder(domain.SCOOP[0], "") == "סקופ חלבון צמחי" and all("חלבון צמחי" in t for t in scoops), [t for t in scoops if "צמחי" not in t]
    assert "whey and casein powders are milk" in agent.context_message(s)


def test_everyone_else_keeps_a_plain_scoop(tmp_path):
    from coach import agent
    s = person(tmp_path, avoid="אלרגיה לאגוזים")
    s.program()
    assert "סקופ" in menu_text(s) and "צמחי" not in menu_text(s) and "whey" not in agent.context_message(s)
