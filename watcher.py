"""Status fetching and alert decisions. No UI code here, so it is easy to test.

Data by Horde Open (https://hordeopen.com), whose /api/status is offered for use
in apps with credit.
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

STATUS_URL = "https://hordeopen.com/api/status"
USER_AGENT = "horde-watch-tray/2.0"

OPEN, MAYBE, LOCKED = "open", "maybe", "locked"


@dataclass
class Status:
    key: str
    name: str
    state: str  # "open" | "maybe" | "locked"
    chance: int | None  # site's 0-100 estimate that it opens
    last_open: datetime | None
    horde_pct: float | None  # combined Horde share estimate
    early: bool = False  # True when "open" comes from a fresh player report, before the site confirms


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def fresh_open_report(payload: dict, r: dict, fresh_seconds: float) -> bool:
    """True when the newest accepted player report says "open" and is only seconds old.

    The site waits for several reports before it calls a ruleset open, which costs a
    minute or two of a window that lasts about three. The first report is the earliest
    signal that exists. Ages are measured against the site's own clock (generatedAt),
    so a wrong PC clock doesn't matter.
    """
    accepted = [x for x in (r.get("recent") or []) if x.get("ok") and _parse_time(x.get("at"))]
    if not accepted:
        return False
    newest = max(accepted, key=lambda x: _parse_time(x["at"]))
    if newest.get("result") != OPEN:
        return False  # someone has reported "locked" since
    now = _parse_time(payload.get("generatedAt")) or datetime.now(timezone.utc)
    age = (now - _parse_time(newest["at"])).total_seconds()
    return -30 <= age <= fresh_seconds


def parse_status(payload: dict, ruleset: str, early_alert: bool = True, fresh_seconds: float = 180.0) -> Status:
    rulesets = payload.get("rulesets") or {}
    if ruleset not in rulesets:
        raise KeyError(f"ruleset {ruleset!r} not in API response (have: {', '.join(rulesets) or 'none'})")
    r = rulesets[ruleset]
    chance = r.get("chance") or {}
    state = r.get("state", LOCKED)
    early = False
    if early_alert and state != OPEN and fresh_open_report(payload, r, fresh_seconds):
        state, early = OPEN, True
    return Status(
        key=ruleset,
        name=r.get("name", ruleset),
        state=state,
        chance=chance.get("score"),
        last_open=_parse_time(r.get("lastOpen")),
        horde_pct=chance.get("index"),
        early=early,
    )


def fetch_status(ruleset: str, early_alert: bool = True) -> Status:
    req = urllib.request.Request(STATUS_URL, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return parse_status(json.load(resp), ruleset, early_alert=early_alert)


class AlertPolicy:
    """Turns a stream of states into at most one alert per real change.

    The site's status flaps between "locked" and "maybe" every few minutes, so
    "maybe" alerts are rate limited. A confirmed "open" always alerts.
    """

    def __init__(self, alert_on_maybe: bool = True, maybe_cooldown: float = 600.0, open_cooldown: float = 300.0):
        self.open_cooldown = open_cooldown  # one "open" alert per window, even if reports flip-flop
        self._last_open_alert: float | None = None
        self.alert_on_maybe = alert_on_maybe
        self.maybe_cooldown = maybe_cooldown
        self.prev: str | None = None
        self._last_maybe_alert: float | None = None

    def update(self, state: str, now: float) -> str | None:
        """Returns "open", "maybe", "locked" (re-locked after open) or None."""
        prev, self.prev = self.prev, state
        if state == prev:
            return None
        if state == OPEN:
            if self._last_open_alert is not None and now - self._last_open_alert < self.open_cooldown:
                return None
            self._last_open_alert = now
            return OPEN
        if state == MAYBE:
            if not self.alert_on_maybe or prev == OPEN:
                return None
            if self._last_maybe_alert is not None and now - self._last_maybe_alert < self.maybe_cooldown:
                return None
            self._last_maybe_alert = now
            return MAYBE
        if state == LOCKED and prev == OPEN:
            return LOCKED
        return None


def _ago(when: datetime | None) -> str:
    if when is None:
        return "unknown"
    secs = int((datetime.now(timezone.utc) - when).total_seconds())
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{secs // 60} min ago"
    if secs < 86400:
        return f"{secs // 3600} h {secs % 3600 // 60} min ago"
    return f"{secs // 86400} d ago"


def describe(status: Status) -> str:
    label = {OPEN: "OPEN", MAYBE: "maybe open", LOCKED: "locked"}.get(status.state, status.state)
    lines = [f"**Horde on {status.name}: {label}**"]
    if status.chance is not None:
        lines.append(f"Chance it opens: {status.chance}%")
    if status.horde_pct is not None:
        lines.append(f"Estimated Horde share: {status.horde_pct}% (Blizzard aims for 50%)")
    lines.append(f"Last seen open: {_ago(status.last_open)}")
    lines.append("Data: <https://hordeopen.com>")
    return "\n".join(lines)


def alert_text(kind: str, status: Status) -> str:
    if kind == OPEN:
        head = f"🟢 **Horde is OPEN on {status.name}!** Create your character now, windows can be short."
    elif kind == MAYBE:
        head = f"🟡 **Horde might be open on {status.name}.** Unconfirmed report, worth a try right now."
    else:
        head = f"🔴 Horde on {status.name} is locked again."
    return head + "\n" + describe(status).split("\n", 1)[1]
