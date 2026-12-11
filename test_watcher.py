"""Run with: python test_watcher.py   (add --live to also hit the real API)"""

import sys

from watcher import AlertPolicy, alert_text, describe, fetch_status, parse_status


def run(states, **kw):
    policy = AlertPolicy(**kw)
    return [policy.update(s, now=i * 60.0) for i, s in enumerate(states)]


def test_policy():
    # startup while locked: silent
    assert run(["locked", "locked"]) == [None, None]
    # confirmed open always alerts, re-lock after open is reported once
    assert run(["locked", "open", "open", "locked"]) == [None, "open", None, "locked"]
    # maybe -> open: both alert; open -> maybe is not a new alert
    assert run(["locked", "maybe", "open", "maybe", "locked"]) == [None, "maybe", "open", None, None]
    # flapping maybe/locked every minute: one alert per 10 min cooldown
    flap = ["locked", "maybe"] * 8
    assert run(flap).count("maybe") == 2
    # open still alerts during the maybe cooldown
    assert run(["maybe", "locked", "open"]) == ["maybe", None, "open"]
    # maybe alerts can be turned off
    assert run(["locked", "maybe", "open"], alert_on_maybe=False) == [None, None, "open"]
    # already open at startup alerts
    assert run(["open"]) == ["open"]


def test_early():
    def payload(state, reports, now="2026-12-04T09:15:00Z"):
        return {"generatedAt": now, "rulesets": {"us-pvp": {"name": "US PvP", "state": state, "recent": reports}}}

    def rep(result, at, ok=True):
        return {"result": result, "at": at, "ok": ok}

    # first fresh report: treated as open before the site says so
    s = parse_status(payload("locked", [rep("open", "2026-12-04T09:14:53Z"), rep("locked", "2026-12-04T08:59:16Z")]), "us-pvp")
    assert (s.state, s.early) == ("open", True)
    # a newer "locked" report cancels it
    s = parse_status(payload("locked", [rep("locked", "2026-12-04T09:14:58Z"), rep("open", "2026-12-04T09:14:53Z")]), "us-pvp")
    assert (s.state, s.early) == ("locked", False)
    # rejected reports (ok: false) are ignored
    s = parse_status(payload("locked", [rep("open", "2026-12-04T09:14:53Z", ok=False)]), "us-pvp")
    assert s.state == "locked"
    # old reports don't count
    s = parse_status(payload("locked", [rep("open", "2026-12-04T09:05:00Z")]), "us-pvp")
    assert s.state == "locked"
    # can be switched off
    s = parse_status(payload("maybe", [rep("open", "2026-12-04T09:14:53Z")]), "us-pvp", early_alert=False)
    assert (s.state, s.early) == ("maybe", False)
    # site-confirmed open is not marked early
    s = parse_status(payload("open", [rep("open", "2026-12-04T09:14:53Z")]), "us-pvp")
    assert (s.state, s.early) == ("open", False)
    # reports flip-flopping inside one window: a single open alert
    assert run(["locked", "open", "locked", "open", "maybe", "open"], alert_on_maybe=False).count("open") == 1
    # a new window later alerts again
    assert run(["open"] + ["locked"] * 6 + ["open"], alert_on_maybe=False).count("open") == 2


def test_parse():
    payload = {"rulesets": {"us-pvp": {
        "name": "US PvP", "state": "open", "lastOpen": "2026-12-04T03:09:16.583Z",
        "chance": {"score": 34, "index": 52},
    }}}
    s = parse_status(payload, "us-pvp")
    assert (s.name, s.state, s.chance, s.horde_pct) == ("US PvP", "open", 34, 52)
    assert s.last_open is not None and s.last_open.year == 2026
    assert "OPEN" in alert_text("open", s) and "34%" in describe(s)
    try:
        parse_status(payload, "nope")
    except KeyError:
        pass
    else:
        raise AssertionError("missing ruleset should raise")


if __name__ == "__main__":
    test_policy()
    test_parse()
    test_early()
    print("policy and parsing tests passed")
    if "--live" in sys.argv:
        print(describe(fetch_status("us-pvp")))
