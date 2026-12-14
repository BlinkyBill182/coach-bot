"""The coaching references (exercises.md, nutrition.md), read one chapter at a time.

Together they are 17k tokens, 40% of everything sent with each message, and most messages ("drank two glasses")
need none of it. The model opens a chapter with read_reference; log_exercise adds the cues for an exercise's first set.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache

FILES = ("exercises.md", "nutrition.md")
ALWAYS = "Daily rules for the bot"  # short, and every food answer follows them: stays in the instructions


def skill_path() -> str:
    return os.environ.get("SKILL_PATH", os.path.join(os.path.dirname(__file__), "..", "..", ".claude", "skills", "muscle-coach", "SKILL.md"))


@lru_cache(maxsize=4)
def _chapters(folder: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for f in FILES:
        try:
            with open(os.path.join(folder, f), encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            continue
        for part in re.split(r"(?m)^(?=#{2,3} )", text)[1:]:
            title, _, body = part.partition("\n")
            if title.strip() != "## Exercises":  # that one only introduces the entries under it
                out[title.lstrip("# ").strip()] = body.strip()
    return out


def chapters() -> dict[str, str]:
    return _chapters(os.path.dirname(skill_path()))


def topics() -> list[str]:
    return [t for t in chapters() if t != ALWAYS]


def read(topic: str) -> str:
    c = chapters()
    if topic not in c:
        raise ValueError(f"no chapter {topic!r}; chapters: {topics()}")
    return c[topic]


def cues(exercise: str) -> str:
    """Setup, cues and mistakes of one exercise, by its Hebrew library name. Empty when the reference has no entry."""
    name = exercise.strip()
    for title, body in chapters().items():
        entry = title.split(" (")[0].strip()
        if name == entry or name.startswith(entry + " מעל"):  # the overhead version shares its entry
            part = re.search(r"- \*\*(?:Cues|Pushdown setup):\*\*.*?(?=\n- \*\*Alternatives|\Z)", body, re.S)
            return part.group(0).replace("**", "").strip() if part else ""
    return ""
