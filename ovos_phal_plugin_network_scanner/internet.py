"""Is the internet there - and when it isn't, is it the router or the provider?

The check opens a TCP connection to a couple of well-known addresses and
closes it again at once: nothing is sent, nothing is asked, no name is looked
up. When none answers, the router is asked too (a ping): if it answers, the
house's network is fine and the trouble is out at the provider; if it
doesn't, it is the router or the wifi.

Two misses in a row before "lost", so one slow moment isn't news.
"""
from __future__ import annotations

import socket
from typing import Optional

DEFAULT_HOSTS = ["1.1.1.1:443", "9.9.9.9:443"]
LOST = "lost"
BACK = "back"
ROUTER = "router"
PROVIDER = "provider"


def _host_port(text: str) -> tuple[str, int]:
    text = text.strip()
    if text.count(":") == 1:
        host, port = text.rsplit(":", 1)
        return host, int(port)
    return text, 443


def reachable(hosts: list[str], timeout: float = 3) -> bool:
    for h in hosts:
        try:
            host, port = _host_port(h)
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except (OSError, ValueError):
            continue
    return False


class Internet:
    """The state of the connection, fed one check at a time."""

    MISSES = 2

    def __init__(self):
        self.online: Optional[bool] = None
        self.cause: Optional[str] = None
        self.since: Optional[float] = None
        self.misses = 0
        self.down_for = 0.0       # how long it was gone, at the last BACK

    def update(self, ok: bool, router_ok: bool, now: float) -> Optional[str]:
        """Returns LOST, BACK or None."""
        if ok:
            self.misses = 0
            was, down_since = self.online, self.since
            if was is not True:
                self.online, self.cause, self.since = True, None, now
                self.down_for = now - down_since if was is False and down_since else 0
                return BACK if was is False else None
            return None
        self.misses += 1
        cause = PROVIDER if router_ok else ROUTER
        if self.online is False:
            self.cause = cause          # it can move from the router to the provider
            return None
        if self.misses >= self.MISSES or self.online is None:
            first = self.online is None
            self.online, self.cause, self.since = False, cause, now
            return None if first else LOST
        return None

    def state(self) -> dict:
        return {"online": self.online, "cause": self.cause, "since": self.since}
