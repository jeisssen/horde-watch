"""Horde Watch: a Windows tray app that alerts you when Horde character creation opens.

Checks hordeopen.com every few seconds. When Horde opens it shows a Windows notification and
plays the Horde horn at the volume you pick in the tray menu. Optionally presses the game's
Finish button for you (see autoclick.py).

Run HordeWatch.exe, or `python horde_watch.py` from source.
"""

from __future__ import annotations

import array
import ctypes
import io
import json
import logging
import os
import sys
import threading
import time
import wave
import winsound
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pystray
from PIL import Image, ImageDraw

import overlay
from autoclick import AutoClicker, make_dpi_aware
from watcher import AlertPolicy, Status, fetch_status

log = logging.getLogger("horde-watch")
LABELS = {"open": "OPEN", "maybe": "maybe open", "locked": "locked"}
VOLUMES = [0, 25, 50, 75, 100]
DEFAULTS = {"ruleset": "us-pvp", "volume": 75, "alert_on_maybe": False, "early_alert": True, "poll_seconds": 5}


def app_dir() -> Path:
    """Where settings and the log live: next to the .exe when built, else next to this file."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_path(name: str) -> Path:
    """A bundled file: inside the exe (sys._MEIPASS) or next to this script."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / name


def last_seen_text(status: Status) -> str:
    if status.last_open is None:
        return "last seen open: unknown"
    mins = max(0, int((datetime.now(timezone.utc) - status.last_open).total_seconds() // 60))
    if mins < 60:
        return f"last seen open {mins} min ago"
    if mins < 1440:
        return f"last seen open {mins // 60} h {mins % 60} min ago"
    return f"last seen open {mins // 1440} d {mins % 1440 // 60} h ago"


def message_box(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, "Horde Watch", 0x40)


def already_running() -> bool:
    """Single instance: a second launch just says where the first one is."""
    ctypes.windll.kernel32.CreateMutexW(None, False, "HordeWatchSingleInstance")
    return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS


# --------------------------------------------------------------------------- settings
class Settings:
    def __init__(self, path: Path):
        self.path = path
        self.data = dict(DEFAULTS)
        try:
            self.data.update(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            self.save()
        except Exception as exc:
            log.warning("Could not read %s: %s", path.name, exc)

    def __getitem__(self, key):
        return self.data[key]

    def set(self, key, value) -> None:
        self.data[key] = value
        self.save()

    def save(self) -> None:
        try:
            self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        except Exception as exc:
            log.warning("Could not save %s: %s", self.path.name, exc)


# ------------------------------------------------------------------------------- horn
class Horn:
    """Plays the Horde horn (alert.wav) at a chosen volume, without blocking the caller."""

    def __init__(self, path: Path):
        with wave.open(str(path), "rb") as w:
            self.params = w.getparams()
            self.samples = array.array("h", w.readframes(w.getnframes()))
        peak = max(1, max(abs(min(self.samples)), max(self.samples)))
        self.full = 32000 / peak  # 100% = as loud as the sound can go without distortion

    def _wav(self, volume: int) -> bytes:
        gain = self.full * volume / 100
        scaled = array.array("h", (max(-32768, min(32767, int(s * gain))) for s in self.samples))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setparams(self.params)
            w.writeframes(scaled.tobytes())
        return buf.getvalue()

    def play(self, volume: int) -> None:
        if volume <= 0:
            return

        def run():
            try:
                winsound.PlaySound(self._wav(volume), winsound.SND_MEMORY)
            except Exception as exc:
                log.warning("Could not play the horn: %s", exc)

        threading.Thread(target=run, daemon=True).start()


# -------------------------------------------------------------------------------- app
class HordeWatch:
    def __init__(self):
        self.settings = Settings(app_dir() / "settings.json")
        self.policy = AlertPolicy(alert_on_maybe=True, maybe_cooldown=600.0)
        self.clicker = AutoClicker(app_dir() / "autoclick.json")
        self.horn = Horn(resource_path("alert.wav"))
        self.latest: Status | None = None
        self.icon: pystray.Icon | None = None
        self.wake = threading.Event()  # set to check right now instead of waiting
        self._ac_state: str | None = None
        self._announced = False

    # ---------------------------------------------------------------- notifications
    def notify(self, text: str) -> None:
        log.info(text)
        if self.icon:
            self.icon.notify(text, "Horde Watch")

    def alert(self, kind: str, status: Status) -> None:
        if kind == "open":
            self.notify(f"HORDE PVP IS OPEN on {status.name}! Make your character now.")
        else:
            self.notify(f"Horde MIGHT be open on {status.name} (unconfirmed). Worth a try.")
        self.horn.play(self.settings["volume"])

    # -------------------------------------------------------------------- auto-click
    def run_autoclick(self, status: Status) -> None:
        """Open/maybe mode: one Finish press, then one every 30 s. Non-stop mode: every 30-40 s."""
        previous, self._ac_state = self._ac_state, status.state
        c = self.clicker
        if c.nonstop:
            if not c.nonstop_due():
                return
        else:
            if status.state not in ("open", "maybe"):
                c.new_window()
                return
            if status.state == "open" and previous != "open":
                c.new_window()  # a confirmed opening gets a fresh set of tries, right away
            if not c.due():
                return
        nonstop = c.nonstop
        with overlay.hidden:  # no setup marker may be drawn over the button while it looks
            message = c.attempt()
        if message:
            log.info(message)
            # "maybe" and non-stop tries happen all the time: only pop up when one worked
            # (a success switches auto-click off)
            if (status.state == "open" and not nonstop) or not c.armed:
                self.notify(message)

    # ------------------------------------------------------------------- watch loop
    def watch(self) -> None:
        failures = 0
        previous_state = None
        while True:
            try:
                status = fetch_status(self.settings["ruleset"], early_alert=self.settings["early_alert"])
            except Exception as exc:  # no internet, site down, bad data
                failures += 1
                if failures in (1, 5) or failures % 60 == 0:
                    log.warning("Status check failed (%d in a row): %s", failures, exc)
            else:
                failures = 0
                self.latest = status
                kind = self.policy.update(status.state, time.monotonic())
                if kind == "open" or (kind == "maybe" and self.settings["alert_on_maybe"]):
                    log.info("Alert: %s%s", kind, " (early, first player report)" if status.early else "")
                    self.alert(kind, status)
                if status.state != previous_state:
                    log.info("%s: %s", status.name, status.state)
                previous_state = status.state
                self.update_icon(status)
                try:
                    self.run_autoclick(status)
                except Exception:
                    log.exception("Auto-click failed")
            poll = max(5, float(self.settings["poll_seconds"]))
            delay = min(poll * (2 ** min(failures, 4)), 300) if failures else poll
            self.wake.wait(delay)
            self.wake.clear()

    # ------------------------------------------------------------------------- tray
    def update_icon(self, status: Status) -> None:
        if not self.icon:
            return
        self.icon.icon = make_icon(status.state)
        self.icon.title = f"Horde Watch: {LABELS.get(status.state, status.state)}, {last_seen_text(status)}"[:127]
        self.icon.update_menu()
        if not self._announced:
            self._announced = True
            self.notify("Running in the system tray. Right-click the Horde icon for volume, auto-click and Quit.")

    def status_line(self, _item=None) -> str:
        s = self.latest
        if not s:
            return "Checking..."
        return f"Horde on {s.name}: {LABELS.get(s.state, s.state)}"

    def last_seen_line(self, _item=None) -> str:
        return last_seen_text(self.latest) if self.latest else " "


EMBLEM: Image.Image | None = None
DOTS = {"open": (46, 200, 80), "maybe": (240, 180, 30)}


def make_icon(state: str | None) -> Image.Image:
    """The emblem, plus a green (open) or yellow (maybe) dot in the corner."""
    global EMBLEM
    if EMBLEM is None:
        EMBLEM = Image.open(resource_path("icon.png")).convert("RGBA").resize((64, 64), Image.LANCZOS)
    img = EMBLEM.copy()
    if state in DOTS:
        d = ImageDraw.Draw(img)
        d.ellipse((34, 34, 63, 63), fill=(20, 20, 20, 255))
        d.ellipse((37, 37, 60, 60), fill=DOTS[state])
    return img


def main() -> None:
    make_dpi_aware()
    if already_running():
        message_box("Horde Watch is already running.\nLook for the red Horde icon in the system tray (the ^ arrow by the clock).")
        return

    log_path = app_dir() / "horde-watch.log"
    handler = RotatingFileHandler(log_path, maxBytes=500_000, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])

    app = HordeWatch()
    clicker = app.clicker
    settings = app.settings

    def in_background(fn):
        def handler(*_):
            threading.Thread(target=fn, daemon=True).start()

        return handler

    # ----- horn
    def set_volume(v: int):
        def handler(*_):
            settings.set("volume", v)
            app.horn.play(v)  # let you hear the new level right away

        return handler

    volume_menu = pystray.Menu(
        *[
            pystray.MenuItem(
                "Off" if v == 0 else f"{v}%",
                set_volume(v),
                checked=lambda _i, v=v: settings["volume"] == v,
                radio=True,
            )
            for v in VOLUMES
        ],
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Play horn now", lambda *_: app.horn.play(settings["volume"] or 50)),
    )

    def toggle_maybe(*_):
        settings.set("alert_on_maybe", not settings["alert_on_maybe"])

    def test_alert():
        app.notify("TEST: this is what you get when Horde opens (notification + horn).")
        app.horn.play(settings["volume"])

    # ----- auto-click
    def set_position(which: str):
        def work():
            # a ring with a countdown follows the mouse, then a green target marks the saved spot
            overlay.countdown(which, 5)
            app.notify(clicker.record(which))
            app.icon.update_menu()
            overlay.show_targets([(f"{which.upper()} SAVED", getattr(clicker, which), overlay.GREEN)], 3.0)

        return in_background(work)

    def test_positions():
        """Draws targets on the saved spots, then presses Finish and Okay once to prove they work."""
        points = []
        if clicker.finish:
            points.append(("FINISH", clicker.finish, overlay.RED))
        if clicker.okay:
            points.append(("OKAY", clicker.okay, overlay.BLUE))
        if not points:
            app.notify("No button positions saved yet. Use Set Finish button position first.")
            return
        app.notify("Targets are on screen for 5 seconds, then it presses Finish and Okay once.")
        overlay.show_targets(points, 5.0)
        with overlay.hidden:
            app.notify(clicker.test_click())

    def toggle_armed():
        with overlay.hidden:  # wait for any target on screen to go away before arming
            text = clicker.disarm() if clicker.armed else clicker.arm()
        app.notify(text)
        app.icon.update_menu()

    def toggle_nonstop():
        with overlay.hidden:
            text = clicker.disarm() if clicker.nonstop else clicker.start_nonstop()
        app.notify(text)
        app.icon.update_menu()
        if clicker.nonstop:  # first press exactly 5 s after switching on
            threading.Timer(clicker.NONSTOP_FIRST + 0.05, app.wake.set).start()

    app.icon = pystray.Icon(
        "HordeWatch",
        make_icon(None),
        "Horde Watch: starting",
        pystray.Menu(
            pystray.MenuItem(app.status_line, None, enabled=False),
            pystray.MenuItem(app.last_seen_line, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _i: f"Horn volume ({'off' if not settings['volume'] else str(settings['volume']) + '%'})", volume_menu),
            pystray.MenuItem("Also alert on \"maybe open\"", toggle_maybe, checked=lambda _i: settings["alert_on_maybe"]),
            pystray.MenuItem("Test alert (notification + horn)", in_background(test_alert)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Auto-click Finish when open or maybe",
                in_background(toggle_armed),
                checked=lambda _i: clicker.armed and not clicker.nonstop,
            ),
            pystray.MenuItem("Keep pressing Finish every 30-40 s", in_background(toggle_nonstop), checked=lambda _i: clicker.nonstop),
            pystray.MenuItem(lambda _i: "Set Finish button position" + (" (saved)" if clicker.finish else ""), set_position("finish")),
            pystray.MenuItem(lambda _i: "Set Okay button position" + (" (saved)" if clicker.okay else ""), set_position("okay")),
            pystray.MenuItem("Test positions (shows targets, then clicks once)", in_background(test_positions)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open log", lambda *_: os.startfile(log_path)),
            pystray.MenuItem("Quit Horde Watch", lambda icon, _i: icon.stop()),
        ),
    )

    def setup(icon) -> None:
        icon.visible = True
        threading.Thread(target=app.watch, daemon=True).start()

    log.info("Horde Watch started")
    app.icon.run(setup=setup)
    os._exit(0)


if __name__ == "__main__":
    main()
