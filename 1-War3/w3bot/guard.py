"""Stuck detection and error recovery for the bot.

Taken from AzurLaneAutoScript (module/device/device.py, alas.py; see 0-Sum/01-cv-script-assistants.md):
the bot itself never decides "I am stuck". A separate watchdog does, raises a named error, and one table
says what to do about each kind of error. Before anything is done, the last few screenshots and log lines
are saved so the cause can be looked at later.

What counts as trouble (each raises an Incident from inside the bot's own input/capture calls):
  step_timeout  one step() is still running after STEP_LIMIT seconds (a routine that never returns)
  input_loop    the same click outside the minimap, over and over, very fast (a retry loop with no exit).
                Minimap clicks are left out: orders and camera moves repeat on purpose every few seconds.
  hud_lost      the resource bar has been unreadable for HUD_LOST_SECS (a menu, dialog or score screen
                is covering the game)
  hud_frozen    gold, lumber and food have not changed at all for HUD_FROZEN_SECS (the game is paused,
                e.g. the F10 menu, which pauses a single-player game)
Errors raised by other code are sorted into:
  capture       a screen grab failed (mss ScreenShotError: lock screen, UAC prompt, display change)
  window        the War3 window is gone
  exception     anything else (a bug)

Incident is a BaseException, like bot.Stopped, so an `except Exception` inside a routine cannot swallow
it and keep going.
"""
import json
import os
import shutil
import time
import traceback
from collections import deque

import cv2

STEP_LIMIT = 120          # s; normal steps take a few seconds, the longest routines well under a minute
HUD_LOST_SECS = 20
HUD_FROZEN_SECS = 90
LOOP_CLICKS, LOOP_SECS = 30, 60        # look at the last 30 clicks; only a burst within 60 s counts
LOOP_SAME, LOOP_PAIR = 25, 28          # one target >= 25 of them, or two alternating targets >= 28
FRAME_EVERY, FRAME_KEEP = 1.0, 15      # ring buffer: one screenshot per second, the last 15
KEEP_INCIDENTS = 30                    # incident folders kept on disk
WINDOW = 600                           # s; the "recent" budget below counts incidents in this window
MAX_PER_GAME = 12                      # recoveries of any kind in one run before giving up

# kind -> (recovery, max in WINDOW, max per run, what to do when the budget is spent)
#   reset: let go of all keys, Esc twice (closes the game menu, the chat box, a placement or targeting
#          cursor), re-park the camera, carry on
#   wait:  wait WAIT_SECS (a lock screen or UAC prompt goes away), carry on
#   mute:  stop checking for this kind for the rest of the run, carry on
#   give_up: stop the bot with state "error: ..."
RECOVERY = {
    "step_timeout": ("reset", 3, 6, "give_up"),
    "input_loop":   ("reset", 3, 6, "give_up"),
    "hud_lost":     ("reset", 3, 5, "give_up"),
    "hud_frozen":   ("reset", 2, 4, "mute"),
    "capture":      ("wait", 3, 8, "give_up"),
    "window":       ("give_up", 0, 0, "give_up"),
    "exception":    ("reset", 3, 6, "give_up"),
}
WAIT_SECS = 10


class Incident(BaseException):
    kind = "incident"


class StepTimeout(Incident):
    kind = "step_timeout"


class InputLoop(Incident):
    kind = "input_loop"


class HudLost(Incident):
    kind = "hud_lost"


class HudFrozen(Incident):
    kind = "hud_frozen"


class WindowLost(RuntimeError):
    """The War3 window is gone (a RuntimeError, so code that expects one still works)."""


def classify(exc):
    if isinstance(exc, Incident):
        return exc.kind
    if isinstance(exc, WindowLost):
        return "window"
    if type(exc).__name__ == "ScreenShotError":         # mss.exception.ScreenShotError
        return "capture"
    return "exception"


def _in_box(fx, fy, box):
    return box[0] <= fx <= box[2] and box[1] <= fy <= box[3]


class Watchdog:
    """One per bot. The bot calls begin_step/end_step around step(), check() before every input and
    capture, click() for every click, frame() for every screenshot and hud() with each resource read."""

    def __init__(self, minimap_box=(0.012, 0.757, 0.187, 0.985), clock=time.time):
        self.clock = clock
        self.minimap_box = minimap_box
        self.clicks = deque(maxlen=LOOP_CLICKS)     # (t, label)
        self.frames = deque(maxlen=FRAME_KEEP)      # (t, jpeg bytes)
        self.history = []                           # (t, kind, action), whole run
        self.muted = set()
        self.step_t0 = None
        self._last_frame = 0.0
        self._reset_hud()

    # ------------------------------------------------------------ timers ---

    def _reset_hud(self):
        now = self.clock()
        self.hud_seen = now          # last time the resource bar could be read
        self.hud_value = None        # last (gold, wood, food, cap) read
        self.hud_changed = now       # last time that changed

    def new_run(self):
        """A new game, or a resume: fresh budgets and timers (the old history stays for status)."""
        self.history.append((self.clock(), "_run", "start"))
        self.muted.clear()
        self.recovered()

    def recovered(self):
        """After a recovery (or a focus pause) start every measurement again."""
        self.clicks.clear()
        self._reset_hud()
        if self.step_t0 is not None:
            self.step_t0 = self.clock()

    def paused(self, secs):
        """Input was paused (War3 not in front) for secs: that time is not the bot's fault."""
        if self.step_t0 is not None:
            self.step_t0 += secs
        self.hud_seen += secs
        self.hud_changed += secs
        self.clicks.clear()

    def begin_step(self):
        self.step_t0 = self.clock()

    def end_step(self):
        self.step_t0 = None

    # ------------------------------------------------------------ checks ---

    def check(self):
        """Called before every input and capture: a step that has run too long ends here."""
        if self.step_t0 is not None and "step_timeout" not in self.muted:
            secs = self.clock() - self.step_t0
            if secs > STEP_LIMIT:
                raise StepTimeout(f"step still running after {secs:.0f}s")

    def click(self, fx, fy, button="left", mods=()):
        if _in_box(fx, fy, self.minimap_box) or "input_loop" in self.muted:
            return
        now = self.clock()
        self.clicks.append((now, (round(fx, 3), round(fy, 3), button, tuple(mods))))
        if len(self.clicks) < LOOP_CLICKS or now - self.clicks[0][0] > LOOP_SECS:
            return
        counts = {}
        for _, label in self.clicks:
            counts[label] = counts.get(label, 0) + 1
        top = sorted(counts.items(), key=lambda kv: -kv[1])[:2]
        if top[0][1] >= LOOP_SAME:
            raise InputLoop(f"clicked {top[0][0]} {top[0][1]}x of the last {LOOP_CLICKS} clicks "
                            f"in {now - self.clicks[0][0]:.0f}s")
        if len(top) == 2 and top[0][1] + top[1][1] >= LOOP_PAIR:
            raise InputLoop(f"alternated {top[0][0]} / {top[1][0]} ({top[0][1]}+{top[1][1]} of the last "
                            f"{LOOP_CLICKS} clicks in {now - self.clicks[0][0]:.0f}s)")

    def hud(self, r):
        """r: the raw read_resources() result of this step."""
        now = self.clock()
        vals = tuple(r.get(k) for k in ("gold", "wood", "food", "food_cap"))
        if all(v is None for v in vals):
            if now - self.hud_seen > HUD_LOST_SECS and "hud_lost" not in self.muted:
                raise HudLost(f"resource bar unreadable for {now - self.hud_seen:.0f}s")
            return
        self.hud_seen = now
        if None in vals:
            return                       # a partial read says nothing about change
        if vals != self.hud_value:
            self.hud_value, self.hud_changed = vals, now
        elif now - self.hud_changed > HUD_FROZEN_SECS and "hud_frozen" not in self.muted:
            raise HudFrozen(f"gold/lumber/food stuck at {vals} for {now - self.hud_changed:.0f}s")

    # -------------------------------------------------------- decisions ---

    def decide(self, kind):
        """Record an incident of this kind and return what to do: reset, wait, mute or give_up."""
        now = self.clock()
        how, max_recent, max_run, spent = RECOVERY.get(kind, RECOVERY["exception"])
        start = max([t for t, k, _ in self.history if k == "_run"], default=0)
        run = [(t, k) for t, k, _ in self.history if k != "_run" and t >= start]
        same = [t for t, k in run if k == kind]
        recent = [t for t in same if now - t <= WINDOW]
        if how == "give_up" or len(recent) >= max_recent or len(same) >= max_run or len(run) >= MAX_PER_GAME:
            action = spent
        else:
            action = how
        if action == "mute":
            self.muted.add(kind)
        self.history.append((now, kind, action))
        return action

    def summary(self, n=8):
        return [{"t": round(t), "kind": k, "action": a} for t, k, a in self.history[-n:] if k != "_run"]

    # ---------------------------------------------------------- evidence ---

    def frame(self, img):
        now = self.clock()
        if now - self._last_frame < FRAME_EVERY:
            return
        self._last_frame = now
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 75])
        if ok:
            self.frames.append((now, buf.tobytes()))

    def dump(self, log_dir, kind, exc, action, status=None, log_lines=()):
        """Save the ring buffer, the log tail and what happened to log_dir/incidents/<time>-<kind>/.
        Returns the folder, or None if saving failed (saving must never make things worse)."""
        try:
            now = self.clock()
            root = os.path.join(log_dir, "incidents")
            path = os.path.join(root, time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{kind}")
            os.makedirs(path, exist_ok=True)
            for t, jpg in self.frames:
                with open(os.path.join(path, f"frame-{now - t:05.1f}s-ago.jpg"), "wb") as f:
                    f.write(jpg)
            info = {
                "kind": kind, "action": action, "error": f"{type(exc).__name__}: {exc}",
                "traceback": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
                "recent_clicks": [[round(now - t, 1), list(lbl)] for t, lbl in self.clicks],
                "history": self.summary(n=50), "status": status,
            }
            with open(os.path.join(path, "incident.json"), "w", encoding="utf-8") as f:
                json.dump(info, f, ensure_ascii=False, indent=1, default=str)
            with open(os.path.join(path, "log.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(list(log_lines)[-100:]) + "\n")
            old = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
            for d in old[:-KEEP_INCIDENTS]:
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)
            return path
        except Exception:
            return None
