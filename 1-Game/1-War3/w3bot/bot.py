"""Scripted Human bot for Warcraft III 1.24-1.27 that plays by looking at the screen and pressing keys.

Strategy (aimed at beating the built-in computer AI in an offline custom game):
  * 5 starting peasants on gold, new peasants rally to trees, ~15 peasants total.
  * Farms whenever supply gets tight; Barracks -> Altar (Mountain King) -> Blacksmith -> 2nd Barracks.
  * Footmen, then Footmen + Riflemen. Army gathers at a rally point facing the enemy.
  * Attacks in waves with attack-move on the minimap toward the mirrored start location,
    then sweeps the other corners. Hero uses Thunder Clap during attacks.

The camera is parked on the Town Hall (double-tap of control group 1) for the whole game, so the
screen positions of the mine, trees, buildings and rally point stay valid.

Control groups: 1 Town Hall, 2 Barracks, 3 army, 4 Altar, 5 Blacksmith.
"""
import json
import os
import time
import traceback

import cv2
import numpy as np

import guard
import vision as V
import winio
if getattr(winio, "_loaded_once", False):
    import importlib
    importlib.reload(winio)          # a hot-patch also picks up input/capture fixes
    importlib.reload(guard)
winio._loaded_once = True

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "logs")

NAMES = {  # Chinese client names shown in the selection panel
    "townhall": "城镇大厅", "farm": "农场", "barracks": "兵营", "altar": "国王祭坛", "lumbermill": "伐木场", "tower": "塔",
    "blacksmith": "铁匠铺", "peasant": "农民", "sanctum": "神秘圣地",
}
COST = {"farm": (80, 20), "barracks": (160, 60), "altar": (180, 50), "blacksmith": (140, 60),
        "sanctum": (150, 140), "keep": (320, 210), "castle": (360, 210), "townhall2": (385, 205), "priest": (135, 10), "upgrade": (150, 100),
        "lumbermill": (120, 0), "tower": (30, 20), "guardtower": (70, 50), "vault": (130, 30), "potion": (150, 0), "tp": (350, 0), "tower2": (30, 20),
        "aviary": (140, 150), "gryphon": (280, 70), "peasant": (75, 0), "footman": (135, 0), "rifleman": (205, 30), "knight": (245, 60), "hero": (425, 100)}
BUILD_KEY = {"farm": "f", "barracks": "b", "altar": "a", "blacksmith": "s", "sanctum": "r", "townhall2": "h", "lumbermill": "l", "tower": "t", "vault": "v", "tower2": "t", "aviary": "g"}
BUILD_CELL = {"farm": (1, 0), "barracks": (0, 1), "altar": (1, 1), "blacksmith": (0, 3),
              "sanctum": (1, 2), "townhall2": (0, 0), "lumbermill": (0, 2), "tower": (2, 0), "vault": (2, 2), "tower2": (2, 0), "aviary": (2, 1)}  # (row, col) in the peasant's build menu
GROUP = {"townhall": 1, "barracks": 2, "army": 3, "altar": 4, "blacksmith": 5, "sanctum": 6, "townhall2": 7, "lumbermill": None, "tower": None, "vault": 0, "army2": 9, "tower2": None, "builder": 8, "aviary": None}
# Arcane Vault card (row, col): Scroll of Regeneration (100 g, heals everything around the hero) is
# there from the start; the Potion of Healing (150 g, 250 hp) needs the Keep
REGEN_CELL, POTION_CELL, CLARITY_CELL, TP_CELL = (0, 0), (1, 0), (0, 1), (1, 2)   # Clarity: Lesser Clarity Potion, 70 g, +100 mana
# Altar card (row, col), seen on the 1.24 Chinese client: Blood Mage alone in the middle row,
# then Archmage, Mountain King, Paladin along the bottom ("p" and "b" used to be swapped here:
# the third hero came out as a Blood Mage)
HERO_CELL = {"b": (1, 0), "a": (2, 0), "m": (2, 1), "p": (2, 2)}
BIG = {"barracks", "altar", "blacksmith", "sanctum", "lumbermill", "aviary"}
# skill orders of the second and third hero (hotkeys in the learn menu). Things that work without
# aiming come first: Archmage - Water Elemental (W, an instant summon) and Brilliance Aura (R);
# Paladin - Devotion Aura (V) and Holy Light (T, cast on our heroes through their portraits).
EXTRA_SKILLS = {"a": "wrwrwrtb", "p": "vtvtvtrd", "m": "tctbtv", "b": "fsfsfp"}


# OCR of the small panel font is imperfect, so each name is matched on its distinctive characters.
NAME_KEYS = {"mine": ("金矿", 1), "townhall": ("城镇大厅", 2), "townhall2": ("城镇大厅", 2), "farm": ("场", 1), "barracks": ("兵营", 1), "altar": ("国王祭坛", 2),
             "blacksmith": ("铁匠铺", 1), "peasant": ("民", 1),
             "sanctum": ("神秘圣地", 2), "lumbermill": ("伐木场", 2), "tower": ("塔", 1), "tower2": ("塔", 1), "vault": ("宝库", 1), "keep": ("主城", 2), "castle": ("城堡", 2), "aviary": ("狮鹫笼", 2)}


# characters that show up in unit names the building keys could be confused with (步兵 Footman,
# 民兵 Militia, 农民 Peasant all contain 兵 or 民)
NOT_BUILDING = "步民农手"


class HeroAlarm(Exception):
    """Raised from snap() when the first hero is about to die far from home with a Town Portal
    scroll in his bag: whatever routine is running is dropped and the scroll is read at once."""


class Stopped(BaseException):   # BaseException, like KeyboardInterrupt: `except Exception` won't eat it
    """Raised by the input helpers once stop() was called, so a long routine (a build, a creep run)
    ends at its next key or click instead of running to completion (BetterGI: runtime.Delay throws
    on cancel)."""


def name_match(text, key):
    chars, need = NAME_KEYS[key]
    if key in ("barracks", "blacksmith", "tower") and any(ch in text for ch in NOT_BUILDING):
        return False
    return sum(ch in text for ch in chars) >= need


class Bot:
    siege = False        # class default, so a bot object made before this option existed still works
    def __init__(self, hero="a", hero_skills=None, peasants=12, first_wave=40, wave_step=8, rush=False, insane=False, resume=False,
                 max_minutes=45, debug_shots=True, steal_focus=True, stop_at=None, siege=False, exp_army=None):
        self._resume = False
        if resume:
            # take over a stopped bot's state (the server keeps it in __main__._bot) and skip setup
            import __main__
            old = getattr(__main__, "_bot", {}).get("bot")
            if old is not None:
                self.__dict__.update(old.__dict__)
                self._resume = True
                return
        self.hero_key = hero
        if exp_army:
            self.EXP_ARMY = int(exp_army)   # army food that goes for the expansion mine's guards (Insane)
        # rush: fastest win plan. Three Barracks + Blacksmith, footmen/riflemen nonstop, a timing push
        # on the enemy main at ~30 army food, no tech/expansion until the push has gone out
        self.rush = rush
        # siege: tower push. A crew of lumber workers builds Guard Towers at the edge of the enemy
        # base from ~4 minutes while the hero and the footmen fight under them. Against the Insane
        # computer (about twice our income) a plain army loses early and late; towers cost mostly
        # lumber, which is the one thing we have plenty of.
        self.siege = siege
        # insane: the built-in AI's own Human opening (human.ai basic_opening) step by step
        self.insane = insane
        if insane:
            self.peasant_target = max(peasants, 16)
        # skill orders taken from the built-in AI (human.ai set_skills)
        default = {"a": "wrwbwt", "m": "tctbtv", "p": "hdhshr", "b": "fsfsfp"}[hero]
        self.hero_skills = list(hero_skills or default)
        # five on gold (never more); the rest cut lumber. At Fastest speed gold piles up and lumber
        # is what runs short, so the Insane plan keeps 13 on lumber
        # (insane: 12 = five on gold + seven on lumber. With the lumber crew really cutting wood -
        # see the builder-to-mine bug - ten of them banked 2,000 unused lumber by 16 minutes while
        # gold was the limit; three peasants fewer is a footman and a half sooner.)
        self.peasant_target = max(peasants, 12) if insane else max(peasants, 16) if siege else peasants
        # (user rule, 2026-12-01: the army is not stockpiled at home. It creeps, takes the
        # expansion, and attacks from `first_wave` army food on - against Insane too, where it used
        # to wait for 60 at the towers.)
        self.wave_size = first_wave
        self.wave_step = wave_step
        self.max_minutes = max_minutes
        # hard deadline (epoch seconds): the bot stops by itself then, whatever the Mac is doing
        self.stop_at = stop_at
        self.debug_shots = debug_shots
        # False: when another window is in front, wait for the user to switch back instead of
        # grabbing the focus (use while sharing the PC)
        self.steal_focus = steal_focus
        self._stop = False
        self.state = "init"
        self.log_lines = []
        self.res = {}
        os.makedirs(LOG_DIR, exist_ok=True)

    # ------------------------------------------------------------ plumbing ---

    def stop(self):
        self._stop = True

    @property
    def watch(self):
        """The stuck detector (guard.py). Made on first use, so a hot-patched bot that predates it
        gets one too; after a hot-patch an existing one is moved onto the reloaded class."""
        w = self.__dict__.get("_watch")
        if w is None:
            w = self.__dict__["_watch"] = guard.Watchdog(minimap_box=V.MINIMAP)
        elif type(w) is not guard.Watchdog:
            w.__class__ = guard.Watchdog
        return w

    def status(self):
        s = {k: getattr(self, k, None) for k in (
            "state", "res", "peasants", "gold_workers", "built", "pending", "attacking", "wave_size",
            "hero_queued", "result", "exp_mine_mm", "cam")}
        s["elapsed"] = round(time.time() - self.t0) if hasattr(self, "t0") else 0
        s["incidents"] = self.watch.summary()
        s["log"] = self.log_lines[-15:]
        return json.loads(json.dumps(s, default=str))

    def log(self, msg):
        line = f"{time.time() - getattr(self, 't0', time.time()):7.1f} {msg}"
        self.log_lines.append(line)
        with open(os.path.join(LOG_DIR, "bot.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def _refresh_window(self):
        self.hwnd = winio.find_window()
        if not self.hwnd:
            raise guard.WindowLost("Warcraft III window not found")
        wr = winio.window_rect(self.hwnd)
        if getattr(self, "win_lock", None) is None:
            self.win_lock = wr
        elif wr != self.win_lock:
            # a stray drag on the title bar moved the window: put it back where it was
            x, y, w, h = self.win_lock
            winio.user32.SetWindowPos(self.hwnd, 0, x, y, w, h, 0x0004)  # SWP_NOZORDER
            self.log(f"window moved to {wr}; restored")
            time.sleep(0.3)
        self.rect = winio.client_rect(self.hwnd)

    def ensure_focus(self):
        """Gate in front of every key and click (BetterGI's IsOperable check): input goes out only
        while War3 is the foreground window. If it isn't, take it back (steal_focus=True, default)
        or wait for the user to switch back (steal_focus=False). Either way nothing is sent to
        another window: a click meant for War3 must never land in Genshin, a UAC prompt or a toast."""
        if self._stop:
            raise Stopped()
        self.watch.check()             # a step that has run far too long ends at its next input
        if winio.foreground_hwnd() == self.hwnd:
            return
        steal = getattr(self, "steal_focus", True)
        if steal and winio.focus(self.hwnd):
            return
        if not winio.user32.IsWindow(self.hwnd):
            raise guard.WindowLost("Warcraft III window closed")
        winio.release_all()
        prev, t = self.state, time.time()
        self.state = "paused: focus"
        self.log(f"foreground is {winio.foreground_title()!r}, not War3: input paused")
        while True:
            time.sleep(2)
            if self._stop:
                self.state = prev
                raise Stopped()
            if not winio.user32.IsWindow(self.hwnd):
                raise guard.WindowLost("Warcraft III window closed")
            if winio.foreground_hwnd() == self.hwnd or (steal and winio.focus(self.hwnd)):
                break
        self.state = prev
        self.view_dirty = True     # the camera may have been moved while we were away
        self.watch.paused(time.time() - t)   # time away from War3 doesn't count as being stuck
        self.log(f"War3 is in front again after {time.time() - t:.0f}s: input resumed")

    def snap(self):
        self.watch.check()
        img = winio.grab(self.rect)
        self.watch.frame(img)          # ring buffer saved with an incident
        self.hero_watch(img)
        return img

    def hero_watch(self, img):
        """Every frame the bot looks at also gets a look at the first hero's health bar (no input,
        so it costs nothing). Low on two frames in a row while far from home with a scroll:
        HeroAlarm ends the running routine (a tree search or a building round once left him
        unwatched for ten seconds, from over half health to 5 %)."""
        if (getattr(self, "state", "") != "playing" or getattr(self, "_hero_busy", False)
                or not getattr(self, "_in_step", False)
                or not getattr(self, "hero_queued", None) or time.time() - self.hero_queued < 60):
            return
        hp = V.hero_hp(img)
        low = hp is not None and hp < 0.40
        prev, self._hp_low = getattr(self, "_hp_low", False), low
        # (far = the army has been walking to something well away from the base for a while;
        # the scroll was once read five seconds after setting off, right outside the base)
        if (low and prev and time.time() < getattr(self, "army_far_until", 0)
                and "tp" in self.inventory() and time.time() - getattr(self, "_alarm_t", 0) > 6):
            self._alarm_t = time.time()
            raise HeroAlarm(f"hero hp {hp:.0%}")

    def hero_emergency(self, e):
        self._hero_busy = True
        try:
            winio.release_all()
            self.keys("esc")                   # leave any placement / targeting cursor
            time.sleep(0.1)
            hp = V.hero_hp(winio.grab(self.rect))
            self.log(f"HERO ALARM ({e}): dropping everything for the Town Portal")
            if hp is not None and "tp" in self.inventory():
                self.town_portal(hp)
            self.view_dirty = True
        finally:
            self._hero_busy = False

    def pt(self, fx, fy):
        # never leave the client area: a press on the title bar would drag the window
        fx, fy = min(max(fx, 0.003), 0.997), min(max(fy, 0.003), 0.997)
        x, y, w, h = self.rect
        return x + fx * w, y + fy * h

    def click(self, fx, fy, button="left", mods=()):
        self.ensure_focus()
        self.watch.click(fx, fy, button, mods)   # the same click again and again: InputLoop
        winio.click_screen(*self.pt(fx, fy), button=button, mods=mods)
        time.sleep(0.05)

    def hover(self, fx, fy):
        self.ensure_focus()
        winio.move_screen(*self.pt(fx, fy))

    def drag(self, x0, y0, x1, y1):
        # a box that starts on the top menu bar or the console selects nothing: keep it in the
        # play area
        y0, y1 = min(max(y0, 0.06), 0.71), min(max(y1, 0.06), 0.71)
        self.ensure_focus()
        winio.drag_screen(*self.pt(x0, y0), *self.pt(x1, y1))
        time.sleep(0.1)

    def keys(self, *ks, gap=0.07):
        self.ensure_focus()
        for k in ks:
            winio.tap(k)
            time.sleep(gap)

    _last_group_tap = {}

    def group(self, n, center=False):
        """Select control group n. A quick second tap would centre the camera, so avoid that
        unless asked."""
        last = self._last_group_tap.get(n, 0)
        if not center and time.time() - last < 0.7:
            time.sleep(0.7 - (time.time() - last))
        self.keys(str(n))
        if center:
            time.sleep(0.08)
            self.keys(str(n))
        self._last_group_tap[n] = time.time()
        time.sleep(0.08)

    def save_debug(self, img, tag):
        if self.debug_shots:
            cv2.imwrite(os.path.join(LOG_DIR, f"{tag}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 70])

    # --------------------------------------------------------------- setup ---

    # The minimap camera box spans about this much of the minimap for the full 3D view.
    VIEW_ON_MINIMAP = (0.26, 0.151)
    VIEW_TARGET_Y = 0.40   # screen height fraction where the camera target point appears

    def mm_to_screen(self, mx, my, view=0):
        """Predict where a minimap point appears on screen in camera view `view`."""
        hx, hy = self.views[view]
        fx = 0.5 + (mx - hx) / self.VIEW_ON_MINIMAP[0]
        fy = self.VIEW_TARGET_Y + (my - hy) / self.VIEW_ON_MINIMAP[1] * (V.PLAY[3] - V.PLAY[1])
        return fx, fy

    def screen_to_mm(self, fx, fy, view=0):
        hx, hy = self.views[view]
        return (hx + (fx - 0.5) * self.VIEW_ON_MINIMAP[0],
                hy + (fy - self.VIEW_TARGET_Y) / (V.PLAY[3] - V.PLAY[1]) * self.VIEW_ON_MINIMAP[1])

    def set_view(self, i):
        """Left-click the minimap at view i's point. The same minimap pixel always gives the same
        camera, so stored screen positions stay valid, and the selection is untouched.
        Never call this while a placement/targeting cursor is active."""
        # (far views are always re-clicked: a stale "already there" once had the Guard Tower
        # routine clicking our own Altar at home instead of the forward towers)
        if i >= 2 or getattr(self, "view_dirty", True) or getattr(self, "cur_view", None) != i:
            self.click(*V.minimap_to_frac(*self.views[i]))
            time.sleep(0.15)
            self.cur_view, self.view_dirty = i, False

    def home_view(self):
        self.set_view(0)

    def find_townhall(self, guess=(0.5, 0.42)):
        """Click candidate points (nearest the guess first) until the panel says Town Hall."""
        pts = [(fx, fy) for fy in np.arange(0.1, 0.70, 0.05) for fx in np.arange(0.05, 0.96, 0.05)]
        pts.sort(key=lambda p: np.hypot(p[0] - guess[0], p[1] - guess[1]))
        for fx, fy in pts[:150]:
            if self._stop:
                return None
            self.click(fx, fy)
            time.sleep(0.12)
            if name_match(V.selected_name(self.snap()), "townhall"):
                # the first hit is somewhere on the model: probe around it and use the centre of
                # all points that select the hall
                hits = [(fx, fy)]
                for dx in np.arange(-0.12, 0.13, 0.04):
                    for dy in np.arange(-0.15, 0.16, 0.05):
                        q = (fx + dx, fy + dy)
                        if (dx, dy) == (0, 0) or not (0.03 < q[0] < 0.97 and 0.08 < q[1] < 0.7):
                            continue
                        self.click(*q)
                        time.sleep(0.06)
                        if name_match(V.selected_name(self.snap()), "townhall"):
                            hits.append(q)
                centre = float(np.mean([h[0] for h in hits])), float(np.mean([h[1] for h in hits]))
                # the probing clicks changed the selection: select the hall again (the caller
                # binds it to group 1 right after)
                for q in (centre, hits[0]):
                    self.click(*q)
                    time.sleep(0.1)
                    if name_match(V.selected_name(self.snap()), "townhall"):
                        break
                return centre
        return None

    def confirm_mine(self, blob):
        """The yellow gold pile sits at the foot of the mine, and right-clicking the pile itself
        is just a move order. Click around it (mostly above) until the panel says Gold Mine."""
        offs = [(0, -0.04), (0, -0.07), (-0.03, -0.06), (0.03, -0.06), (0, 0), (-0.05, -0.03),
                (0.05, -0.03), (0, -0.1), (-0.06, -0.08), (0.06, -0.08)]
        for dx, dy in offs:
            p = (blob[0] + dx, blob[1] + dy)
            self.click(*p)
            time.sleep(0.12)
            if name_match(V.selected_name(self.snap()), "mine"):
                self.log(f"gold mine confirmed at {p}")
                return p
        self.log(f"gold mine not confirmed; using {blob}")
        return blob

    def setup(self):
        self._refresh_window()
        self.keys("esc", "esc")          # keys() takes the focus first
        th_mm = mines = None
        for _ in range(60):              # wait for a freshly loaded game: 5/12 food and a sane minimap
            img = self.snap()
            r = V.read_resources(img)
            th_mm, mines = V.minimap_self(img), V.minimap_mines(img)
            near = th_mm and mines and min(np.hypot(m[0] - th_mm[0], m[1] - th_mm[1]) for m in mines) < 0.2
            if r.get("food") == 5 and r.get("food_cap") == 12 and near:
                break
            time.sleep(1)
        else:
            th_mm = None
        if not th_mm or not mines:
            raise RuntimeError(f"minimap read failed: base {th_mm} mines {mines}")
        # the bot finds its units by their health bars: check the option (War3 forgets it when it
        # was not closed cleanly) before anything else
        try:
            import menu
            opt = menu.ensure_gameplay_options(self.hwnd)
            self.log(f"gameplay options: {opt}")
        except Exception as e:
            self.log(f"gameplay options check failed: {e}")
            self.keys("esc", "esc")
        mine_mm = min(mines, key=lambda m: np.hypot(m[0] - th_mm[0], m[1] - th_mm[1]))
        # home camera: between the Town Hall and its gold mine so both are on screen
        self.home_mm = (th_mm[0] + 0.5 * (mine_mm[0] - th_mm[0]), th_mm[1] + 0.5 * (mine_mm[1] - th_mm[1]))
        # second view for extra building room: shifted from the hall away from the mine
        away = np.array(th_mm) - np.array(mine_mm)
        away = away / (np.linalg.norm(away) + 1e-9)
        alt = np.array(th_mm) + away * np.array([0.11, 0.07])
        self.views = [self.home_mm, (float(np.clip(alt[0], 0.13, 0.87)), float(np.clip(alt[1], 0.08, 0.92)))]
        # expansion: the nearest other gold mine; view 2 is centred on it
        others = sorted((m for m in mines if m != mine_mm), key=lambda m: np.hypot(m[0] - th_mm[0], m[1] - th_mm[1]))
        # (on the map played here the computer takes the bottom-left mine first, whichever corner
        # it starts in: every army sent there ran into its expansion, so that mine goes last)
        def _rank(m):
            if any(np.hypot(m[0] - sx, m[1] - sy) < 0.12 for sx, sy in self.KNOWN_STARTS):
                return 2                                   # the enemy's own start mine: never
            return 1 if np.hypot(m[0] - 0.08, m[1] - 0.95) < 0.12 else 0
        others.sort(key=_rank)
        others = [m for m in others if _rank(m) < 2] or others
        self.exp_mine_mm = others[0] if others else None
        self.exp_candidates = others[:3]
        # the mine the computer takes as its own second base (see _rank): the first target of an
        # attack, since a lone hall with a few defenders is softer than its main base and half
        # of its gold comes from there
        self.enemy_exp_mm = next((tuple(m) for m in others[1:] if _rank(m) == 1), None)
        self.enemy_pts = []           # minimap points where enemy units were seen (expansion choice)
        if self.exp_mine_mm:
            # a minimap click on the mine itself puts it near the middle of the screen (tested on a
            # corner mine; aiming further toward the map centre pushed it behind the console)
            self.views.append(tuple(self.exp_mine_mm))
        self.cam = th_mm
        self.log(f"minimap: base {th_mm} mine {mine_mm} home view {self.home_mm}")
        self.view_dirty = True
        self.home_view()
        time.sleep(0.4)
        self.home = self.find_townhall(self.mm_to_screen(*th_mm))
        if not self.home:
            raise RuntimeError("could not find the Town Hall")
        self.keys("ctrl+1")   # never Esc with a building selected: Esc cancels its queue/construction
        self.log(f"town hall at {self.home}")
        self.hover(0.1, 0.87)            # cursor onto the minimap so no tooltip hides the mine
        time.sleep(0.3)
        img = self.snap()
        self.save_debug(img, "setup")
        blob = V.find_gold_mine(img) or self.mm_to_screen(*mine_mm)
        self.mine = self.confirm_mine(blob)
        self.tree_cands = V.tree_candidates(img, self.home, avoid=[self.mine], n=60, spacing=0.025)
        self.tree = None          # set once a candidate is confirmed with the Gather command
        self.spots = [(0, p) for p in V.build_spots(img, self.home, self.mine)]
        # spots from the second view, skipping any that the home view already covers
        self.set_view(1)
        self.hover(0.1, 0.87)
        time.sleep(0.3)
        img1 = self.snap()
        self.save_debug(img1, "setup_view1")
        th1, mine1 = self.mm_to_screen(*th_mm, view=1), self.mm_to_screen(*mine_mm, view=1)
        for p in V.build_spots(img1, th1, mine1):
            mx, my = self.screen_to_mm(*p, view=1)
            hx, hy = self.mm_to_screen(mx, my, view=0)
            if not (0.03 < hx < 0.97 and 0.08 < hy < 0.7):
                self.spots.append((1, p))
        self.home_view()
        self.mine_mm, self.outer_views, self.blocked = mine_mm, [], {}
        self.log(f"mine {self.mine} spots {len(self.spots)} (view1 {sum(v == 1 for v, _ in self.spots)}) views {self.views}")

        # enemy start is assumed to mirror ours through the map centre (true for most melee maps)
        ex, ey = 1 - self.cam[0], 1 - self.cam[1]
        self.targets = [(ex, ey), (1 - self.cam[0], self.cam[1]), (self.cam[0], 1 - self.cam[1]), (0.5, 0.5)]
        self.target_i = 0
        self.targets[0] = self.enemy_hall()      # known start pairs: the mirror is ~0.06 off
        if self.insane and self.enemy_exp_mm:
            self.targets.insert(0, self.enemy_exp_mm)
        d = np.array([ex - self.cam[0], ey - self.cam[1]])
        d = d / (np.linalg.norm(d) + 1e-9)
        # rally: the free build spot that is most toward the enemy, not too far from the hall
        home_spots = [p for v, p in self.spots if v == 0]
        cands = [p for p in home_spots if np.hypot(p[0] - self.home[0], p[1] - self.home[1]) < 0.35
                 and 0.15 < p[0] < 0.85 and 0.15 < p[1] < 0.62]
        self.rally = max(cands or home_spots, key=lambda p: np.dot(np.array(p) - self.home, d))
        self._reserve(0, self.rally, 0.14)
        self.log(f"rally {self.rally} targets {self.targets}")

        # all starting peasants to gold, Town Hall rally to trees, queue peasants
        self.drag(0.02, 0.08, 0.98, 0.70)
        self.click(*self.mine, button="right")
        self.gold_workers = 5
        self.peasants = 5
        self.group(1)
        # first new peasant rallies to open ground and goes idle; the idle handler then uses it
        # to find a real tree (Gather-validated) and repoints the rally there
        self.click(*self.rally, button="right")
        self.keys("p")
        self.peasants += 1
        self.last_peasant = time.time()
        self.init_camps()

    # ------------------------------------------------------------- creeps ---

    def _toggle_creeps(self):
        self.click(*V.CREEP_TOGGLE)
        time.sleep(0.25)

    def init_camps(self):
        """Find out whether the minimap creep display is on, read the camps, leave it off (the
        coloured camp discs would otherwise look like enemy units to the minimap readers)."""
        a = self.snap()
        self._toggle_creeps()
        b = self.snap()
        ab, ba = V.minimap_camps(b, a), V.minimap_camps(a, b)
        if len(ab) >= len(ba):        # the click turned the display on: turn it off again
            self.camps = ab
            self._toggle_creeps()
        else:                         # it was on and the click turned it off
            self.camps = ba
        self.camps = [c for c in self.camps if np.hypot(c[0] - self.cam[0], c[1] - self.cam[1]) > 0.08]
        self.creep_tgt, self.creep_skip = None, []
        # dark terrain pixels that look like creep dots, per camp (subtracted in camp_gone)
        self.navy_base = {(round(c[0], 3), round(c[1], 3)): V.neutral_pixels(a, c[0], c[1], 0.11) for c in self.camps}
        self.log(f"creep camps: {[(round(x, 2), round(y, 2), l) for x, y, l in self.camps]}")

    def read_camps(self):
        """Camps now shown, or None if the read failed. Two toggles give one frame with the
        display on and one with it off; which is which is decided by which shows more camps (so a
        display left on by mistake doesn't make every camp look cleared), and it is left off."""
        a = self.snap()
        self._toggle_creeps()
        b = self.snap()
        self._toggle_creeps()
        ab, ba = V.minimap_camps(b, a), V.minimap_camps(a, b)
        if len(ba) > len(ab):          # it was on: a is the "on" frame and it is on again now
            self._toggle_creeps()
            ab = ba
        return ab or None

    def camp_gone(self, x, y):
        """True when the camp at (x, y) is dead: its disc is not drawn with the creep display on,
        AND no creep dots stand there. (A camp we can see is drawn as dark dots for its creeps
        instead of the disc; "disc gone" alone called the expansion's guards dead the moment the
        army came into sight of them, and three worker crews walked into the live camp.)"""
        a = self.snap()
        self._toggle_creeps()
        b = self.snap()
        self._toggle_creeps()
        pa, pb = V.camp_marker_pixels(b, a, x, y), V.camp_marker_pixels(a, b, x, y)
        na, nb = len(V.minimap_camps(a, b)), len(V.minimap_camps(b, a))
        if na > nb:                        # the display was on in frame a (and is on again): off
            self._toggle_creeps()
        if na + nb == 0:
            return False                   # the toggle didn't work: no information
        base = getattr(self, "navy_base", {}).get((round(x, 3), round(y, 3)), 0)
        # (r = 0.11: the creeps stand and fight up to 0.1 away from the camp's marker)
        dots = max(V.neutral_pixels(a, x, y, 0.11), V.neutral_pixels(b, x, y, 0.11)) - base
        gone = max(pa, pb) < 3 and dots < 8
        if max(pa, pb) < 3 and self.debug_shots and self.every("campgone_shot", 10):
            self.save_debug(a, "campgone_a")
            self.save_debug(b, "campgone_b")
            self.log(f"camp check ({x:.2f}, {y:.2f}): disc gone, creep dots {dots} -> {'dead' if gone else 'alive (in sight)'}")
        return gone

    def creeps_off(self):
        """Make sure the creep-camp display ends up off (its discs confuse the other minimap
        readers)."""
        time.sleep(0.15)
        if V.creep_display_on(self.snap()):
            self._toggle_creeps()
            self.log("creep display was left on: turned off")

    def camp_near(self, pt, r=0.12):
        near = [c for c in self.camps if np.hypot(c[0] - pt[0], c[1] - pt[1]) < r]
        return min(near, key=lambda c: np.hypot(c[0] - pt[0], c[1] - pt[1])) if near else None

    def creep(self, army_food):
        """Between attack waves the hero and the army clear neutral camps for experience (weak
        ones first, stronger ones as the army grows), and the camp guarding the expansion mine
        before the second Town Hall is built."""
        # like the built-in AI: start once the hero has two footmen with him (army food ~9)
        if (self.no_creep or not self.hero_queued or time.time() - self.hero_queued < 60 or not self.camps
                or army_food < 9 or time.time() < getattr(self, "creep_hold", 0)):
            return
        # (the army used to stay at the towers from 8 minutes on against Insane; now it always has
        # a job outside: camps, the expansion's guards, or the enemy)
        if self.insane and not getattr(self, "hero_retreat", False) and not self.heroes_fit():
            # no hero to go with the troops (dead, being revived): everybody waits at home
            if self.creep_tgt:
                self.home_view()
                self.army_order(self.rally, attack=False)
                self.log(f"creeping paused at {self.creep_tgt[:2]} (no hero alive)")
                self.creep_tgt = None
            return
        if getattr(self, "hero_retreat", False):
            if self.creep_tgt:
                # the hero is going home to heal: bring the army back too and try again later
                self.home_view()
                self.army_order(self.rally, attack=False)
                self.heroes_order(self.rally, attack=False)     # the other heroes come home too
                self.log(f"creeping paused at {self.creep_tgt[:2]} (hero hurt)")
                if self.exp_mine_mm and self.creep_tgt == self.camp_near(self.exp_mine_mm):
                    self.exp_camp_fails = getattr(self, "exp_camp_fails", 0) + 1
                    self.exp_recall_crew("the try at the guards failed")
                self.creep_tgt = None
            return
        if self.creep_tgt and self.every("camp_check", 15):
            x, y, _ = self.creep_tgt
            gone = self.camp_gone(x, y)
            self.camp_miss = getattr(self, "camp_miss", 0) + 1 if gone else 0
            walk = np.hypot(x - self.cam[0], y - self.cam[1]) / 0.0125      # s, at footman speed
            if self.camp_miss >= 2 and time.time() - self.creep_since > 15 + 0.7 * walk:   # seen gone twice
                self.camp_miss = 0
                self.log(f"camp cleared at ({x:.2f}, {y:.2f})")
                was_exp = bool(self.exp_mine_mm) and self.creep_tgt == self.camp_near(self.exp_mine_mm)
                self.camps = [c for c in self.camps if np.hypot(c[0] - x, c[1] - y) >= 0.04]
                self.creep_tgt = None
                if was_exp:
                    # the expansion mine's guards are dead: the army stays there and covers the
                    # builder; the Town Hall is placed as soon as its 385 gold is there
                    self.exp_cleared, self.exp_cleared_t = True, time.time()
                    self.log("expansion mine is clear: Town Hall next, the army holds the mine")
                    return
            elif time.time() - self.creep_since > 180:
                self.log(f"camp at ({x:.2f}, {y:.2f}) taking too long; skipping it")
                if self.creep_tgt != (self.camp_near(self.exp_mine_mm) if self.exp_mine_mm else None):
                    self.creep_skip.append(self.creep_tgt)
                else:
                    self.exp_camp_fails = getattr(self, "exp_camp_fails", 0) + 1
                self.creep_tgt = None
        if not self.creep_tgt:
            # the built-in AI creeps camps up to 0.8 x its force (hero 4, footman 2, rifleman 3,
            # knight 5...), i.e. roughly: green with hero + 2 footmen, orange from ~19 army food,
            # red from ~31
            allowed = 1 + (army_food >= 19) + (army_food >= 31)
            if self.rush and not getattr(self, "pushed", False):
                allowed = 1                       # quick XP on weak camps only before the push
            exp_camp = self.camp_near(self.exp_mine_mm) if self.exp_mine_mm else None
            exp_due = self.insane and self.built["vault"] and not self.built["townhall2"]
            # (against Insane the expansion mine is a far corner of the map: only a 40-food army
            # goes there, a smaller one gets picked apart on the way)
            if exp_camp and self.built["barracks"] >= 1 and self.gate_open() and self.fort_ok() and (
                    army_food >= self.exp_need() if self.insane else (army_food >= 31 or exp_due and army_food >= 16)):
                # the expansion comes first: its guards are the target whatever their level
                cands = [exp_camp]
            else:
                eh = self.enemy_hall()
                cands = [c for c in self.camps if c[2] <= allowed and c not in self.creep_skip
                         and not self.enemy_near(c[:2], r=0.18)    # not next to the enemy base
                         and not (self.insane and np.hypot(c[0] - eh[0], c[1] - eh[1]) < 0.42)]
                if self.insane and exp_camp and not self.fort_ok():
                    # the expansion's guards are only taken on with the towers standing (they
                    # slipped in here as an ordinary level-3 camp)
                    cands = [c for c in cands if c != exp_camp]
                if self.insane or self.rush:
                    # against Insane the army must be home when its waves come: only camps close
                    # to the base (the others cost the hero and the footmen in the last games)
                    reach = 0.5 if army_food < 30 else 1.5      # (was 0.38 / 0.6: mostly "stay home")
                    if self.insane and not self.gate_open():
                        # before the first attack: camps near the base only, nearer still when
                        # the attack is due (from 14 minutes); never the expansion's guards
                        reach = 0.45 if time.time() - self.t0 < 840 else 0.3
                        cands = [c for c in cands if c != exp_camp]
                    cands = [c for c in cands if np.hypot(c[0] - self.cam[0], c[1] - self.cam[1]) < reach]
            if not cands:
                return
            if exp_camp in cands:
                tgt = exp_camp
            else:
                tgt = min(cands, key=lambda c: np.hypot(c[0] - self.cam[0], c[1] - self.cam[1]) + 0.15 * c[2])
            self.creep_tgt, self.creep_since = tgt, time.time()
            self.timers["creep_order"] = 0
            self.log(f"creeping: camp level {tgt[2]} at ({tgt[0]:.2f}, {tgt[1]:.2f}), army food {army_food}")
        if (self.exp_mine_mm and self.creep_tgt == self.camp_near(self.exp_mine_mm)
                and time.time() - self.creep_since > 15 and self.every("expfight_shot", 8)):
            # a look at the fight for the expansion mine (kept in the log folder): what guards it
            # and how the army does against them
            self.click(*V.minimap_to_frac(*self.creep_tgt[:2]))
            self.view_dirty = True
            time.sleep(0.3)
            self.save_debug(self.snap(), f"expfight_{int(time.time() - self.t0):05d}")
            self.home_view()
        self.summon_elemental()
        if self.every("creep_order", 10):
            # the troops go first; the hero only goes with them, never alone
            p = V.minimap_to_frac(*self.creep_tgt[:2])
            # the expansion's guards are across the map: units that attack-move there arrive one
            # by one and die one by one (30 army food came back as 9). So everyone first walks to
            # a point short of the camp and only attacks once the group has had time to gather.
            staging = (self.insane and self.exp_mine_mm and self.creep_tgt == self.camp_near(self.exp_mine_mm)
                       and time.time() - self.creep_since < self.EXP_STAGE_SECS)
            p_hero = p
            if staging:
                # (the creeps stand up to 0.1 away from the camp's marker: at 0.10 short of it the
                # Mountain King, first to arrive, was inside their reach and died alone in 16 s.
                # Troops gather 0.15 short, the heroes behind them.)
                c, me = np.array(self.creep_tgt[:2]), np.array(self.cam)
                u = (me - c) / (np.linalg.norm(me - c) + 1e-9)
                p = V.minimap_to_frac(*(c + 0.15 * u))
                p_hero = V.minimap_to_frac(*(c + 0.21 * u))
            elif not getattr(self, "exp_charge_logged", None) == self.creep_since and self.exp_mine_mm \
                    and self.creep_tgt == self.camp_near(self.exp_mine_mm):
                self.exp_charge_logged = self.creep_since
                self.log("expansion guards: the army is gathered, attacking")
                if (not getattr(self, "exp_crew", 0) and not getattr(self, "exp_builder_sent", None)
                        and not self.built["townhall2"] and not getattr(self, "fort", None)):
                    # the hall crew sets off now and waits a little short of the camp: it is
                    # there when the guards fall, with the army still around it
                    self.exp_send_crew(staging=True)

            def go(hero=False):
                if staging:
                    self.click(*(p_hero if hero else p), button="right")
                else:
                    self.keys("a")
                    self.click(*p)
            troops = False
            if getattr(self, "army_grouped", False):
                for g in (GROUP["army"], GROUP["army2"]):
                    self.group(g)
                    time.sleep(0.08)
                    if not V.card_empty(self.snap()):
                        go()
                        troops = True
            rx, ry = self.rally
            self.home_view()
            self.drag(rx - 0.1, ry - 0.13, rx + 0.1, ry + 0.13)
            img = self.snap()
            if not V.card_empty(img) and V.selected_name(img) == "":
                # several new units wait at the rally point: they go together (a lone unit
                # walking after the army just dies on the way)
                go()
                troops = True
            if self.every("role_bind", 30) and self.bind_army():   # ...and get sorted into 3 / 9
                self.army_order(p, attack=not staging)
                troops = True
            if troops:
                # every hero goes with the troops (the second and third used to get no orders
                # at all and stood at the rally point for the whole game)
                for i in self.heroes_fit():
                    self.keys(f"f{i + 1}")
                    go(hero=True)
            elif not troops:
                # no supporting units: call the heroes back and wait
                self.home_view()
                self.heroes_order(self.rally, attack=False)
                self.log("creeping on hold: no troops to go with the hero")
                self.creep_tgt = None
                self.creep_hold = time.time() + 12      # (it used to retry every second)

    # ------------------------------------------------------------ building ---

    used = None

    def _reserve(self, view, p, r):
        """Reserve a screen-space radius r around spot p (stored in minimap coords so that
        overlapping views agree)."""
        self.used = self.used or []
        self.used.append((self.screen_to_mm(*p, view=view), r * self.VIEW_ON_MINIMAP[0]))

    def _free(self, view, p):
        mx, my = self.screen_to_mm(*p, view=view)
        k = getattr(self, "space_k", 1.0)
        return all(np.hypot(mx - q[0], (my - q[1]) * 1.6) > r * k for q, r in (self.used or []))

    # Builders come from a box on the lumber or mining lane. The idle-worker button (F8) is not
    # used for this because it also jumps the camera, which would break every stored position.
    # Builders only ever come from the lumber crew (or idle peasants): exactly five peasants stay on
    # gold. The mining lane and the Town Hall drop-off area are never boxed for builders, since both
    # catch miners.
    # (wood-cutters drift deeper into the forest as trees fall, hence the larger and farther boxes)
    LANES = [("builder", 0, 0), ("pick", 0, 0), ("wood", 1.0, 0.09), ("wood", 0.55, 0.08), ("wood", 0.8, 0.1), ("wood", 1.0, 0.16),
             ("wood", 1.25, 0.14), ("wood", 0.7, 0.12), ("side", 0, 0), ("seek", 0, 0), ("idle", 0, 0)]
    # small boxes that catch a single worker, for moving one between gold and lumber
    GOLD_LANE, WOOD_ONE = ("gold", 0.55, 0.03), ("wood", 1.0, 0.03)

    BUILDING_KEYS = ("townhall", "barracks", "altar", "blacksmith", "sanctum", "lumbermill", "tower",
                     "vault", "farm", "keep", "castle", "aviary")

    def has_peasant(self, img):
        """The selection holds a worker: a single peasant, or several units (no single name shown)
        that are not one building. A box with no units in it selects a building inside it instead,
        which must never count as a builder."""
        if V.card_empty(img):
            return False
        name = V.selected_name(img)
        if name_match(name, "peasant"):
            return True
        if any(name_match(name, k) for k in self.BUILDING_KEYS):
            return False
        return name == ""          # several units selected (the build menu step checks for peasants)

    def in_mining_zone(self, x, y, view=0):
        """True for a screen point on the miners' ground: the strip between the Town Hall and the
        gold mine and the ground around the mine. Nobody standing there is ever taken as a
        builder (in one base layout the builder search emptied the mine in two minutes)."""
        if view != 0:
            x, y = self.mm_to_screen(*self.screen_to_mm(x, y, view=view), view=0)
        return (V._seg_dist((x, y), self.home, self.mine) < 0.16
                or np.hypot(x - self.mine[0], y - self.mine[1]) < 0.2)

    def open_sites(self, view=0):
        """Screen positions (in camera view `view`) of buildings that may still be under
        construction: placed and not confirmed, found unfinished by the repair check, or placed
        in the last 100 s. Nobody standing at one of them is taken for another job: with the
        miners off limits the few early lumber workers were pulled off the Altar three times
        and the hero came at 3:57 instead of 2:30."""
        def here(v, p):
            return p if v == view else self.mm_to_screen(*self.screen_to_mm(*p, view=v), view=view)
        sites = [here(b["view"], b["pos"]) for b in self.pending if b["view"] != 2]
        sites += [here(v, p) for (k, v, p) in getattr(self, "stalled", {}) if v != 2]
        sites += [here(v, p) for (v, p), t in getattr(self, "site_time", {}).items()
                  if time.time() - t < 100 and v != 2]
        return sites

    def select_builder(self, attempt, lane_def=None, bind=True):
        got = self._select_builder(attempt, lane_def)
        lane = (lane_def or self.LANES[attempt])[0]
        if got and bind and lane not in ("builder",) and lane_def is None:
            # a single peasant found another way becomes the dedicated builder (group 8)
            if name_match(V.selected_name(self.snap()), "peasant"):
                self.keys(f"ctrl+{GROUP['builder']}")
                self.log("new builder peasant -> group 8")
        return got

    def _select_builder(self, attempt, lane_def=None):
        lane, t, half = lane_def or self.LANES[attempt]
        if lane == "idle":
            # idle-worker key, then put the camera back (the selection survives a minimap click)
            if not V.idle_worker_shown(self.snap()):
                return None
            self.keys("f8")
            self.view_dirty = True
            time.sleep(0.2)
            self.home_view()
            return "wood" if name_match(V.selected_name(self.snap()), "peasant") else None
        if lane == "builder":
            # the dedicated builder peasant (control group 8) - unless it is still putting up the
            # last building (a Human building stops growing when its peasant walks away)
            if time.time() < getattr(self, "builder_busy", 0):
                return None
            self.group(GROUP["builder"])
            time.sleep(0.1)
            return "wood" if name_match(V.selected_name(self.snap()), "peasant") else None
        if lane == "pick":
            # click units in the home view (found by their health bars) until one is a peasant,
            # skipping the mine-hall path so a miner is never taken
            img = self.snap()
            # construction sites in this (home) view: placed buildings not confirmed yet, and
            # those the repair check found unfinished
            # (sites placed from another camera view count too, moved into this view's screen
            # coordinates: the Barracks is usually placed from view 1, and its builder used to be
            # picked for the next farm - "barracks construction had stalled" in every game)
            sites = self.open_sites(0)
            for x, y in V.unit_positions(img)[:25]:
                if (self.in_mining_zone(x, y)
                        or any(np.hypot(x - sx, y - sy) < 0.12 for sx, sy in sites)):
                    continue
                self.click(x, y)
                time.sleep(0.08)
                if name_match(V.selected_name(self.snap()), "peasant"):
                    return "wood"
            return None
        if lane == "seek":
            # look for a unit at the tree line (health bar next to trees) in the home view, then
            # the second view, and box it; accept it only if it is a peasant
            for view in (0, 1):
                self.set_view(view)
                time.sleep(0.15)
                img = self.snap()
                avoid = [self.mm_to_screen(*self.mine_mm, view=view), self.mm_to_screen(*self.cam, view=view)]
                sites = self.open_sites(view)
                for x, y in V.wood_workers(img, avoid):
                    if self.in_mining_zone(x, y, view):
                        continue               # trees stand next to the mine too: that is a miner
                    if any(np.hypot(x - sx, y - sy) < 0.12 for sx, sy in sites):
                        continue               # busy at a construction site
                    self.drag(x - 0.025, y - 0.04, x + 0.025, y + 0.03)
                    time.sleep(0.1)
                    if name_match(V.selected_name(self.snap()), "peasant"):
                        self.home_view()
                        return "wood"
            self.home_view()
            return None
        if lane == "side":
            # the whole forest side of the home view (beyond the mine), where the wood-cutters
            # spread out along the tree line
            tx = (self.tree or self.home)[0]
            edge = min(self.mine[0], self.home[0]) - 0.06 if tx < self.home[0] else max(self.mine[0], self.home[0]) + 0.06
            x0, x1 = (0.0, edge) if tx < self.home[0] else (edge, 1.0)
            if any(x0 - 0.05 < sx < x1 + 0.05 and 0.02 < sy < 0.75 for sx, sy in self.open_sites(0)):
                return None                # a builder is at work in that box
            self.drag(x0, 0.06, x1, 0.71)
            time.sleep(0.08)
            return "wood" if self.has_peasant(self.snap()) else None
        if lane == "hall":
            # workers dropping off resources crowd around the Town Hall
            hx, hy = self.home
            self.drag(hx - half, hy - half * 1.3, hx + half, hy + half * 1.3)
            time.sleep(0.08)
            img = self.snap()
            # a box with no units selects the hall itself; only accept peasants
            if V.card_empty(img) or name_match(V.selected_name(img), "townhall"):
                return None
            return "wood"
        a = np.array(self.home)
        if lane != "gold" and not self.tree:
            return None                # (no tree known: the box used to go to the mine instead)
        b = np.array(self.mine if lane == "gold" else self.tree)
        m = a + (b - a) * t
        if lane != "gold" and self.in_mining_zone(m[0], m[1]):
            return None
        if lane != "gold" and any(abs(sx - m[0]) < half + 0.05 and abs(sy - m[1]) < half * 1.3 + 0.06
                                  for sx, sy in self.open_sites(0)):
            return None                    # a builder is at work in that box
        self.drag(m[0] - half, m[1] - half * 1.3, m[0] + half, m[1] + half * 1.3)
        time.sleep(0.08)
        return lane if self.has_peasant(self.snap()) else None

    def add_expansion_spots(self):
        """Building spots around the second Town Hall (camera view 2), for its towers."""
        self.keys("esc")
        self.set_view(2)
        self.hover(0.1, 0.87)
        time.sleep(0.3)
        img = self.snap()
        th2 = next((p for v, p in self.bpos.get("townhall2", [])), (0.5, 0.4))
        mine = V.find_gold_mine(img) or (0.47, 0.42)
        for p in V.build_spots(img, th2, mine):
            self.spots.append((2, p))
        # ...and a ring around the hall itself (the grid found four spots at a corner mine and
        # the game refused them all: "no valid spot for tower2" for the rest of the game)
        mine2 = (0.51, 0.38)
        for r in (0.14, 0.19, 0.24):
            for k in range(12):
                a = 2 * np.pi * k / 12
                q = (float(th2[0] + r * np.cos(a)), float(th2[1] + r * 1.25 * np.sin(a)))
                if (0.05 < q[0] < 0.95 and 0.12 < q[1] < 0.68 and V._seg_dist(q, th2, mine2) > 0.1
                        and np.hypot(q[0] - mine2[0], q[1] - mine2[1]) > 0.17):
                    self.spots.append((2, q))
        self.home_view()
        self.log(f"expansion spots: {sum(v == 2 for v, _ in self.spots)}")
        self.keys("b", BUILD_KEY["tower2"], gap=0.12)    # back into placement for the caller

    def add_outer_view(self):
        """A new camera view farther out from the Town Hall (away from the mine first, then to the
        sides) with its own building spots, for when the ground near the base is full or blocked.
        -> the new view index, or None when there is no room left to try."""
        th, mine = np.array(self.cam), np.array(self.mine_mm)
        away = th - mine
        away = away / (np.linalg.norm(away) + 1e-9)
        side = np.array([-away[1], away[0]])
        for off in (away * 0.2, side * 0.17, -side * 0.17, away * 0.17 + side * 0.13,
                    away * 0.17 - side * 0.13, away * 0.3, side * 0.26, -side * 0.26,
                    away * 0.28 + side * 0.2, away * 0.28 - side * 0.2):
            c = np.clip(th + off, 0.1, 0.9)
            if any(np.hypot(c[0] - v[0], c[1] - v[1]) < 0.07 for v in self.views):
                continue
            k = len(self.views)
            self.views.append((float(c[0]), float(c[1])))
            self.set_view(k)
            self.hover(0.1, 0.87)
            time.sleep(0.3)
            img = self.snap()
            self.save_debug(img, f"outer_view{k}")
            n = 0
            for p in V.build_spots(img, self.mm_to_screen(*th, view=k), self.mm_to_screen(*mine, view=k)):
                mx, my = self.screen_to_mm(*p, view=k)
                # only ground that the home views don't already cover
                if all(not (0.03 < fx < 0.97 and 0.08 < fy < 0.7)
                       for fx, fy in (self.mm_to_screen(mx, my, view=0), self.mm_to_screen(mx, my, view=1))):
                    self.spots.append((k, p))
                    n += 1
            self.home_view()
            if n:
                self.outer_views.append(k)
                self.log(f"outer building view {k} at {tuple(round(a, 2) for a in c)}: {n} spots")
                return k
        return None

    def _mm_dist(self, a, b):
        return float(np.hypot(a[0] - b[0], (a[1] - b[1]) * 1.6))

    def forest_mm(self):
        """Minimap position of the trees the lumber workers use: the tree they were last sent to,
        else the nearest forest patch found at the start."""
        t = self.tree or getattr(self, "last_tree", None) or (self.tree_cands[0] if self.tree_cands else None)
        return self.screen_to_mm(*t, view=0) if t else None

    def build(self, kind):
        self.hero_guard()
        self.home_view()
        for attempt in range(len(self.LANES)):
            lane = self.select_builder(attempt)
            if not lane:
                continue
            self.keys("b", BUILD_KEY[kind], gap=0.12)
            time.sleep(0.1)
            for _ in range(2):
                if V.in_placement_mode(self.snap()):
                    break
                # the box also caught soldiers, whose card is shown first: Tab moves the card to the
                # next unit type in the selection (the peasants)
                self.keys("esc", "tab", "b", BUILD_KEY[kind], gap=0.12)
                time.sleep(0.1)
            if not V.in_placement_mode(self.snap()):
                # hotkey didn't work: open the build menu again and click the card cell instead
                self.keys("esc", "b", gap=0.12)
                r, c = BUILD_CELL[kind]
                self.click(V.CARD_COLS[c], V.CARD_ROWS[r])
                time.sleep(0.12)
                if not V.in_placement_mode(self.snap()):
                    self.keys("esc", "esc")
                    if "不够" in V.message_text(self.snap()):    # "not enough gold/lumber"
                        self.log(f"not enough resources for {kind}")
                        return False
                    continue
            views = [2] if kind == "tower2" else [0, 1] + list(self.outer_views)
            forest = self.forest_mm() if kind == "lumbermill" else None
            if forest:
                # user rule: the Lumber Mill goes as close to the forest as possible (short trips
                # for the lumber workers). Start with the camera view whose nearest free spot is
                # closest to the trees being cut.
                def near(v):
                    d = [self._mm_dist(self.screen_to_mm(*q, view=v), forest)
                         for vv, q in self.spots if vv == v and self._free(v, q)]
                    return min(d) if d else 9
                views.sort(key=near)
            if kind == "tower2" and not any(v == 2 for v, _ in self.spots):
                self.add_expansion_spots()
            tried_outer = False
            i = 0
            while True:
                if i >= len(views):
                    if tried_outer or kind == "tower2" or (kind == "tower" and self.insane):
                        break                      # (expansion towers only at the expansion,
                                                   #  home towers only around the hall)
                    # everything near the base is full or blocked: build farther out
                    tried_outer = True
                    self.keys("esc")              # leave placement before moving the camera
                    k = self.add_outer_view()
                    if k is None:
                        break
                    views.append(k)
                view = views[i]
                i += 1
                now = time.time()
                free = [p for v, p in self.spots if v == view and self._free(v, p)
                        and now - self.blocked.get((v, p), 0) > 120]
                if kind == "vault" and view == 0:
                    # the shop sells only to a hero standing next to it: put it where the hero
                    # walks home to (the middle of the home view)
                    free.sort(key=lambda p: np.hypot(p[0] - 0.5, p[1] - 0.4))
                if forest:
                    free.sort(key=lambda q: self._mm_dist(self.screen_to_mm(*q, view=view), forest))
                    t = self.tree or getattr(self, "last_tree", None)
                    if view == 0 and t:
                        # right at the tree line first: points a little way from the tree the
                        # workers cut, toward the Town Hall and to both sides (the game refuses
                        # what does not fit). The grid spots keep clear of the forest, and the
                        # mill once ended up half a screen away from the trees.
                        d = np.array(self.home) - np.array(t)
                        d = d / (np.linalg.norm(d) + 1e-9)
                        perp = np.array([-d[1], d[0]])
                        edge = [tuple(float(v) for v in np.array(t) + a * d + b * perp)
                                for a in (0.1, 0.13, 0.16) for b in (0, 0.07, -0.07, 0.13, -0.13)]
                        edge = [q for q in edge if 0.06 < q[0] < 0.94 and 0.12 < q[1] < 0.66
                                and not self.in_mining_zone(*q) and self._free(0, q)]
                        free = edge + free
                if kind == "tower" and self.insane:
                    # towers stand together around the Town Hall, on the side the army gathers
                    # on: within a third of a screen of the hall, so they cover each other and
                    # the buildings (they used to end up in far-off building views, alone)
                    rally_mm = self.screen_to_mm(*self.rally, view=0)
                    mid = ((self.cam[0] + rally_mm[0]) / 2, (self.cam[1] + rally_mm[1]) / 2)
                    free = [q for q in free if self._mm_dist(self.screen_to_mm(*q, view=view), self.cam) < 0.13]
                    free.sort(key=lambda q: self._mm_dist(self.screen_to_mm(*q, view=view), mid))
                elif kind == "tower" and view == 0:
                    # towers guard the way in: next to the rally point, where the army gathers
                    free.sort(key=lambda p: np.hypot(p[0] - self.rally[0], p[1] - self.rally[1]))
                free = free[:32 if forest else 20]
                if not free:
                    continue
                if view != 0:
                    # leave placement mode before moving the camera (a minimap click while
                    # placing would place the building there), then re-enter it
                    self.keys("esc")
                    self.set_view(view)
                    self.keys("b", BUILD_KEY[kind], gap=0.12)
                    time.sleep(0.1)
                    if not V.in_placement_mode(self.snap()):
                        self.keys("esc", "esc")
                        break
                for p in free:
                    self.click(*p)
                    time.sleep(0.25)
                    if V.in_placement_mode(self.snap()):
                        self.blocked[(view, p)] = time.time()   # refused: skip it for a while
                    else:
                        self._reserve(view, p, 0.15 if kind in BIG else 0.09 if kind == "farm" else 0.08)   # roomy: keeps walking lanes open
                        self.pending.append({"kind": kind, "pos": p, "view": view, "t": time.time()})
                        self.site_time = getattr(self, "site_time", {})
                        self.site_time[(view, p)] = time.time()
                        # queue the builder straight back to the resource it came from
                        self.home_view()
                        # (never the mine for a lumber worker: with no tree known, "self.tree or
                        # self.mine" put every builder on gold - twelve miners and 50 lumber in
                        # one game. With no tree it just goes idle and the idle handler finds one.)
                        back = self.mine if lane == "gold" else (self.tree or getattr(self, "last_tree", None))
                        if back:
                            self.click(*back, button="right", mods=("shift",))
                        if kind == "farm":
                            self.farm_times = getattr(self, "farm_times", []) + [time.time()]
                        if lane == "wood" and name_match(V.selected_name(self.snap()), "peasant"):
                            # build times at Slow game speed, with a margin
                            secs = {"farm": 60, "tower": 60, "tower2": 60}.get(kind, 150)
                            self.builder_busy = time.time() + secs
                        self.log(f"placed {kind} at {p} view {view} (builder: {self.LANES[attempt][0]})")
                        return True
            self.keys("esc", "esc")
            self.home_view()
            self.log(f"no valid spot for {kind}")
            if kind != "tower2" and getattr(self, "space_k", 1.0) > 0.55:
                # the base is full at the roomy spacing (a corner base has little ground):
                # pack the buildings closer; the game itself refuses real overlaps
                self.space_k = round(getattr(self, "space_k", 1.0) - 0.15, 2)
                self.blocked = {}
                self.log(f"building room: spacing factor now {self.space_k}")
            return False
        self.log(f"no builder for {kind}")
        return False

    def note_enemy(self, pt):
        pts = getattr(self, "enemy_pts", [])
        pts.append((float(pt[0]), float(pt[1]), time.time()))
        self.enemy_pts = pts[-40:]
        self.check_expansion_mine()

    def retarget_bases(self):
        """Attack targets in order: mines the enemy was seen on (its expansions), its start
        location, the remaining corners - never the mine we took ourselves (the first target
        used to be "the mine the computer usually takes", which in one game was our own)."""
        mine = getattr(self, "exp_mine_mm", None)
        ours = lambda t: bool(mine) and np.hypot(t[0] - mine[0], t[1] - mine[1]) < 0.12
        hall = self.enemy_hall()
        held = [tuple(m) for m in getattr(self, "exp_candidates", [])
                if not ours(m) and self.enemy_near(m) and np.hypot(m[0] - hall[0], m[1] - hall[1]) > 0.12]
        rest = [tuple(t) for t in self.targets
                if not ours(t) and all(np.hypot(t[0] - h[0], t[1] - h[1]) > 0.08 for h in held + [hall])]
        new = held + [tuple(hall)] + rest
        if new != [tuple(t) for t in self.targets]:
            self.targets, self.target_i = new, 0
            self.log(f"attack targets now {[tuple(round(float(a), 2) for a in t) for t in new]}")

    def enemy_near(self, mm, r=0.22, n=2):
        """True when enemy units were seen near this minimap point at least n times (a start
        location the enemy owns shows its units again and again; a passing hero only once)."""
        return sum(np.hypot(x - mm[0], y - mm[1]) < r for x, y, _ in getattr(self, "enemy_pts", [])) >= n

    def check_expansion_mine(self):
        """Never expand onto the enemy's own start location (on a four-player map the 'nearest
        other mine' may be where the computer started): move to the next candidate mine."""
        mm = getattr(self, "exp_mine_mm", None)
        if (not mm or not self.enemy_near(mm) or self.built.get("townhall2")
                or any(p["kind"] == "townhall2" for p in self.pending) or getattr(self, "exp_cleared", False)):
            return     # (never once the guards are dead or the hall is going up: enemy units that
                       # pass by do not make it "enemy ground", and switching dropped the new hall)
        alt = [m for m in getattr(self, "exp_candidates", []) if m != mm and not self.enemy_near(m)]
        if not alt:
            return
        self.exp_mine_mm = alt[0]
        self.views[2] = tuple(alt[0])
        self.exp_builder_sent = None
        if getattr(self, "creep_tgt", None) and np.hypot(self.creep_tgt[0] - mm[0], self.creep_tgt[1] - mm[1]) < 0.25:
            self.creep_tgt = None
        self.log(f"expansion mine {tuple(round(a, 2) for a in mm)} is enemy ground; using {tuple(round(a, 2) for a in alt[0])}")
        self.retarget_bases()

    # ---- tower-backed advance on the second gold mine ------------------------------------------
    # Gold is what runs short against Insane; lumber piles up into the thousands. A Guard Tower
    # costs 100 gold and 70 lumber and out-fights three Footmen where it stands. So the army no
    # longer walks up to the contested mine alone (the computer's army met it there in four games
    # and won each time): the hall crew comes along, builds Guard Towers a short way from the
    # mine, and the fight for the mine happens under them.
    FORT_TOWERS = 4

    def fort_ok(self):
        """True when the army may go for the expansion's guards: no fort is wanted (not Insane,
        or two forts already failed), or the fort stands."""
        f = getattr(self, "fort", None)
        if f:
            return f["phase"] == "ready"
        return not self.insane or getattr(self, "fort_fails", 0) >= 2 or getattr(self, "fort_done", False)

    def fort_start(self, army_food, target=None, purpose="expand"):
        tgt = self.camp_near(self.exp_mine_mm) if self.exp_mine_mm else None
        c = np.array(target if target is not None else (tgt[:2] if tgt else self.exp_mine_mm))
        me = np.array(self.cam)
        u = (me - c) / (np.linalg.norm(me - c) + 1e-9)
        self.fort_mm = tuple(float(v) for v in c + 0.17 * u)
        self.views.append(self.fort_mm)
        self.fort_view = len(self.views) - 1
        keep = (getattr(self, "exp_crew", 0), getattr(self, "exp_builder_sent", None), getattr(self, "exp_tries", 0))
        self.exp_crew, self.exp_builder_sent = 0, None
        if not self.exp_send_crew(dest=self.fort_mm):
            self.fort_fails = getattr(self, "fort_fails", 0) + 1
            self.exp_crew, self.exp_builder_sent, self.exp_tries = keep
            return False
        self.fort = {"t": time.time(), "phase": "walk", "placed": 0, "used": [], "food": army_food,
                     "purpose": purpose, "target": tuple(float(v) for v in c), "crew": self.exp_crew}
        if purpose != "expand":
            self.exp_crew, self.exp_builder_sent, self.exp_tries = keep   # (the hall's own bookkeeping)
        self.creep_tgt = None
        self.timers["fort_walk"] = 0
        self.log(f"FORT ({purpose}): army (food {army_food}) and a crew of {self.fort['crew']} go to "
                 f"{tuple(round(a, 2) for a in self.fort_mm)}, short of "
                 f"{tuple(round(float(a), 2) for a in c)}")
        return True

    def fort_for_attack(self, army_food):
        """An attack wave on a base of the computer starts the same way: Guard Towers a short walk
        from it first, built from the lumber that is lying around, so that its army has to come
        to them. False when that is not possible (then the plain attack goes ahead)."""
        if (not self.insane or getattr(self, "fort", None) or getattr(self, "fort_att_fails", 0) >= 2
                or (self.res.get("wood") or 0) < 300 or (self.res.get("gold") or 0) < 60
                or not self.built["lumbermill"] or not self.heroes_fit()
                or (self.built["townhall2"] and getattr(self, "exp_peasants", 0) < 5)):
            return False
        self.retarget_bases()
        target = self.targets[self.target_i]
        if any(np.hypot(target[0] - t[0], target[1] - t[1]) < 0.1 for t in getattr(self, "fort_targets", [])):
            return False                   # there is a fort at that base already
        n = getattr(self, "fort_fails", 0)
        ok = self.fort_start(army_food, target=target, purpose="attack")
        if not ok:
            self.fort_fails = n
            self.fort_att_fails = getattr(self, "fort_att_fails", 0) + 1
        return ok

    def fort_step(self, army_food):
        """Runs the advance. True while it owns the army this step."""
        f = getattr(self, "fort", None)
        if not f:
            if (self.insane and self.gate_open() and not self.attacking and self.exp_mine_mm
                    and not self.built["townhall2"] and not getattr(self, "fort_done", False)
                    and not any(p["kind"] == "townhall2" for p in self.pending)
                    and getattr(self, "fort_fails", 0) < 2 and not getattr(self, "hero_retreat", False)
                    and army_food >= max(30, self.exp_need() - 10) and self.heroes_fit()
                    and (self.res.get("wood") or 0) >= 300 and (self.res.get("gold") or 0) >= 100
                    and self.built["lumbermill"] and self.every("fort_try", 20)):
                return self.fort_start(army_food)
            return False
        if f["phase"] == "ready":
            return False
        now = time.time()
        age = now - f["t"]
        p = V.minimap_to_frac(*self.fort_mm)
        attack = f.get("purpose") == "attack"
        if f["phase"] == "hold":
            # between two goes at the base: the army stands at its towers, soldiers trained
            # meanwhile walk over from home, and it goes in again once it is strong enough
            if self.every("fort_hold", 8):
                self.army_order(p)
                self.heroes_order(p)
            if self.every("fort_reinforce", 25) and self.bind_army():
                self.army_order(p)
            if army_food < 18:
                return self.fort_end(f"army food {army_food}: giving the fort up", failed=True)
            held = now - f["hold_t"]
            if (army_food >= max(40, 0.8 * f.get("peak", 60)) and held > 40) or (army_food >= 50 and held > 150):
                if not self.heroes_fit():
                    return True
                f["phase"] = "ready"
                self.tgt_mm, self.tgt_seen, self.target_lock = f["target"], True, now + 240
                self.attacking, self.wave_peak = now, army_food
                self.log(f"ATTACK wave (army food {army_food}) -> {tuple(round(a, 2) for a in f['target'])} from the fort again")
                return False
            return True
        if army_food < 0.45 * f["food"] or army_food < 12:
            return self.fort_end(f"army food {army_food} of {f['food']}: the advance is lost", failed=True)
        if f["phase"] == "walk":
            if self.every("fort_walk", 10):
                # everybody walks (a move order, so they arrive together and do not chase)
                self.army_order(p, attack=False)
                self.heroes_order(p, attack=False)
                rx, ry = self.rally
                self.home_view()
                self.drag(rx - 0.1, ry - 0.13, rx + 0.1, ry + 0.13)
                img = self.snap()
                if not V.card_empty(img) and V.selected_name(img) == "":
                    self.click(*p, button="right")
                if self.every("role_bind", 30) and self.bind_army():
                    self.army_order(p, attack=False)
            if age > 70:
                f["phase"], f["t_build"] = "build", now
                self.log("FORT: everybody should be there; building towers")
            return True
        # build: the army stands at the fort and fights whatever comes; one tower per crew member
        if self.every("fort_hold", 8):
            self.army_order(p)
            self.heroes_order(p)
        done = sum(1 for (v, q) in getattr(self, "gt_done", set()) if v == self.fort_view)
        standing = sum(1 for (v, q) in self.bpos.get("tower2", []) if v == self.fort_view)
        waiting = sum(1 for b in self.pending if b["kind"] == "tower2" and b["view"] == self.fort_view)
        if (standing + waiting < self.FORT_TOWERS and f["placed"] < self.FORT_TOWERS + 3
                and self.afford("tower") and self.every("fort_tower", 7)):
            self.fort_place_tower(f)
        if done >= 3 and not f.get("gt_t"):
            f["gt_t"] = now
        if f.get("gt_t") and now - f["gt_t"] > 20 and attack and f.get("stage", 1) == 1:
            # second set of towers closer in, within reach of the base's outer buildings: the
            # computer has to come to them, and the army is standing there
            c, me = np.array(f["target"]), np.array(self.cam)
            u = (me - c) / (np.linalg.norm(me - c) + 1e-9)
            self.fort_back = self.fort_mm
            self.fort_mm = tuple(float(v) for v in c + 0.11 * u)
            self.views.append(self.fort_mm)
            self.fort_view = len(self.views) - 1
            f.update(stage=2, used=[], placed=0, gt_t=None, t_build=now, lost=0)
            self.group(GROUP["townhall2"])
            time.sleep(0.1)
            if self.has_peasant(self.snap()):
                self.click(*V.minimap_to_frac(*self.fort_mm), button="right")
            self.home_view()
            self.log(f"FORT: {done} Guard Towers stand; second set at {tuple(round(a, 2) for a in self.fort_mm)}")
            return True
        if f.get("gt_t") and now - f["gt_t"] > 20 and attack:
            f["phase"] = "ready"
            self.fort_targets = getattr(self, "fort_targets", []) + [f["target"]]
            self.tgt_mm, self.tgt_seen = f["target"], True
            self.target_lock = now + 240
            self.attacking, self.pushed, self.wave_peak = now, True, army_food
            self.log(f"FORT ready: {done} Guard Towers at {tuple(round(a, 2) for a in self.fort_mm)}")
            self.log(f"ATTACK wave (army food {army_food}) -> {tuple(round(a, 2) for a in f['target'])} from the fort")
            return False
        if f.get("gt_t") and now - f["gt_t"] > 20:
            f["phase"] = "ready"
            self.fort_done = True
            self.log(f"FORT ready: {done} Guard Towers at {tuple(round(a, 2) for a in self.fort_mm)}; on to the mine")
            if not self.camp_near(self.exp_mine_mm):
                # no creeps there (the computer's own base, or already cleared): straight on
                self.exp_cleared, self.exp_cleared_t = True, now
            return False
        if now - f["t_build"] > 200:
            return self.fort_end(f"only {done} Guard Towers after 200 s", failed=done < 2)
        return True

    def fort_end(self, why, failed):
        self.log(f"FORT {'failed' if failed else 'ends'}: {why}")
        if failed:
            attack = self.fort.get("purpose") == "attack"
            if attack:
                self.fort_att_fails = getattr(self, "fort_att_fails", 0) + 1
                self.group(GROUP["townhall2"])
                time.sleep(0.1)
                if self.has_peasant(self.snap()):
                    self.click(*V.minimap_to_frac(*self.cam), button="right")
            else:
                self.fort_fails = getattr(self, "fort_fails", 0) + 1
                self.exp_recall_crew("the advance failed")
                self.exp_crew, self.exp_builder_sent = 0, None
            self.fort = None
            self.home_view()
            self.army_order(self.rally, attack=False)
            self.heroes_order(self.rally, attack=False)
            return True
        if self.fort.get("purpose") == "attack":
            # too few towers, but the army is there: attack anyway
            f, now = self.fort, time.time()
            f["phase"] = "ready"
            self.tgt_mm, self.tgt_seen, self.target_lock = f["target"], True, now + 240
            self.attacking, self.pushed, self.wave_peak = now, True, getattr(self, "army_food_now", 0)
            self.log(f"ATTACK wave -> {tuple(round(a, 2) for a in f['target'])} from the fort")
            return False
        self.fort["phase"] = "ready"
        self.fort_done = True
        return False

    def fort_place_tower(self, f):
        """One Scout Tower by one crew member (each builds his own, so they go up side by side;
        an order to the whole group goes to one worker, and a second order would cancel his
        first). The usual Guard Tower routine upgrades them."""
        g = GROUP["townhall2"]
        self.group(g)
        time.sleep(0.1)
        img = self.snap()
        if V.card_empty(img) or not self.has_peasant(img):
            f["lost"] = f.get("lost", 0) + 1
            if f["lost"] >= 3:
                self.fort_end("the crew is gone", failed=True)
            return
        f["lost"] = 0
        k = f["placed"] % max(1, min(4, f.get("crew") or getattr(self, "exp_crew", 1)))
        self.click(0.397 + 0.0385 * k, 0.858)             # k-th portrait of the selection
        time.sleep(0.12)
        if not name_match(V.selected_name(self.snap()), "peasant"):
            self.group(g)
        self.set_view(self.fort_view)
        time.sleep(0.15)
        self.keys("b", BUILD_KEY["tower"], gap=0.12)
        time.sleep(0.1)
        if not V.in_placement_mode(self.snap()):
            self.keys("esc", "tab", "b", BUILD_KEY["tower"], gap=0.12)
            time.sleep(0.1)
        if not V.in_placement_mode(self.snap()):
            img = self.snap()
            self.log(f"FORT: no build menu (selected {V.selected_name(img)!r}, msg {V.message_text(img)!r})")
            self.keys("esc", "esc")
            self.home_view()
            return
        grid = [(0.5 + dx * 0.085, 0.4 + dy * 0.11) for dx in range(-3, 4) for dy in range(-2, 3)]
        grid.sort(key=lambda q: np.hypot(q[0] - 0.5, (q[1] - 0.4) * 1.3))
        tried = 0
        for q in grid:
            if any(np.hypot(q[0] - u[0], q[1] - u[1]) < 0.07 for u in f["used"]):
                continue
            self.click(*q)
            tried += 1
            time.sleep(0.2)
            f["used"].append(q)
            if not V.in_placement_mode(self.snap()):
                self.pending.append({"kind": "tower2", "pos": q, "view": self.fort_view, "t": time.time(), "ttl": 150})
                f["placed"] += 1
                self.log(f"FORT: tower #{f['placed']} placed at {tuple(round(a, 2) for a in q)}")
                if f["placed"] == 1:
                    self.save_debug(self.snap(), "fort_first")
                break
            if tried >= 5:
                self.keys("esc", "esc")
                break
        else:
            self.keys("esc", "esc")
        self.home_view()

    def exp_recall_crew(self, why):
        if not getattr(self, "exp_crew", 0) or self.built.get("townhall2") \
                or any(p["kind"] == "townhall2" for p in self.pending):
            return
        self.group(GROUP["townhall2"])
        time.sleep(0.1)
        if self.has_peasant(self.snap()):
            self.click(*V.minimap_to_frac(*self.cam), button="right")
        self.exp_crew, self.exp_builder_sent = 0, None
        self.home_view()
        self.log(f"expansion crew called home ({why})")

    def exp_send_crew(self, staging=False, dest=None):
        """The expansion mine's guards are dead: five lumber workers (one at a time, never the
        miners) walk there at once, while the gold for the Town Hall is still coming in. All of
        them build the hall together (a Human building goes up much faster with helpers; a lone
        builder needs three minutes) and then mine there: they are that mine's five."""
        g = GROUP["townhall2"]
        got = 0
        # idle workers first (F8 picks one at a time): they are doing nothing anyway, and the
        # lane boxes found only one worker when the forest edge had moved
        for _ in range(5):
            if got >= 5 or not V.idle_worker_shown(self.snap()):
                break
            self.keys("f8")
            self.view_dirty = True
            time.sleep(0.2)
            if not name_match(V.selected_name(self.snap()), "peasant"):
                break
            self.keys(f"shift+{g}" if got else f"ctrl+{g}")
            got += 1
            # (send him off at once, or F8 would offer the same idle worker again)
            self.click(*V.minimap_to_frac(*(dest or self.exp_mine_mm)), button="right")
            time.sleep(0.15)
        for lane_def in [l for l in self.LANES if l[0] in ("wood", "side", "seek")]:
            if got >= 5:
                break
            self.home_view()
            if self.select_builder(0, lane_def) != "wood":
                continue
            if not name_match(V.selected_name(self.snap()), "peasant"):
                self.click(0.392, 0.857)           # several caught: keep the first one only
                time.sleep(0.1)
                if not name_match(V.selected_name(self.snap()), "peasant"):
                    continue
            self.keys(f"shift+{g}" if got else f"ctrl+{g}")
            got += 1
            if got >= 5:
                break
        if not got:
            self.home_view()
            self.log("expansion crew: no lumber workers found")
            return False
        self.group(g)
        time.sleep(0.1)
        to = dest
        dest = dest or self.exp_mine_mm
        camp = self.camp_near(self.exp_mine_mm)
        if to:
            staging, camp = True, True
        elif staging and camp:
            c, me = np.array(camp[:2]), np.array(self.cam)
            dest = tuple(c + 0.12 * (me - c) / (np.linalg.norm(me - c) + 1e-9))
        self.click(*V.minimap_to_frac(*dest), button="right")
        self.exp_builder_sent, self.exp_crew, self.exp_tries = time.time(), got, 0
        self.home_view()
        self.log(f"expansion crew: {got} lumber workers walking to the {'staging point' if staging and camp else 'mine'}")
        return True

    def expand(self):
        """Second Town Hall next to the nearest other gold mine (camera view 2). The builder is
        bound to group 7 only (never the general builder group 8, or a farm order would pull it
        back home). It first tries to place the hall straight away from the expansion view (the
        ground there is explored once the guards were creeped); only if placement is refused
        (unexplored ground) does it walk to the mine and try again from there."""
        self.hero_guard()
        sent = getattr(self, "exp_builder_sent", None)
        if not sent and V.minimap_threat_near(self.snap(), self.exp_mine_mm, radius=0.1):
            # the enemy already sits on that mine (the AI expands too): use the other nearby mine
            alt = [m for m in getattr(self, "exp_candidates", []) if m != self.exp_mine_mm]
            if not alt:
                return False
            self.exp_mine_mm = alt[0]
            self.views[2] = tuple(self.exp_mine_mm)
            self.log(f"expansion mine taken by the enemy; switching to {alt[0]}")
            return False
        if sent and time.time() - sent < 35:
            return False
        if (not sent or time.time() - sent > 150) and not getattr(self, "exp_crew", 0):
            if not self.attacking:
                # clear the spot first: army and hero attack-move to the expansion
                self.army_order(V.minimap_to_frac(*self.exp_mine_mm))
            for attempt in range(1, len(self.LANES)):        # not the general builder (group 8)
                self.home_view()
                lane = self.select_builder(attempt, bind=False)
                if not lane:
                    self.log(f"expansion builder: lane {self.LANES[attempt][0]} found nobody")
                    continue
                # the box may have caught soldiers too (then B opens nothing): check the build menu
                self.keys("b", "h", gap=0.12)
                time.sleep(0.1)
                if not V.in_placement_mode(self.snap()):
                    self.keys("esc", "tab", "b", "h", gap=0.12)
                    time.sleep(0.1)
                    if not V.in_placement_mode(self.snap()):
                        img = self.snap()
                        msg = V.message_text(img)
                        self.log(f"expansion builder: lane {lane}: b h gave no placement "
                                 f"(selected {V.selected_name(img)!r}, msg {msg!r})")
                        self.save_debug(img, "expand_fail")
                        self.keys("esc", "esc")
                        if "不" in msg and ("金" in msg or "木" in msg):
                            # the game itself says "not enough gold/lumber": our reading was off;
                            # no point asking eight more workers
                            self.res_doubt = time.time()
                            self.home_view()
                            self.log(f"expansion: the game says not enough resources (we read {self.res})")
                            return False
                        continue
                self.keys("esc")          # leave placement before moving the camera
                break
            else:
                self.home_view()
                self.log("expansion: no builder")
                return False
            self.keys(f"ctrl+{GROUP['townhall2']}")
            self.exp_tries = 0
            if self.place_expansion_hall():
                return True
            self.group(GROUP["townhall2"])
            time.sleep(0.12)
            self.click(*V.minimap_to_frac(*self.exp_mine_mm), button="right")   # walk there
            self.exp_builder_sent = time.time()
            self.home_view()
            self.log("expansion: builder walking to the mine")
            return False
        # the builder has had time to reach the mine
        self.group(GROUP["townhall2"])
        time.sleep(0.12)
        img = self.snap()
        if not self.has_peasant(img):
            self.log(f"expansion: group 7 builder lost (selected {V.selected_name(img)!r}); new one next time")
            self.exp_builder_sent, self.exp_crew = None, 0
            return False
        if self.place_expansion_hall():
            return True
        self.exp_tries = getattr(self, "exp_tries", 0) + 1
        if self.exp_tries >= 3:
            self.exp_builder_sent, self.exp_tries = None, 0
        else:
            self.exp_builder_sent = time.time() - 20     # look again in about 15 s
        self.log(f"expansion: no valid spot (try {self.exp_tries})")
        return False

    def expansion_spots(self, img, mine, toward):
        """Where to try the second Town Hall: every open spot of the expansion view, nearest to
        the mine first (short trips for the miners). The game wants the hall well away from the
        mine (the start hall stands ~0.38 screen widths from its own), so spots closer than 0.28
        are left out; forest and unlit ground are skipped. Screen y is a fraction of the height,
        so the same distance is ~1.25x as large in y units. A ring of 16 directions used to be
        tried instead: off the open side it mostly fell outside the screen, and one dropped item
        on the two spots left was enough to block the expansion for a whole game."""
        h, w = img.shape[:2]
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        tm = V.tree_mask(img) > 0
        dark = hsv[..., 2] < 45
        blocked = (dark | tm) if tm.mean() < 0.2 else dark      # (at night the tree mask is useless)
        blocked[int(V.PLAY[3] * h):] = False                     # the console is not forest
        dens = cv2.blur(blocked.astype(np.float32), (int(0.13 * w) | 1, int(0.2 * h) | 1))
        out = []
        for fy in np.arange(0.16, 0.69, 0.045):
            for fx in np.arange(0.08, 0.93, 0.04):
                r = np.hypot(fx - mine[0], (fy - mine[1]) / 1.25)
                if not 0.36 <= r <= 0.62 or dens[int(fy * h), int(fx * w)] > 0.3:
                    continue
                off = abs((np.arctan2(fy - mine[1], fx - mine[0]) - toward + np.pi) % (2 * np.pi) - np.pi)
                out.append((r + 0.03 * off / np.pi, (float(fx), float(fy))))
        out.sort()
        # the spot the game accepted twice at the top-right mine comes first when it is on screen
        hint = (mine[0] - 0.39, mine[1] + 0.275)
        first = [hint] if 0.06 < hint[0] < 0.94 and 0.14 < hint[1] < 0.69 else []
        return (first + [p for _, p in out])[:45]

    def place_expansion_hall(self):
        """With the expansion builder selected: camera to view 2, B H, then a ring of spots around
        the mine, the side facing the map centre (open ground) first. True once one is accepted."""
        self.set_view(2)
        self.hover(0.1, 0.87)
        time.sleep(0.3)
        img = self.snap()
        self.snap_before_menu = img
        self.save_debug(img, "expansion_view")
        mine = V.find_gold_mine(img)
        # nothing, a stray speck, or the yellow "Low Upkeep" notice at the top of the screen (it was
        # once taken for the mine at y = 0.11, and all 26 spots around it were refused)
        # ...or the golden treasure chest the guards dropped (taken for the mine at (0.25, 0.64)).
        # The camera was put there by a minimap click on the mine itself, so the mine is always
        # at about the same place on screen: anything else is not it.
        # (the detected position wobbles by up to 0.06, enough to rule out the good spots: the
        # fixed one is used)
        mine = (0.51, 0.38)
        self.keys("b", "h", gap=0.12)
        time.sleep(0.1)
        img = self.snap()
        if not V.in_placement_mode(img):
            self.log(f"expansion: build menu failed (selected {V.selected_name(img)!r}, "
                     f"msg {V.message_text(img)!r})")
            self.save_debug(img, "expand_menu_fail")
            self.keys("esc", "esc")
            self.home_view()
            return False
        cx, cy = self.mm_to_screen(0.5, 0.5, view=2)
        toward = np.arctan2(cy - mine[1], cx - mine[0])
        ring = self.expansion_spots(self.snap_before_menu if hasattr(self, "snap_before_menu") else img, mine, toward)
        tried = 0
        for p in ring:
            self.click(*p)
            tried += 1
            time.sleep(0.25)
            if not V.in_placement_mode(self.snap()):
                self.pending.append({"kind": "townhall2", "pos": p, "view": 2, "t": time.time(), "mine": mine})
                self.log(f"expansion Town Hall placed at {p} near mine {mine}")
                # (the rest of the crew is NOT touched here: a right-click on the spot before the
                # site exists is a plain move order, and it replaced the builder's build order -
                # the hall was "placed" and never started. They join once the site is seen.)
                self.exp_builder_sent, self.exp_tries = None, 0
                self.exp_placed = time.time()
                self.home_view()
                return True
        self.log(f"expansion: {tried} spots refused around mine {mine} (msg {V.message_text(self.snap())!r})")
        self.keys("esc", "esc")
        self.home_view()
        return False

    def exp_queue_towers(self, hall, mine):
        """One member of the hall crew gets a queue: help with the hall, then Scout Towers around
        it (Shift-clicks queue one after the other), then the mine. Walking a builder over from
        the home base for each tower took minutes per tower; the computer came for the new hall
        about four minutes after it was started. Lumber is plentiful, a tower is 30 gold."""
        self.group(GROUP["townhall2"])
        time.sleep(0.12)
        self.click(0.392, 0.857)                 # first portrait: one worker only
        time.sleep(0.12)
        if not name_match(V.selected_name(self.snap()), "peasant"):
            return
        self.click(*hall, button="right")
        time.sleep(0.1)
        d = np.array(hall) - np.array(mine)
        base = np.arctan2(d[1] / 1.25, d[0])
        spots = []
        for off in (0, 0.9, -0.9, 1.7, -1.7, 2.5, -2.5):          # far side of the hall first
            for r in (0.15, 0.2):
                q = (hall[0] + r * np.cos(base + off), hall[1] + r * 1.25 * np.sin(base + off))
                if (0.05 < q[0] < 0.95 and 0.12 < q[1] < 0.68
                        and V._seg_dist(q, hall, mine) > 0.1
                        and all(np.hypot(q[0] - u[0], (q[1] - u[1]) / 1.25) > 0.085 for u in spots)):
                    spots.append((float(q[0]), float(q[1])))
        spots = spots[:6]
        self.keys("b", BUILD_KEY["tower2"], gap=0.12)
        time.sleep(0.1)
        if not V.in_placement_mode(self.snap()):
            self.keys("esc", "esc")
            self.log("expansion towers: build menu did not open")
            return
        for q in spots:
            self.click(*q, mods=("shift",))
            time.sleep(0.2)
            # which ones the game accepted is only known once they stand: all go on the list
            self.pending.append({"kind": "tower2", "pos": q, "view": 2, "t": time.time(), "ttl": 240})
        self.keys("esc")
        self.click(*mine, button="right", mods=("shift",))
        self.log(f"expansion towers: {len(spots)} Scout Towers queued around the hall")

    def finish_construction(self):
        """A Human building stops growing when its peasant walks off. Click every placed building;
        one that still shows the lone Cancel card of a construction site on two checks in a row
        gets a peasant sent to it (right-click on the site resumes construction)."""
        stalled = getattr(self, "stalled", {})
        items = list(self.bpos.items())
        cap = self.res.get("food_cap") or 0
        if 0 < cap < 100 and 12 + 6 * self.built.get("farm", 0) - cap >= 6 and getattr(self, "farm_sites", None):
            # the supply cap is lower than the farms placed: some farm was never finished (its
            # builder was called away or killed; one game sat at 68/72 with seven farms missing).
            # Farms are not confirmed one by one, so look at the latest sites now.
            items.append(("farm", self.farm_sites[-8:]))
        for kind, lst in items:
            for view, p in lst:
                self.hero_guard()
                self.set_view(view)
                self.click(*p)
                time.sleep(0.1)
                img = self.snap()
                building = (kind in NAME_KEYS and V.under_construction(img)
                            and name_match(V.selected_name(img), kind))
                key = (kind, view, p)
                if not building:
                    stalled.pop(key, None)
                    continue
                stalled[key] = stalled.get(key, 0) + 1
                if stalled[key] >= 2:
                    # (not the dedicated builder and no new binding to group 8: the next build
                    # order would take that worker straight off the site again)
                    for attempt in range(1, len(self.LANES) - 1):
                        self.home_view()
                        if self.select_builder(attempt, bind=False):
                            self.set_view(view)
                            self.click(*p, button="right")
                            self.log(f"{kind} construction had stalled: peasant sent to finish it")
                            stalled[key] = 0
                            break
        self.stalled = stalled
        self.home_view()

    def regroup(self, kind):
        """Select every building of a kind by clicking where each was confirmed (Shift-click
        adds), then Ctrl+n. Rebuilding the group from positions keeps stray units out of it."""
        first = True
        for view, p in self.bpos.get(kind, []):
            self.set_view(view)
            self.click(*p, mods=() if first else ("shift",))
            time.sleep(0.08)
            first = False
        if not first:
            self.keys(f"ctrl+{GROUP[kind]}")
        self.home_view()

    def confirm_buildings(self):
        """Click each pending building's spot; once it shows up, put it in its control group."""
        now = time.time()
        for b in list(self.pending):
            self.hero_guard()
            age = now - b["t"]
            # (a far-away site only shows up once its builder has walked there: look less often)
            if age < 6 or now - b.get("checked", 0) < (
                    6 if b["view"] == getattr(self, "fort_view", -1) else 15 if b["view"] == 2 and age > 20 else 3):
                continue
            b["checked"] = now
            if b["kind"] == "farm":
                if age > 12:   # farms need no group; assume it went up
                    self.pending.remove(b)
                    self.built["farm"] += 1
                    self.farm_sites = (getattr(self, "farm_sites", []) + [(b["view"], b["pos"])])[-24:]
                continue
            self.set_view(b["view"])
            # the model sits a bit above its footprint and neighbours overlap, so probe around it
            seen, hit = "", None
            for dx, dy in [(0, 0), (0, -0.04), (0, -0.08), (-0.03, -0.03), (0.03, -0.03), (-0.04, 0.02), (0.04, 0.02)]:
                p = (b["pos"][0] + dx, b["pos"][1] + dy)
                self.click(*p)
                time.sleep(0.12)
                seen = V.selected_name(self.snap())
                if name_match(seen, b["kind"]):
                    hit = p
                    break
            if hit:
                b["pos"] = hit
                g = GROUP[b["kind"]]
                if g is None:                      # no control group (Lumber Mill, towers)
                    self.bpos.setdefault(b["kind"], []).append((b["view"], hit))
                    self.built[b["kind"]] = self.built.get(b["kind"], 0) + 1
                    self.pending.remove(b)
                    self.home_view()
                    self.log(f"{b['kind']} confirmed")
                    continue
                # only the new building is selected: Shift+n adds it to an existing group,
                # Ctrl+n would replace the group (and the finished buildings would drop out)
                self.bpos.setdefault(b["kind"], []).append((b["view"], hit))
                if b["kind"] == "townhall2" and getattr(self, "exp_crew", 0) > 1:
                    # the site stands now: the whole crew (still group 7) helps build it, then
                    # mines here; after that the hall itself takes over group 7
                    self.group(g)
                    time.sleep(0.12)
                    if self.has_peasant(self.snap()):
                        self.click(*hit, button="right")
                        time.sleep(0.1)
                        self.click(*b["mine"], button="right", mods=("shift",))
                        self.log(f"expansion: crew of {self.exp_crew} builds the hall together, then mines")
                        self.exp_queue_towers(hit, b["mine"])
                    self.click(*hit)
                    time.sleep(0.12)
                if self.built[b["kind"]] > 0:
                    self.regroup(b["kind"])       # rebuild the group from every known position
                else:
                    self.keys(f"ctrl+{g}")
                if b["kind"] == "townhall2":
                    self.click(*b["mine"], button="right")    # new peasants there mine gold
                    # the building crew are this mine's miners already: only the rest get trained
                    self.exp_peasants = min(5, getattr(self, "exp_crew", 0))
                    self.exp_hall_t = time.time()
                    self.fort = None               # the advance has done its job
                    self.retarget_bases()
                    self.exp_guard_until = time.time() + 100
                self.home_view()
                if b["kind"] in ("barracks", "altar", "sanctum"):
                    self.click(*self.rally, button="right")
                self.built[b["kind"]] += 1
                self.pending.remove(b)
                self.log(f"{b['kind']} confirmed -> group {g}")
            # (the expansion hall only appears once its builders have walked there: up to 3 min)
            elif age > (30 if b["kind"] == "altar" else 200 if b["kind"] == "townhall2" else b.get("ttl", 50)):
                self.pending.remove(b)
                mm = self.screen_to_mm(*b["pos"], view=b["view"])
                self.used = [u for u in self.used if u[0] != mm]
                self.log(f"{b['kind']} never appeared (saw {seen!r}); will retry")

    # ---------------------------------------------------------------- loop ---

    def run(self):
        if self._resume:
            self.log("resumed")
            return self.loop()
        self.t0 = time.time()
        self.pending, self.built = [], {k: 0 for k in ("farm", "barracks", "altar", "blacksmith", "sanctum", "lumbermill", "tower", "tower2", "vault",
                                                             "townhall2", "aviary")}
        self.attacking, self.hero_queued, self.result = False, None, None
        self.bpos = {}
        self.inv = [None] * 6
        self.orders, self.no_creep = [], False
        self.timers = {}
        winio.release_all()
        try:
            self.state = "setup"
            self.setup()
        except Stopped:
            self.state = "stopped"
            self.log("stopped during setup")
            return
        except (Exception, guard.Incident) as e:
            # setup is not retried, but the screenshots before the failure are kept
            path = self.watch.dump(LOG_DIR, f"setup-{guard.classify(e)}", e, "give_up", self.status(), self.log_lines)
            self.log(f"ERROR {e}\n{traceback.format_exc()}" + (f"saved {path}" if path else ""))
            self.state = f"error: {e}"
            return
        finally:
            winio.release_all()
        self.loop()

    def loop(self):
        """Main loop; also used to resume a stopped bot mid-game (state kept, no setup).
        An error inside a step no longer ends the game: recover() looks it up in guard.RECOVERY."""
        self._stop = False
        winio.release_all()
        self.watch.new_run()
        try:
            self.state = "playing"
            self.view_dirty = True
            while not self._stop and time.time() - self.t0 < self.max_minutes * 60:
                if getattr(self, "stop_at", None) and time.time() >= self.stop_at:
                    self.log("deadline reached: stopping")
                    self._stop = True
                    break
                try:
                    self.watch.begin_step()
                    _t = time.time()
                    self._in_step = True
                    self.step()
                    # loop latency: how long the bot is blind between two looks at the army
                    self.step_times = (getattr(self, "step_times", []) + [time.time() - _t])[-200:]
                    if self.every("step_stats", 120) and len(self.step_times) > 5:
                        st = sorted(self.step_times)
                        self.log(f"step time: median {st[len(st)//2]:.1f}s, max {st[-1]:.1f}s over {len(st)} steps")
                        self.step_times = []
                except HeroAlarm as e:
                    self._in_step = False
                    self.hero_emergency(e)
                except (Exception, guard.Incident) as e:
                    if not self.recover(e):
                        return
                finally:
                    self._in_step = False
                    self.watch.end_step()
                time.sleep(0.25)
        except Stopped:
            pass                       # stop() came in mid-routine; handled below
        finally:
            winio.release_all()
        # a finished game sets result before stopping; a plain stop() leaves it empty
        self.state = f"done: {self.result}" if self.result or not self._stop else "stopped"
        self.log(self.state)

    def recover(self, e):
        """Something went wrong inside a step (guard.py lists the kinds). Save the evidence, then do
        what guard.RECOVERY says for that kind. Returns False when the bot should stop."""
        self.watch.end_step()          # the recovery itself must not trip the step timer
        kind = guard.classify(e)
        action = self.watch.decide(kind)
        tb = traceback.format_exc()
        winio.release_all()
        path = self.watch.dump(LOG_DIR, kind, e, action, self.status(), self.log_lines)
        where = os.path.relpath(path, HERE) if path else "not saved"
        self.log(f"INCIDENT {kind}: {e} -> {action} ({where})")
        if kind in ("exception", "capture") or action == "give_up":
            self.log(tb.rstrip())
        if action == "give_up":
            self.state = f"error: {kind}: {e}"
            return False
        if action == "mute":
            self.log(f"{kind} keeps coming back and recovery doesn't help: no longer checked this game")
            self.watch.recovered()
            return True
        self.state = f"recovering: {kind}"
        try:
            if action == "wait":
                self._pause(guard.WAIT_SECS)
            else:
                self.reset_input()
        except Stopped:
            raise
        except (Exception, guard.Incident) as e2:
            self.log(f"recovery from {kind} failed: {e2}")
            self.state = f"error: {kind}: {e} (recovery failed: {e2})"
            return False
        self.watch.recovered()
        self.state = "playing"
        return True

    def _pause(self, secs):
        t = time.time()
        while time.time() - t < secs:
            if self._stop:
                raise Stopped()
            time.sleep(0.5)

    def reset_input(self):
        """The universal way out in War3: let go of everything and press Esc twice. Esc closes the
        game menu (F10, which also pauses a single-player game), the chat box, a submenu of the
        command card, and cancels a placement or targeting cursor. Then the camera is re-parked."""
        winio.release_all()
        self._refresh_window()
        if self.check_game_over(self.snap()):
            return                     # the victory/defeat dialog: leave it for the normal ending
        self.keys("esc")
        time.sleep(0.3)
        self.keys("esc")
        time.sleep(0.5)
        self.view_dirty = True
        self.cur_view = None

    def check_game_over(self, img):
        """Victory/defeat dialog in the middle of the screen: set result and stop."""
        t = V.center_text(img)
        # defeat text is "你没能达到胜利" (contains 胜利), so test defeat first
        if any(w in t for w in ("没能", "失败", "战败", "被击败")):
            self.result = "defeat"
        elif any(w in t for w in ("胜利", "获胜")):
            self.result = "victory"
        if self.result:
            self.log(f"game over: {self.result} ({t[:40]})")
            self._stop = True
            return True
        return False

    def every(self, name, secs):
        now = time.time()
        if now - self.timers.get(name, 0) >= secs:
            self.timers[name] = now
            return True
        return False

    # things that never wait for the expansion savings
    EXP_EXEMPT = {"townhall2", "farm", "hero", "peasant", "potion", "tp", "tower", "guardtower", "keep", "castle"}

    # army food that goes for the expansion mine's guards against Insane (a level-3 camp; the
    # built-in AI takes red camps from about 31). Was 60 while a second mine added no income.
    EXP_ARMY = 30
    EXP_STAGE_SECS = 55      # walking time to the staging point short of the expansion camp

    # s: if no attack has come by 14.5 minutes, stop waiting for it. (Was 18 minutes: in the two
    # games played with it no real attack came before then, the second hall went up at 24-27
    # minutes and the home mine was empty at 25. The advance on the mine is covered by Guard
    # Towers now, and the base keeps eight of its own.)
    FIRST_WAVE_BY = 870

    def gate_open(self):
        """Against Insane the army leaves the neighbourhood of the base only once the computer's
        first big attack has been beaten at the towers (it comes at 16-18 minutes), or when none
        has come by 18 minutes. Before that every fight in the open was lost: the computer's
        army walked into ours at the expansion's guards (two games), or met it creeping far out
        (two more), and then took the undefended base. Right after a beaten attack its army is
        dead, which is the safe window for the walk to the second gold mine."""
        return (not self.insane or getattr(self, "waves_held", 0) >= 1
                or time.time() - self.t0 > self.FIRST_WAVE_BY or getattr(self, "force_expand", False))

    def exp_need(self):
        """Army food needed before (another) go at the expansion mine's guards against Insane: 30,
        then 10 more after each failed try (the first try with 30 lost 6 food and the hero came
        back at 25 %). No more tries after three failures."""
        fails = getattr(self, "exp_camp_fails", 0)
        return self.EXP_ARMY + 10 * fails if fails < 3 else 999

    def exp_waiting(self):
        """Against Insane the second gold mine comes before the Castle and the Aviary: true while
        the expansion is still to come and still has a chance (fewer than three failed tries, and
        not past 16 minutes)."""
        return bool(self.insane and getattr(self, "exp_mine_mm", None) and not self.built.get("townhall2")
                    and not any(p["kind"] == "townhall2" for p in self.pending)
                    and getattr(self, "exp_camp_fails", 0) < 3 and time.time() - self.t0 < 960)

    def exp_ground_clear(self):
        """True once the expansion mine's guards are dead: the army cleared that camp itself, or no
        camp shows there and the army is big enough to cover the builder anyway."""
        mm = getattr(self, "exp_mine_mm", None)
        if not mm or self.camp_near(mm):
            return False
        return getattr(self, "exp_cleared", False) or getattr(self, "army_food_now", 0) >= self.EXP_ARMY

    EXP_EXEMPT_INSANE = {"townhall2", "farm", "hero", "peasant", "potion", "tp"}

    def expansion_due(self):
        """The second Town Hall is next: from 6 minutes (or once the Vault/Keep stands) until it is
        placed. One gold mine runs dry at about 20 minutes, so its 385 gold is kept aside."""
        if (getattr(self, "siege", False) or not getattr(self, "exp_mine_mm", None) or self.built.get("townhall2")
                or any(p["kind"] == "townhall2" for p in self.pending) or getattr(self, "defending", False)):
            return False
        if self.insane and not getattr(self, "force_expand", False):
            # against Insane the 385 gold is only held back once the mine's guards are dead (the
            # hall can then be placed at once): holding it back earlier just starved the Barracks
            # (one game sat at 6 army food for 18 minutes). With five miners per mine the second
            # hall pays for itself in about two minutes, so it comes as soon as the guards fall.
            # ...and from the moment the army sets off for those guards: the walk and the fight
            # take about two minutes, enough to have the 385 gold ready when they fall.
            tgt = getattr(self, "creep_tgt", None)
            due = self.exp_ground_clear() or bool(tgt and tgt == self.camp_near(self.exp_mine_mm))
            if not due:
                self.exp_due_since = None
                return False
            # ...but not for ever: a hall that cannot be placed (crew lost, enemy there) must not
            # hold the army's gold back for the rest of the game
            self.exp_due_since = getattr(self, "exp_due_since", None) or time.time()
            return time.time() - self.exp_due_since < 240
        return (time.time() - self.t0 > 360 or self.built.get("vault")
                or getattr(self, "keep_done", False))

    def afford(self, item, reserve=(0, 0)):
        g, w = COST[item]
        # against Insane the hall is only "due" once its ground is clear, and then nothing but
        # supply, heroes and peasants may spend ahead of it: in one game the guards were dead at
        # 10:50 and the hall still was not placed at 19:00, because Guard Tower upgrades and
        # Blacksmith research kept eating the 205 lumber it needs
        exempt = self.EXP_EXEMPT_INSANE if self.insane else self.EXP_EXEMPT
        if item not in exempt and self.expansion_due():
            reserve = (reserve[0] + COST["townhall2"][0], reserve[1] + COST["townhall2"][1])
        # a reserve only holds back the resource the item actually uses: a Footman (no lumber)
        # must never wait for lumber that is being saved for the Keep
        reserve = (reserve[0] if g else 0, reserve[1] if w else 0)
        return (self.res.get("gold") or 0) >= g + reserve[0] and (self.res.get("wood") or 0) >= w + reserve[1]

    def step(self):
        self._refresh_window()
        img = self.snap()
        if self.every("debugshot", 8):
            self.save_debug(img, f"t{int(time.time() - self.t0):05d}")
        r = V.read_resources(img)
        old = self.res or {}
        for k in ("gold", "wood"):
            # an OCR slip can turn "135" into "2501": ignore a jump of 1000+ unless it repeats
            # the coin icon is sometimes read as a leading digit ("461" -> "3461"): if dropping the
            # thousands lands next to the last value, that is the real number
            # (the icon can stay "a digit" for many frames in a row - "561" was read as "1561" until
            # the bot had spent the expansion's gold - so a jump of 1000+ is only believed after it
            # has been there for 20 s; until then the thousands digit is dropped)
            if r.get(k) is not None and old.get(k) is not None and r[k] - old[k] > 1000:
                since = getattr(self, f"big_{k}", None) or time.time()
                setattr(self, f"big_{k}", since)
                if time.time() - since < 20:
                    low = r[k] % 1000
                    r[k] = low if abs(low - old[k]) <= 600 else None
            else:
                setattr(self, f"big_{k}", None)
            if (r.get(k) is not None and old.get(k) is not None and r[k] - old[k] > 1000
                    and abs(r[k] % 1000 - old[k]) <= 400):
                r[k] = r[k] % 1000
            if r.get(k) is not None and old.get(k) is not None and abs(r[k] - old[k]) > 1000:
                # a jump is believed once the next reading lands near it (not exactly on it: the
                # real number keeps moving, and demanding an exact repeat left the bot stuck on a
                # misread "2741" for a whole game while the real gold was ~300)
                cand = getattr(self, f"jump_{k}", None)
                if cand is not None and abs(cand - r[k]) <= 400:
                    setattr(self, f"jump_{k}", None)
                else:
                    setattr(self, f"jump_{k}", r[k])
                    r[k] = None
            elif r.get(k) is not None:
                setattr(self, f"jump_{k}", None)
        self.res = {**old, **{k: v for k, v in r.items() if v is not None}}

        if self.every("endcheck", 5) and self.check_game_over(img):
            return
        self.watch.hud(r)              # resource bar gone (menu, dialog) or frozen (game paused)

        if self.every("camera", 20):
            self.view_dirty = True   # cheap insurance: re-park the camera now and then
        self.home_view()

        food, cap = self.res.get("food", 0), self.res.get("food_cap", 12)
        if r.get("food") is not None and r["food"] < self.peasants:
            # units died: we can't have more peasants than total food; rebuild from there
            self.log(f"food {r['food']} < peasant count {self.peasants}: resyncing")
            self.peasants = r["food"]
            self.gold_workers = min(self.gold_workers, self.peasants)
        self.do_orders(food)
        if getattr(self, "defending", False):
            # under attack: no economy or tech, only units (and the farms they need) and the fight
            self.army(food)
            if cap - food <= 2 and cap < 100 and self.afford("farm") and self.every("try_farm_def", 10):
                self.build("farm")
            self.production(food, cap)
            return
        self.economy(food, cap)
        if self.every("finish_sites", 25):
            self.finish_construction()
        self.construction(food, cap)
        self.production(food, cap)
        self.army(food)
        self.confirm_buildings()

    SOLDIERS = ("步兵", "火枪", "狮鹫", "骑士", "牧师", "女巫")   # footman, rifleman, knight, priest, sorceress

    # Army control groups (a group holds at most 12 units): 3 = melee (footmen, knights),
    # 9 = ranged and casters (riflemen, priests, sorceresses). Heroes are on F1-F3. New units are
    # ADDED to their role's group (Shift+number), so a group grows instead of being replaced.
    MELEE, RANGED = ("步兵", "骑士", "狮鹫"), ("火枪", "牧师", "女巫")

    def bind_army(self, g=None):
        """Sort every soldier in the home view into its role group: click units (found by their
        health bars) until one of each soldier type is known, then per role double-click one unit
        of each type (= all of that type on screen, Shift adds the next type) and add the
        selection to the role's group. Peasants and buildings are skipped."""
        self.hero_guard()
        self.view_dirty = True
        self.home_view()
        time.sleep(0.15)
        pts = V.unit_positions(self.snap())
        # soldiers gather at the rally point: look there first (in list order the first twenty
        # were often all peasants, and the footmen standing next to the hero were "not found")
        rx, ry = self.rally
        pts = sorted(pts, key=lambda q: np.hypot(q[0] - rx, (q[1] - ry) * 1.3))
        found = {}                                   # soldier type -> one screen position
        for x, y in pts[:20]:
            if len(found) == len(self.SOLDIERS):
                break
            self.click(x, y)
            time.sleep(0.1)
            name = V.selected_name(self.snap())
            kind = next((k for k in self.SOLDIERS if k in name), None)
            if kind and kind not in found:
                found[kind] = (x, y)
        if not found:
            self.log(f"bind_army: no soldiers in the home view ({len(pts)} units checked)")
            return False
        bound = []
        for role, types, grp in (("melee", self.MELEE, GROUP["army"]), ("ranged", self.RANGED, GROUP["army2"])):
            spots = [found[k] for k in types if k in found]
            for i, (x, y) in enumerate(spots):
                self.ensure_focus()
                winio.click_screen(*self.pt(x, y), double=True, mods=("shift",) if i else ())
                time.sleep(0.12)
            if not spots:
                continue
            # the selection must be soldiers, not a building the double-click hit after units moved
            img = self.snap()
            name = V.selected_name(img)
            if any(name_match(name, k) for k in ("barracks", "townhall", "farm", "altar", "blacksmith", "tower")) \
                    or V.card_empty(img):
                self.log(f"bind_army: {role} selection was {name!r}, not soldiers")
                continue
            self.keys(f"shift+{grp}")
            bound.append(f"{role} -> group {grp} ({', '.join(k for k in types if k in found)})")
        if bound:
            self.army_grouped = True
            self.log("army groups: " + "; ".join(bound))
        return bool(bound)

    # ------------------------------------------------------------- tower push ---

    SIEGE_GROUP = 7                 # the tower crew (the expansion's group is free in this mode)

    def siege_send_crew(self):
        """Gather lumber workers (never the miners) from the wood lanes into the tower crew
        (group 7; Shift adds each lane's catch) and walk them to the forward point."""
        lanes = [l for l in self.LANES if l[0] == "side"] + [l for l in self.LANES if l[0] == "wood"]
        got = 0
        for lane_def in lanes:
            self.home_view()
            if self.select_builder(0, lane_def) != "wood":
                continue
            self.keys(f"shift+{self.SIEGE_GROUP}" if got else f"ctrl+{self.SIEGE_GROUP}")
            got += 1
            if got >= 4:
                break
        if not got:
            self.log("tower crew: no lumber workers found")
            return False
        self.group(self.SIEGE_GROUP)
        time.sleep(0.1)
        self.click(*V.minimap_to_frac(*self.siege_mm), button="right")
        self.siege_crew_t = time.time()
        self.home_view()
        self.log(f"tower crew sent to {tuple(round(a, 2) for a in self.siege_mm)} ({got} lane catches)")
        return True

    # Town Hall positions of the two start locations on the map played here (minimap fractions).
    # The map is not point-symmetric, so the mirror of our own hall is ~0.06 off the enemy's.
    KNOWN_STARTS = [(0.1258, 0.1560), (0.8615, 0.9067)]
    SIEGE_FAR, SIEGE_STEP, SIEGE_NEAR = 0.24, 0.055, 0.075

    def enemy_hall(self):
        me = self.cam
        near = [p for p in self.KNOWN_STARTS if np.hypot(p[0] - me[0], p[1] - me[1]) < 0.05]
        if near:
            return next(p for p in self.KNOWN_STARTS if p != near[0])
        return tuple(self.targets[0])

    def siege_point(self, off):
        ex, ey = self.enemy_hall()
        d = np.array(self.cam) - np.array([ex, ey])
        d = d / (np.linalg.norm(d) + 1e-9)
        return (float(ex + d[0] * off), float(ey + d[1] * off))

    def siege_start(self, army_food):
        # first forward point: well outside the enemy base, so the first Guard Towers finish
        # before the computer's army reacts (towers started at its doorstep were all killed
        # half built)
        self.siege_stage, self.siege_off = 1, self.SIEGE_FAR
        self.siege_mm = self.siege_point(self.siege_off)
        self.gt_stage_times = []
        self.views.append(tuple(self.siege_mm))
        self.siege_view = len(self.views) - 1
        self.siege_used, self.siege_towers = [], 0
        if not self.siege_send_crew():
            return False
        self.siege_on = time.time()
        tgt = V.minimap_to_frac(*self.siege_mm)
        self.bind_army()
        self.army_order(tgt)
        if V.hero_hp(self.snap()) is not None:
            self.keys("f1", "a")
            self.click(*tgt)
        self.tgt_mm, self.tgt_seen = self.siege_mm, True
        self.target_lock = time.time() + 3600
        self.attacking, self.pushed, self.wave_peak = time.time(), True, army_food
        self.creep_tgt = None
        self.log(f"TOWER PUSH: army food {army_food}, forward point {tuple(round(a, 2) for a in self.siege_mm)}")
        return True

    def siege_step(self):
        """One Scout Tower per call at the forward point: the crew places it (the game checks
        the spot), then the whole crew right-clicks the site so they all build it. The usual
        Guard Tower routine upgrades it. After four towers the push moves into the base."""
        if time.time() - self.siege_crew_t < 55 or not self.every("siege_tower", 9):
            return
        if not self.afford("tower"):
            return
        # many placed, few standing (the crew is busy or dead): slow down to one try per 40 s
        if self.siege_towers >= 2 * self.built.get("tower2", 0) + 4 and not self.every("siege_slow", 40):
            return
        # four towers per forward point, then wait for their Guard Tower upgrades
        if getattr(self, "siege_stage_placed", 0) >= 4 and not self.every("siege_extra", 60):
            self.siege_advance()
            return
        self.group(self.SIEGE_GROUP)
        time.sleep(0.1)
        img = self.snap()
        if V.card_empty(img) or not self.has_peasant(img):
            if self.every("siege_crew", 45):
                self.log("tower crew lost: sending a new one")
                self.siege_send_crew()
            return
        # one crew member per tower, in turn (portraits in the selection panel): an order given to
        # the whole crew goes to one worker of the game's choosing, and a second order to the same
        # worker cancels a tower he has not started yet
        self.click(0.406 + 0.039 * (getattr(self, "siege_towers", 0) % 3), 0.859)
        time.sleep(0.12)
        if not name_match(V.selected_name(self.snap()), "peasant"):
            self.group(self.SIEGE_GROUP)
        self.set_view(self.siege_view)
        time.sleep(0.15)
        self.keys("b", "t", gap=0.12)
        time.sleep(0.1)
        if not V.in_placement_mode(self.snap()):
            self.keys("esc", "tab", "b", "t", gap=0.12)   # soldiers in the box: Tab to the peasants
            time.sleep(0.1)
        if not V.in_placement_mode(self.snap()):
            img = self.snap()
            self.log(f"tower crew: no build menu (selected {V.selected_name(img)!r}, msg {V.message_text(img)!r})")
            self.keys("esc", "esc")
            self.home_view()
            return
        # spots around the middle of the view (where the crew stands), nearest first
        grid = [(0.5 + dx * 0.085, 0.4 + dy * 0.11) for dx in range(-3, 4) for dy in range(-2, 3)]
        grid.sort(key=lambda p: np.hypot(p[0] - 0.5, (p[1] - 0.4) * 1.3))
        tried = 0
        for p in grid:
            if any(np.hypot(p[0] - u[0], p[1] - u[1]) < 0.07 for u in self.siege_used):
                continue
            self.click(*p)
            tried += 1
            time.sleep(0.2)
            self.siege_used.append(p)
            if not V.in_placement_mode(self.snap()):
                # (no right-click on the spot: the site only exists once the worker gets there,
                # and a right-click on bare ground is a move order that cancels the tower)
                self.save_debug(self.snap(), f"siege_{getattr(self, 'siege_towers', 0) + 1:02d}")
                self.pending.append({"kind": "tower2", "pos": p, "view": self.siege_view, "t": time.time()})
                self.siege_towers += 1
                self.siege_stage_placed = getattr(self, "siege_stage_placed", 0) + 1
                self.log(f"forward tower #{self.siege_towers} placed at {tuple(round(a, 2) for a in p)} (stage {self.siege_stage})")
                break
            if tried >= 4:
                self.keys("esc", "esc")
                break
        else:
            self.keys("esc", "esc")
        self.home_view()
        self.siege_advance()

    def siege_advance(self):
        """Leapfrog: once three Guard Towers have finished at the current forward point (their
        upgrade takes ~35 s), the point moves one step toward the enemy hall, so the next towers
        go up inside the cover of working Guard Towers."""
        done = sum(1 for t in getattr(self, "gt_stage_times", []) if time.time() - t > 38)
        if done < 3 or self.siege_off <= self.SIEGE_NEAR + 0.005:
            return
        self.siege_off = max(self.SIEGE_NEAR, self.siege_off - self.SIEGE_STEP)
        self.siege_stage += 1
        self.siege_stage_placed, self.gt_stage_times = 0, []
        self.siege_mm = self.siege_point(self.siege_off)
        self.views.append(self.siege_mm)
        self.siege_view = len(self.views) - 1
        self.siege_used = []
        self.group(self.SIEGE_GROUP)
        self.click(*V.minimap_to_frac(*self.siege_mm), button="right")
        self.siege_crew_t = time.time() - 45
        self.tgt_mm = self.siege_mm
        self.log(f"TOWER PUSH step {self.siege_stage}: forward point now {self.siege_off:.2f} from the enemy hall "
                 f"({self.built.get('tower2', 0)} towers built, {getattr(self, 'guard_towers', 0)} upgraded)")

    def bind_rally(self, g):
        """Box the units at the rally point (in the home view) into control group g, and check the
        group really holds units (a box made while the camera was elsewhere selects nothing)."""
        for _ in range(2):
            self.view_dirty = True
            self.home_view()
            rx, ry = self.rally
            self.drag(rx - 0.12, ry - 0.15, rx + 0.12, ry + 0.15)
            time.sleep(0.1)
            img = self.snap()
            if V.card_empty(img) or name_match(V.selected_name(img), "peasant"):
                continue
            self.keys(f"shift+{g}")           # add: never throw the earlier units out of the group
            time.sleep(0.1)
            self.click(0.5, 0.9)               # deselect (console), then recall the group
            self.group(g)
            time.sleep(0.12)
            if not V.card_empty(self.snap()):
                return True
        self.log(f"could not bind the rally units to group {g}")
        return False

    def army_order(self, target, attack=True):
        """Same order to both army groups: 3 = melee, 9 = ranged and casters."""
        for g in (GROUP["army"], GROUP["army2"]):
            self.group(g)
            if attack:
                self.keys("a")
                self.click(*target)
            else:
                self.click(*target, button="right")

    def do_orders(self, food):
        """Orders from a human commander (server: {"cmd":"bot","action":"order","opts":{...}}):
        attack (send everything now), retreat (army back to the rally point), build (kind),
        wave (attack wave size), creep (true/false)."""
        while self.orders:
            o = self.orders.pop(0)
            self.log(f"ORDER {o}")
            if o.get("wave") is not None:
                self.wave_size = int(o["wave"])
            if o.get("creep") is not None:
                self.no_creep = not o["creep"]
                self.creep_tgt = None
            if o.get("build"):
                self.build(o["build"])
            if o.get("peasants"):
                self.peasant_target = int(o["peasants"])
            if o.get("look") is not None:
                # a screenshot of camera view n (2 = the expansion), saved as look.jpg in the logs
                self.set_view(int(o["look"]))
                self.hover(0.1, 0.87)
                time.sleep(0.35)
                self.save_debug(self.snap(), "look")
                self.home_view()
            if o.get("unpend"):
                self.pending = [b for b in self.pending if b["kind"] != o["unpend"]]
            if o.get("repend"):
                # put a building that was placed back on the "waiting to be confirmed" list
                d = dict(o["repend"])
                d["pos"], d["t"] = tuple(d["pos"]), time.time()
                if d.get("mine"):
                    d["mine"] = tuple(d["mine"])
                self.pending.append(d)
            if o.get("exp_mine"):
                self.exp_mine_mm = tuple(o["exp_mine"])
                self.views[2] = tuple(o["exp_mine"])
            if o.get("exp_army"):
                self.EXP_ARMY = int(o["exp_army"])
            if o.get("max_minutes"):
                self.max_minutes = float(o["max_minutes"])
            if o.get("expand"):
                self.force_expand = True
            if o.get("target"):
                # attack this minimap point (and keep it as the target for two minutes)
                self.tgt_mm, self.tgt_seen = tuple(o["target"]), True
                self.target_lock = time.time() + 120
            if o.get("attack"):
                self.attacking = False
                self.wave_size = min(self.wave_size, max(food - self.peasants, 1))
            if o.get("retreat"):
                self.home_view()
                self.army_order(self.rally, attack=False)
                for i in range(len(self.hero_order_keys())):
                    self.keys(f"f{i + 1}")
                    self.click(*self.rally, button="right")
                self.attacking = False
                self.wave_size = max(self.wave_size, food - self.peasants + self.wave_step)

    # --------------------------------------------------------- economy etc ---

    def economy(self, food, cap):
        self.hero_guard()
        # (the expansion's own five miners are extra: they don't count against the home target)
        # hero first, for peasants too: while the Altar stands without a hero, a peasant is only
        # trained from gold beyond the hero's 425 (ten peasants in a row once kept the hero back
        # until 4:10; the Altar had been ready since about 1:50)
        # (only once his 100 lumber is nearly there: before that more lumber workers are the faster way)
        hero_wait = bool(self.built.get("altar") and not self.hero_queued and (self.res.get("wood") or 0) >= 60
                         and not self.afford("peasant", (425, 0)))
        # gold piling up while lumber is short: up to four more lumber workers
        short = (self.res.get("gold") or 0) > 400 and (self.res.get("wood") or 0) < 150
        target = self.peasant_target + (4 if short and self.insane else 0)
        if (self.peasants - getattr(self, "exp_peasants", 0) < target and food < cap and self.afford("peasant")
                and not hero_wait and time.time() - self.last_peasant > 15.5):
            self.group(1)
            want_gold = self.gold_workers < 5 and not getattr(self, "main_dry", False)
            if want_gold != getattr(self, "rally_gold", False) and (want_gold or self.tree):
                self.click(*(self.mine if want_gold else (self.tree or self.mine)), button="right")
                self.rally_gold = want_gold
            self.keys("p")
            self.peasants += 1
            if want_gold:
                self.gold_workers += 1
            self.last_peasant = time.time()
            self.log(f"peasant #{self.peasants} ({'gold' if want_gold else 'wood'})")

        # (off: on this two-player map the enemy is always in the opposite corner, and the other
        # two corners are expansion mines guarded by strong creeps that kill a lone scout)
        if (getattr(self, "want_scout", False) and not getattr(self, "scouted", False)
                and time.time() - self.t0 > 50 and self.peasants >= 8):
            self.scout()

        if self.every("rebalance", 30):
            self.home_view()
            self.rebalance()

        if self.every("idle", 8) and time.time() > getattr(self, "idle_pause", 0):
            # F8 selects an idle peasant but also jumps the camera to it; a minimap click brings
            # the home view back without touching the selection.
            for _ in range(3):
                self.hero_guard()
                if not V.idle_worker_shown(self.snap()):
                    break
                self.keys("f8")
                self.view_dirty = True
                time.sleep(0.2)
                if not name_match(V.selected_name(self.snap()), "peasant"):
                    break
                self.home_view()
                if not self.find_tree_with_peasant():
                    break
            self.home_view()

    def scout(self):
        """One lumber worker walks the other start locations (queued Shift+right-clicks on the
        minimap). Enemy buildings it passes stay on the minimap, so the attack knows where to go
        instead of sweeping the corners with the whole army."""
        self.scouted = True
        for lane_def in [l for l in self.LANES if l[0] in ("wood", "side", "seek")]:
            self.home_view()
            if self.select_builder(0, lane_def) != "wood":
                continue
            if not name_match(V.selected_name(self.snap()), "peasant"):
                self.click(0.392, 0.857)           # several selected: keep the first one only
                time.sleep(0.1)
                if not name_match(V.selected_name(self.snap()), "peasant"):
                    continue
            # the two neighbouring corners first, the far one between them
            route = [self.targets[1], self.targets[0], self.targets[2]]
            for i, t in enumerate(route):
                self.click(*V.minimap_to_frac(*t), button="right", mods=("shift",) if i else ())
                time.sleep(0.08)
            self.home_view()
            self.log(f"scout peasant sent to {[tuple(round(a, 2) for a in t) for t in route]}")
            return
        self.log("scout: no lumber worker found")

    def rebalance(self):
        """Keep exactly five peasants on the home gold mine (the expansion has its own five, trained
        at its Town Hall): one at a time from / to the lumber crew. The miners
        are counted on screen (unit health bars on the path between the mine and the Town Hall;
        some are inside the mine at any moment, so the best of a few looks is used), because a
        running count drifts when peasants die or get pulled for other work."""
        self.hero_guard()
        x0, x1 = sorted((self.mine[0], self.home[0]))
        y0, y1 = sorted((self.mine[1], self.home[1]))
        box = (x0 - 0.05, y0 - 0.06, x1 + 0.03, y1 + 0.02)
        if getattr(self, "main_dry", False):
            return                         # the home mine is gone: the expansion's five mine now
        img = self.snap()
        m = V.find_gold_mine(img)
        mine_gone = m is None or np.hypot(m[0] - self.mine[0], m[1] - self.mine[1]) > 0.15
        seen = []
        for _ in range(6):                 # some miners are always inside the mine: best of 6 looks
            seen.append(V.unit_bars(self.snap(), box))
            time.sleep(0.6)
        n = max(seen)
        # mined out: no gold pile AND nobody on the mining path, three checks in a row (the pile
        # alone can fail to show at night)
        self.mine_missing = getattr(self, "mine_missing", 0) + 1 if (mine_gone and n == 0) else 0
        if self.mine_missing >= 3 and time.time() - self.t0 > 600:
            self.main_dry = True
            self.gold_workers = 0
            self.log("home gold mine is gone (mined out): its five miners go to lumber, the expansion keeps its own five")
            return
        # with five miners, 3-5 are visible at some point in six looks (the rest are inside the
        # mine); only act on clear cases, one worker per check
        # soldiers standing at home also show bars in that box: only trust a high count while the
        # army is away (otherwise real miners would be sent off the mine)
        self.high_counts = getattr(self, "high_counts", 0) + 1 if (n >= 7 and self.attacking) else 0
        # at the mine itself (soldiers do not stand there): five miners never show more than
        # five bars around it; a queue of seven or more is too many on gold. One game had twelve
        # there and 48 lumber against 1,300 gold.
        mx, my = self.mine
        looks = []
        for _ in range(3):
            looks.append(V.crowd_units(self.snap(), (mx - 0.14, my - 0.13, mx + 0.10, my + 0.17)))
            time.sleep(0.4)
        near = sorted(looks)[1]            # the middle one of three looks
        self.mine_crowd = getattr(self, "mine_crowd", 0) + 1 if near >= 7.5 and not mine_gone else 0
        if self.mine_crowd >= 2:
            self.high_counts = max(self.high_counts, 2)
            self.log(f"about {near:.0f} workers at the gold mine: too many, one goes to lumber")
        # (five miners show four or five bars at some point in six looks; "at most three, twice in
        # a row" is one short. The old rule only refilled at 0-1 and left a mine with three.)
        self.low_counts = getattr(self, "low_counts", 0) + 1 if n <= 3 else 0
        if n <= 1 or self.low_counts >= 2:
            self.low_counts = 0
            self.gold_workers = 4          # short: one more from the lumber crew
        elif self.high_counts >= 2:
            self.gold_workers = 6          # clearly too many, twice in a row: one back to lumber
        else:
            self.gold_workers = 5
        self.log(f"miners seen on the mining path: {seen}")
        if self.gold_workers > 5:
            # more than five on gold (e.g. a builder sent back to the mine): one goes to lumber
            if self.select_builder(0, self.GOLD_LANE) == "gold":
                # a right-click on a known tree works whatever the worker carries (Gather is
                # missing from the card of one that carries gold)
                spot = self.tree or getattr(self, "last_tree", None)
                if spot:
                    self.home_view()
                    self.click(*spot, button="right")
                if spot or self.find_tree_with_peasant():
                    self.gold_workers -= 1
                    self.log("rebalance: gold -> wood")
        elif self.gold_workers < 5:
            # refill gold to five from the lumber crew, found like builders (lane boxes, then the
            # forest side, then a unit at the tree line); each found worker goes to the mine
            for _ in range(1):
                # lumber workers only: never the builder, never someone at a construction site
                for lane_def in [l for l in self.LANES if l[0] in ("wood", "side", "seek")]:
                    self.home_view()
                    if self.select_builder(0, lane_def) == "wood":
                        # several selected: click the first portrait in the selection panel to keep
                        # just one, so exactly one worker moves
                        if not name_match(V.selected_name(self.snap()), "peasant"):
                            self.click(0.392, 0.857)
                            time.sleep(0.1)
                        self.home_view()
                        self.click(*self.mine, button="right")
                        self.gold_workers += 1
                        self.log("rebalance: wood -> gold")
                        break
                else:
                    break

    def find_tree_with_peasant(self):
        """With a peasant selected, try Gather (G) + click on each tree candidate. An invalid target
        leaves the game in targeting mode (card shows only Cancel), so the first click that ends
        targeting hit a real tree. Then the Town Hall rally is pointed at it."""
        ref = self.tree or getattr(self, "last_tree", None) or self.home
        # (never a point on our own buildings: their grass rims look like tree canopy)
        self.tree_cands = [c for c in self.tree_cands if c == self.tree or self._free(0, c)]
        rest = sorted((c for c in self.tree_cands if c != self.tree),
                      key=lambda c: np.hypot(c[0] - ref[0], c[1] - ref[1]))   # trees next to the last one first
        # the forest edge retreats as it is cut: just beyond the last tree that worked (away from
        # the Town Hall, and a little to either side) is the likeliest place for the next one
        lt, near = self.tree or getattr(self, "last_tree", None), []
        if lt:
            d = np.array(lt) - np.array(self.home)
            d = d / (np.linalg.norm(d) + 1e-9)
            perp = np.array([-d[1], d[0]])
            for a_, b_ in ((0.03, 0), (0.03, 0.035), (0.03, -0.035), (0.06, 0)):
                q = np.array(lt) + a_ * d + b_ * perp
                if 0.03 < q[0] < 0.97 and 0.08 < q[1] < 0.70:
                    near.append((float(q[0]), float(q[1])))
        cands = (([self.tree] if self.tree else []) + near + rest)[:8]
        for p in cands:
            self.keys("g")
            time.sleep(0.15)
            if not V.in_placement_mode(self.snap()):
                # carrying lumber: Gather is gone from the card; click Return Resources (row 1,
                # col 3; its hotkey clashes with Repair) so the load gets dropped off
                self.keys("esc")
                self.click(V.CARD_COLS[3], V.CARD_ROWS[1])
                time.sleep(0.15)
                if V.in_placement_mode(self.snap()):
                    # that button was Gather after all (nothing carried): leave targeting, or the
                    # next left-click on a gold mine sends this worker mining
                    self.keys("esc")
                    self.log("peasant: Gather did not open at first; retry later")
                else:
                    self.log("peasant carrying lumber; returning it first")
                return False
            self.click(*p)
            time.sleep(0.2)
            if not V.in_placement_mode(self.snap()):
                self.last_tree = p
                self.tree_fails = 0
                if p != self.tree:
                    self.tree = p
                    self.log(f"tree confirmed at {p}")
                    self.group(1)
                    self.click(*p, button="right")
                return True
            self.keys("esc")
            if p in self.tree_cands:
                self.tree_cands.remove(p)   # chopped down or not a tree
            if p == self.tree:
                self.tree = None
        # nothing found in a few tries: walk it to the remaining tree area (it gets retried when idle);
        # only top up gold if it has fewer than 5 workers
        if self.gold_workers < 5:
            self.click(*self.mine, button="right")
            self.gold_workers += 1
            where = "gold (was short)"
        else:
            # no blind right-click any more: the old "nearest candidate" was usually the rim of
            # our own Town Hall. Where the last real tree stood is the best guess for the next
            # one (a right-click on a tree there harvests it); otherwise the worker waits.
            if getattr(self, "last_tree", None):
                self.click(*self.last_tree, button="right")
            where = "waits near the last tree" if getattr(self, "last_tree", None) else "waits"
        self.log(f"no tree in {len(cands)} tries ({len(self.tree_cands)} candidates left); peasant {where}; "
                 f"tried {[(round(c[0], 2), round(c[1], 2)) for c in cands]}")
        if self.every("treefail_shot", 60):
            self.home_view()
            self.hover(0.5, 0.75)
            time.sleep(0.15)
            self.save_debug(self.snap(), f"treefail_{int(time.time() - self.t0):05d}")
        # two failed rounds in a row: leave idle workers alone for a while. Late in one game the
        # search ran every 20 s for five seconds each time - a quarter of the bot's attention,
        # in the middle of its attack.
        self.tree_fails = getattr(self, "tree_fails", 0) + 1
        if self.tree_fails >= 2:
            self.idle_pause = time.time() + (60 if time.time() - self.t0 < 600 else 150)
        if self.every("tree_rescan", 30):
            # a whole round failed: the list is stale (the forest it was made from has been cut
            # down - the first stand is gone after about four minutes). Look again and replace it;
            # a night frame gives nothing, then the old list stays.
            self.home_view()
            self.hover(0.5, 0.75)
            time.sleep(0.15)
            new = [c for c in V.tree_candidates(self.snap(), self.home, avoid=[self.mine], n=60, spacing=0.025)
                   if self._free(0, c)]
            if new:
                self.tree_cands = new
                self.last_tree = None          # start from the trees nearest the Town Hall again
            self.log(f"tree rescan: {len(new)} found, {len(self.tree_cands)} candidates now")
        return False

    def construction(self, food, cap):
        placed = lambda k: self.built.get(k, 0) + sum(p["kind"] == k for p in self.pending)
        margin = 3 + 3 * self.built["barracks"] + (2 if self.hero_queued else 0)
        if self.rush or self.insane or self.siege:
            margin += 2 + (self.res.get("gold") or 0) // 400     # gold piling up = supply-blocked
        recent_farm = any(p["kind"] == "farm" and time.time() - p["t"] < (10 if self.rush else 25) for p in self.pending)
        # farms still being built don't show in the supply cap yet: count every farm placed in the
        # last ~70 s (construction is slow at Slow game speed)
        # (a farm takes 35 s at the fastest speed; counting placed farms for 70 s let a farm whose
        # builder was pulled away block new ones while the base sat supply-capped on 800 gold)
        building = sum(1 for t in getattr(self, "farm_times", []) if time.time() - t < 45)
        capped = cap < 100 and cap - food <= 4 and (self.res.get("gold") or 0) > 300 and self.every("farm_capped", 20)
        if (capped or cap + 6 * building < 100 and cap + 6 * building - food <= margin and not recent_farm) \
                and self.afford("farm"):
            self.build("farm")
            return
        if self.built["altar"] and not self.hero_queued:
            return       # save for the hero before any other building
        if (self.exp_mine_mm and not self.built["townhall2"] and not self.siege
                and not any(p["kind"] == "townhall2" for p in self.pending)
                and time.time() - self.t0 > (960 if self.insane else 720)
                # (against Insane only once the guards are dead: forcing it with them alive sent
                # the army and a builder into the camp just before the computer's main attack)
                and ((not self.camp_near(self.exp_mine_mm)) if self.insane else self.expansion_due())
                and not getattr(self, "force_expand", False)):
            # 12 minutes and still one mine: expand now (the army goes there first to cover it)
            self.force_expand = True
            self.log("expansion overdue: forcing it")
        plan = []
        if self.insane:
            nf, nr = getattr(self, "n_footman", 0), getattr(self, "n_rifleman", 0)
            if self.peasants >= 6:
                plan.append(("altar", 1))
            if self.peasants >= 7 and placed("altar"):
                plan.append(("barracks", 1))
            # against the Insane computer: Guard Towers at home early (they cost mostly lumber,
            # which piles up anyway). Its first attack (hero + 6-8 units at ~5 min) breaks on
            # towers + militia + the hero, instead of wiping the base
            if placed("barracks") and self.hero_queued:
                plan.append(("lumbermill", 1))
            if self.built["lumbermill"]:
                plan.append(("tower", 2))
            if nf >= 3:
                plan.append(("blacksmith", 1))     # early: Riflemen and the weapon upgrades need it
            keep_on = bool(getattr(self, "keep_started", None) or getattr(self, "keep_done", False))
            if placed("blacksmith") and self.built["tower"] >= 2 and (keep_on or time.time() - self.t0 > 480):
                # (after the Keep is started: four early towers took 280 lumber, and the Keep's
                # 210 was then missing while 800 gold lay unused)
                plan.append(("tower", 4))
            if self.built["tower"] >= 4 and time.time() - self.t0 > 420 and (self.res.get("wood") or 0) >= 120:
                # towers five and six from ten minutes on, whether or not the second hall
                # stands (they used to wait for it; the computer's main attack did not)
                plan.append(("tower", 6))
            if nr >= 2 or getattr(self, "keep_done", False):
                plan.append(("vault", 1))          # potions and a new Town Portal for the hero
            if (self.exp_mine_mm and not self.built["townhall2"] and self.exp_ground_clear()
                    and not getattr(self, "exp_crew", 0) and not getattr(self, "exp_builder_sent", None)
                    and getattr(self, "army_food_now", 0) >= 16      # (no workers out with the army gone)
                    and not any(p["kind"] == "townhall2" for p in self.pending)
                    and self.every("exp_crew_try", 20)):
                self.exp_send_crew()
            if self.exp_mine_mm and not self.built["townhall2"] and \
                    not any(p["kind"] == "townhall2" for p in self.pending):
                # the second Town Hall as soon as its mine's guards are dead (no longer waiting for
                # the Vault): with five miners of its own it doubles the gold income
                if (self.exp_ground_clear() or getattr(self, "force_expand", False)) \
                        and self.afford("townhall2") and self.every("try_expand", 15):
                    self.expand()
                    return
            wood = self.res.get("wood") or 0
            exp_set = self.built["townhall2"] or any(p["kind"] == "townhall2" for p in self.pending)
            if self.built["lumbermill"] and self.built["townhall2"]:
                # GuardSecondary: towers at the expansion (four when lumber is piling up: the
                # computer killed a hall with two)
                plan.append(("tower2", 4 if wood > 300 else 2))
            if self.built["tower"] >= 8 and wood > 800 and time.time() - self.t0 > 1200:
                # late game, lumber in the thousands: twelve at home (the computer's
                # counter-attack at 34 minutes went through eight)
                plan.append(("tower", 12))
            if self.built["tower"] >= 6 and wood > 200 and time.time() - self.t0 > 540:
                # lumber piles up into the thousands while gold is short: a Guard Tower is 100
                # gold and 70 lumber and needs no supply. Eight at home before the computer's
                # main attack (16-18 min).
                plan.append(("tower", 8))
            if getattr(self, "keep_done", False):
                plan.append(("sanctum", 1))
            if getattr(self, "castle_done", False):
                # a third production line that is not a Barracks: Gryphon Riders (the gold piles
                # up faster than one Barracks and the Sanctum can spend it)
                plan.append(("aviary", 1))
            # spare lumber and gold become more Guard Towers (up to 12): the Insane computer's
            # waves keep coming, and towers are the only defence that needs no supply
            if (self.built["tower"] >= 6 and placed("tower") < 9 and (self.res.get("wood") or 0) > 400
                    and (self.res.get("gold") or 0) > 700):
                plan.append(("tower", placed("tower") + 1))
            self.saving_for = None
            tr = self.tech_reserve(food)
            for kind, n in plan:
                if placed(kind) < n:
                    self.saving_for = kind
                    # (towers beyond the fourth wait for the Keep/Castle money)
                    # (...but only once eight stand: a 40-unit attack came at 10:30 against four)
                    res = tr if kind == "tower" and placed("tower") >= 8 else (0, 0)
                    if self.afford(kind, res) and self.every(f"try_{kind}", 4):
                        self.build(kind)
                    return
            return
        if self.siege:
            if self.peasants >= 7:
                plan.append(("altar", 1))
            if placed("altar") >= 1:
                plan.append(("barracks", 1))
            if placed("barracks") >= 1 and self.hero_queued:
                plan.append(("lumbermill", 1))      # Guard Tower upgrades need it
            if getattr(self, "siege_towers", 0) >= 3:
                plan.append(("blacksmith", 1))
            self.saving_for = None
            for kind, n in plan:
                if placed(kind) < n:
                    self.saving_for = kind
                    if self.afford(kind) and self.every(f"try_{kind}", 4):
                        self.build(kind)
                    return
            return
        if self.rush and not getattr(self, "pushed", False):
            if self.peasants >= 7:
                plan.append(("altar", 1))
            if placed("altar") >= 1:
                plan.append(("barracks", 1))
            if placed("barracks") >= 1:
                plan.append(("blacksmith", 1))     # one Barracks is enough: its queue stays full
            self.saving_for = None
            for kind, n in plan:
                if placed(kind) < n:
                    self.saving_for = kind
                    if self.afford(kind) and self.every(f"try_{kind}", 4):
                        self.build(kind)
                    return
            return
        if self.peasants >= 7:
            plan.append(("altar", 1))          # hero first: it is the strongest early unit
        if placed("altar") >= 1:
            plan.append(("barracks", 1))       # Normal's first attack comes at ~6 min: units early
        if placed("barracks") >= 1 and self.hero_queued:
            plan.append(("blacksmith", 1))
        if getattr(self, "keep_done", False):
            plan.append(("vault", 1))          # healing potions need the Keep anyway
        # the second gold mine as soon as its guards are dead (or when ordered)
        if (self.exp_mine_mm and not self.built["townhall2"] and self.built["barracks"] >= 1
                and (getattr(self, "force_expand", False) or not self.camp_near(self.exp_mine_mm))
                and not any(p["kind"] == "townhall2" for p in self.pending)
                and self.afford("townhall2") and self.every("try_expand", 15)):
            self.expand()
            return
        if getattr(self, "keep_done", False):
            plan.append(("sanctum", 1))      # needs the Keep
        # turtle: Lumber Mill right after the Blacksmith, then Guard Towers at the base entrance (they
        # cost mostly lumber, which piles up anyway); the computer's attacks break on them
        if self.built["blacksmith"]:
            plan.append(("lumbermill", 1))
        if self.built["lumbermill"]:
            plan.append(("tower", 2))
        if self.built["townhall2"] and self.built["lumbermill"]:
            # like the built-in AI's GuardSecondary: towers at the expansion; the computer only
            # attacks a towered expansion when it has siege in daylight
            plan.append(("tower2", 2))
        self.saving_for = None
        for kind, n in plan:
            if placed(kind) < n:
                self.saving_for = kind     # unit training leaves this much gold/lumber alone
                if self.afford(kind) and self.every(f"try_{kind}", 4):
                    self.build(kind)
                return   # save up for the next planned building before spending on units

    def tech_reserve(self, food):
        """Gold and lumber kept back for the next Town Hall upgrade (Keep, then Castle) while it
        is neither running nor done. It used to apply to Barracks units only: Sanctum units,
        research and extra towers went on spending, and the Castle came five minutes late."""
        if (self.insane and self.built["blacksmith"] and self.built["barracks"] >= 1 and self.built["lumbermill"]
                and not getattr(self, "keep_started", None) and not getattr(self, "castle_done", False)
                and food - self.peasants >= 9 and not getattr(self, "defending", False)
                and not (getattr(self, "keep_done", False) and self.exp_waiting() and self.expansion_due())):
            return (360, 210)
        return (0, 0)

    def production(self, food, cap):
        self.hero_guard()
        defending = getattr(self, "defending", False)
        tr = self.tech_reserve(food)
        if (self.built["altar"] and not self.hero_queued and self.afford("hero") and cap - food >= 5
                and self.every("hero_try", 5)):
            self.group(GROUP["altar"])
            time.sleep(0.12)
            if self.every("altar_shot", 99999):
                self.save_debug(self.snap(), "altar_card")
            # an Altar still under construction shows no hero buttons: wait until it is finished
            if V.card_cell(self.snap(), *HERO_CELL[self.hero_key]).mean() > 15:
                self.keys(self.hero_key)
                self.hero_queued = time.time()
                self.log("hero queued")
        if self.built["altar"] and not self.hero_queued and not (defending and time.time() - self.t0 > 240):
            # the Altar stands: every coin goes to the hero first (it wins the early fights). An
            # alarm in the first minutes is the computer's scout: footmen bought for it once cost
            # the hero's 425 gold and delayed him by minutes.
            return
        if self.hero_queued and time.time() - self.hero_queued > 60 and self.hero_skills and self.every("skills", 20):
            if V.hero_hp(self.snap()) is not None and self.learn_skill(0, self.hero_skills):
                self.skill_learned = True
        ks = self.hero_order_keys()
        for i in range(1, len(ks)):
            # the second and third hero learn skills too (one game ended with a level-4 Archmage
            # that had four unspent points)
            if self.every(f"skills{i}", 20) and V.hero_hp(self.snap(), i) is not None:
                self.learn_skill(i, self.__dict__.setdefault("extra_skills", {}).setdefault(ks[i], list(EXTRA_SKILLS[ks[i]])))
        if (self.hero_queued and time.time() - self.hero_queued > 70 and self.every("revive", 30)
                and V.hero_hp(self.snap()) is None and self.afford("peasant", (100, 0))):
            # no hero portrait: the hero died; the Altar's first button revives it
            self.group(GROUP["altar"])
            time.sleep(0.12)
            # a dead hero's Revive button takes the first slot; the hero's own button trains it
            # if it was never made (both do nothing otherwise)
            self.click(V.CARD_COLS[0], V.CARD_ROWS[0])
            r, c = HERO_CELL[self.hero_key]
            self.click(V.CARD_COLS[c], V.CARD_ROWS[r])
            self.log("hero missing: revive/train at the Altar")
        if (len(ks) > 1 and self.every("revive_extra", 30) and self.afford("peasant", (150, 0))
                and time.time() - getattr(self, "extra_hero_t", time.time()) > 90):
            img = self.snap()
            dead = [i for i in range(1, len(ks)) if V.hero_hp(img, i) is None]
            if dead:
                self.group(GROUP["altar"])
                time.sleep(0.12)
                self.click(V.CARD_COLS[0], V.CARD_ROWS[0])     # a dead hero's Revive button
                for i in dead:
                    r, c = HERO_CELL[ks[i]]
                    self.click(V.CARD_COLS[c], V.CARD_ROWS[r])
                self.log(f"hero {[i + 1 for i in dead]} missing: revive at the Altar")
        # more heroes, like the Insane AI (three by the end): Archmage after the Keep, Paladin after
        # the Castle; they walk to the rally point and fight with the army
        n_heroes = getattr(self, "n_heroes", 1)
        extra = [(k, need) for k, need in (("a", "keep_done"), ("m", "keep_done"), ("p", "castle_done"))
                 if k != self.hero_key][:2]
        if (not defending and self.hero_queued and n_heroes - 1 < len(extra) and self.afford("hero")
                and cap - food >= 5 and self.every("extra_hero", 20)):
            key, need = extra[n_heroes - 1]
            if getattr(self, need, False):
                self.group(GROUP["altar"])
                time.sleep(0.12)
                if V.card_cell(self.snap(), *HERO_CELL[key]).mean() > 15:
                    r, c = HERO_CELL[key]
                    self.click(V.CARD_COLS[c], V.CARD_ROWS[r])   # (the Paladin's hotkey is not P)
                    self.n_heroes = n_heroes + 1
                    self.extra_hero_t = time.time()
                    self.log(f"hero #{self.n_heroes} queued ({key})")
        if self.every("regroup", 60) and len(self.bpos.get("barracks", [])) > 1:
            self.regroup("barracks")
        if self.every("rallies", 45):
            for kind in ("barracks", "altar", "sanctum"):
                if self.built[kind]:
                    self.group(GROUP[kind])
                    self.click(*self.rally, button="right")
        # Keep: Town Hall card, bottom-left button (row 2, col 0)
        if (not defending and not (self.rush and not getattr(self, "pushed", False))
                and not (self.siege and getattr(self, "siege_towers", 0) < 8)
                and not (self.insane and not self.built["lumbermill"])
                and not getattr(self, "castle_done", False) and self.built["blacksmith"] and self.built["barracks"] >= 1
                and food - self.peasants >= 9 and self.every("keep", 15)):
            self.group(1)
            time.sleep(0.15)
            img = self.snap()
            name = V.selected_name(img)
            # while upgrading, the panel already shows the new name, but the card is empty except
            # Cancel; a finished upgrade has the Peasant button (row 0, col 0) back
            upgrading = V.card_cell(img, 0, 0).mean() < 15
            if upgrading:
                pass
            elif name_match(name, "castle"):
                self.castle_done = True
                self.log("Castle finished")
            elif name_match(name, "keep") and not getattr(self, "keep_done", False):
                self.keep_done, self.keep_started = True, None   # next: Keep -> Castle, same button
                self.log("Keep finished")
            elif V.card_cell(img, 2, 0).mean() < 15:
                pass   # button gone: the upgrade is running
            elif getattr(self, "keep_done", False) and self.exp_waiting() and self.expansion_due():
                pass   # only while the army is on its way to the second mine or its hall is being
                       # paid for; otherwise tech goes ahead (user rule: prioritise higher tiers)
            elif self.afford("castle" if getattr(self, "keep_done", False) else "keep"):
                # Upgrade to Keep / Castle: hotkey U, card row 2 col 0
                self.keys("u")
                time.sleep(0.15)
                if V.card_cell(self.snap(), 2, 0).mean() < 15:
                    self.keep_started = time.time()
                    self.log(f"upgrading to {'Castle' if getattr(self, 'keep_done', False) else 'Keep'}")
        # Blacksmith upgrades: swords, gunpowder, plating (top row); unavailable ones do nothing
        # (research used to wait for 650 spare gold, which a one-mine economy almost never has)
        if (not defending and self.built["blacksmith"] and self.afford("upgrade", (150 + tr[0], tr[1]))
                and self.every("upgrades", 45)):
            self.group(GROUP["blacksmith"])
            # one upgrade per round, in turn (three at once took 325 gold in one go while the
            # Barracks stood empty)
            self.up_i = getattr(self, "up_i", -1) + 1
            self.click(V.CARD_COLS[self.up_i % 3], V.CARD_ROWS[0])
            time.sleep(0.1)
            self.log(f"blacksmith upgrade {self.up_i % 3} queued")
        # Healing potions from the Arcane Vault (sold only to a hero next to it, so just try:
        # the gold only drops if the sale went through)
        inv = self.inventory()
        heals = sum(1 for x in inv if x in ("potion", "regen"))
        if self.built["vault"] and self.every("buy_items", 12) and None in inv:
            mana = V.hero_mana(self.snap())
            if (getattr(self, "keep_done", False) and "tp" not in inv and self.afford("tp")):
                self.buy_item("tp")          # Town Portal first: the hero's way out of a lost fight
            elif heals < 1 and self.afford("potion"):
                self.buy_item("potion" if getattr(self, "keep_done", False) else "regen")
            elif heals < 2 and self.afford("potion", (200, 0)):
                self.buy_item("potion" if getattr(self, "keep_done", False) else "regen")
            elif mana is not None and mana < 0.5 and "clarity" not in inv and self.afford("peasant"):
                self.buy_item("clarity")     # mana for Water Elemental / Storm Bolt
        # Scout Towers -> Guard Towers (hotkey G on the tower card)
        if (self.built["tower"] + self.built["tower2"] > getattr(self, "guard_towers", 0) and self.afford("guardtower")
                and self.every("guardtower", 6 if (getattr(self, "siege_on", None) or getattr(self, "fort", None)) else 20)):
            # towers have no control group (8 is the builder): click each known tower directly
            upgraded = getattr(self, "gt_done", set())
            for view, p in (self.bpos.get("tower", []) + self.bpos.get("tower2", []))[::-1]:
                if (view, p) in upgraded:
                    continue
                self.set_view(view)
                self.click(*p)
                time.sleep(0.12)
                img = self.snap()
                if getattr(self, "siege_on", None) and self.every("gt_diag", 15):
                    cells = [[int(V.card_cell(img, r, c).mean()) for c in range(4)] for r in range(3)]
                    self.log(f"guard tower check view {view} {tuple(round(a, 2) for a in p)}: "
                             f"selected {V.selected_name(img)!r}, card {cells}")
                    self.save_debug(img, "gt_diag")
                if V.card_cell(img, 2, 0).mean() > 15:      # Guard Tower button (row 2, col 0)
                    self.click(V.CARD_COLS[0], V.CARD_ROWS[2])
                    time.sleep(0.15)
                    if V.card_cell(self.snap(), 2, 0).mean() < 15:  # card emptied: upgrade running
                        self.guard_towers = getattr(self, "guard_towers", 0) + 1
                        upgraded.add((view, p))
                        self.gt_done = upgraded
                        if view == getattr(self, "siege_view", -1):
                            self.gt_stage_times = getattr(self, "gt_stage_times", []) + [time.time()]
                        self.log("tower -> Guard Tower")
                        break
            self.home_view()
        # Priests (Heal is on autocast by default): one every 25 s up to ~6 alive
        # (against Insane the Sanctum is a second production line next to the one Barracks:
        # Priest and Sorceress in turn - Sorceresses slow the enemy by themselves - every 12 s)
        # (casters support the line, they are not the line: at most four plus one for every
        # three Barracks units - one army was a dozen Sorceresses and Priests around the heroes)
        if (self.built["sanctum"] and cap - food >= 2 and self.afford("priest", (100 + tr[0], tr[1]))
                and (not self.insane or getattr(self, "n_casters", 0) < 4 + getattr(self, "n_units", 0) // 3)
                and self.every("priest", 12 if self.insane else 25)):
            self.group(GROUP["sanctum"])
            self.n_casters = getattr(self, "n_casters", 0) + 1
            # card: Sorceress in the first cell, Priest in the second (seen in game: the first
            # cell's units come out as 女巫)
            priest = self.insane and self.n_casters % 2 == 0
            self.click(V.CARD_COLS[1 if priest else 0], V.CARD_ROWS[0])
            self.log("train priest" if priest else "train sorceress")
        # Gryphon Riders: the Aviary has no control group, so click it where it stands
        if (self.built.get("aviary") and cap - food >= 4 and self.afford("gryphon", (100, 0))
                and self.every("gryphon", 12)):
            for view, p in self.bpos.get("aviary", [])[:1]:
                self.set_view(view)
                self.click(*p)
                time.sleep(0.12)
                img = self.snap()
                if name_match(V.selected_name(img), "aviary") and V.card_cell(img, 0, 0).mean() > 15:
                    self.click(V.CARD_COLS[0], V.CARD_ROWS[0])
                    self.log("train gryphon rider")
            self.home_view()
        # five miners per gold mine: the expansion trains its own five as soon as its Town Hall is
        # finished (its rally point is the mine), while the home mine keeps its five
        if (not defending and self.built["townhall2"]
                and getattr(self, "exp_peasants", 0) < 5 and cap - food >= 1
                and self.afford("peasant") and self.every("exp_peasant", 16)):
            self.group(GROUP["townhall2"])
            time.sleep(0.12)
            img = self.snap()
            # a hall still under construction has no Peasant button (only Cancel): wait for it
            if name_match(V.selected_name(img), "townhall2") and V.card_cell(img, 0, 0).mean() > 15:
                self.keys("p")
                self.exp_peasants = getattr(self, "exp_peasants", 0) + 1
                self.peasants += 1
                self.log(f"expansion peasant #{self.exp_peasants} of 5 (second mine)")
            elif self.every("exp_hall_wait_log", 60):
                self.log(f"expansion Town Hall not ready for peasants yet (selected {V.selected_name(img)!r})")
        nb = self.built["barracks"]
        if nb and self.every("barracks_ready", 20) and not getattr(self, "barracks_ok", False):
            # trained units only come from a finished Barracks: its card shows the Footman button
            self.group(GROUP["barracks"])
            time.sleep(0.1)
            self.barracks_ok = V.card_cell(self.snap(), 0, 0).mean() > 15
        if nb and not getattr(self, "barracks_ok", False):
            nb = 0
        interval = 8 if defending else (5 if self.rush or self.insane or self.siege else 12)
        if nb and cap - food >= 2 and time.time() - self.timers.get("unit", 0) > interval / nb:
            reserve = (100, 0) if self.built["altar"] and not self.hero_queued else (0, 0)
            if (not (self.rush and not getattr(self, "pushed", False)) and not self.siege
                    and self.built["blacksmith"] and self.built["barracks"] >= 1 and not getattr(self, "keep_started", None)
                    and not getattr(self, "castle_done", False) and food - self.peasants >= 9
                    and not (getattr(self, "keep_done", False) and self.exp_waiting() and self.expansion_due())):
                reserve = (360, 210)   # save for the Keep/Castle once there is an army to defend with
            elif getattr(self, "keep_done", False) and not self.built["sanctum"]:
                reserve = (150, 140)   # save for the Arcane Sanctum
            if getattr(self, "saving_for", None):
                c = COST[self.saving_for]
                reserve = (max(reserve[0], c[0]), max(reserve[1], c[1]))
            if (self.exp_mine_mm and not self.built["townhall2"] and self.built["barracks"] >= 1
                    and not any(p["kind"] == "townhall2" for p in self.pending)
                    and (getattr(self, "force_expand", False)
                         or (self.exp_ground_clear() if self.insane else not self.camp_near(self.exp_mine_mm)))
                    and not self.expansion_due()):
                # (when expansion_due() is true, afford() already keeps the hall's price back;
                # doing it here as well made every unit wait for 975 gold - 160 s without a
                # single unit and 1,017 gold in the bank when the computer attacked)
                c = COST["townhall2"]           # the expansion is due: units wait for its Town Hall
                reserve = (max(reserve[0], c[0]), max(reserve[1], c[1]))
            if defending:
                reserve = (0, 0)       # every coin into units while the base is attacked
            # Castle + Lumber Mill + Blacksmith unlock Knights: from then on every other order is a
            # Knight (the winning Insane AI's late army); before that Footmen and Riflemen alternate
            k = getattr(self, "n_units", 0)
            knights_ok = getattr(self, "castle_done", False) and self.built["lumbermill"] and self.built["blacksmith"]
            # user rule (2026-12-01): a balanced army of higher-tier units, not a mass of Footmen.
            #  - four Footmen as the first front line, then two Riflemen for every Footman;
            #  - with the Castle: three Knights for every Rifleman, and no more Footmen.
            # The wanted unit is waited for; a Footman is no longer the fallback whenever the gold
            # is short of a Rifleman or Knight (that fallback is what made the army all Footmen).
            nf = getattr(self, "n_footman", 0)
            if knights_ok:
                want = "knight" if k % 4 != 3 else "rifleman"
            elif self.built["blacksmith"] and nf >= 4:
                want = "rifleman" if k % 3 != 0 else "footman"
            else:
                want = "footman"
            unit = want if self.afford(want, reserve) else None
            if unit is None and defending and self.afford("footman", reserve):
                unit = "footman"               # under attack: whatever comes out fastest
            gold_now, wood_now = self.res.get("gold") or 0, self.res.get("wood") or 0
            if unit is None and gold_now >= 450 and wood_now < COST[want][1] + reserve[1] + 40:
                # gold is piling up and lumber is what is missing (821 gold and 42 lumber at
                # 4:46 in one game, the Barracks idle): Footmen cost no lumber
                if self.afford("footman", (reserve[0] if wood_now >= reserve[1] else 0, 0)):
                    unit = "footman"
            if unit:
                self.group(GROUP["barracks"])
                # rich: queue two (each Barracks in the group gets one)
                n = 2 if (self.res.get("gold") or 0) > 450 else 1
                # keep the (single) Barracks' queue full: up to 3 orders when the gold is there
                n = max(1, min(3, (self.res.get("gold") or 0) // 200))
                # ...but never more than the gold above the reserve pays for
                n = max(1, min(n, ((self.res.get("gold") or 0) - reserve[0]) // COST[unit][0]))
                # a queued unit is paid for at once: with three already waiting (third slot of
                # the training queue lit), more orders only lock gold away from towers and tech
                time.sleep(0.1)
                q = V.crop(self.snap(), (0.436, 0.938, 0.460, 0.968))   # second waiting slot = three in all
                if q.mean() > 60:
                    n = 0
                    self.timers["unit"] = time.time()
                for _ in range(n):
                    self.keys({"knight": "k", "rifleman": "r", "footman": "f"}[unit])
                if n:
                    # (what was just spent is gone for the rest of this step too: the expansion
                    # check right after used to see the old number)
                    self.res["gold"] = max(0, (self.res.get("gold") or 0) - n * COST[unit][0])
                    self.res["wood"] = max(0, (self.res.get("wood") or 0) - n * COST[unit][1])
                    self.n_units = k + 1
                    setattr(self, f"n_{unit}", getattr(self, f"n_{unit}", 0) + n)
                    self.timers["unit"] = time.time()
                    self.log(f"train {unit} #{self.n_units}")

    def attack_target(self):
        """Minimap point to attack: the largest enemy cluster seen on the minimap, else the
        current entry of the start-location sweep list."""
        if time.time() < getattr(self, "target_lock", 0):
            return V.minimap_to_frac(*self.tgt_mm)
        if self.every("retarget", 15) or not hasattr(self, "tgt_mm"):
            seen, hue = V.minimap_enemy_target(self.snap(), self.cam, return_hue=True)
            if hue is not None:
                self.enemy_hue = hue
            new = seen or self.targets[self.target_i]
            if seen:
                self.note_enemy(seen)
            if new != getattr(self, "tgt_mm", None):
                self.log(f"target {'enemy seen at' if seen else 'sweep'} {tuple(round(a, 2) for a in new)}")
            self.tgt_mm, self.tgt_seen = new, bool(seen)
        return V.minimap_to_frac(*self.tgt_mm)

    def defend(self, img, army_food=0):
        """Enemies (or the attack ping) near our base on the minimap: pull everything home.
        Returns True while defending, so the attack logic waits."""
        home = V.minimap_to_frac(*self.cam)
        if V.minimap_threat_near(img, self.cam):
            self.last_threat = time.time()
            if (self.rush or getattr(self, "siege_on", None)) and self.attacking:
                # the push keeps going: lumber-worker Militia (and towers) hold the base meanwhile
                if not getattr(self, "militia", None):
                    self.call_militia("base raided during the push")
                return False
            if not getattr(self, "defending", False):
                self.defending = True
                self.defend_since = time.time()
                self.log("base under attack: army home")
                # (not in the first minutes: that alarm is the computer's scout walking past, and
                # militia called for it cost 45 s of lumber in two games)
                # (from 13 minutes on every attack is the computer's main army: the lumber workers
                # fight at the towers too, whatever the army's size)
                if ((army_food < 16 or time.time() - self.t0 > 780) and not getattr(self, "militia", None)
                        and time.time() - self.t0 > 200):
                    self.call_militia("base under attack")
            self.threat_since = getattr(self, "threat_since", None) or time.time()
            if (time.time() - self.threat_since > 5 and time.time() < getattr(self, "army_far_until", 0)
                    and "tp" in self.inventory() and time.time() - self.t0 > 420 and self.every("tp_home", 10)):
                # the base is attacked while the army is far out: the Town Portal scroll brings
                # the hero and the troops around him home at once (walking back took over a
                # minute; the base once fell in 90 s)
                hp = V.hero_hp(self.snap())
                if hp is not None:
                    self.town_portal(hp, retreat=False, why="base under attack, army far away")
            self.summon_elemental()
            if self.every("bolt", 6) and self.bolt_enemy_hero():
                return True
            if self.every("defend_order", 4):
                self.creep_tgt = None
                self.army_order(home)
                self.heroes_order(home)           # the heroes fight at home too
                rx, ry = self.rally
                self.home_view()
                self.drag(rx - 0.1, ry - 0.13, rx + 0.1, ry + 0.13)
                img2 = self.snap()
                if not V.card_empty(img2) and not name_match(V.selected_name(img2), "peasant"):
                    self.keys("a")
                    self.click(*home)
                if self.every("role_bind", 30):
                    self.bind_army()
            return True
        if time.time() - getattr(self, "last_threat", 0) > 15:
            self.threat_since = None
        if getattr(self, "defending", False) and time.time() - self.last_threat > 15:
            self.defending = False
            self.counter_due = time.time()
            self.log("threat gone")
            if time.time() - self.t0 > 780 and self.last_threat - getattr(self, "defend_since", self.last_threat) > 12:
                # a real attack (more than a scout passing), beaten at home
                self.waves_held = getattr(self, "waves_held", 0) + 1
                self.log(f"attack wave #{self.waves_held} beaten at the base")
        if (getattr(self, "militia", None) and not getattr(self, "defending", False)
                and not getattr(self, "militia_for_camp", False)
                and time.time() - getattr(self, "last_threat", 0) > 15 or
                getattr(self, "militia", None) and time.time() - self.militia > 48):
            # Back to Work (Town Hall card row 2, col 2; it only affects Militia), then the idle
            # handler sorts them out
            self.group(1)
            time.sleep(0.1)
            self.click(V.CARD_COLS[2], V.CARD_ROWS[2])
            self.militia = None
            self.log("Back to Work")
        if not getattr(self, "defending", False) and self.exp_mine_mm and (
                self.built.get("townhall2") or any(p["kind"] == "townhall2" for p in self.pending)):
            # the second base: the computer went for it three and a half minutes after the hall
            # was started and killed it while the army stood at home. Enemies there (and none at
            # home): the whole army attack-moves to it.
            if V.minimap_threat_near(img, self.exp_mine_mm, radius=0.1):
                self.exp_threat = time.time()
                if not getattr(self, "exp_defending", False):
                    self.exp_defending = True
                    self.exp_def_since = time.time()
                    self.log("expansion under attack: army goes there")
                since = time.time() - getattr(self, "exp_def_since", time.time())
                if (5 < since < 40 and "tp" in self.inventory() and time.time() - self.t0 > 420
                        and time.time() - getattr(self, "exp_hall_t", time.time()) > 150
                        and self.every("tp_exp", 10)):
                    # on foot the army needs more than a minute to get there; the scroll takes
                    # the hero and the troops around him to the second hall at once
                    hp = V.hero_hp(self.snap())
                    if hp is not None:
                        self.town_portal(hp, retreat=False, why="expansion under attack", dest=self.exp_mine_mm)
                if self.every("exp_defend_order", 6):
                    self.creep_tgt = None
                    p = V.minimap_to_frac(*self.exp_mine_mm)
                    self.army_order(p)
                    self.heroes_order(p)
                return True
            if getattr(self, "exp_defending", False) and time.time() - getattr(self, "exp_threat", 0) > 20:
                self.exp_defending = False
                self.log("expansion: threat gone, army back home")
                self.home_view()
                self.army_order(self.rally, attack=False)
                self.heroes_order(self.rally, attack=False)
        return getattr(self, "defending", False)

    def call_militia(self, why, for_camp=False):
        """Turn lumber workers (never the five miners) into Militia for ~45 s: select them with the
        forest-side / tree-line boxes and press the peasant's own Call to Arms button (card row 2,
        col 1). The Town Hall's Call to Arms is not used: it would take the miners too."""
        n = 0
        for lane in (("side", 0, 0), ("seek", 0, 0)):
            self.home_view()
            if not self.select_builder(0, lane):
                continue
            img = self.snap()
            if not name_match(V.selected_name(img), "peasant") and V.card_cell(img, 2, 1).mean() < 15:
                continue
            # (both boxes avoid the mining path: the side box stops short of the mine, the tree-line
            # pick keeps away from the mine and the hall, so no miner is ever in the selection)
            self.click(V.CARD_COLS[1], V.CARD_ROWS[2])
            n += 1
            break
        if n:
            self.militia, self.militia_for_camp = time.time(), for_camp
            self.log(f"Militia from the lumber crew ({why})")
        self.home_view()

    def summon_elemental(self):
        """Archmage: a Water Elemental (W, an instant summon next to him; the built-in AI learns it
        first) every 20 s while creeping or fighting; it tanks for the hero. Without mana or while
        on cooldown the key does nothing."""
        ks = self.hero_order_keys()
        if "a" not in ks or not self.every("elemental", 20):
            return
        i = ks.index("a")
        if i not in self.heroes_fit():
            return
        self.keys(f"f{i + 1}", "w")

    def bolt_enemy_hero(self):
        if self.hero_key != "m":
            return False
        """Mountain King micro: centre on him (F1 twice), find hero health bars (wide, with a mana
        bar) around him, Storm Bolt (T) the nearest one; the game refuses a friendly target (the
        cursor stays in targeting mode), so an accepted cast means an enemy hero. Then both army
        groups attack that hero. Returns True if a bolt went out."""
        if V.hero_hp(self.snap()) is None or getattr(self, "hero_retreat", False):
            return False
        self.keys("f1")
        time.sleep(0.08)
        self.keys("f1")                      # second tap centres the camera on him
        self.view_dirty = True
        time.sleep(0.25)
        img = self.snap()
        me = (0.5, 0.42)
        # longest health bars first (heroes), within Storm Bolt range, not the Mountain King himself
        cands = [p for p in V.hero_bars(img) if 0.05 < np.hypot(p[0] - me[0], p[1] - me[1]) < 0.45]
        for p in cands[:3]:
            self.keys("t")
            time.sleep(0.1)
            if not V.in_placement_mode(self.snap()):
                return False                     # not learned yet, no mana or on cooldown
            self.click(*p)
            time.sleep(0.15)
            if V.in_placement_mode(self.snap()):
                self.keys("esc")                 # refused: one of our own heroes
                continue
            # focus fire: the ranged group (9) shoots the stunned hero (right-click = attack it);
            # the melee group (3) attack-moves onto him so it keeps fighting whatever blocks the way
            self.group(GROUP["army2"])
            self.click(*p, button="right")
            self.group(GROUP["army"])
            self.keys("a")
            self.click(*p)
            self.log(f"Storm Bolt on an enemy hero at {tuple(round(a, 2) for a in p)}; army focuses it")
            return True
        return False

    def hero_safety(self, img):
        """The AI focuses heroes: walk the hero home when it is low, let it rejoin when healed."""
        now = time.time()
        tgt = getattr(self, "creep_tgt", None)
        if (self.attacking and now - self.attacking > 25 or getattr(self, "exp_defending", False)
                or tgt and now - getattr(self, "creep_since", now) > 25
                and np.hypot(tgt[0] - self.cam[0], tgt[1] - self.cam[1]) > 0.25):
            self.army_far_until = now + 40      # the army is well away from the base (Town Portal home)
        f = getattr(self, "fort", None)
        if f and now - f["t"] > 30:
            self.army_far_until = self.hero_far_until = now + 40
        self.extra_heroes_safety(img)
        hp = V.hero_hp(img)
        if hp is None and self.hero_queued and time.time() - self.hero_queued > 70:
            self.hero_retreat = False      # dead: he comes back from the Altar at full health
        if hp is None or not self.hero_queued or time.time() - self.hero_queued < 50:
            return     # (no hero yet: a "4 %" was read off the empty portrait corner at ~105 s)
        # the bar flickers while the hero is hit, so healing must be seen on several reads
        self.hp_hist = (getattr(self, "hp_hist", []) + [hp])[-6:]
        away = bool(self.attacking or getattr(self, "creep_tgt", None) or getattr(self, "exp_defending", False))
        if not getattr(self, "tp_init", False):
            # the first hero comes with a Scroll of Town Portal in his first slot (seen in game);
            # the bot never knew it had one, so it was never used
            self.tp_init = True
            if "tp" not in self.inventory() and self.inventory()[0] is None:
                self.inventory()[0] = "tp"
        if away:
            self.hero_far_until = time.time() + 45      # still far from home for a while after
        far = away or time.time() < getattr(self, "hero_far_until", 0)
        # user rule (2026-12-01): hero survival first. Low health away from home = Town Portal at
        # once, also when he is already walking back (the walk is what got him killed before).
        if (hp < 0.42 and time.time() < getattr(self, "army_far_until", 0) and "tp" in self.inventory()
                and self.every("tp_use", 8)):
            self.town_portal(hp)
        if hp < 0.5 and not getattr(self, "hero_retreat", False):
            self.hero_retreat = True
            self.retreat_t = time.time()
            self.log(f"hero hp {hp:.0%}: retreating")
        # (rejoin at 58 %, not 65 %: without a fountain or Priests the Mountain King regains about
        # 5 % a minute, and a 36-food army once stood at home for two minutes waiting for him)
        elif (getattr(self, "hero_retreat", False) and len(self.hp_hist) >= 4 and min(self.hp_hist[-4:]) > 0.58
              and time.time() - self.retreat_t > 8):
            self.hero_retreat = False
            self.log("hero healed: rejoining")
        if hp < 0.4 and self.every("potion_use", 6):
            self.drink_potion()
        # Mountain King in a fight (he is being hit, so enemies stand next to him): Thunder Clap,
        # an instant area hit that also slows. It was learned but never used before.
        if (self.hero_key == "m" and getattr(self, "skill_learned", False) and hp < 0.93
                and not getattr(self, "hero_retreat", False)
                and (away or getattr(self, "defending", False))
                and (V.hero_mana(img) or 0) > 0.3 and self.every("clap", 7)):
            self.keys("f1", "c")
        mana = V.hero_mana(img)
        if mana is not None and mana < 0.3 and self.every("clarity_use", 20):
            self.use_item(("clarity",))
        if getattr(self, "hero_retreat", False) and self.every("hero_home", 4):
            self.keys("f1")
            self.click(*V.minimap_to_frac(*self.hero_refuge()), button="right")

    def hero_refuge(self):
        """Where a hurt hero walks to (minimap): the Town Hall - or, while the base itself is
        being attacked, the far side of the gold mine, away from the fight (a hero "walking
        home" inside an attacked base just stood in the fight at a quarter of his health)."""
        if getattr(self, "defending", False) and getattr(self, "mine_mm", None):
            m, c = np.array(self.mine_mm), np.array(self.cam)
            q = m + 0.03 * (m - c) / (np.linalg.norm(m - c) + 1e-9)
            return (float(np.clip(q[0], 0.02, 0.98)), float(np.clip(q[1], 0.02, 0.98)))
        return self.cam

    def hero_order_keys(self):
        """Letters of our heroes in portrait order: F1 is the first hero, then the extra ones in
        the order the Altar trains them."""
        extra = [k for k in ("a", "m", "p") if k != self.hero_key][:2]
        return [self.hero_key] + extra[:max(0, getattr(self, "n_heroes", 1) - 1)]

    def heroes_fit(self, img=None):
        """Indices (0 = F1) of the heroes that are alive and not walking home hurt."""
        img = self.snap() if img is None else img
        hr = getattr(self, "h_retreat", {})
        return [i for i in range(len(self.hero_order_keys()))
                if V.hero_hp(img, i) is not None
                and not (getattr(self, "hero_retreat", False) if i == 0 else hr.get(i))]

    def heroes_order(self, target, attack=True):
        """The same order (attack-move or move to a screen/minimap point) to every fit hero."""
        fit = self.heroes_fit()
        for i in fit:
            self.keys(f"f{i + 1}")
            if attack:
                self.keys("a")
                self.click(*target)
            else:
                self.click(*target, button="right")
        return len(fit)

    def extra_heroes_safety(self, img):
        """The second and third hero: walk home below 45 % health, rejoin above 62 %. (They carry
        no scroll; the first hero's Town Portal takes them along when they stand near him.) A
        Paladin heals the most hurt hero with Holy Light, cast on that hero's portrait."""
        ks = self.hero_order_keys()
        if len(ks) < 2:
            return
        hr = self.__dict__.setdefault("h_retreat", {})
        hps = [V.hero_hp(img, i) for i in range(len(ks))]
        for i in range(1, len(ks)):
            hp = hps[i]
            if hp is None:
                hr[i] = False                  # not out yet, or dead (revived at the Altar)
                continue
            if hp < 0.45 and not hr.get(i):
                hr[i] = time.time()
                self.log(f"hero {i + 1} ({ks[i]}) hp {hp:.0%}: walking home")
            elif hr.get(i) and hp > 0.62 and time.time() - hr[i] > 8:
                hr[i] = False
                self.log(f"hero {i + 1} ({ks[i]}) healed: rejoining")
            if hr.get(i) and self.every(f"hero_home{i}", 4):
                self.keys(f"f{i + 1}")
                self.click(*V.minimap_to_frac(*self.hero_refuge()), button="right")
        if "p" in ks:
            ip = ks.index("p")
            hurt = [(hps[j], j) for j in range(len(ks)) if hps[j] is not None and hps[j] < 0.6]
            if (hurt and hps[ip] is not None and (V.hero_mana(img, ip) or 0) > 0.28
                    and self.every("holy_light", 6)):
                j = min(hurt)[1]
                self.keys(f"f{ip + 1}", "t")
                time.sleep(0.12)
                if V.in_placement_mode(self.snap()):
                    self.click(*V.hero_icon(j))
                    time.sleep(0.12)
                    if V.in_placement_mode(self.snap()):
                        self.keys("esc")
                    else:
                        self.log(f"Holy Light on hero {j + 1} ({hps[j]:.0%})")

    def learn_skill(self, i, skills):
        """Hero i (0 = F1): open the learn menu (the red cross, card row 1 col 3) and press the
        next skill's hotkey. Without a free point the button is not there and nothing happens.
        True when the menu opened."""
        self.keys(f"f{i + 1}")
        time.sleep(0.15)
        row0 = lambda im: np.array([V.card_cell(im, 0, c).mean() for c in range(4)])
        before = row0(self.snap())
        self.click(V.CARD_COLS[3], V.CARD_ROWS[1])
        time.sleep(0.15)
        if np.abs(row0(self.snap()) - before).max() <= 8:
            return False
        self.keys(skills[0])
        time.sleep(0.1)
        self.keys("esc")
        self.log(f"hero {i + 1} skill '{skills[0]}' learn attempted")
        skills.append(skills.pop(0))
        return True

    def hero_guard(self):
        """A quick look at the hero's health between the bot's other jobs (a building round or a
        tree search can take 10-30 s, long enough for a hero to die unwatched). Only called where
        nothing is selected for later use."""
        if not self.hero_queued or time.time() - getattr(self, "_hero_guard_t", 0) < 1.5:
            return
        self._hero_guard_t = time.time()
        self.hero_safety(self.snap())

    def inventory(self):
        """What the first hero carries, slot by slot (bought items fill the first free slot)."""
        if not hasattr(self, "inv"):
            self.inv = [None] * 6
        return self.inv

    def buy_item(self, kind):
        """Buy at the Arcane Vault (only works with a hero next to it). The purchase counts when a
        slot of the hero's bag that was empty before is filled afterwards (the gold dropping was
        the old test, and a unit trained in the same second passed it: "bought tp" with no
        scroll, found out when the hero needed it)."""
        cell = {"potion": POTION_CELL, "regen": REGEN_CELL, "clarity": CLARITY_CELL, "tp": TP_CELL}[kind]
        if V.hero_hp(self.snap()) is None or time.time() < getattr(self, "buy_block_until", 0):
            return False
        self.keys("f1")
        time.sleep(0.12)
        img = self.snap()
        gold_before = V.read_resources(img).get("gold")
        before = [V.inv_filled(img, i) for i in range(6)]
        self.group(GROUP["vault"])
        time.sleep(0.12)
        self.click(V.CARD_COLS[cell[1]], V.CARD_ROWS[cell[0]])
        time.sleep(0.4)
        self.keys("f1")
        time.sleep(0.15)
        img = self.snap()
        after = [V.inv_filled(img, i) for i in range(6)]
        inv = self.inventory()
        for i in range(6):                      # what the bag really holds wins over the notes
            if not after[i]:
                inv[i] = None
            elif inv[i] is None and before[i]:
                inv[i] = "item"                 # something picked up from creeps
        new = [i for i in range(6) if after[i] and not before[i]]
        if not new:
            g = V.read_resources(img).get("gold")
            if gold_before is not None and g is not None and gold_before - g >= 60:
                # the gold went, but not into the first hero's bag: the shop sold to another
                # hero standing nearer. Do not keep buying for him.
                self.buy_block_until = time.time() + 240
                self.log(f"bought {kind}, but another hero got it; no more purchases for 4 minutes")
            return False
        inv[new[0]] = kind
        g = V.read_resources(img).get("gold")
        if g is not None:
            self.res["gold"] = g
        self.log(f"bought {kind}; carrying {[x for x in inv if x]}")
        return True

    def use_item(self, kinds):
        inv = self.inventory()
        slot = next((i for i, x in enumerate(inv) if x in kinds), None)
        if slot is None:
            return False
        self.keys("f1")
        time.sleep(0.1)
        r, c = divmod(slot, 2)
        self.click(V.INV_COLS[c], V.INV_ROWS[r])
        self.log(f"hero used {inv[slot]}")
        inv[slot] = None
        return True

    def town_portal(self, hp, retreat=True, why=None, dest=None):
        """Read the Town Portal scroll: the hero and the units around him teleport to one of our
        Town Halls after ~3 s. dest: minimap point of the hall (default: the home base)."""
        inv = self.inventory()
        slot = inv.index("tp")
        self._alarm_t = time.time()             # (the frame watch stays quiet while this runs)
        self.keys("f1")
        time.sleep(0.12)
        if not V.inv_filled(self.snap(), slot):
            # (a dead or reviving hero cannot be selected, so his bag is not on screen: that
            # once wiped the note of a scroll he still had)
            if hp is not None and hp >= 0.12 and self.every("tp_slot_doubt", 20):
                inv[slot] = None
                self.log("Town Portal: the scroll is not in its slot any more")
            return False
        r, c = divmod(slot, 2)
        self.click(V.INV_COLS[c], V.INV_ROWS[r])
        time.sleep(0.15)
        targeting = V.in_placement_mode(self.snap())
        self.click(*V.minimap_to_frac(*(dest or self.cam)))   # (a plain camera move if no cursor)
        self.view_dirty = True
        time.sleep(0.15)
        if targeting and V.in_placement_mode(self.snap()):
            # the game refused the target (no finished hall there): keep the scroll
            self.keys("esc")
            self.log(f"Town Portal to {tuple(round(a, 2) for a in (dest or self.cam))} refused")
            return False
        if not targeting:
            self.log("Town Portal: no target cursor seen (clicked the base anyway)")
        inv[slot] = None
        if retreat:
            self.hero_retreat = True            # heal at home, rejoin when healthy
            self.retreat_t = time.time()
        self.creep_tgt = None
        self.hero_far_until = self.army_far_until = 0
        self.log(f"hero hp {hp:.0%}: Town Portal {'to the expansion' if dest else 'home'} ({why or 'low health away from base'})")
        return True

    def drink_potion(self):
        self.use_item(("potion", "regen"))

    def army(self, food):
        army_food = food - self.peasants
        self.army_food_now = army_food
        tgt = self.attack_target()
        rx, ry = self.rally
        img = self.snap()
        defending = self.defend(img, army_food)
        self.hero_safety(img)
        if defending and not getattr(self, "siege_on", None):
            return
        if self.fort_step(army_food):
            return
        if (self.insane and time.time() - self.t0 > 540 and not self.attacking and not getattr(self, "fort", None)
                and self.every("alert_scan", 4)):
            # early warning: the computer's attack wave shows on the minimap up to a minute
            # before it reaches the base (three sightings on its way in, in one game, while the
            # army went on creeping into its path and died in the open). A group of enemy units
            # on our half of the map that is not at one of its own bases: everybody home.
            pos, score = V.minimap_enemy_target(img, self.cam, return_score=True)
            bases = [self.enemy_hall()] + ([self.enemy_exp_mm] if getattr(self, "enemy_exp_mm", None) else [])
            exp = self.exp_mine_mm if (self.built.get("townhall2") or any(p["kind"] == "townhall2" for p in self.pending)) else None
            ct = getattr(self, "creep_tgt", None)
            # ...or right where the army is creeping (the computer's army walked into ours at
            # the expansion's guards: a fight in the open is the one we always lose)
            at_army = bool(pos and ct and np.hypot(pos[0] - ct[0], pos[1] - ct[1]) < 0.3)
            if (pos and score >= 55 and (np.hypot(pos[0] - self.cam[0], pos[1] - self.cam[1]) < 0.5 or at_army)
                    and all(np.hypot(pos[0] - b[0], pos[1] - b[1]) > 0.2 for b in bases)
                    and not (exp and np.hypot(pos[0] - exp[0], pos[1] - exp[1]) < 0.15)):
                if time.time() > getattr(self, "alert_until", 0):
                    self.log(f"enemy group at {tuple(round(float(a), 2) for a in pos)} (size {int(score)}) "
                             f"coming our way: army home to the towers")
                    self.timers["alert_order"] = 0
                self.alert_until = time.time() + 25
        if time.time() < getattr(self, "alert_until", 0) and not self.attacking:
            if self.every("alert_order", 6):
                self.creep_tgt = None
                self.home_view()
                self.army_order(self.rally, attack=False)
                self.heroes_order(self.rally, attack=False)
            return
        if self.siege and not getattr(self, "siege_on", None):
            # start the tower push once the hero is out with a few footmen and the Lumber Mill stands
            if (self.hero_queued and time.time() - self.hero_queued > 55 and self.built["lumbermill"]
                    and army_food >= 15 and V.hero_hp(img) is not None
                    and self.every("siege_try", 10)):
                self.siege_start(army_food)
            return
        if getattr(self, "siege_on", None):
            self.siege_step()
        # out of gold for good (the home mine is empty and there is no second one): everything
        # that is left attacks now and does not come back - waiting only helps the enemy. One game
        # stood idle for 12 minutes with 22 army food after its mine ran dry.
        gold_now = self.res.get("gold") or 0
        if gold_now >= 135:
            self.broke_since = None
        elif not getattr(self, "broke_since", None):
            self.broke_since = time.time()
        # (only with the home mine really gone and no second one: low gold while the expansion
        # and the Castle are being paid for is not "out of gold" - that sent a 51-food army off
        # on a no-retreat attack just as the second Town Hall was going up)
        broke = bool(getattr(self, "broke_since", None)) and time.time() - self.broke_since > 90 \
            and time.time() - self.t0 > 900 and getattr(self, "main_dry", False) \
            and not self.built.get("townhall2") and not any(p["kind"] == "townhall2" for p in self.pending)
        self.broke = broke
        if broke and not self.attacking and army_food >= 6:
            self.wave_size = min(self.wave_size, army_food)
            self.orders_attack = True
            if self.every("last_stand_log", 120):
                self.log(f"out of gold: all-in attack with army food {army_food}")
        if (self.insane and not self.attacking and time.time() - getattr(self, "counter_due", 0) < 40
                and army_food >= 50 and (getattr(self, "waves_held", 0) >= 2 or self.built.get("townhall2"))
                and V.hero_hp(img) is not None and (V.hero_hp(img) or 0) > 0.5):
            # the Insane computer just broke its army on our towers and militia: hit its base now,
            # before it rebuilds (waiting only lets its double income pull further ahead)
            self.counter_due = 0
            self.wave_size = min(self.wave_size, army_food)
            self.orders_attack = True
            self.log(f"COUNTER-PUSH after a held defence: army food {army_food}")
        if (self.insane and not self.attacking and self.exp_mine_mm and not getattr(self, "orders_attack", False)
                and (getattr(self, "exp_cleared", False) and not self.built["townhall2"]
                     and time.time() - getattr(self, "exp_cleared_t", 0) < 300
                     or time.time() < getattr(self, "exp_guard_until", 0))):
            # the guards are dead: the army stays on the mine until the crew has the hall up
            # (it used to walk off to the next camp, and the crews died alone)
            if self.every("exp_hold", 10):
                p = V.minimap_to_frac(*self.exp_mine_mm)
                self.army_order(p)
                self.heroes_order(p)
            return
        if not self.attacking:
            # the second gold mine before any attack: one mine runs dry at ~20 min, and a wave
            # lost at the enemy base leaves nothing to rebuild with. Its guards come first.
            exp_first = (self.exp_mine_mm and not self.built["townhall2"]
                         and (army_food < 60 or self.insane and getattr(self, "exp_camp_fails", 0) < 3)
                         and self.camp_near(self.exp_mine_mm) and not self.enemy_near(self.exp_mine_mm)
                         and not (self.rush and not getattr(self, "pushed", False))   # timing attack first
                         and not getattr(self, "orders_attack", False))
            hold = self.insane and not self.gate_open() and army_food < 80 and not getattr(self, "orders_attack", False)
            if army_food < self.wave_size or exp_first or hold:
                self.creep(army_food)
            if army_food >= self.wave_size and not exp_first and not hold:
                if self.insane:
                    # everybody gathers at home first. A 66-food army was once sent from where
                    # it happened to be creeping, next to the computer's base: it walked past
                    # the front door in a line and lost half its strength and two heroes in
                    # under a minute, far from the target.
                    m = getattr(self, "muster_t", None)
                    if not m or time.time() - m > 180:
                        self.muster_t, self.creep_tgt = time.time(), None
                        self.timers["muster_order"] = 0
                        self.log(f"attack wave of {army_food} food: gathering at home first")
                    if time.time() - self.muster_t < 50:
                        if self.every("muster_order", 10):
                            self.home_view()
                            self.army_order(self.rally, attack=False)
                            self.heroes_order(self.rally, attack=False)
                            if self.every("role_bind", 30):
                                self.bind_army()
                        return
                    self.muster_t = None
                if self.fort_for_attack(army_food):
                    return
                if getattr(self, "army_grouped", False):
                    # survivors of earlier waves / defence may stand elsewhere: send them too
                    self.army_order(tgt)
                # sort the units at home into the role groups (3 melee, 9 ranged/casters), then
                # both groups get the order
                if self.bind_army() or self.bind_rally(GROUP["army2"]):
                    self.army_grouped = True
                    self.army_order(tgt)
                self.heroes_order(tgt)
                self.attacking = time.time()
                if self.insane:
                    self.retarget_bases()
                self.pushed = True
                self.wave_peak = army_food
                self.creep_tgt = None
                self.log(f"ATTACK wave (army food {army_food}) -> {self.targets[self.target_i]}")
            return
        self.wave_peak = max(getattr(self, "wave_peak", 0), army_food)
        if (army_food < (0.4 if self.rush else 0.55) * self.wave_peak and army_food >= 4
                and time.time() - self.attacking > 20 and not getattr(self, "siege_on", None)
                and not getattr(self, "broke", False)):
            # the fight is going badly: save what is left instead of feeding it to the AI
            f = getattr(self, "fort", None)
            if f and f.get("purpose") == "attack" and army_food >= 18:
                # back to our own towers a short walk away, not across the whole map
                p = V.minimap_to_frac(*self.fort_mm)
                self.army_order(p, attack=False)
                for i in range(len(self.hero_order_keys())):
                    self.keys(f"f{i + 1}")
                    self.click(*p, button="right")
                self.attacking = False
                f.update(phase="hold", hold_t=time.time(), peak=self.wave_peak)
                self.log(f"RETREAT to the fort: army food {army_food} of peak {self.wave_peak}")
                return
            # back to the rally point (home view is up), where the next wave is gathered from
            self.home_view()
            self.army_order(self.rally, attack=False)
            self.home_view()
            for i in range(len(self.hero_order_keys())):
                self.keys(f"f{i + 1}")
                self.click(*self.rally, button="right")
            self.attacking = False
            if f and f.get("purpose") == "attack":
                self.fort = None
            self.retreated = time.time()
            self.wave_size = min(max(self.wave_size, army_food) + self.wave_step, 60)
            self.log(f"RETREAT: army food {army_food} of peak {self.wave_peak}; next wave at {self.wave_size}")
            return
        if army_food < 4 and not getattr(self, "siege_on", None):
            self.attacking = False
            if getattr(self, "fort", None) and self.fort.get("purpose") == "attack":
                self.fort = None
            self.wave_size = min(self.wave_size + self.wave_step, 50)
            self.target_i = 0
            self.log(f"wave lost; next wave at {self.wave_size} food")
            return
        self.summon_elemental()
        if self.every("bolt", 6) and self.bolt_enemy_hero():
            self.timers["reattack"] = time.time()   # let the focus order stand for a moment
            return
        if self.every("reattack", 10):
            self.army_order(tgt)
            self.heroes_order(tgt)        # the heroes fight with the wave (hurt ones are walking home)
        if self.every("reinforce", 25):
            # soldiers trained since the wave left stand in the base: bind every soldier in the
            # home view (not a fixed box, which missed most of them) to group 9 and send them
            if self.bind_army():
                self.army_order(tgt)
                self.log("reinforcements sent")
        if (getattr(self, "skill_learned", False) and not getattr(self, "hero_retreat", False)
                and time.time() - self.attacking > 25 and self.every("clap", 9)):
            if self.hero_key == "m":
                self.keys("f1", "c")      # Thunder Clap
        if self.every("sweep", 100) and time.time() - self.attacking > 90 and not self.tgt_seen:
            self.target_i = (self.target_i + 1) % len(self.targets)
            self.log(f"sweeping to {self.targets[self.target_i]}")
