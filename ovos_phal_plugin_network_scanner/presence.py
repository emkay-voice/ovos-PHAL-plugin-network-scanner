"""Who is home: the devices the user follows, seen on the network or not.

A phone asleep in a pocket drops off the wifi for minutes at a time, so
"gone" only counts once a device has not been seen for ``away_after``
seconds; "came home" counts the moment it is seen again.

Nothing is announced about a device until its state is known: right after a
start a device is "unknown" until it is seen (home) or has been missing for
``away_after`` (away) - so a restart never says "Mum came home".

The trackers are plain objects with the clock passed in, so they are tested
without waiting.
"""
from __future__ import annotations

from typing import Optional

ARRIVED = "arrived"
LEFT = "left"


class Presence:
    def __init__(self, away_after: float, started: float):
        self.away_after = away_after
        self.started = started
        self.home: dict[str, Optional[bool]] = {}
        self.last_seen: dict[str, float] = {}
        self.since: dict[str, float] = {}
        self.watched_from: dict[str, float] = {}

    def watch(self, device_id: str, now: float):
        """A device followed from now on (added in the panel while running)."""
        self.forget(device_id)
        self.watched_from[device_id] = now

    def forget(self, device_id: str):
        for d in (self.home, self.last_seen, self.since, self.watched_from):
            d.pop(device_id, None)

    def update(self, device_id: str, seen: bool, now: float) -> Optional[str]:
        """Feeds one look at a device; returns ARRIVED, LEFT or None."""
        was = self.home.get(device_id)
        if seen:
            self.last_seen[device_id] = now
            if was is not True:
                self.home[device_id] = True
                self.since[device_id] = now
                return ARRIVED if was is False else None
            return None
        missing_since = self.last_seen.get(device_id, self.watched_from.get(device_id, self.started))
        if was is not False and now - missing_since >= self.away_after:
            self.home[device_id] = False
            self.since[device_id] = missing_since
            return LEFT if was is True else None
        return None

    def state(self, device_id: str) -> str:
        """"home", "away" or "unknown"."""
        h = self.home.get(device_id)
        return "unknown" if h is None else ("home" if h else "away")
