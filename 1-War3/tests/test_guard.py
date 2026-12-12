"""Tests for the stuck detector (w3bot/guard.py) and the bot's recovery loop. They run anywhere, the Mac
included: Windows input/capture (winio) is replaced by a fake that records what would be sent.

    python3 -m unittest discover -s tests -v        (from 1-War3/)
"""
import os
import shutil
import sys
import tempfile
import types
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "w3bot"))


class FakeClock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def fake_winio():
    """Stands in for winio.py (which needs Windows) and records the input the bot sends."""
    w = types.ModuleType("winio")
    w.sent = []
    w.grab_errors = []                      # exceptions grab() raises, one per call, before working
    w.find_window = lambda: 1
    w.window_rect = lambda h: (0, 0, 800, 600)
    w.client_rect = lambda h: (0, 0, 800, 600)
    w.foreground_hwnd = lambda: 1
    w.foreground_title = lambda: "Warcraft III"
    w.focus = lambda h: True
    w.user32 = types.SimpleNamespace(IsWindow=lambda h: True, SetWindowPos=lambda *a: None)

    def grab(rect=None):
        if w.grab_errors:
            raise w.grab_errors.pop(0)
        return np.zeros((60, 80, 3), np.uint8)
    w.grab = grab
    w.tap = lambda k, hold=0.03: w.sent.append(("key", k))
    w.click_screen = lambda x, y, button="left", mods=(), double=False: w.sent.append(("click", button))
    w.move_screen = lambda x, y: None
    w.drag_screen = lambda *a: w.sent.append(("drag",))
    w.release_all = lambda: w.sent.append(("release",))
    return w


sys.modules["winio"] = fake_winio()
import guard  # noqa: E402
import bot as botmod  # noqa: E402


class ScreenShotError(Exception):
    """Same name as mss.exception.ScreenShotError, which is how guard.classify spots it."""


# ------------------------------------------------------------------ watchdog ---

class WatchdogTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.w = guard.Watchdog(clock=self.clock)
        self.w.new_run()

    def tick(self, secs):
        self.clock.t += secs

    def test_step_timeout(self):
        self.w.begin_step()
        self.tick(guard.STEP_LIMIT - 1)
        self.w.check()
        self.tick(2)
        with self.assertRaises(guard.StepTimeout):
            self.w.check()

    def test_no_timeout_between_steps(self):
        self.w.begin_step()
        self.w.end_step()
        self.tick(10 * guard.STEP_LIMIT)
        self.w.check()

    def test_focus_pause_does_not_count(self):
        self.w.begin_step()
        self.tick(guard.STEP_LIMIT - 10)
        self.tick(300)                        # 5 min with War3 in the background
        self.w.paused(300)
        self.w.check()

    def test_same_click_burst_is_a_loop(self):
        with self.assertRaises(guard.InputLoop):
            for _ in range(guard.LOOP_CLICKS):
                self.w.click(0.5, 0.4)
                self.tick(1)

    def test_alternating_clicks_are_a_loop(self):
        with self.assertRaises(guard.InputLoop):
            for i in range(guard.LOOP_CLICKS):
                self.w.click(0.5, 0.4) if i % 2 else self.w.click(0.6, 0.3, "right")
                self.tick(1)

    def test_slow_repeats_are_not_a_loop(self):
        for _ in range(200):                  # the same click every 3 s: a routine order, not a loop
            self.w.click(0.5, 0.4)
            self.tick(3)

    def test_minimap_clicks_never_count(self):
        x, y = 0.1, 0.85                      # inside the minimap: orders and camera moves
        for _ in range(500):
            self.w.click(x, y, "right")
            self.tick(0.2)

    def test_varied_clicks_are_not_a_loop(self):
        rng = np.random.default_rng(1)
        for _ in range(500):
            self.w.click(*rng.uniform(0.2, 0.7, 2))
            self.tick(0.1)

    def test_defence_pattern_is_not_a_loop(self):
        # defend(): every 4 s, army order + hero + rally group on the minimap, a drag at the rally
        # point, and now and then the hero retreating with a right-click at the rally point
        for i in range(300):
            for _ in range(4):
                self.w.click(0.1, 0.85)
            if i % 3 == 0:
                self.w.click(0.45, 0.5, "right")
            self.tick(4)

    def test_hud_lost(self):
        self.w.hud({"gold": 100, "wood": 50, "food": 5, "food_cap": 12})
        for _ in range(int(guard.HUD_LOST_SECS) - 1):
            self.tick(1)
            self.w.hud({})
        self.tick(2)
        with self.assertRaises(guard.HudLost):
            self.w.hud({"gold": None, "wood": None, "food": None, "food_cap": None})

    def test_partial_read_keeps_hud_alive(self):
        for _ in range(100):
            self.tick(1)
            self.w.hud({"gold": None, "wood": 50, "food": None, "food_cap": None})

    def test_hud_frozen(self):
        same = {"gold": 100, "wood": 50, "food": 5, "food_cap": 12}
        self.w.hud(same)
        self.tick(guard.HUD_FROZEN_SECS - 1)
        self.w.hud(same)
        self.tick(2)
        with self.assertRaises(guard.HudFrozen):
            self.w.hud(same)

    def test_changing_hud_is_not_frozen(self):
        for i in range(1000):
            self.w.hud({"gold": 100 + i % 7, "wood": 50, "food": 5, "food_cap": 12})
            self.tick(1)

    def test_budgets(self):
        self.assertEqual([self.w.decide("exception") for _ in range(4)], ["reset", "reset", "reset", "give_up"])

    def test_budget_window_expires(self):
        for _ in range(3):
            self.assertEqual(self.w.decide("capture"), "wait")
            self.tick(guard.WINDOW + 1)
        # three per 10 min, eight per run
        self.assertEqual([self.w.decide("capture") for _ in range(3)], ["wait", "wait", "wait"])

    def test_frozen_is_muted_not_fatal(self):
        acts = [self.w.decide("hud_frozen") for _ in range(3)]
        self.assertEqual(acts, ["reset", "reset", "mute"])
        same = {"gold": 1, "wood": 1, "food": 5, "food_cap": 12}
        self.w.hud(same)
        self.tick(10 * guard.HUD_FROZEN_SECS)
        self.w.hud(same)                       # muted: no longer raises

    def test_window_lost_gives_up_at_once(self):
        self.assertEqual(guard.classify(guard.WindowLost("gone")), "window")
        self.assertEqual(self.w.decide("window"), "give_up")

    def test_new_run_resets_budget(self):
        for _ in range(4):
            self.w.decide("exception")
        self.tick(1)
        self.w.new_run()
        self.assertEqual(self.w.decide("exception"), "reset")

    def test_classify(self):
        self.assertEqual(guard.classify(ScreenShotError("BitBlt")), "capture")
        self.assertEqual(guard.classify(guard.HudLost("x")), "hud_lost")
        self.assertEqual(guard.classify(ValueError("x")), "exception")
        self.assertFalse(isinstance(guard.StepTimeout("x"), Exception))   # can't be swallowed

    def test_dump_and_prune(self):
        d = tempfile.mkdtemp()
        try:
            for i in range(guard.FRAME_KEEP + 5):
                self.w.frame(np.full((40, 60, 3), i, np.uint8))
                self.tick(guard.FRAME_EVERY)
            self.w.click(0.5, 0.5)
            path = self.w.dump(d, "exception", ValueError("boom"), "reset", {"state": "playing"}, ["a", "b"])
            files = os.listdir(path)
            self.assertEqual(sum(f.endswith(".jpg") for f in files), guard.FRAME_KEEP)
            self.assertIn("incident.json", files)
            self.assertIn("log.txt", files)
            for _ in range(guard.KEEP_INCIDENTS + 5):
                self.tick(1)
                self.w.dump(d, "exception", ValueError("boom"), "reset")
            self.assertEqual(len(os.listdir(os.path.join(d, "incidents"))), guard.KEEP_INCIDENTS)
        finally:
            shutil.rmtree(d)

    def test_dump_never_raises(self):
        self.assertIsNone(self.w.dump("/dev/null/nope", "exception", ValueError("x"), "reset"))


# ------------------------------------------------------------- bot recovery ---

class BotRecoveryTest(unittest.TestCase):
    """Drive Bot.loop() with a scripted step() and check what happens after each kind of error."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = botmod.LOG_DIR, guard.WAIT_SECS, botmod.V.center_text, botmod.time.sleep
        botmod.LOG_DIR = self.tmp
        guard.WAIT_SECS = 0
        botmod.V.center_text = lambda img: self.center
        botmod.time.sleep = lambda s: None
        self.center = ""
        self.win = botmod.winio
        self.win.sent.clear()
        self.b = botmod.Bot()
        self.b.t0 = botmod.time.time()
        self.b.rect = (0, 0, 800, 600)
        self.b.hwnd = 1
        self.b.result, self.b.timers = None, {}      # what run() sets before loop()

    def tearDown(self):
        botmod.LOG_DIR, guard.WAIT_SECS, botmod.V.center_text, botmod.time.sleep = self._old
        shutil.rmtree(self.tmp)

    def script(self, *events):
        """step() raises each event in turn (None = a normal step); after the last it stops."""
        events = list(events)

        def step():
            if not events:
                self.b._stop = True
                return
            e = events.pop(0)
            if e is not None:
                raise e
        self.b.step = step

    def incidents(self):
        root = os.path.join(self.tmp, "incidents")
        return sorted(os.listdir(root)) if os.path.isdir(root) else []

    def test_capture_error_no_longer_ends_the_game(self):
        # what happened at 670.9 s in a real game: mss raised ScreenShotError and the bot stopped
        self.script(None, ScreenShotError("Windows graphics function failed: BitBlt"), None)
        self.b.loop()
        self.assertEqual(self.b.state, "stopped")
        self.assertEqual([i["kind"] for i in self.b.status()["incidents"]], ["capture"])
        self.assertEqual(len(self.incidents()), 1)
        self.assertTrue(any("INCIDENT capture" in line for line in self.b.log_lines))

    def test_reset_presses_escape(self):
        self.script(guard.HudLost("resource bar unreadable for 21s"))
        self.b.loop()
        self.assertEqual(self.win.sent.count(("key", "esc")), 2)
        self.assertTrue(self.b.view_dirty)

    def test_reset_leaves_end_dialog_alone(self):
        self.center = "你没能达到胜利。退出游戏"
        self.script(guard.HudLost("covered"), None, None)
        self.b.loop()
        self.assertNotIn(("key", "esc"), self.win.sent)
        self.assertEqual(self.b.state, "done: defeat")

    def test_repeated_bug_gives_up(self):
        self.script(*[ValueError("bug")] * 5)
        self.b.loop()
        self.assertEqual(self.b.state, "error: exception: bug")
        self.assertEqual([i["action"] for i in self.b.status()["incidents"]], ["reset"] * 3 + ["give_up"])

    def test_window_lost_gives_up(self):
        self.script(guard.WindowLost("Warcraft III window closed"))
        self.b.loop()
        self.assertTrue(self.b.state.startswith("error: window"))

    def test_stop_during_recovery(self):
        def step():
            self.b._stop = True                # stop arrives, then the step fails
            raise guard.HudFrozen("frozen")
        self.b.step = step
        self.b.loop()
        self.assertEqual(self.b.state, "stopped")

    def test_real_step_timeout_through_input(self):
        # a step that never returns: it keeps pressing keys, so ensure_focus() ends it
        clock = FakeClock()
        self.b.watch.clock = clock
        calls = {"n": 0}

        def step():
            calls["n"] += 1
            if calls["n"] > 1:
                self.b._stop = True
                return
            while True:
                clock.t += 5
                self.b.keys("f")
        self.b.step = step
        self.b.loop()
        self.assertEqual([i["kind"] for i in self.b.status()["incidents"]], ["step_timeout"])
        self.assertEqual(self.b.state, "stopped")

    def test_setup_failure_saves_frames(self):
        self.b.setup = lambda: (self.b.snap(), (_ for _ in ()).throw(RuntimeError("minimap read failed")))
        self.b.run()
        self.assertEqual(self.b.state, "error: minimap read failed")
        inc = self.incidents()
        self.assertEqual(len(inc), 1)
        self.assertIn("setup-exception", inc[0])
        self.assertTrue(any(f.endswith(".jpg") for f in os.listdir(os.path.join(self.tmp, "incidents", inc[0]))))

    def test_hotpatched_bot_gets_a_watchdog(self):
        self.b.__dict__.pop("_watch", None)
        self.assertIsInstance(self.b.watch, guard.Watchdog)


if __name__ == "__main__":
    unittest.main()
