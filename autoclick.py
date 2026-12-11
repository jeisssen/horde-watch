"""Optional: press the game's Finish button once when Horde opens (Windows only).

Off unless armed from the tray menu. Positions are recorded by hovering the mouse over the
button, so it works at any resolution. Each attempt is a single press, at most one every
RETRY_SECONDS, so the game's "currently throttled" limit is never hit.

How one attempt goes:
  1. bring the game window to the front
  2. click the remembered "Okay" spot, in case the "faction unavailable" box is still up
  3. check the Finish button still looks like it did when armed, then click it once
  4. a moment later click "Okay" to close the error box, then compare again: if the screen
     still changed, the character was probably created, so disarm; if not, wait for the next try
"""

from __future__ import annotations

import ctypes
import json
import logging
import random
import time
from ctypes import wintypes
from pathlib import Path

from PIL import ImageChops, ImageGrab, ImageStat

log = logging.getLogger("horde-watch.autoclick")

user32 = ctypes.windll.user32
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]

PATCH_W, PATCH_H = 90, 26  # screen area around the Finish button used to recognise it
CHANGED = 30.0  # mean colour difference (0-255) that counts as "the screen changed"


def make_dpi_aware() -> None:
    """So mouse positions and screenshots use the same real pixels on scaled displays."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def _click(pos: tuple[int, int]) -> None:
    user32.SetCursorPos(int(pos[0]), int(pos[1]))
    time.sleep(0.12)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # left down
    time.sleep(0.06)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # left up


def _grab(pos: tuple[int, int]):
    x, y = pos
    box = (x - PATCH_W // 2, y - PATCH_H // 2, x + PATCH_W // 2, y + PATCH_H // 2)
    try:
        return ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")
    except Exception as exc:
        log.warning("Screen capture failed: %s", exc)
        return None


def _usable(img) -> bool:
    """False for a failed or all-black capture (exclusive fullscreen can't be captured)."""
    return img is not None and any(hi > 12 for _lo, hi in img.getextrema())


def _diff(a, b) -> float:
    return sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3


class AutoClicker:
    RETRY_SECONDS = 30
    MAX_ATTEMPTS = 8  # per opening

    def __init__(self, path: Path):
        self.path = path
        self.finish: tuple[int, int] | None = None  # exactly where "Set Finish button position" saved it
        self.okay: tuple[int, int] | None = None  # exactly where "Set Okay button position" saved it
        self.window: dict | None = None  # {"title":..., "cls":...} of the game window
        self.armed = False  # saved, so a restart or crash doesn't quietly switch it off
        self.nonstop = False  # press every 30-40 s whatever the status says (also saved)
        self._next_nonstop = 0.0
        self._ref_stale = False  # Finish was moved: take a new picture before the next press
        self._ref = None  # what the Finish button looked like when armed
        self._attempts = 0
        self._last = 0.0
        self._load()

    # ------------------------------------------------------------ saved positions
    def _load(self) -> None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.finish = tuple(d["finish"]) if d.get("finish") else None
            self.okay = tuple(d["okay"]) if d.get("okay") else None
            self.window = d.get("window")
            self.armed = bool(d.get("armed")) and self.finish is not None
            self.nonstop = bool(d.get("nonstop")) and self.armed
            if self.armed:
                self._ref_stale = True  # take a fresh picture of the button on the first press
                log.info("Auto-click was on before the restart: still on%s", " (every 30-40 s)" if self.nonstop else "")
            if self.nonstop:
                self._next_nonstop = time.monotonic() + self.NONSTOP_FIRST
        except FileNotFoundError:
            pass
        except Exception as exc:
            log.warning("Could not read %s: %s", self.path.name, exc)

    def _save(self) -> None:
        try:
            self.path.write_text(
                json.dumps({"finish": self.finish, "okay": self.okay, "window": self.window, "armed": self.armed, "nonstop": self.nonstop}), encoding="utf-8"
            )
        except Exception as exc:
            log.warning("Could not save %s: %s", self.path.name, exc)

    def record(self, which: str) -> str:
        """Remembers where the mouse is right now as the Finish or Okay button.

        Auto-click uses the new spot from its very next press; if it is running it keeps running.
        """
        pos = cursor_pos()
        if which == "finish":
            self.finish = pos
            self.window = self._window_at(pos) or self.window
            self._ref_stale = True  # next press re-takes the picture of the button at the new spot
        else:
            self.okay = pos
        self._save()
        where = f" in \"{self.window['title']}\"" if which == "finish" and self.window else ""
        still = " Auto-click is still on and uses it from the next press." if self.armed else ""
        return f"Saved the {which.capitalize()} button at {pos[0]}, {pos[1]}{where}.{still}"

    @staticmethod
    def _window_at(pos: tuple[int, int]) -> dict | None:
        hwnd = user32.WindowFromPoint(wintypes.POINT(pos[0], pos[1]))
        root = user32.GetAncestor(hwnd, 2) or hwnd  # GA_ROOT
        if not root:
            return None
        title = ctypes.create_unicode_buffer(256)
        cls = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(root, title, 256)
        user32.GetClassNameW(root, cls, 256)
        return {"title": title.value, "cls": cls.value}

    def _focus_game(self) -> bool:
        if not self.window:
            return False
        hwnd = user32.FindWindowW(self.window["cls"] or None, self.window["title"] or None)
        if not hwnd and self.window["cls"]:
            hwnd = user32.FindWindowW(self.window["cls"], None)
        if not hwnd:
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # restore from minimized
        if user32.GetForegroundWindow() != hwnd:
            # Windows only lets a background program take focus right after a key press
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 2, 0)
            user32.SetForegroundWindow(hwnd)
        time.sleep(0.8)
        return user32.GetForegroundWindow() == hwnd

    def _park(self) -> None:
        """Moves the mouse off the buttons so hover highlights don't confuse the comparison."""
        x, y = self.finish
        user32.SetCursorPos(x - 320, y - 260)  # no clamping: other monitors can have negative coordinates
        time.sleep(0.35)

    # ---------------------------------------------------------------- arm / disarm
    def arm(self) -> str:
        if not self.finish:
            return "Set the Finish button position first (tray menu)."
        if not self._focus_game():
            return "Couldn't find the game window. Open the game on the character creation screen, then arm again."
        self._park()
        self._ref = _grab(self.finish)
        if not _usable(self._ref):
            self._ref = None
        self._ref_stale = False
        self.armed = True
        self._save()
        self._attempts = 0
        self._last = 0.0
        note = "" if self.okay else " Tip: also set the Okay button position so the error box gets dismissed."
        check = "" if self._ref else " (Couldn't see the screen, so it will click without checking.)"
        return f"Auto-click is ARMED. Leave the game on the creation screen.{check}{note}"

    def disarm(self) -> str:
        self.armed = False
        self.nonstop = False
        self._save()
        return "Auto-click is off."

    NONSTOP_MIN, NONSTOP_MAX = 30.0, 40.0
    NONSTOP_FIRST = 5.0  # seconds after switching it on

    def start_nonstop(self) -> str:
        """Arms and keeps pressing Finish at a random 30-40 s gap until the character is made."""
        msg = self.arm()
        if not self.armed:
            return msg
        self.nonstop = True
        self._next_nonstop = time.monotonic() + self.NONSTOP_FIRST
        self._save()
        return (
            f"First press in {self.NONSTOP_FIRST:.0f} s, then Finish + Okay every "
            f"{self.NONSTOP_MIN:.0f}-{self.NONSTOP_MAX:.0f} s, open or not, "
            "until the character is made. Click the option again to stop."
        )

    def nonstop_due(self) -> bool:
        return self.nonstop and self.armed and self.finish is not None and time.monotonic() >= self._next_nonstop

    def new_window(self) -> None:
        """Call when Horde is no longer open, so the next opening starts fresh."""
        self._attempts = 0
        self._last = 0.0

    def due(self) -> bool:
        return (
            self.armed
            and self.finish is not None
            and self._attempts < self.MAX_ATTEMPTS
            and time.monotonic() - self._last >= self.RETRY_SECONDS
        )

    def test_click(self) -> str:
        """For checking the setup: brings up the game, presses Finish once, then Okay. No screen checks."""
        if not self.finish:
            return "Set the Finish button position first."
        if not self._focus_game():
            return "Couldn't bring the game window to the front, so the test did not click."
        self._park()
        _click(self.finish)
        log.info("Test: pressed Finish at %s", self.finish)
        if not self.okay:
            return "Test pressed Finish. Set the Okay position too so the error box gets closed."
        time.sleep(2.0)
        _click(self.okay)
        self._park()
        log.info("Test: pressed Okay at %s", self.okay)
        return "Test pressed Finish, then Okay. If the error box popped up and closed, both positions are right."

    # ------------------------------------------------------------------ one attempt
    def attempt(self) -> str | None:
        """Presses Finish once. Returns a message worth telling the owner, or None."""
        self._last = time.monotonic()
        self._next_nonstop = self._last + random.uniform(self.NONSTOP_MIN, self.NONSTOP_MAX)
        self._attempts += 1
        n = self._attempts
        if not self._focus_game():
            log.warning("Attempt %d: game window not found or couldn't be focused", n)
            return "Auto-click couldn't bring the game window to the front, so it did not click." if n == 1 else None

        self._park()
        if self.okay:  # a leftover "faction unavailable" box would block the Finish button
            _click(self.okay)
            self._park()

        before = _grab(self.finish)
        if self._ref_stale:  # Finish was moved since arming: this is the new spot's picture
            self._ref = before if _usable(before) else None
            self._ref_stale = False
        checking = self._ref is not None and _usable(before)
        if checking and _diff(before, self._ref) > CHANGED:
            log.warning("Attempt %d: Finish button not where expected, not clicking", n)
            return (
                "Auto-click did not click: the Finish button isn't on screen "
                "(the game may have left the creation screen)." if n == 1 else None
            )

        _click(self.finish)
        log.info("Attempt %d: pressed Finish at %s", n, self.finish)
        self._park()
        time.sleep(2.5)

        # Always press Okay first: the "faction unavailable" box can change the screen too, so
        # only after closing it does a changed screen mean the character was really made.
        if self.okay:
            _click(self.okay)
            log.info("Attempt %d: pressed Okay at %s", n, self.okay)
            self._park()
        time.sleep(1.5)

        after = _grab(self.finish)
        if checking and _usable(after) and _diff(after, self._ref) > CHANGED:
            self.armed = False
            self.nonstop = False
            self._save()
            log.info("Attempt %d: screen changed after pressing Finish and Okay, disarming", n)
            return (
                "Auto-click pressed Finish and the game left the creation screen. "
                "Your character was probably created, go check. Auto-click is now off."
            )

        if n == 1:
            return f"Auto-click pressed Finish but the game is still on the creation screen. Retrying every {self.RETRY_SECONDS} s while it's open."
        return None
