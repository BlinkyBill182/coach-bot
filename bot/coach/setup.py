"""First run: the whole install in a browser page. Paste the bot's token, paste the Claude key, press Start in Telegram.

It runs only while the server has no bot token (settings.fresh), and closes for good once the owner is known. Every value is checked
against the real service before the next step. Nothing is written to the log or sent back to the page."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import secrets
import time

import aiohttp
from aiohttp import web

from . import domain, host, settings

log = logging.getLogger(__name__)
PAGE = os.path.join(os.path.dirname(__file__), "..", "web", "setup.html")
TELEGRAM = os.environ.get("TELEGRAM_API", "https://api.telegram.org")
CLAUDE = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
TOKEN_RE = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")  # BotFather's app copies the token alone; its older chat sends a whole message
KEY_RE = re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}")
IDLE = 30 * 60  # after this long with no sign of life, another browser may start over (it never sees what the first one entered)


NO_NAME = ("<!doctype html><html lang=he dir=rtl><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
           "<body style='font:18px/1.6 system-ui;max-width:32rem;margin:2rem auto;padding:0 1rem'><h1>אין לשרת כתובת מאובטחת</h1>"
           "<p>בלי כתובת מאובטחת לא ממשיכים, כי המפתחות שלכם היו עוברים גלויים. בדף השרת בהוסטינגר מעתיקים את שם השרת "
           "(<bdi dir=ltr>srv…hstgr.cloud</bdi>), ופותחים אותו עם <bdi dir=ltr>https://</bdi> לפניו. עדיין לא נפתח? מחכים דקה ומנסים שוב.</p>")


class Problem(Exception):
    """Something the person can fix. The text is shown on the page."""


class Setup:
    def __init__(self) -> None:
        self.token = self.key = self.name = self.username = ""
        self.owner = 0
        self.code = secrets.token_urlsafe(12)
        self.browser = ""  # the cookie of the browser doing the setup, once a token passed
        self.seen = 0.0
        self.url = ""
        self.busy = False  # the same bot also runs somewhere else
        self.done = asyncio.Event()
        self.wait: asyncio.Task | None = None
        self.http: aiohttp.ClientSession | None = None

    # ---------- the services ----------
    async def telegram(self, method: str, token: str = "", **params) -> dict:
        try:
            async with self.http.post(f"{TELEGRAM}/bot{token or self.token}/{method}", json=params,
                                      timeout=aiohttp.ClientTimeout(total=40)) as r:
                return await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            raise Problem("טלגרם לא ענה. נסו שוב בעוד רגע.") from None

    async def check_token(self, text: str) -> None:
        m = TOKEN_RE.search(text or "")
        if not m:
            raise Problem("זה לא נראה כמו מפתח של בוט. חוזרים ל־BotFather, לוחצים Copy ומדביקים שוב.")
        token = m[0]
        me = await self.telegram("getMe", token)
        if not me.get("ok") and len(token.split(":")[1]) > 35:  # the paste lost its line breaks and the next word stuck to the token
            token = token.split(":")[0] + ":" + token.split(":")[1][:35]
            me = await self.telegram("getMe", token)
        if not me.get("ok"):
            raise Problem("טלגרם לא מכיר את המפתח הזה. חוזרים ל־BotFather, לוחצים Copy ומדביקים שוב.")
        await self.telegram("deleteWebhook", token)
        if token != self.token:  # another bot means starting over: nothing of the one before may serve it
            self.key, self.owner, self.code = "", 0, secrets.token_urlsafe(12)
        self.token, self.name, self.username = token, me["result"].get("first_name", ""), me["result"].get("username", "")
        self.listen()

    async def check_key(self, text: str) -> None:
        m = KEY_RE.search(text or "")
        if not m:
            raise Problem("זה לא נראה כמו מפתח של Claude. הוא מתחיל ב־sk-ant.")
        body = {"model": "claude-haiku-5-5", "max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]}
        try:
            async with self.http.post(f"{CLAUDE}/v1/messages", json=body, timeout=aiohttp.ClientTimeout(total=40),
                                      headers={"x-api-key": m[0], "anthropic-version": "2023-06-01"}) as r:
                status, data = r.status, await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            raise Problem("השירות של Claude לא ענה. נסו שוב בעוד רגע.") from None
        message = str((data.get("error") or {}).get("message", "")).lower()
        if status == 401:
            raise Problem("המפתח לא תקין. העתיקו אותו שוב, או צרו מפתח חדש.")
        if "credit" in message or "billing" in message:
            raise Problem("המפתח תקין, אבל אין כסף בחשבון. הוסיפו אמצעי תשלום וקנו קרדיט, ואז לחצו שוב.")
        if status == 403:
            raise Problem("למפתח אין הרשאה. צרו מפתח רגיל, בלי הגבלות.")
        if status != 200:
            log.warning("claude key check: HTTP %s", status)
            raise Problem("השירות של Claude עמוס כרגע. נסו שוב בעוד דקה.")
        self.key = m[0]

    # ---------- who is the owner ----------
    def listen(self) -> None:
        if self.wait:
            self.wait.cancel()
        self.busy = False
        self.wait = asyncio.create_task(self.find_owner())

    async def find_owner(self) -> None:
        """The owner is whoever presses Start through this page's own link: the code in it is known to this browser only."""
        offset, conflicts, told = 0, 0, set()
        while not self.owner:
            try:
                got = await self.telegram("getUpdates", offset=offset, timeout=20, allowed_updates=["message"])
            except Problem:
                await asyncio.sleep(3)
                continue
            conflicts = conflicts + 1 if got.get("error_code") == 409 else 0
            self.busy = conflicts >= 3  # once can be our own last call still closing
            if not got.get("ok"):
                await asyncio.sleep(1 if conflicts else 3)
            for u in got.get("result") or []:
                offset = u["update_id"] + 1
                msg = u.get("message") or {}
                chat, words = msg.get("chat") or {}, str(msg.get("text") or "").split()
                if chat.get("type") == "private" and len(words) == 2 and words[0] == "/start" and secrets.compare_digest(
                        words[1].encode(), self.code.encode()):
                    self.owner = int(msg["from"]["id"])
                    await self.telegram("getUpdates", offset=offset, timeout=0)  # mark it read, or the bot answers it again
                    await self.telegram("sendMessage", chat_id=self.owner, text="מחובר ✓ עוד רגע אני מתחיל.")
                    break
                if chat.get("type") == "private" and words[:1] == ["/start"] and chat.get("id") not in told and len(told) < 20:
                    told.add(chat.get("id"))
                    with contextlib.suppress(Problem):  # an answer that failed must not end the wait for the owner
                        await self.telegram("sendMessage", chat_id=chat["id"],
                                            text="ההתקנה עוד לא הסתיימה. חזרו לדף ההתקנה בדפדפן, ולחצו שם על \"לפתוח את הבוט שלי\".")

    def finish(self) -> None:
        if self.token and self.key and self.owner and not self.done.is_set():
            settings.save({"TELEGRAM_TOKEN": self.token, "ANTHROPIC_API_KEY": self.key, "OWNER_ID": self.owner, "WEB_URL": self.url,
                           "INSTALLED": domain.today().isoformat()})
            self.done.set()

    def state(self) -> dict:
        step = "token" if not self.token else "key" if not self.key else "start" if not self.owner else "done"
        link = f"https://t.me/{self.username}?start={self.code}" if step == "start" else f"https://t.me/{self.username}" if step == "done" else ""
        return {"step": step, "bot": self.name, "link": link, "busy": self.busy}


def make_app(s: Setup) -> web.Application:
    def mine(request: web.Request) -> bool:
        if not s.browser:
            return True
        if not secrets.compare_digest(request.cookies.get("setup", ""), s.browser):
            return False
        s.seen = time.monotonic()
        return True

    def private(request: web.Request) -> bool:
        """https through the proxy, or this computer itself. Keys never travel in the open."""
        proto = request.headers.get("X-Forwarded-Proto")
        return proto == "https" if proto else request.remote in ("127.0.0.1", "::1")

    async def page(request: web.Request) -> web.StreamResponse:
        if not private(request):
            if own := await host.own_name():
                raise web.HTTPFound(f"https://{own}/")
            return web.Response(text=NO_NAME, content_type="text/html", status=503)
        return web.FileResponse(PAGE, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"})

    async def state(request: web.Request) -> web.Response:
        if not mine(request):
            return web.json_response({"step": "elsewhere"})
        return web.json_response(s.state())

    async def submit(request: web.Request) -> web.Response:
        if request.headers.get("X-Setup") != "1" or not private(request):  # another site can't send this header, so it can't post here
            raise web.HTTPForbidden()
        what = request.match_info["what"]
        value = str((await request.json()).get("value", ""))[:5000]
        # another device may only start from the bot's token: right away with the same one, which proves it, or after a long silence
        owns = mine(request) or (what == "token" and (s.token in value or time.monotonic() - s.seen > IDLE))
        if not owns:
            return web.json_response({"error": "ההתקנה פתוחה בדפדפן אחר. המשיכו שם, או חכו חצי שעה."}, status=403)
        try:
            await (s.check_token if what == "token" else s.check_key)(value)
        except Problem as e:
            return web.json_response({"error": str(e)}, status=400)
        s.browser, s.seen = secrets.token_urlsafe(24), time.monotonic()
        if request.headers.get("X-Forwarded-Proto") == "https":
            s.url = f"https://{request.host}/"
        res = web.json_response(s.state())
        res.set_cookie("setup", s.browser, httponly=True, samesite="Strict", max_age=86400, secure=bool(s.url))
        return res

    async def tls(request: web.Request) -> web.Response:
        return web.Response(status=200 if await host.is_own(request.query.get("domain", "")) else 403)

    app = web.Application(client_max_size=20_000)
    app.router.add_get("/setup/state", state)
    app.router.add_post("/setup/{what:token|key}", submit)
    app.router.add_get("/_tls", tls)
    app.router.add_static("/setup/img", os.path.join(os.path.dirname(PAGE), "img"))
    app.router.add_get("/{rest:.*}", page)
    return app


async def run(listen: str, port: int) -> None:
    """Serves the page until everything is in place, then returns."""
    s = Setup()
    async with aiohttp.ClientSession() as s.http:
        runner = web.AppRunner(make_app(s), access_log=None)
        await runner.setup()
        await web.TCPSite(runner, listen, port).start()
        log.info("setup page is waiting on port %d", port)
        while not s.done.is_set():
            await asyncio.sleep(.5)
            s.finish()
        await asyncio.sleep(4)  # let the page show that it worked
        if s.wait:
            s.wait.cancel()
        await runner.cleanup()
    log.info("setup is done")
