import asyncio
import json
import os
import stat

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from coach import host, settings, setup
from tests.fake_services import BUSY, GOOD, KEY, POOR, STATE, make_app

H = {"X-Setup": "1"}


@pytest.fixture
def flow(tmp_path, monkeypatch):
    """Runs a scenario against the real setup app, with Telegram and Claude faked."""
    monkeypatch.setattr(settings, "PATH", str(tmp_path / "settings.json"))

    def run(scenario):
        async def go():
            fake = TestServer(make_app())
            await fake.start_server()
            monkeypatch.setattr(setup, "TELEGRAM", str(fake.make_url("")).rstrip("/"))
            monkeypatch.setattr(setup, "CLAUDE", str(fake.make_url("")).rstrip("/"))
            s = setup.Setup()
            async with aiohttp.ClientSession() as s.http, TestClient(TestServer(setup.make_app(s))) as c:
                try:
                    await scenario(s, c, fake.app[STATE])
                finally:
                    if s.wait:
                        s.wait.cancel()
            await fake.close()
        asyncio.run(go())
    return run


async def send(c, what, value, **kw):
    r = await c.post(f"/setup/{what}", json={"value": value}, headers=H, **kw)
    return r.status, await r.json()


def test_the_whole_install(flow):
    async def scenario(s, c, fake):
        assert (await (await c.get("/setup/state")).json())["step"] == "token"
        status, st = await send(c, "token", f"Done! Congratulations on your new bot.\nUse this token:\n{GOOD}\nKeep it secure")
        assert (status, st["step"], st["bot"]) == (200, "key", "המאמן של דנה")
        status, st = await send(c, "key", f" {KEY}\n")
        assert (status, st["step"]) == (200, "start") and s.code in st["link"]
        fake["press"]("/start")  # a stranger who found the bot, without the code
        fake["press"]("/start wrong", user=7)
        fake["press"](f"/start {s.code}", user=8, kind="group")
        await asyncio.sleep(.4)
        assert not s.owner
        fake["press"](f"/start {s.code}", user=42)
        await asyncio.sleep(.4)
        assert s.owner == 42
        s.finish()
        assert s.done.is_set()
        assert settings.read() == {"TELEGRAM_TOKEN": GOOD, "ANTHROPIC_API_KEY": KEY, "OWNER_ID": 42, "WEB_URL": ""}
        assert stat.S_IMODE(os.stat(settings.PATH).st_mode) == 0o600
        assert (await (await c.get("/setup/state")).json())["step"] == "done"
    flow(scenario)


@pytest.mark.parametrize("what,value,word", [
    ("token", "hello", "לא נראה"), ("token", "", "לא נראה"), ("token", GOOD.replace("A", "C"), "לא מכיר"),
    ("key", "my password", "sk-ant"), ("key", "sk-ant-" + "x" * 30, "לא תקין"), ("key", POOR, "אין כסף")])
def test_a_wrong_value_says_what_to_do(flow, what, value, word):
    async def scenario(s, c, fake):
        status, st = await send(c, what, value)
        assert status == 400 and word in st["error"]
        assert not s.token and not s.key and not s.browser
    flow(scenario)


def test_another_browser_is_kept_out_but_the_token_moves_the_setup(flow):
    async def scenario(s, c, fake):
        await send(c, "token", GOOD)
        async with TestClient(TestServer(setup.make_app(s))) as other:
            assert (await (await other.get("/setup/state")).json()) == {"step": "elsewhere"}
            assert (await send(other, "key", KEY))[0] == 403
            assert (await send(other, "token", BUSY))[0] == 403
            assert (await send(other, "token", GOOD))[0] == 200  # the owner moved from the computer to the phone
            assert (await send(other, "key", KEY))[0] == 200
        assert (await (await c.get("/setup/state")).json()) == {"step": "elsewhere"}
    flow(scenario)


def test_another_site_cannot_post_here(flow):
    async def scenario(s, c, fake):
        assert (await c.post("/setup/token", json={"value": GOOD})).status == 403
    flow(scenario)


def test_secrets_stay_out_of_answers_and_logs(flow, caplog):
    caplog.set_level("DEBUG")

    async def scenario(s, c, fake):
        _, a = await send(c, "token", GOOD)
        _, b = await send(c, "key", KEY)
        text = json.dumps([a, b]) + await (await c.get("/setup/state")).text()
        assert GOOD not in text and KEY not in text
    flow(scenario)
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("coach"))  # the fake Telegram logs its own addresses
    assert GOOD not in ours and KEY not in ours


def test_an_env_file_still_wins_and_an_install_by_hand_never_sees_the_page(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "PATH", str(tmp_path / "s.json"))
    for k in ("TELEGRAM_TOKEN", "ANTHROPIC_API_KEY", "OWNER_ID"):
        monkeypatch.setenv(k, "")  # an empty line in .env counts as missing
    assert settings.fresh()
    settings.save({"TELEGRAM_TOKEN": "saved", "ANTHROPIC_API_KEY": "saved", "OWNER_ID": 5})
    settings.load()
    assert not settings.fresh() and os.environ["OWNER_ID"] == "5"
    monkeypatch.setenv("TELEGRAM_TOKEN", "from env")
    monkeypatch.setenv("OWNER_ID", "")  # SETUP.md: the first run has no owner, the bot answers with the number
    assert not settings.fresh()
    settings.load()
    assert os.environ["TELEGRAM_TOKEN"] == "from env"


@pytest.fixture
def server_name(monkeypatch):
    monkeypatch.delenv("WEB_URL", raising=False)
    monkeypatch.setattr(host, "_name", "")

    async def ip():
        return "203.0.113.9"
    monkeypatch.setattr(host, "public_ip", ip)
    monkeypatch.setattr(host.socket, "gethostbyaddr", lambda ip: ("srv1.hstgr.cloud", [], [ip]))


def test_certificates_only_for_the_servers_own_name(server_name, monkeypatch):
    ok = lambda d: asyncio.run(host.is_own(d))
    assert ok("srv1.hstgr.cloud") and ok("SRV1.hstgr.cloud.")
    assert not ok("dns.google") and not ok("evil.example") and not ok("203.0.113.9") and not ok("")
    monkeypatch.setenv("WEB_URL", "https://coach.example/")  # after the setup: that address and nothing else
    assert ok("coach.example") and not ok("srv1.hstgr.cloud")


def test_keys_never_travel_in_the_open(flow, server_name, monkeypatch):
    async def scenario(s, c, fake):
        plain = {"X-Forwarded-Proto": "http"}
        r = await c.get("/", headers=plain, allow_redirects=False)
        assert (r.status, r.headers["Location"]) == (302, "https://srv1.hstgr.cloud/")
        assert (await c.post("/setup/token", json={"value": GOOD}, headers={**H, **plain})).status == 403
        assert not s.token

        async def none():
            return ""
        monkeypatch.setattr(host, "own_name", none)
        r = await c.get("/", headers=plain, allow_redirects=False)
        assert r.status == 503 and "כתובת מאובטחת" in await r.text()
    flow(scenario)


def test_after_a_long_silence_a_stranger_can_only_start_over(flow):
    """Found by a reviewer: after 30 minutes anyone got the Start link and became the owner, on the first person's key."""
    async def scenario(s, c, fake):
        await send(c, "token", GOOD)
        await send(c, "key", KEY)
        code, s.seen = s.code, s.seen - setup.IDLE - 1
        async with TestClient(TestServer(setup.make_app(s))) as other:
            assert (await (await other.get("/setup/state")).json()) == {"step": "elsewhere"}
            assert (await send(other, "key", KEY))[0] == 403
            status, st = await send(other, "token", BUSY)
            assert status == 200 and st["step"] == "key" and not s.key and s.code != code and not s.owner
    flow(scenario)


def test_the_first_browser_stays_in_charge_while_it_is_open(flow):
    async def scenario(s, c, fake):
        await send(c, "token", GOOD)
        s.seen -= setup.IDLE + 1
        await c.get("/setup/state")  # the page asks every second and a half
        async with TestClient(TestServer(setup.make_app(s))) as other:
            assert (await send(other, "token", BUSY))[0] == 403
    flow(scenario)


def test_a_wrong_token_from_a_second_tab_does_not_stop_the_wait(flow):
    async def scenario(s, c, fake):
        await send(c, "token", GOOD)
        await send(c, "key", KEY)
        assert (await send(c, "token", "nonsense"))[0] == 400
        fake["press"](f"/start {s.code}", user=42)
        await asyncio.sleep(.4)
        assert s.owner == 42
    flow(scenario)


def test_a_bot_that_also_runs_elsewhere_is_reported(flow, monkeypatch):
    async def scenario(s, c, fake):
        await send(c, "token", BUSY)
        await asyncio.sleep(2.6)
        assert (await (await c.get("/setup/state")).json())["busy"] is True
    flow(scenario)


def test_start_without_the_link_is_sent_back_to_the_page(flow):
    async def scenario(s, c, fake):
        await send(c, "token", GOOD)
        fake["press"]("/start", user=9)
        fake["press"]("/start", user=9)
        await asyncio.sleep(.4)
        said = [b for m, b in fake["sent"] if m == "sendMessage"]
        assert len(said) == 1 and said[0]["chat_id"] == 9 and not s.owner
    flow(scenario)


def test_a_paste_that_lost_its_line_breaks(flow):
    """A one-line field glues BotFather's next sentence to the token (found in the browser, 13.12.2026)."""
    async def scenario(s, c, fake):
        status, st = await send(c, "token", f"Use this token to access the HTTP API:{GOOD}Keep your token secure")
        assert status == 200 and s.token == GOOD
    flow(scenario)


def test_no_key_ever_reaches_the_log():
    """The Telegram library logs its own traceback with the whole token in it (seen in the container, 13.12.2026)."""
    import logging

    from coach.logs import Redact
    try:
        raise ValueError(f"The token `{GOOD}` was rejected by the server.")
    except ValueError:
        import sys
        rec = logging.LogRecord("telegram.ext", logging.ERROR, "", 0, "url /bot%s/getMe key %s", (GOOD, KEY), sys.exc_info())
    text = Redact("%(message)s").format(rec)
    assert GOOD not in text and KEY not in text and text.count("<secret>") == 3 and "rejected by the server" in text


def test_the_pictures_of_the_steps_are_served(flow):
    async def scenario(s, c, fake):
        page = await (await c.get("/")).text()
        for name in ("new.jpg", "copy.jpg"):
            assert f"/setup/img/{name}" in page
            r = await c.get(f"/setup/img/{name}")
            assert r.status == 200 and r.content_type == "image/jpeg"
        assert (await c.get("/setup/img/../../coach/setup.py")).content_type == "text/html"  # nothing else from the disk
    flow(scenario)
