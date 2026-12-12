"""The container's entry point: the setup page while something is missing, then the bot."""
from __future__ import annotations

import asyncio
import os
import sys

from . import logs, settings, setup


def main() -> None:
    logs.start()
    settings.load()
    if settings.fresh():
        asyncio.run(setup.run(os.environ.get("WEB_HOST", "127.0.0.1"), int(os.environ.get("PORT", "8080"))))
        settings.load()
        os.environ["FIRST_RUN"] = "1"
    os.execv(sys.executable, [sys.executable, "-m", "coach.bot"])  # a fresh process, with the saved values in its environment


if __name__ == "__main__":
    main()
