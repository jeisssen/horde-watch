"""On-screen helpers for setting up auto-click (Windows only).

Draws click-through, always-on-top markers over the game: a countdown ring that follows the
mouse while a button position is being recorded, and labelled targets on the saved spots.
Nothing here clicks or moves the mouse.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
import tkinter as tk
from ctypes import wintypes

log = logging.getLogger("horde-watch.overlay")

KEY = "#ff00ff"  # this colour is made fully transparent
RED, BLUE, GREEN, DARK = "#ff3030", "#2f8cff", "#22dd55", "#111111"
_lock = threading.Lock()  # one overlay at a time

# Hold this while looking at the screen (arming, auto-click attempts) so no marker is in the picture.
hidden = _lock

user32 = ctypes.windll.user32


def _click_through(win: tk.Toplevel) -> None:
    """Lets clicks pass through to the game and keeps the overlay from taking focus."""
    win.update_idletasks()
    hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
    style = user32.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
    # LAYERED | TRANSPARENT | TOOLWINDOW (no taskbar button) | NOACTIVATE
    user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x80 | 0x08000000)


def _window(root: tk.Tk, w: int, h: int) -> tuple[tk.Toplevel, tk.Canvas]:
    win = tk.Toplevel(root)
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    win.attributes("-transparentcolor", KEY)
    win.configure(bg=KEY)
    canvas = tk.Canvas(win, width=w, height=h, bg=KEY, highlightthickness=0)
    canvas.pack()
    return win, canvas


def _place(win: tk.Toplevel, x: int, y: int, cx: int, cy: int) -> None:
    """Puts canvas point (cx, cy) on screen point (x, y). Works with negative monitor coordinates."""
    # "+-100" means 100 px left of the main screen; "-100" would mean 100 px from the RIGHT edge
    win.geometry(f"+{x - cx}+{y - cy}")


def _target(canvas: tk.Canvas, cx: int, cy: int, colour: str, label: str) -> None:
    for r, width in ((26, 4), (14, 2)):
        canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=colour, width=width)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        canvas.create_line(cx + dx * 8, cy + dy * 8, cx + dx * 40, cy + dy * 40, fill=colour, width=3)
    text = canvas.create_text(cx, cy + 58, text=label, fill="white", font=("Segoe UI", 13, "bold"))
    x0, y0, x1, y1 = canvas.bbox(text)
    box = canvas.create_rectangle(x0 - 8, y0 - 4, x1 + 8, y1 + 4, fill=DARK, outline=colour, width=2)
    canvas.tag_lower(box, text)


def _run(build, seconds: float, tick=None) -> None:
    with _lock:
        root = tk.Tk()
        root.withdraw()
        try:
            state = build(root)
            end = time.monotonic() + seconds
            while (left := end - time.monotonic()) > 0:
                if tick:
                    tick(state, left)
                root.update()
                time.sleep(0.03)
        finally:
            root.destroy()


def _safe(fn):
    def wrapper(*args, **kwargs):
        try:
            fn(*args, **kwargs)
        except Exception as exc:  # an overlay problem must never break the bot
            log.warning("Overlay failed: %s", exc)

    return wrapper


@_safe
def countdown(which: str, seconds: int = 5) -> None:
    """A ring with a big countdown that follows the mouse. Returns when time is up."""
    colour = RED if which == "finish" else BLUE
    W, H, CX, CY = 420, 200, 210, 60

    def build(root):
        win, canvas = _window(root, W, H)
        canvas.create_oval(CX - 30, CY - 30, CX + 30, CY + 30, outline=colour, width=5)
        text = canvas.create_text(CX, CY + 72, text="", fill="white", font=("Segoe UI", 15, "bold"))
        box = canvas.create_rectangle(0, 0, 0, 0, fill=DARK, outline=colour, width=2)
        canvas.tag_lower(box, text)
        _click_through(win)
        return win, canvas, text, box

    def tick(state, left):
        win, canvas, text, box = state
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        _place(win, pt.x, pt.y, CX, CY)
        canvas.itemconfigure(text, text=f"Hold on the {which.upper()} button\nsaving in {int(left) + 1}...")
        x0, y0, x1, y1 = canvas.bbox(text)
        canvas.coords(box, x0 - 10, y0 - 6, x1 + 10, y1 + 6)

    _run(build, seconds, tick)


@_safe
def show_targets(points: list[tuple[str, tuple[int, int], str]], seconds: float = 6.0) -> None:
    """Draws a labelled target on each (label, (x, y), colour) for a few seconds."""
    W, H, CX, CY = 360, 180, 180, 50

    def build(root):
        for label, (x, y), colour in points:
            win, canvas = _window(root, W, H)
            _target(canvas, CX, CY, colour, label)
            _place(win, x, y, CX, CY)
            _click_through(win)

    _run(build, seconds)
