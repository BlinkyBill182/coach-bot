"""What the browser setup saves: the two keys, the owner and the address, in one file on the server's data volume.

The environment wins, so an install with an .env file keeps working and never sees the setup page."""
from __future__ import annotations

import json
import os

PATH = os.environ.get("SETTINGS_PATH", "/data/settings.json")


def read() -> dict:
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def load() -> None:
    domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN")  # the address Railway gives; after a change there, the new one
    if domain and not os.environ.get("WEB_URL"):
        os.environ["WEB_URL"] = f"https://{domain}/"
    for k, v in read().items():
        if v and not os.environ.get(k):
            os.environ[k] = str(v)


def fresh() -> bool:
    """No bot yet. An install by hand (bot/SETUP.md) sets the token first and the owner later, so only the token counts."""
    return not os.environ.get("TELEGRAM_TOKEN")


def save(values: dict) -> None:
    """Readable by the bot's user only, and replaced in one step, so a power cut never leaves half a file."""
    tmp = PATH + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({**read(), **values}, f)
    os.replace(tmp, PATH)
