"""This server's own address. A VPS has an IP, and the IP points back to a name (srv123456.hstgr.cloud), so nobody has to type
an address during setup. The IP comes from outside: inside a container the server sees only private addresses."""
from __future__ import annotations

import asyncio
import ipaddress
import os
import re
import socket
from urllib.parse import urlsplit

import aiohttp

WHATS_MY_IP = ("https://checkip.amazonaws.com", "https://www.cloudflare.com/cdn-cgi/trace")
_name = ""  # found once; a server's address doesn't change while it runs


def is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


async def public_ip() -> str:
    for url in WHATS_MY_IP:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as http, http.get(url) as r:
                text = await r.text()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            continue
        for ip in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
            if is_ip(ip) and ipaddress.ip_address(ip).is_global:
                return ip
    return ""


async def own_name() -> str:
    """The server's name on the internet, or "" when its IP has none."""
    global _name
    if not _name and (ip := await public_ip()):
        try:
            name = (await asyncio.to_thread(socket.gethostbyaddr, ip))[0].lower().rstrip(".")
        except OSError:
            return ""
        if "." in name and not is_ip(name):
            _name = name
    return _name


async def is_own(domain: str) -> bool:
    """May a certificate be issued for this name? Only for the server's own. Otherwise anyone could aim names at the server and
    burn its certificate quota."""
    domain = domain.lower().rstrip(".")
    ours = urlsplit(os.environ.get("WEB_URL", "")).hostname or await own_name()
    return bool(domain) and domain == ours
