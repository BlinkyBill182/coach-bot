"""Logging that can't leak a key: every line, tracebacks of other libraries included, goes through one filter on its way out."""
from __future__ import annotations

import logging
import re

SECRET = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}|sk-ant-[A-Za-z0-9_-]{8,}")


class Redact(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return SECRET.sub("<secret>", super().format(record))


def start() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(Redact("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)
