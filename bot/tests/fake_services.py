"""Telegram and Claude stand-ins for the setup page: python tests/fake_services.py 9100, then TELEGRAM_API and ANTHROPIC_BASE_URL point here."""
import asyncio
import sys

from aiohttp import web

STATE = web.AppKey("state", dict)
GOOD = "123456789:" + "A" * 35
BUSY = "987654321:" + "B" * 35
KEY, POOR = "sk-ant-" + "k" * 30, "sk-ant-" + "p" * 30


def make_app() -> web.Application:
    app = web.Application()
    st = app[STATE] = {"updates": [], "sent": [], "id": 0}

    def press(text: str, user: int = 42, kind: str = "private") -> None:
        st["id"] += 1
        st["updates"].append({"update_id": st["id"], "message": {"text": text, "from": {"id": user}, "chat": {"id": user, "type": kind}}})
    st["press"] = press

    async def telegram(r: web.Request) -> web.Response:
        token, method = r.match_info["token"], r.match_info["method"]
        body = await r.json() if r.can_read_body else {}
        if token not in (GOOD, BUSY):
            return web.json_response({"ok": False, "error_code": 401, "description": "Unauthorized"}, status=401)
        if method == "getMe":
            return web.json_response({"ok": True, "result": {"id": 1, "first_name": "המאמן של דנה", "username": "dana_coach_bot"}})
        if method == "getUpdates":
            if token == BUSY:
                return web.json_response({"ok": False, "error_code": 409, "description": "Conflict"}, status=409)
            st["updates"] = [u for u in st["updates"] if u["update_id"] >= body.get("offset", 0)]
            if not st["updates"] and body.get("timeout"):
                await asyncio.sleep(.1)
            return web.json_response({"ok": True, "result": st["updates"]})
        st["sent"].append((method, body))
        return web.json_response({"ok": True, "result": True})

    async def claude(r: web.Request) -> web.Response:
        key = r.headers.get("x-api-key")
        if key == KEY:
            return web.json_response({"type": "message", "content": []})
        if key == POOR:
            return web.json_response({"error": {"message": "Your credit balance is too low to access the Anthropic API."}}, status=400)
        return web.json_response({"error": {"message": "invalid x-api-key"}}, status=401)

    async def start(r: web.Request) -> web.Response:
        press("/start " + r.match_info["code"])
        return web.Response(text="ok")

    app.router.add_post("/bot{token}/{method}", telegram)
    app.router.add_post("/v1/messages", claude)
    app.router.add_get("/press/{code}", start)
    return app


if __name__ == "__main__":
    web.run_app(make_app(), host="127.0.0.1", port=int(sys.argv[1]), print=None)
