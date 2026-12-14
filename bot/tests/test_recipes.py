import asyncio
import json

from coach import domain
from coach.gcal import Calendar
from coach.tools import TOOLS, ToolRunner

DAY = "2026-10-18"  # a rest day in the fixtures' calendar


def run(runner, name, args, fail=False):
    out, err = asyncio.run(runner.run(name, args))
    assert err == fail, out
    return json.loads(out)


def recipe(name, p, f, c, **kw):
    return {"name": name, "servings": 4, "protein": p, "fat": f, "carbs": c,
            "ingredients": ["600 ג׳ חזה עוף", "800 ג׳ תפוחי אדמה"], "steps": ["לחתוך", "לאפות 35 דקות"], **kw}


def test_portion_is_the_closest_half_serving_not_far_over():
    r = {"p": 40, "f": 10, "c": 50}  # 450 kcal a serving
    budget = {"k": 700, "p": 50, "f": 25, "c": 70}
    got = domain.recipe_portion(r, budget)
    assert got["servings"] == 1.5 and got["k"] == 675 and got["p"] == 60
    assert got["short"] == {"k": 25, "p": -10, "f": 10, "c": -5}
    assert domain.recipe_portion(r, {**budget, "k": 880})["servings"] == 2      # 900 is within 10% over
    assert domain.recipe_portion(r, {**budget, "k": 100})["servings"] == 0.5   # never less than half
    assert domain.recipe_portion(r, {**budget, "k": 5000})["servings"] == 3    # never more than three


def test_miss_counts_fat_over_the_budget():
    budget = {"k": 700, "p": 50, "f": 25, "c": 70}
    lean = domain.recipe_portion({"p": 50, "f": 20, "c": 80}, budget)   # 700 kcal
    fatty = domain.recipe_portion({"p": 50, "f": 50, "c": 12.5}, budget)  # 700 kcal, double the fat
    assert domain.recipe_miss(lean, budget) < domain.recipe_miss(fatty, budget)


def test_meal_budget_follows_the_planned_meal_and_what_is_left(store):
    d = store.day(DAY)
    plan = domain.day_plan(store.schedule(), d)
    dinner = next(x for x in plan if x["n"] == "ארוחת ערב")
    b = domain.meal_budget(d, plan, "ארוחת ערב")
    assert b["for"].endswith("ארוחת ערב") and b["k"] == domain.kcal(dinner) and b["p"] == round(dinner["p"])
    left = domain.remaining(d)
    assert domain.meal_budget(d, plan)["k"] == round(left["k"]) and domain.meal_budget(d, plan)["for"] == "left today"
    d["items"].append({"n": "הרבה", "p": left["p"] - 10, "f": 0, "c": (left["k"] - 300) / 4 - (left["p"] - 10)})
    b = domain.meal_budget(d, plan, "ארוחת ערב")
    assert b["k"] == 300 and b["p"] == 10  # the meal can't take more than the day has left
    assert domain.meal_budget(d, plan, "אין כזאת")["for"] == "left today"


def test_recipe_book_save_find_update_delete(store, tmp_path):
    r = ToolRunner(store, Calendar(str(tmp_path / "none.json")))
    assert run(r, "find_recipes", {"date": DAY})["in_book"] == 0
    a = run(r, "save_recipe", recipe("עוף ותפוחי אדמה בתנור", 45, 12, 40, minutes=45, tags=["עוף", "בישול מראש"], rating=5, note="פחות מלח"))
    b = run(r, "save_recipe", recipe("קציצות הודו", 35, 30, 5, minutes=25, tags=["הודו"]))
    assert (a["id"], b["id"], b["in_book"]) == (1, 2, 2) and a["per_serving_kcal"] == 448

    out = run(r, "find_recipes", {"date": DAY, "meal": "ארוחת ערב"})
    assert out["budget"]["for"].endswith("ארוחת ערב")
    first = out["recipes"][0]
    assert first["portion"]["servings"] in domain.RECIPE_PORTIONS and "steps" not in first
    assert [x["miss"] for x in out["recipes"]] == sorted(x["miss"] for x in out["recipes"])

    assert [x["name"] for x in run(r, "find_recipes", {"date": DAY, "query": "הודו"})["recipes"]] == ["קציצות הודו"]
    assert [x["id"] for x in run(r, "find_recipes", {"date": DAY, "query": "תפוחי אדמה", "max_minutes": 30})["recipes"]] == [2]

    upd = run(r, "save_recipe", recipe("קציצות הודו", 38, 20, 6))  # same name: updated, tags and date kept
    assert upd["updated"] and upd["id"] == 2 and upd["in_book"] == 2
    full = run(r, "get_recipe", {"id": 2})
    assert full["p"] == 38 and full["tags"] == ["הודו"] and full["steps"] == ["לחתוך", "לאפות 35 דקות"] and full["added"]

    assert run(r, "delete_recipe", {"id": 1}) == {"deleted": True, "name": "עוף ותפוחי אדמה בתנור", "in_book": 1}
    assert "error" in run(r, "get_recipe", {"id": 1}, fail=True)
    assert run(r, "save_recipe", recipe("סלמון", 36, 31, 64))["id"] == 3  # ids are never reused below the highest
    assert "config/recipes" in store.export()["docs"]


def test_recipe_tools_are_registered_with_handlers(store, tmp_path):
    r = ToolRunner(store, Calendar(str(tmp_path / "none.json")))
    names = {t["name"] for t in TOOLS}
    assert {"find_recipes", "get_recipe", "save_recipe", "delete_recipe"} <= names and names == set(r.handlers)
    from coach import agent
    assert "find_recipes" in agent.BOT_RULES and "save_recipe" in agent.BOT_RULES
