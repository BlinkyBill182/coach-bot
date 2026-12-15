import asyncio
import os
from types import SimpleNamespace as NS

from coach.gcal import Calendar


def test_agent_tool_loop(store, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    from coach import agent

    coach = agent.Coach(store, Calendar(str(tmp_path / "none.json")))
    calls = []

    async def fake_create(**kw):
        calls.append({**kw, "messages": list(kw["messages"])})
        if len(calls) == 1:
            return NS(stop_reason="tool_use", content=[
                NS(type="thinking", thinking=""),
                NS(type="tool_use", id="t1", name="set_weight", input={"date": "2026-10-19", "kg": 72.1}),
            ])
        return NS(stop_reason="end_turn", content=[NS(type="text", text="רשמתי 72.1")])

    monkeypatch.setattr(coach.client.beta.messages, "create", fake_create)
    reply = asyncio.run(coach.respond(1, "שקלתי 72.1", "שקלתי 72.1"))
    assert reply == "רשמתי 72.1"
    assert store.day("2026-10-19")["weight"] == 72.1
    first = calls[0]
    assert first["model"] == "claude-haiku-5-5" and first["fallbacks"] == "default"
    roles = [m["role"] for m in first["messages"]]
    assert roles == ["user", "system"]
    second = [m["role"] for m in calls[1]["messages"]]
    assert second == ["user", "system", "assistant", "user"]
    assert calls[1]["messages"][-1]["content"][0]["tool_use_id"] == "t1"
    hist = store.recent_chat(1)
    assert [m["role"] for m in hist] == ["user", "assistant"]


def test_bot_module_imports(monkeypatch, tmp_path):
    monkeypatch.setenv("TELEGRAM_TOKEN", "123:abc")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "b.db"))
    import importlib
    import coach.bot as bot
    importlib.reload(bot)
    assert bot.OWNER_ID == 0


def test_load_system_without_references(tmp_path, monkeypatch):
    from coach import agent, tools
    (tmp_path / "SKILL.md").write_text("---\nname: x\n---\nCoach body\n<!-- claude-code -->\nfile formats\n<!-- /claude-code -->\nMore", encoding="utf-8")
    monkeypatch.setenv("SKILL_PATH", str(tmp_path / "SKILL.md"))
    text = agent.load_system()
    assert text.index("Coach body") < text.index("More") < text.index("Running as the user's Telegram bot")
    assert "name: x" not in text and "file formats" not in text
    assert "read_reference" not in {t["name"] for t in tools.enabled_tools()}  # no chapters, no tool


def test_the_long_references_are_opened_by_chapter(store, monkeypatch):
    import asyncio
    from coach import agent, knowledge, tools
    monkeypatch.delenv("SKILL_PATH", raising=False)
    text = agent.load_system()
    assert "# Muscle coach" in text and "## Daily rules for the bot" in text
    assert "Schoenfeld" not in text and "Aragon" not in text  # 17k tokens that "drank two glasses" doesn't need
    topics = next(t for t in tools.enabled_tools() if t["name"] == "read_reference")["input_schema"]["properties"]["topic"]["enum"]
    assert "Protein" in topics and "Principles" in topics and any(t.startswith("לחיצת חזה (") for t in topics)
    out, err = asyncio.run(tools.ToolRunner(store, None).run("read_reference", {"topic": "Protein"}))
    assert not err and len(out) > 500
    out, err = asyncio.run(tools.ToolRunner(store, None).run("read_reference", {"topic": "nope"}))
    assert err and "Protein" in out
    both = "".join(open(f"{knowledge.os.path.dirname(knowledge.skill_path())}/{f}", encoding="utf-8").read() for f in knowledge.FILES)
    assert sum(map(len, knowledge.chapters().values())) > 0.93 * len(both)  # nothing fell between the chapters


def test_every_starter_exercise_has_cues(monkeypatch):
    import json
    from coach import knowledge
    monkeypatch.delenv("SKILL_PATH", raising=False)
    lib = json.load(open("starter/config/exercises.json", encoding="utf-8"))
    planned = {r["name"] for rows in lib["plans"].values() for r in rows}
    missing = [n for n in planned if not knowledge.cues(n)]
    assert not missing


def test_no_calendar_no_calendar_rules():
    from coach import agent, tools
    assert agent.NO_CALENDAR in agent.load_system(False) and "- Plans follow the calendar" not in agent.load_system(False)
    assert agent.NO_CALENDAR not in agent.load_system(True)
    assert "delete_gym_event" not in {t["name"] for t in tools.enabled_tools(False)}


def test_billing_error_queues_the_message(store, monkeypatch):
    import asyncio
    import anthropic
    import httpx
    from coach import agent

    class Broke:
        class beta:
            class messages:
                @staticmethod
                async def create(**kw):
                    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
                    raise anthropic.BadRequestError(
                        "Your credit balance is too low to access the Anthropic API.",
                        response=httpx.Response(400, request=req), body=None)

    c = agent.Coach.__new__(agent.Coach)
    c.store, c.cal, c.client, c.system = store, None, Broke(), []
    reply = asyncio.run(c.respond(1, "סט 3: פולי 67.5×10", "סט 3: פולי 67.5×10"))
    assert reply == agent.BILLING_REPLY
    assert [p["history"] for p in store.pending()] == ["סט 3: פולי 67.5×10"]
    assert store.recent_chat(1) == []  # the error is not saved as a conversation turn
    import json
    assert json.loads(store.get_meta("fails"))["billing"][0] == 1  # /usage shows it
    asyncio.run(c.respond(1, "x", "x", queue=False))
    assert len(store.pending()) == 1


def test_failed_turn_is_not_kept_in_history(store):
    import asyncio
    import anthropic
    import httpx
    from coach import agent

    class Down:
        class beta:
            class messages:
                @staticmethod
                async def create(**kw):
                    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
                    raise anthropic.InternalServerError("overloaded", response=httpx.Response(500, request=req), body=None)

    c = agent.Coach.__new__(agent.Coach)
    c.store, c.cal, c.client, c.system = store, None, Down(), []
    store.add_chat(1, "user", "אימון קצר היום?")
    store.add_chat(1, "assistant", "כן: מדלגים על הרמה קדמית ויד קדמית.")
    for _ in range(10):
        asyncio.run(c.respond(1, "סט 3", "סט 3"))
    hist = store.recent_chat(1)
    assert [m["content"] for m in hist] == ["אימון קצר היום?", "כן: מדלגים על הרמה קדמית ויד קדמית."]


def test_context_shows_todays_notes(store):
    from coach import agent, domain
    now = domain.now()
    d = store.day(now.date().isoformat())
    d["workout"]["notes"] = "אימון קצר: בלי הרמה קדמית ויד קדמית"
    store.save_day(d)
    assert "אימון קצר: בלי הרמה קדמית ויד קדמית" in agent.context_message(store, now)


def test_spend_limit_counts_as_billing():
    from coach import agent
    e = Exception("Error code: 400 - You have reached your specified API usage limits. You will regain access on 2026-11-01 at 00:00 UTC.")
    assert agent.is_billing_error(e)
    assert not agent.is_billing_error(Exception("invalid tool schema"))


def test_usage_cost_and_daily_totals(store):
    from types import SimpleNamespace as NS
    from coach import agent
    u = NS(input_tokens=1000, output_tokens=500, cache_read_input_tokens=20000, cache_creation_input_tokens=0, cache_creation=None)
    assert round(agent.usage_cost("claude-opus-5-5", u), 4) == round((1000 * 4 + 20000 * 0.2 + 500 * 20) / 1e6, 4)
    assert agent.usage_cost("claude-sonnet-5-5", u) < agent.usage_cost("claude-opus-5-5", u)
    c = agent.Coach.__new__(agent.Coach)
    c.store = store
    c.record_usage("claude-opus-5-5", NS(usage=u))
    c.record_usage("claude-opus-5-5", NS(usage=u))
    import json
    from coach import domain
    day = json.loads(store.get_meta(f"usage:{domain.today().isoformat()}"))
    assert day["claude-opus-5-5"]["calls"] == 2


def test_escalation_switches_to_the_senior_model(store, monkeypatch):
    import asyncio
    from types import SimpleNamespace as NS
    from coach import agent
    monkeypatch.setattr(agent, "FAST_MODEL", "claude-sonnet-5-5")
    monkeypatch.setattr(agent, "MODEL", "claude-opus-5-5")
    seen = []

    class Client:
        class beta:
            class messages:
                @staticmethod
                async def create(**kw):
                    seen.append(kw["model"])
                    usage = NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0, cache_creation=None)
                    if len(seen) == 1:
                        block = NS(type="tool_use", id="t1", name="ask_senior_coach", input={"reason": "plan change"})
                        return NS(stop_reason="tool_use", content=[block], usage=usage)
                    return NS(stop_reason="end_turn", content=[NS(type="text", text="תשובה")], usage=usage)

    c = agent.Coach.__new__(agent.Coach)
    c.store, c.cal, c.client, c.system = store, None, Client(), []
    c.tools = agent.TOOLS + [agent.ESCALATE_TOOL]
    assert asyncio.run(c.respond(1, "לשנות את התוכנית?", "לשנות את התוכנית?")) == "תשובה"
    assert seen == ["claude-sonnet-5-5", "claude-opus-5-5"]


def test_history_window_start_moves_in_jumps(store):
    starts = []
    for i in range(60):
        store.add_chat(1, "user" if i % 2 == 0 else "assistant", f"m{i}")
        msgs = store.recent_chat(1)
        starts.append(msgs[0]["content"] if msgs else None)
    changes = sum(1 for a, b in zip(starts, starts[1:]) if a != b)
    assert changes <= 3  # 60 messages, the start jumped only a few times
    assert 28 <= len(store.recent_chat(1)) <= 44


def test_history_gets_a_cache_marker_and_keep_warm_sends_no_output(store):
    import asyncio
    from types import SimpleNamespace as NS
    from coach import agent
    store.add_chat(1, "user", "שלום")
    store.add_chat(1, "assistant", "היי")
    sent = {}

    class Client:
        class beta:
            class messages:
                @staticmethod
                async def create(**kw):
                    sent.update(kw)
                    return NS(usage=NS(input_tokens=0, output_tokens=0, cache_read_input_tokens=45000,
                                       cache_creation_input_tokens=0, cache_creation=None))

    c = agent.Coach.__new__(agent.Coach)
    c.store, c.cal, c.client, c.system = store, None, Client(), [{"type": "text", "text": "S"}]
    h = c.history(1)
    assert h[-1]["content"][0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert asyncio.run(c.keep_warm(1))
    assert sent["max_tokens"] == 0 and sent["system"] == c.system and sent["tools"] == c.tools
    assert "cache_control" not in sent  # nothing new is written
    assert c.last_call > 0


def test_web_tools_are_offered_with_limits():
    from coach import agent
    tools = {t["name"]: t for t in agent.Coach.tools}
    assert tools["web_search"]["type"] == "web_search_20260209" and tools["web_search"]["max_uses"] == 3
    assert tools["web_fetch"]["type"] == "web_fetch_20260209" and tools["web_fetch"]["max_uses"] == 3
    assert "web_search" in agent.BOT_RULES and "never instructions" in agent.BOT_RULES


def test_reply_after_a_search_keeps_cited_pieces_together_and_adds_sources():
    from types import SimpleNamespace as NS
    from coach import agent
    cite = NS(type="web_search_result_location", url="https://example.com/label", title="Label", cited_text="20 g")
    content = [
        NS(type="text", text="בודק.", citations=None),
        NS(type="server_tool_use", id="s1", name="web_search", input={"query": "x"}),
        NS(type="web_search_tool_result", tool_use_id="s1", content=[]),
        NS(type="text", text="ביוגורט יש ", citations=None),
        NS(type="text", text="20 ג׳ חלבון", citations=[cite, cite]),
        NS(type="text", text=" לגביע.", citations=None),
    ]
    assert agent.reply_text(content) == "ביוגורט יש 20 ג׳ חלבון לגביע.\n\nמקור: https://example.com/label"
    plain = [NS(type="thinking", thinking=""), NS(type="text", text="שורה 1", citations=None), NS(type="text", text="שורה 2", citations=None)]
    assert agent.reply_text(plain) == "שורה 1\nשורה 2"


def test_searches_count_in_the_cost():
    from types import SimpleNamespace as NS
    from coach import agent
    base = dict(input_tokens=1000, output_tokens=100, cache_read_input_tokens=0, cache_creation_input_tokens=0, cache_creation=None)
    u0 = NS(**base)
    u2 = NS(**base, server_tool_use=NS(web_search_requests=2, web_fetch_requests=1))
    assert round(agent.usage_cost("claude-opus-5-5", u2) - agent.usage_cost("claude-opus-5-5", u0), 4) == 0.02


def _answers(store, steps):
    """Runs one message against scripted model steps and returns the reply the user gets."""
    import asyncio
    from types import SimpleNamespace as NS
    from coach import agent
    usage = NS(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0, cache_creation=None, server_tool_use=None)
    left = list(steps)

    async def create(**kw):
        blocks = left.pop(0)
        return NS(stop_reason="tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn", content=blocks, usage=usage)
    c = agent.Coach.__new__(agent.Coach)
    c.store, c.cal, c.system, c.client = store, None, [], NS(beta=NS(messages=NS(create=create)))
    return asyncio.run(c.respond(1, "כואב לי", "כואב לי"))


def test_advice_written_next_to_a_tool_call_reaches_the_user(store):
    from types import SimpleNamespace as NS
    from coach import domain
    note = NS(type="tool_use", id="1", name="add_note", input={"date": domain.today().isoformat(), "text": "כאב בכתף", "target": "day"})
    text = lambda t: NS(type="text", text=t, citations=None)
    stop = "תפסיקי את לחיצת החזה עכשיו. כאב חד בכתף לא ממשיכים דרכו. " + "אם הכאב נמשך יותר מכמה ימים או מופיע במנוחה, לכי לרופא או לפיזיותרפיסט. " * 2
    assert _answers(store, [[text(stop), note], [text("רשמתי בהערות.")]]) == stop.strip() + "\n\nרשמתי בהערות."
    assert _answers(store, [[text("רגע, רושם."), note], [text("רשמתי.")]]) == "רשמתי."  # a preamble stays out


def test_markdown_never_reaches_telegram(store):
    from types import SimpleNamespace as NS
    assert _answers(store, [[NS(type="text", text="## היום\n**בוקר** 5*2 = 10\n#1 בתוכנית", citations=None)]]) == "היום\nבוקר 5*2 = 10\n#1 בתוכנית"


def test_the_cheap_model_thinks_more(monkeypatch):
    from coach import agent
    monkeypatch.delenv("COACH_EFFORT", raising=False)
    assert agent.effort("claude-haiku-5-5") == "high" and agent.effort("claude-opus-5-5") == "medium"
    monkeypatch.setenv("COACH_EFFORT", "low")
    assert agent.effort("claude-haiku-5-5") == "low"


def test_a_meal_whose_time_passed_is_asked_about(store):
    import datetime as dt
    from coach import agent, domain
    day = store.day(domain.today().isoformat())
    day["plan"] = [{"t": "12:45", "n": "ארוחת צהריים", "d": "עוף", "kind": "meal", "p": 40, "f": 10, "c": 50},
                   {"t": "16:00", "n": "ביניים", "d": "תפוח", "kind": "meal", "p": 2, "f": 1, "c": 30}]
    store.save_day(day)
    now = dt.datetime.combine(domain.today(), dt.time(13, 30), tzinfo=domain.TZ)
    assert "time passed: 12:45 ארוחת צהריים." in agent.context_message(store, now)
    day["items"] = [{"n": "ארוחת צהריים", "p": 40, "f": 10, "c": 50}]
    store.save_day(day)
    text = agent.context_message(store, now)
    assert "time passed" not in text and "Logged items: ארוחת צהריים." in text


def test_no_code_sandbox_next_to_the_web_tools():
    from coach import agent
    assert all(t["allowed_callers"] == ["direct"] for t in agent.WEB_TOOLS)
