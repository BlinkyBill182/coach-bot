"""What to order, from a photographed menu: the model reads, the code picks."""
import asyncio
import datetime as dt
import json

import pytest

from coach import agent, domain, order
from coach.tools import ToolRunner

DISHES = [
    {"name": "סלט קיסר עם חזה עוף", "price": "58", "protein": 42, "fat": 22, "carbs": 18},
    {"name": "המבורגר 220 גרם עם צ׳יפס", "price": "69", "protein": 48, "fat": 62, "carbs": 95},
    {"name": "פסטה ברוטב שמנת", "price": "62", "about": "פטריות, שמנת, פרמזן", "protein": 22, "fat": 48, "carbs": 98},
    {"name": "סלמון בגריל עם אורז", "price": "89", "protein": 40, "fat": 24, "carbs": 52},
    {"name": "מרק עדשים", "price": "34", "protein": 14, "fat": 7, "carbs": 36},
]


@pytest.fixture
def lunch(store, monkeypatch):
    """13:00, a planned lunch of about 560 kcal, 432 kcal already logged."""
    now = dt.datetime.combine(domain.today(), dt.time(13, 0), tzinfo=domain.TZ)
    monkeypatch.setattr(domain, "now", lambda: now)
    day = store.day(now.date().isoformat())
    day["plan"] = [{"t": "12:45", "n": "ארוחת צהריים", "d": "עוף", "kind": "meal", "p": 46, "f": 14, "c": 62},
                   {"t": "13:10", "n": "בננה", "d": "", "kind": "meal", "p": 1, "f": 0, "c": 27},
                   {"t": "20:00", "n": "ארוחת ערב", "d": "", "kind": "meal", "p": 40, "f": 12, "c": 50}]
    day["items"] = [{"n": "בוקר", "p": 25, "f": 20, "c": 38}]
    store.save_day(day)
    return store


def ask(store, dishes=DISHES, **k):
    out, err = asyncio.run(ToolRunner(store, None).run("read_menu", {"dishes": dishes, **k}))
    return json.loads(out), err


def test_picks_for_the_meal_they_are_ordering(lunch):
    before = json.dumps(lunch.day(domain.today().isoformat())["items"])
    out, err = ask(lunch, place="הדוגמה")
    assert not err, out
    assert out["meal"] == "ארוחת צהריים" and 540 <= out["meal_target"]["k"] <= 570  # not the banana, which is nearer
    names = [d["name"] for d in out["best"]]
    assert set(names[:2]) == {"סלט קיסר עם חזה עוף", "סלמון בגריל עם אורז"} and names[-1] != "סלמון בגריל עם אורז"
    burger = next(d for d in out["best"] if d["name"].startswith("המבורגר"))
    assert burger["eat"] == "half" and burger["k"] < 650  # 1,130 kcal: not all of it
    left = out["left_today"]["k"]
    assert all(d["left_after"]["k"] == pytest.approx(left - d["k"], abs=1) for d in out["best"])
    assert json.dumps(lunch.day(domain.today().isoformat())["items"]) == before  # a menu is never logged


def test_leaves_out_what_they_avoid(lunch):
    lunch.set("config/avoid", {"items": [{"word": "סלמון", "until": None}, {"word": "פטריות", "until": None}]})
    lunch.program()
    out, _ = ask(lunch)
    assert out["left_out_because_they_avoid_it"].keys() == {"סלמון בגריל עם אורז", "פסטה ברוטב שמנת"}  # by name, and by what is written under it
    assert not {"סלמון בגריל עם אורז", "פסטה ברוטב שמנת"} & {d["name"] for d in out["best"]}


def test_the_menu_stays_open_for_the_next_question(lunch, monkeypatch):
    assert "Menu they photographed" not in agent.context_message(lunch)
    ask(lunch, place="הדוגמה")
    line = next(x for x in agent.context_message(lunch).split("\n") if x.startswith("Menu they photographed"))
    assert "at 13:00 (הדוגמה)" in line and "מרק עדשים 34 ~" in line and "[פטריות, שמנת, פרמזן]" in line
    ask(lunch, [{"name": "שקשוקה", "protein": 24, "fat": 26, "carbs": 30}], more_of_the_same_menu=True)
    assert len(order.opened(lunch)["dishes"]) == 6 and order.opened(lunch)["place"] == "הדוגמה"
    ask(lunch, [{"name": "סושי", "protein": 24, "fat": 12, "carbs": 80}])  # another menu replaces it
    assert [d["n"] for d in order.opened(lunch)["dishes"]] == ["סושי"]
    later = order.time.time() + order.OPEN_FOR + 60
    monkeypatch.setattr(order.time, "time", lambda: later)
    assert order.opened(lunch) is None and order.context_line(lunch) == ""


def test_a_day_that_is_already_full(lunch):
    day = lunch.day(domain.today().isoformat())
    day["items"].append({"n": "חגיגה", "p": 120, "f": 140, "c": 300})
    lunch.save_day(day)
    out, err = ask(lunch)
    assert not err and out["left_today"]["k"] < 0 and out["best"][0]["k"] < 300  # something light, no crash


def test_bad_numbers_come_back_to_the_model(lunch):
    out, err = ask(lunch, [{"name": "מנה", "protein": 900, "fat": 1, "carbs": 1}])
    assert err and "out of range" in out["error"]
    out, err = ask(lunch, [{"name": " ", "protein": 9, "fat": 1, "carbs": 1}])
    assert err and not lunch.get_meta("menu")


def eater(store, text):
    from coach import onboarding
    onboarding.save_draft(store, {"age": 34, "weight": 72, "height": 168, "sex": "f", "goal": "lose", "activity": "mixed", "gym": 3, "when": "evening", "avoid": text})
    onboarding.review(store)
    onboarding.finish(store, True, 42)
    store.program()
    return why(store)


def why(store):
    return lambda dish: order.why_not(store, {"n": dish, "about": "", "no": ""}, domain.today().isoformat())


# What people write, what must never be offered to them, and what must stay: from the independent review (14.12) and real menus.
@pytest.mark.parametrize("text, never, fine", [
    ("אלרגיה לאגוזים", "פאד תאי עם עוף|Pad-Thai|פד תאי|פסטה פסטו|Peanut noodles|סלט עוף קשיו|נוטלה|בקלאווה|קונג פאו|סאטיי עוף|Marzipan|חזה עוף בציפוי שקדים|Walnut salad",
     "פרגית על הגריל|סלט יווני|Classic Burger|מרק עדשים|פסטה רוזה|סטייק אנטריקוט|Coconut curry|Donuts"),
    ("אלרגית לבוטנים", "Pad-Thai|פאד תאי|חמאת בוטנים", "סלט קיסר"),
    ("לא אוהבת דגים", "דניס שלם בגריל|לברק|Salmon Bowl|Tuna Poke|סשימי|Cod and chips|סרדין על טוסט|Fish & Chips|דג היום", "בוריטו עוף|דגנים מלאים|פרגית|Veggie burger|מוסרט"),
    ("אלרגיה לפירות ים", "שרימפס בחמאה|קלמרי מטוגן|Shrimp tacos|פאייה|מולים ביין|Crab cake", "סלמון בגריל|פרגית"),
    ("רגישות לחלב", "פיצה מרגריטה|פסטה שמנת|אלפרדו|לזניה|לבנה|ריקוטה|צ'יזבורגר|צ׳יזבורגר|Mac & Cheese|גרטן", "חזה עוף בגריל|סלט ירקות|אורז לבן|מנת חלבון|Butternut squash soup"),
    ("בלי חלב", "פיצה מרגריטה|מוקה עם חלב", "חזה עוף עם תוספת חלבון"),
    ("לקטוז", "יוגורט עם פירות|פטה", "פטריות צלויות"),
    ("צליאק", "ספגטי בולונז|כריך טונה|קוסקוס|לזניה|שניצל|המבורגר הבית|פלאפל|טאבולה|Ramen|Chicken wrap|פיתה", "סטייק אנטריקוט|סלמון בגריל עם אורז|סלט ירקות|פסטה ללא גלוטן|Gluten free pizza|חומוס"),
    ("אלרגיה לביצים", "סלט קיסר|קרבונרה|שניצל|שקשוקה|חביתת ירק|סביח|Egg benedict|פנקייק", "פרגית|סלט יווני|Veggie bowl|Eggplant salad|מרק עדשים"),
    ("צמחונית", "שווארמה|שרימפס|פסטרמה|סלמון|חזה עוף|קבב|Beef bowl", "פיצה מרגריטה|המבורגר צמחי|שקשוקה|Beyond Burger"),
    ("צמחונית, אוכלת דגים", "שווארמה|חזה עוף", "סלמון בגריל|סלט טונה"),
    ("טבעוני", "המבורגר הבית|פיצה עם מוצרלה|שקשוקה|סלט יווני עם פטה|טוסט עם דבש", "קארי ירקות עם אורז|Vegan burger|חומוס"),
    ("אוכלת כשר", "פילה ברוטב חמאה|צ'יזבורגר|שרימפס|בייקון|פסטה שמנת עם עוף", "המבורגר הבית|פיצה מרגריטה|סלמון בגריל|פילה סלמון בחמאה"),
    ("לא שומר כשרות", "", "צ'יזבורגר|שרימפס"),
    ("לא אוכלת חזיר", "בייקון|Pork ribs|פיצה פפרוני", "סטייק|המבורגר"),
    ("לא אוכל בשר אדום", "המבורגר הבית|סטייק|קבב טלה", "חזה עוף|סלמון"),
    ("אלרגיה לשומשום", "חומוס גרגרים|כרובית עם טחינה|Falafel plate", "סטייק|פיצה"),
    ("אלרגיה לביצים", "אגרול ירקות|סופלה שוקולד|לביבות|קאפקייק", "תפוח אדמה אפוי|אורז לבן"),
    ("צליאק", "קנלוני|טליאטלה|סמבוסק|מרק קרעפלך|אגרול|Onion rings|עוף בפירורי לחם", "תפוח אדמה אפוי|שעועית ירוקה|מרק עדשים"),
    ("אלרגיה לפירות ים", "גמברי|Scampi|פסטה פרוטי די מארה", "תפוח אדמה אפוי"),
    ("לא אוהבת כוסברה וחצילים", "חציל בטחינה|סלט כוסברה|Grilled eggplant", "פרגית|סלט ירקות"),
    ("אלרגיה לחרדל ולתותים", "עוף בחרדל ודבש|Honey mustard chicken|סלט פירות עם תות", "פרגית|סטייק"),
    ("לא אוכלת פטריות", "ריזוטו פטריות|Mushroom risotto", "פסטה רוזה"),
    ("אין אלרגיות, אוכל הכול", "", "פאד תאי|שרימפס|סלט קיסר|הכול כלול"),
    ("אלרגיה לעגבניות", "פסטה עגבניות|Tomato soup", "פרגית"),
    ("no nuts, lactose intolerant", "Pad Thai|Mozzarella salad|פיצה", "סטייק|Grilled chicken"),
    ("", "", "פאד תאי|צ'יזבורגר|שרימפס|סלט קיסר"),
])
def test_what_they_write_and_what_a_menu_calls_it(store, text, never, fine):
    no = eater(store, text)
    assert not [d for d in never.split("|") if d and not no(d)], "offered"
    assert not [(d, no(d)) for d in fine.split("|") if no(d)], "left out for nothing"


@pytest.mark.parametrize("word, dish", [("גלוטן", "פיצה מרגריטה"), ("חלב", "פסטה שמנת"), ("בשר", "המבורגר הבית"), ("בוטנ", "פאד תאי"), ("אגוזים", "בקלאווה"), ("כוסברה", "Cilantro rice"), ("פטריות", "Mushroom risotto")])
def test_what_they_say_in_the_chat_counts_too(store, word, dish):
    assert not why(store)(dish)
    asyncio.run(ToolRunner(store, None).run("set_avoid", {"items": [{"word": word}]}))
    store.program()
    assert why(store)(dish)
    assert not why(store)("סקופ חלבון עם דגנים")  # not חלב, not דג


def test_an_allergy_told_after_the_menu_is_open(lunch):
    ask(lunch, [{"name": "פאד תאי עם עוף", "protein": 30, "fat": 20, "carbs": 70}, {"name": "פרגית ואורז", "protein": 44, "fat": 18, "carbs": 55}])
    assert "פאד תאי עם עוף ~" in order.context_line(lunch)
    asyncio.run(ToolRunner(lunch, None).run("remember", {"fact": "אלרגית לבוטנים"}))
    line = order.context_line(lunch)
    assert "פאד תאי עם עוף ~" not in line and "Never offer these, they avoid what is in them: פאד תאי עם עוף (אגוזים או בוטנים)" in line and "פרגית ואורז ~" in line


def test_the_model_can_rule_a_dish_out_too(lunch):
    paella = {"name": "פאייה הבית", "protein": 35, "fat": 18, "carbs": 60}
    out, _ = ask(lunch, [{**paella, "not_for_them": "עם שרימפס"}, *DISHES[1:]])
    assert out["left_out_because_they_avoid_it"] == {"פאייה הבית": "עם שרימפס"}
    out, _ = ask(lunch, [paella], more_of_the_same_menu=True)  # the next screenshot overlaps, and this time it forgot
    assert "פאייה הבית" in out["left_out_because_they_avoid_it"] and "פאייה הבית" not in {d["name"] for d in out["best"]}
    for nothing in ("none", "אין", "No.", " "):
        out, _ = ask(lunch, [{**paella, "not_for_them": nothing}])
        assert not out["left_out_because_they_avoid_it"], nothing


def test_a_long_menu_keeps_every_dish(lunch):
    many = lambda a, b: [{"name": f"מנה {i}", "protein": 20, "fat": 10, "carbs": 40} for i in range(a, b)]
    ask(lunch, many(0, 40))
    out, _ = ask(lunch, [*many(40, 70), {"name": "פסטה פסטו", "protein": 50, "fat": 10, "carbs": 50, "not_for_them": "צנוברים"}], more_of_the_same_menu=True)
    line = order.context_line(lunch)
    assert len(order.opened(lunch)["dishes"]) == 71 and "פסטה פסטו (צנוברים)" in line and all(d["name"] in line for d in out["best"])


def test_two_sizes_of_the_same_dish(lunch):
    ask(lunch, [{"name": "המבורגר", "price": "58", "protein": 30, "fat": 25, "carbs": 40}, {"name": "המבורגר", "price": "72", "protein": 45, "fat": 38, "carbs": 40}])
    assert [d["price"] for d in order.opened(lunch)["dishes"]] == ["58", "72"]


def test_nothing_on_the_menu_is_safe(store):
    eater(store, "צליאק")
    out, err = ask(store, [{"name": "ספגטי בולונז", "protein": 30, "fat": 20, "carbs": 80}])
    assert not err and out["best"] == [] and "none of them" in order.context_line(store)


def test_a_dish_that_takes_the_whole_days_fat_is_not_first(lunch):
    out, _ = ask(lunch, [{"name": "סטייק אנטריקוט", "protein": 58, "fat": 42, "carbs": 0}, {"name": "פרגית עם אורז", "protein": 44, "fat": 18, "carbs": 55}])
    assert [d["name"] for d in out["best"]] == ["פרגית עם אורז", "סטייק אנטריקוט"]
