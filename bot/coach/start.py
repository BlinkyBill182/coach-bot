"""The container's entry point: the setup page while something is missing, then the bot."""
from __future__ import annotations

import asyncio
import os
import pwd
import sys

from . import logs, settings, setup


def leave_root(disk: str) -> None:
    """Railway mounts the disk for root only, so there the container starts as root (bot/deploy/railway.md). Hand the disk to the
    bot's own user and go on as that user."""
    user = pwd.getpwnam("coach")
    os.chown(disk, user.pw_uid, user.pw_gid)
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    os.environ["HOME"] = user.pw_dir


def check_disk(disk: str) -> None:
    """Before anyone pastes a key: without a lasting disk the setup fails at its last step, or everything is gone after an update."""
    if os.environ.get("RAILWAY_PROJECT_ID") and os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") != disk:
        raise SystemExit(f"No volume is attached at {disk}. Add one to this service in Railway and deploy again.")
    if not os.access(disk, os.W_OK):
        raise SystemExit(f"{disk} is not writable. On Railway set the variable RAILWAY_RUN_UID=0 and deploy again.")


def main() -> None:
    logs.start()
    disk = os.path.dirname(settings.PATH)
    if os.getuid() == 0:
        leave_root(disk)
    settings.load()
    if settings.fresh():
        check_disk(disk)
        asyncio.run(setup.run(os.environ.get("WEB_HOST", "127.0.0.1"), int(os.environ.get("PORT", "8080"))))
        settings.load()
    os.execv(sys.executable, [sys.executable, "-m", "coach.bot"])  # a fresh process, with the saved values in its environment


if __name__ == "__main__":
    main()
