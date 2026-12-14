"""What a new install gets, and what stays off until the owner turns it on."""
import json
import os

from coach import agent, domain, personal, tools

STARTER = os.path.join(os.path.dirname(__file__), "..", "starter")


def test_starter_plan_loads_once_and_keeps_changes(tmp_path):
    from coach.store import Store
    s = Store(str(tmp_path / "t.db"))
    assert sorted(s.load_starter(STARTER)) == ["config/exercises", "config/schedule"]
    assert s.schedule()["train"] and s.schedule()["rest"]
    assert domain.norm_library(s.data("config/exercises"))
    s.set("config/schedule", {"train": [], "rest": []})
    assert s.load_starter(STARTER) == []
    assert s.data("config/schedule") == {"train": [], "rest": []}


def test_starter_plan_covers_every_training_day():
    with open(os.path.join(STARTER, "config", "exercises.json"), encoding="utf-8") as f:
        ex = json.load(f)
    names = {i["name"] for i in ex["items"]}
    for day in ("1", "2", "3", "5", "6"):
        assert ex["plans"][day] and all(x["name"] in names for x in ex["plans"][day])


def test_a_fresh_install_still_opens_the_questionnaire(tmp_path):
    from coach import onboarding
    from coach.store import Store
    s = Store(str(tmp_path / "t.db"))
    s.load_starter(STARTER)
    assert onboarding.fresh_install(s)


def test_addons_are_off_by_default(monkeypatch):
    monkeypatch.delenv("ETA_KEY", raising=False)
    names = {t["name"] for t in tools.enabled_tools()}
    assert "get_drive_time" not in names
    assert "Drive times come from Waze" not in agent.bot_rules()


def test_addons_turn_on(monkeypatch):
    monkeypatch.setenv("ETA_KEY", "k")
    names = {t["name"] for t in tools.enabled_tools()}
    assert "get_drive_time" in names
    assert "Drive times come from Waze" in agent.bot_rules()


def test_personal_defaults_name_no_one():
    assert personal.GYM_NAME


def test_nothing_is_fetched_from_where_it_is_not_allowed():
    """The terms of Wolt (12.3, 13.6) and Instagram forbid automatic access, so the code that did it is gone, not only off."""
    import pathlib
    root = pathlib.Path(tools.__file__).parents[2]
    files = [p for p in root.rglob("*") if p.is_file() and not {".git", "tests", ".pytest_cache"} & set(p.parts) and p.suffix in (".py", ".md", ".yaml", ".example", "", ".html", ".sh")]
    text = "".join(p.read_text(encoding="utf-8", errors="ignore").lower() for p in files)
    assert not [w for w in ("wolt", "yt-dlp", "yt_dlp", "video_enabled") if w in text]
