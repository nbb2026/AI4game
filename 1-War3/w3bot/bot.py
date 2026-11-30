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

import vision as V
import winio
if getattr(winio, "_loaded_once", False):
    import importlib
    importlib.reload(winio)          # a hot-patch also picks up input/capture fixes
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
        "peasant": (75, 0), "footman": (135, 0), "rifleman": (205, 30), "knight": (245, 60), "hero": (425, 100)}
BUILD_KEY = {"farm": "f", "barracks": "b", "altar": "a", "blacksmith": "s", "sanctum": "r", "townhall2": "h", "lumbermill": "l", "tower": "t", "vault": "v", "tower2": "t"}
BUILD_CELL = {"farm": (1, 0), "barracks": (0, 1), "altar": (1, 1), "blacksmith": (0, 3),
              "sanctum": (1, 2), "townhall2": (0, 0), "lumbermill": (0, 2), "tower": (2, 0), "vault": (2, 2), "tower2": (2, 0)}  # (row, col) in the peasant's build menu
GROUP = {"townhall": 1, "barracks": 2, "army": 3, "altar": 4, "blacksmith": 5, "sanctum": 6, "townhall2": 7, "lumbermill": None, "tower": None, "vault": 0, "army2": 9, "tower2": None, "builder": 8}
# Arcane Vault card (row, col): Scroll of Regeneration (100 g, heals everything around the hero) is
# there from the start; the Potion of Healing (150 g, 250 hp) needs the Keep
REGEN_CELL, POTION_CELL, CLARITY_CELL, TP_CELL = (0, 0), (1, 0), (0, 1), (1, 2)   # Clarity: Lesser Clarity Potion, 70 g, +100 mana
HERO_CELL = {"p": (1, 0), "a": (2, 0), "m": (2, 1), "b": (2, 2)}   # Altar card (row, col)
BIG = {"barracks", "altar", "blacksmith", "sanctum", "lumbermill"}


# OCR of the small panel font is imperfect, so each name is matched on its distinctive characters.
NAME_KEYS = {"mine": ("金矿", 1), "townhall": ("城镇大厅", 2), "townhall2": ("城镇大厅", 2), "farm": ("场", 1), "barracks": ("兵营", 1), "altar": ("国王祭坛", 2),
             "blacksmith": ("铁匠铺", 1), "peasant": ("民", 1),
             "sanctum": ("神秘圣地", 2), "lumbermill": ("伐木场", 2), "tower": ("塔", 1), "tower2": ("塔", 1), "vault": ("宝库", 1), "keep": ("主城", 2), "castle": ("城堡", 2)}


# characters that show up in unit names the building keys could be confused with (步兵 Footman,
# 民兵 Militia, 农民 Peasant all contain 兵 or 民)
NOT_BUILDING = "步民农手"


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
    def __init__(self, hero="a", hero_skills=None, peasants=12, first_wave=40, wave_step=8, rush=False, insane=False, resume=False,
                 max_minutes=45, debug_shots=True, steal_focus=True):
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
        # rush: fastest win plan. Three Barracks + Blacksmith, footmen/riflemen nonstop, a timing push
        # on the enemy main at ~30 army food, no tech/expansion until the push has gone out
        self.rush = rush
        # insane: the built-in AI's own Human opening (human.ai basic_opening) step by step
        self.insane = insane
        if insane:
            self.peasant_target = max(peasants, 16)
        # skill orders taken from the built-in AI (human.ai set_skills)
        default = {"a": "wrwbwt", "m": "tctbtv", "p": "hdhshr", "b": "fsfsfp"}[hero]
        self.hero_skills = list(hero_skills or default)
        self.peasant_target = peasants
        self.wave_size = first_wave
        self.wave_step = wave_step
        self.max_minutes = max_minutes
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

    def status(self):
        s = {k: getattr(self, k, None) for k in (
            "state", "res", "peasants", "gold_workers", "built", "pending", "attacking", "wave_size",
            "hero_queued", "result", "exp_mine_mm", "cam")}
        s["elapsed"] = round(time.time() - self.t0) if hasattr(self, "t0") else 0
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
            raise RuntimeError("Warcraft III window not found")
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
        if winio.foreground_hwnd() == self.hwnd:
            return
        steal = getattr(self, "steal_focus", True)
        if steal and winio.focus(self.hwnd):
            return
        if not winio.user32.IsWindow(self.hwnd):
            raise RuntimeError("Warcraft III window closed")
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
                raise RuntimeError("Warcraft III window closed")
            if winio.foreground_hwnd() == self.hwnd or (steal and winio.focus(self.hwnd)):
                break
        self.state = prev
        self.view_dirty = True     # the camera may have been moved while we were away
        self.log(f"War3 is in front again after {time.time() - t:.0f}s: input resumed")

    def snap(self):
        return winio.grab(self.rect)

    def pt(self, fx, fy):
        # never leave the client area: a press on the title bar would drag the window
        fx, fy = min(max(fx, 0.003), 0.997), min(max(fy, 0.003), 0.997)
        x, y, w, h = self.rect
        return x + fx * w, y + fy * h

    def click(self, fx, fy, button="left", mods=()):
        self.ensure_focus()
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
        if getattr(self, "view_dirty", True) or getattr(self, "cur_view", None) != i:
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
        self.exp_mine_mm = others[0] if others else None
        self.exp_candidates = others[:2]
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
        """True when the camp marker at (x, y) has disappeared. Counts marker pixels rather than
        looking for a whole disc, so our units standing on the camp don't make it look cleared."""
        a = self.snap()
        self._toggle_creeps()
        b = self.snap()
        self._toggle_creeps()
        pa, pb = V.camp_marker_pixels(b, a, x, y), V.camp_marker_pixels(a, b, x, y)
        if pa < pb:                        # the display was on: a was the "on" frame; turn it off
            self._toggle_creeps()
        total = len(V.minimap_camps(b, a)) + len(V.minimap_camps(a, b))
        if total == 0:
            return False                   # the toggle didn't work: no information
        return max(pa, pb) < 3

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
                or army_food < 9):
            return
        if getattr(self, "hero_retreat", False):
            if self.creep_tgt:
                # the hero is going home to heal: bring the army back too and try again later
                self.home_view()
                self.army_order(self.rally, attack=False)
                self.log(f"creeping paused at {self.creep_tgt[:2]} (hero hurt)")
                self.creep_tgt = None
            return
        if self.creep_tgt and self.every("camp_check", 15):
            x, y, _ = self.creep_tgt
            gone = self.camp_gone(x, y)
            self.camp_miss = getattr(self, "camp_miss", 0) + 1 if gone else 0
            if self.camp_miss >= 2 and time.time() - self.creep_since > 25:   # seen gone twice
                self.camp_miss = 0
                self.log(f"camp cleared at ({x:.2f}, {y:.2f})")
                self.camps = [c for c in self.camps if np.hypot(c[0] - x, c[1] - y) >= 0.04]
                self.creep_tgt = None
            elif time.time() - self.creep_since > 180:
                self.log(f"camp at ({x:.2f}, {y:.2f}) taking too long; skipping it")
                if self.creep_tgt != (self.camp_near(self.exp_mine_mm) if self.exp_mine_mm else None):
                    self.creep_skip.append(self.creep_tgt)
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
            if exp_camp and (army_food >= 31 or exp_due and army_food >= 16) and self.built["barracks"] >= 1:
                # the expansion comes first: its guards are the target whatever their level
                cands = [exp_camp]
            else:
                cands = [c for c in self.camps if c[2] <= allowed and c not in self.creep_skip]
            if not cands:
                return
            if exp_camp in cands:
                tgt = exp_camp
            else:
                tgt = min(cands, key=lambda c: np.hypot(c[0] - self.cam[0], c[1] - self.cam[1]) + 0.15 * c[2])
            self.creep_tgt, self.creep_since = tgt, time.time()
            self.timers["creep_order"] = 0
            self.log(f"creeping: camp level {tgt[2]} at ({tgt[0]:.2f}, {tgt[1]:.2f}), army food {army_food}")
        self.summon_elemental()
        if self.every("creep_order", 10):
            # the troops go first; the hero only goes with them, never alone
            p = V.minimap_to_frac(*self.creep_tgt[:2])
            troops = False
            if getattr(self, "army_grouped", False):
                for g in (GROUP["army"], GROUP["army2"]):
                    self.group(g)
                    time.sleep(0.08)
                    if not V.card_empty(self.snap()):
                        self.keys("a")
                        self.click(*p)
                        troops = True
            rx, ry = self.rally
            self.home_view()
            self.drag(rx - 0.1, ry - 0.13, rx + 0.1, ry + 0.13)
            if not V.card_empty(self.snap()):
                self.keys("ctrl+9" if getattr(self, "army_grouped", False) else "ctrl+3", "a")
                self.army_grouped = True
                self.click(*p)
                troops = True
            if troops and V.hero_hp(self.snap()) is not None:
                self.keys("f1", "a")
                self.click(*p)
            elif not troops:
                # no supporting units: call the hero back and wait
                if V.hero_hp(self.snap()) is not None:
                    self.keys("f1")
                    self.click(*self.rally, button="right")
                self.log("creeping on hold: no troops to go with the hero")
                self.creep_tgt = None

    # ------------------------------------------------------------ building ---

    used = None

    def _reserve(self, view, p, r):
        """Reserve a screen-space radius r around spot p (stored in minimap coords so that
        overlapping views agree)."""
        self.used = self.used or []
        self.used.append((self.screen_to_mm(*p, view=view), r * self.VIEW_ON_MINIMAP[0]))

    def _free(self, view, p):
        mx, my = self.screen_to_mm(*p, view=view)
        return all(np.hypot(mx - q[0], (my - q[1]) * 1.6) > r for q, r in (self.used or []))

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
                     "vault", "farm", "keep", "castle")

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

    def select_builder(self, attempt, lane_def=None):
        got = self._select_builder(attempt, lane_def)
        lane = (lane_def or self.LANES[attempt])[0]
        if got and lane not in ("builder",) and lane_def is None:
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
            sites = [b["pos"] for b in self.pending if b["view"] == 0]
            sites += [p for (k, v, p) in getattr(self, "stalled", {}) if v == 0]
            # buildings placed in the last ~2.5 min may still be under construction
            sites += [p for (v, p), t in getattr(self, "site_time", {}).items() if v == 0 and time.time() - t < 150]
            for x, y in V.unit_positions(img)[:25]:
                if (V._seg_dist((x, y), self.home, self.mine) < 0.12
                        or np.hypot(x - self.mine[0], y - self.mine[1]) < 0.15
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
                for x, y in V.wood_workers(img, avoid):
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
        b = np.array(self.mine if lane == "gold" else (self.tree or self.mine))
        m = a + (b - a) * t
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
                    away * 0.17 - side * 0.13, away * 0.3):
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

    def build(self, kind):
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
            if kind == "tower2" and not any(v == 2 for v, _ in self.spots):
                self.add_expansion_spots()
            tried_outer = False
            i = 0
            while True:
                if i >= len(views):
                    if tried_outer:
                        break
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
                if kind == "tower" and view == 0:
                    # towers guard the way in: next to the rally point, where the army gathers
                    free.sort(key=lambda p: np.hypot(p[0] - self.rally[0], p[1] - self.rally[1]))
                free = free[:20]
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
                        back = self.mine if lane == "gold" else (self.tree or self.mine)
                        self.click(*back, button="right", mods=("shift",))
                        if kind == "farm":
                            self.farm_times = getattr(self, "farm_times", []) + [time.time()]
                        if lane == "wood" and name_match(V.selected_name(self.snap()), "peasant"):
                            # build times at Slow game speed, with a margin
                            secs = {"farm": 60, "tower": 60, "tower2": 60}.get(kind, 150)
                            self.builder_busy = time.time() + secs
                        self.log(f"placed {kind} at {p} view {view} (builder from {lane} lane)")
                        return True
            self.keys("esc", "esc")
            self.home_view()
            self.log(f"no valid spot for {kind}")
            return False
        self.log(f"no builder for {kind}")
        return False

    def expand(self):
        """Second Town Hall next to the nearest other gold mine (camera view 2). Two steps: a
        builder first walks to the mine (placement is refused in unexplored ground), then, once it
        has had time to get there, it is recalled from group 7 and places the Town Hall."""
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
        if not sent or time.time() - sent > 150:
            if not self.attacking:
                # clear the spot first: army and hero attack-move to the expansion
                self.army_order(V.minimap_to_frac(*self.exp_mine_mm))
            for attempt in range(len(self.LANES)):
                self.home_view()
                lane = self.select_builder(attempt)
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
                        self.log(f"expansion builder: lane {lane}: b h gave no placement "
                                 f"(selected {V.selected_name(img)!r}, msg {V.message_text(img)!r})")
                        self.save_debug(img, "expand_fail")
                        self.keys("esc", "esc")
                        continue
                self.keys("esc")          # leave placement before giving orders
                break
            else:
                self.home_view()
                self.log("expansion: no builder")
                return False
            self.keys(f"ctrl+{GROUP['townhall2']}")
            self.click(*V.minimap_to_frac(*self.exp_mine_mm), button="right")   # walk there
            self.exp_builder_sent = time.time()
            self.home_view()
            self.log("expansion: builder walking to the mine")
            return False
        if time.time() - sent < 35:
            return False
        self.group(GROUP["townhall2"])
        time.sleep(0.12)
        self.set_view(2)
        self.hover(0.1, 0.87)
        time.sleep(0.3)
        img = self.snap()
        self.save_debug(img, "expansion_view")
        mine = V.find_gold_mine(img)
        if not mine or not (0.1 < mine[1] < 0.7):     # nothing, or a stray yellow speck at the edge
            mine = (0.47, 0.42)                        # where a minimap click on the mine puts it
        self.log(f"expansion view: mine on screen at {mine}")
        self.keys("b", "h", gap=0.12)
        time.sleep(0.1)
        if not V.in_placement_mode(self.snap()):
            self.keys("esc", "esc")
            self.home_view()
            self.exp_builder_sent = None
            self.log("expansion: build menu failed")
            return False
        # a Town Hall must stand a little away from the mine: try a ring around it, the side
        # facing the map centre (open ground) first
        cx, cy = self.mm_to_screen(0.5, 0.5, view=2)
        toward = np.arctan2(cy - mine[1], cx - mine[0])
        ring = [(mine[0] + r * np.cos(a), mine[1] + r * 0.9 * np.sin(a))
                for r in (0.3, 0.38, 0.46) for a in toward + np.linspace(-np.pi, np.pi, 16, endpoint=False)]
        ring.sort(key=lambda p: abs((np.arctan2(p[1] - mine[1], p[0] - mine[0]) - toward + np.pi) % (2 * np.pi) - np.pi))
        for p in ring:
                if not (0.05 < p[0] < 0.95 and 0.1 < p[1] < 0.68):
                    continue
                self.click(*p)
                time.sleep(0.25)
                if not V.in_placement_mode(self.snap()):
                    self.pending.append({"kind": "townhall2", "pos": p, "view": 2, "t": time.time(), "mine": mine})
                    self.log(f"expansion Town Hall placed at {p} near mine {mine}")
                    self.exp_builder_sent = None
                    self.home_view()
                    return True
        self.keys("esc", "esc")
        self.home_view()
        # the builder stays in group 7 at the mine: try again a few times before choosing a new one
        self.exp_tries = getattr(self, "exp_tries", 0) + 1
        if self.exp_tries >= 3:
            self.exp_builder_sent, self.exp_tries = None, 0
        self.log(f"expansion: no valid spot (try {self.exp_tries})")
        return False

    def finish_construction(self):
        """A Human building stops growing when its peasant walks off. Click every placed building;
        one that still shows the lone Cancel card of a construction site on two checks in a row
        gets a peasant sent to it (right-click on the site resumes construction)."""
        stalled = getattr(self, "stalled", {})
        for kind, lst in list(self.bpos.items()):
            for view, p in lst:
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
                    for attempt in range(len(self.LANES) - 1):
                        self.home_view()
                        if self.select_builder(attempt):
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
            age = now - b["t"]
            if age < 6 or now - b.get("checked", 0) < 3:
                continue
            b["checked"] = now
            if b["kind"] == "farm":
                if age > 12:   # farms need no group; assume it went up
                    self.pending.remove(b)
                    self.built["farm"] += 1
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
                    self.built[b["kind"]] += 1
                    self.pending.remove(b)
                    self.home_view()
                    self.log(f"{b['kind']} confirmed")
                    continue
                # only the new building is selected: Shift+n adds it to an existing group,
                # Ctrl+n would replace the group (and the finished buildings would drop out)
                self.bpos.setdefault(b["kind"], []).append((b["view"], hit))
                if self.built[b["kind"]] > 0:
                    self.regroup(b["kind"])       # rebuild the group from every known position
                else:
                    self.keys(f"ctrl+{g}")
                if b["kind"] == "townhall2":
                    self.click(*b["mine"], button="right")    # new peasants there mine gold
                    self.exp_peasants = 0
                self.home_view()
                if b["kind"] in ("barracks", "altar", "sanctum"):
                    self.click(*self.rally, button="right")
                self.built[b["kind"]] += 1
                self.pending.remove(b)
                self.log(f"{b['kind']} confirmed -> group {g}")
            elif age > 50:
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
                                                             "townhall2")}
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
        except Exception as e:
            self.log(f"ERROR {e}\n{traceback.format_exc()}")
            self.state = f"error: {e}"
            return
        finally:
            winio.release_all()
        self.loop()

    def loop(self):
        """Main loop; also used to resume a stopped bot mid-game (state kept, no setup)."""
        self._stop = False
        winio.release_all()
        try:
            self.state = "playing"
            self.view_dirty = True
            while not self._stop and time.time() - self.t0 < self.max_minutes * 60:
                self.step()
                time.sleep(0.25)
        except Stopped:
            pass                       # stop() came in mid-routine; handled below
        except Exception as e:
            self.log(f"ERROR {e}\n{traceback.format_exc()}")
            self.state = f"error: {e}"
            return
        finally:
            winio.release_all()
        # a finished game sets result before stopping; a plain stop() leaves it empty
        self.state = f"done: {self.result}" if self.result or not self._stop else "stopped"
        self.log(self.state)

    def every(self, name, secs):
        now = time.time()
        if now - self.timers.get(name, 0) >= secs:
            self.timers[name] = now
            return True
        return False

    def afford(self, item, reserve=(0, 0)):
        g, w = COST[item]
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
            if r.get(k) is not None and old.get(k) is not None and abs(r[k] - old[k]) > 1000:
                if getattr(self, f"jump_{k}", None) != r[k]:
                    setattr(self, f"jump_{k}", r[k])
                    r[k] = None
        self.res = {**old, **{k: v for k, v in r.items() if v is not None}}

        if self.every("endcheck", 5):
            t = V.center_text(img)
            # defeat text is "你没能达到胜利" (contains 胜利), so test defeat first
            if any(w in t for w in ("没能", "失败", "战败", "被击败")):
                self.result = "defeat"
            elif any(w in t for w in ("胜利", "获胜")):
                self.result = "victory"
            if self.result:
                self.log(f"game over: {self.result} ({t[:40]})")
                self._stop = True
                return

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

    SOLDIERS = ("步兵", "火枪", "骑士", "牧师", "女巫")   # footman, rifleman, knight, priest, sorceress

    def bind_army(self, g):
        """Put every soldier in the home view into control group g: click units (found by their
        health bars) until one is a soldier, double-click it (= all of that type on screen), then
        Shift+double-click one of each other soldier type. Peasants and buildings are skipped."""
        self.view_dirty = True
        self.home_view()
        time.sleep(0.15)
        pts = V.unit_positions(self.snap())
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
        # double-click = every unit of that type on screen; Shift adds the next types
        for i, (x, y) in enumerate(found.values()):
            self.ensure_focus()
            winio.click_screen(*self.pt(x, y), double=True, mods=("shift",) if i else ())
            time.sleep(0.12)
        # the selection must be soldiers, not a building the double-click hit after units moved
        name = V.selected_name(self.snap())
        if any(name_match(name, k) for k in ("barracks", "townhall", "farm", "altar", "blacksmith", "tower")) \
                or V.card_empty(self.snap()):
            self.log(f"bind_army: selection was {name!r}, not soldiers")
            return False
        self.keys(f"ctrl+{g}")
        self.log(f"army bound to group {g}: {sorted(found)}")
        return True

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
            self.keys(f"ctrl+{g}")
            time.sleep(0.1)
            self.click(0.5, 0.9)               # deselect (console), then recall the group
            self.group(g)
            time.sleep(0.12)
            if not V.card_empty(self.snap()):
                return True
        self.log(f"could not bind the rally units to group {g}")
        return False

    def army_order(self, target, attack=True):
        """Same order to both army groups (a control group holds at most 12 units): 3 is the
        first wave, 9 the latest batch from the rally point."""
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
                self.keys("f1")
                self.click(*self.rally, button="right")
                self.attacking = False
                self.wave_size = max(self.wave_size, food - self.peasants + self.wave_step)

    # --------------------------------------------------------- economy etc ---

    def economy(self, food, cap):
        if (self.peasants < self.peasant_target and food < cap and self.afford("peasant")
                and time.time() - self.last_peasant > 15.5):
            self.group(1)
            want_gold = self.gold_workers < 5
            if want_gold != getattr(self, "rally_gold", False) and (want_gold or self.tree):
                self.click(*(self.mine if want_gold else (self.tree or self.mine)), button="right")
                self.rally_gold = want_gold
            self.keys("p")
            self.peasants += 1
            if want_gold:
                self.gold_workers += 1
            self.last_peasant = time.time()
            self.log(f"peasant #{self.peasants} ({'gold' if want_gold else 'wood'})")

        if self.every("rebalance", 30):
            self.home_view()
            self.rebalance()

        if self.every("idle", 8):
            # F8 selects an idle peasant but also jumps the camera to it; a minimap click brings
            # the home view back without touching the selection.
            for _ in range(3):
                if not V.idle_worker_shown(self.snap()):
                    break
                self.keys("f8")
                self.view_dirty = True
                time.sleep(0.2)
                if not name_match(V.selected_name(self.snap()), "peasant"):
                    break
                self.home_view()
                self.find_tree_with_peasant()
            self.home_view()

    def rebalance(self):
        """Keep exactly five peasants on gold: one at a time from / to the lumber crew. The miners
        are counted on screen (unit health bars on the path between the mine and the Town Hall;
        some are inside the mine at any moment, so the best of a few looks is used), because a
        running count drifts when peasants die or get pulled for other work."""
        x0, x1 = sorted((self.mine[0], self.home[0]))
        y0, y1 = sorted((self.mine[1], self.home[1]))
        box = (x0 - 0.05, y0 - 0.06, x1 + 0.03, y1 + 0.02)
        seen = []
        for _ in range(6):                 # some miners are always inside the mine: best of 6 looks
            seen.append(V.unit_bars(self.snap(), box))
            time.sleep(0.6)
        n = max(seen)
        # with five miners, 3-5 are visible at some point in six looks (the rest are inside the
        # mine); only act on clear cases, one worker per check
        self.high_counts = getattr(self, "high_counts", 0) + 1 if n >= 7 else 0
        if n <= 1:
            self.gold_workers = 4          # clearly short: one more from the lumber crew
        elif self.high_counts >= 2:
            self.gold_workers = 6          # clearly too many, twice in a row: one back to lumber
        else:
            self.gold_workers = 5
        self.log(f"miners seen on the mining path: {seen}")
        if self.gold_workers > 5:
            # more than five on gold (e.g. a builder sent back to the mine): one goes to lumber
            if self.select_builder(0, self.GOLD_LANE) == "gold" and self.find_tree_with_peasant():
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
        ref = self.tree or self.home
        rest = sorted((c for c in self.tree_cands if c != self.tree),
                      key=lambda c: np.hypot(c[0] - ref[0], c[1] - ref[1]))   # trees next to the last one first
        cands = (([self.tree] if self.tree else []) + rest)[:5]
        for p in cands:
            self.keys("g")
            time.sleep(0.1)
            if not V.in_placement_mode(self.snap()):
                # carrying lumber: Gather is gone from the card; click Return Resources (row 1,
                # col 3; its hotkey clashes with Repair) so the load gets dropped off
                self.keys("esc")
                self.click(V.CARD_COLS[3], V.CARD_ROWS[1])
                self.log("peasant carrying lumber; returning it first")
                return False
            self.click(*p)
            time.sleep(0.2)
            if not V.in_placement_mode(self.snap()):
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
            dest = min(self.tree_cands, key=lambda c: np.hypot(c[0] - self.home[0], c[1] - self.home[1])) \
                if self.tree_cands else self.home
            self.click(*dest, button="right")
            where = "toward trees"
        self.log(f"no tree in {len(cands)} tries ({len(self.tree_cands)} candidates left); peasant {where}")
        if len(self.tree_cands) < 5 and self.every("tree_rescan", 120):
            self.tree_cands += V.tree_candidates(self.snap(), self.home, avoid=[self.mine], n=40, spacing=0.025)
        return False

    def construction(self, food, cap):
        placed = lambda k: self.built[k] + sum(p["kind"] == k for p in self.pending)
        margin = 3 + 3 * self.built["barracks"] + (2 if self.hero_queued else 0)
        if self.rush or self.insane:
            margin += 6 + (self.res.get("gold") or 0) // 300     # gold piling up = supply-blocked
        recent_farm = any(p["kind"] == "farm" and time.time() - p["t"] < (10 if self.rush else 25) for p in self.pending)
        # farms still being built don't show in the supply cap yet: count every farm placed in the
        # last ~70 s (construction is slow at Slow game speed)
        building = sum(1 for t in getattr(self, "farm_times", []) if time.time() - t < 70)
        if cap + 6 * building < 100 and cap + 6 * building - food <= margin and not recent_farm and self.afford("farm"):
            self.build("farm")
            return
        plan = []
        if self.insane:
            nf, nr = getattr(self, "n_footman", 0), getattr(self, "n_rifleman", 0)
            if self.peasants >= 6:
                plan.append(("altar", 1))
            if self.peasants >= 7 and placed("altar"):
                plan.append(("barracks", 1))
            if nf >= 5:
                plan.append(("blacksmith", 1))
            if nr >= 3:
                plan.append(("vault", 1))
            if placed("vault") and self.exp_mine_mm and not self.built["townhall2"] and \
                    not any(p["kind"] == "townhall2" for p in self.pending):
                # BasicExpansion right after the Vault (guards first if the army can't take them)
                if (not self.camp_near(self.exp_mine_mm) or getattr(self, "force_expand", False)) \
                        and self.afford("townhall2") and self.every("try_expand", 15):
                    self.expand()
                    return
            if placed("vault") and (self.built["townhall2"] or self.res.get("gold", 0) > 600):
                plan.append(("lumbermill", 1))
            if self.built["lumbermill"] and self.built["townhall2"]:
                plan.append(("tower2", 2))         # GuardSecondary: towers at the expansion
            if getattr(self, "keep_done", False):
                plan.append(("sanctum", 1))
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

    def production(self, food, cap):
        defending = getattr(self, "defending", False)
        if (self.built["altar"] and not self.hero_queued and self.afford("hero") and cap - food >= 5
                and self.every("hero_try", 5)):
            self.group(GROUP["altar"])
            time.sleep(0.12)
            # an Altar still under construction shows no hero buttons: wait until it is finished
            if V.card_cell(self.snap(), *HERO_CELL[self.hero_key]).mean() > 15:
                self.keys(self.hero_key)
                self.hero_queued = time.time()
                self.log("hero queued")
        if self.hero_queued and time.time() - self.hero_queued > 60 and self.hero_skills and self.every("skills", 20):
            # open the hero's "learn skill" button (card cell row 1, col 3) by clicking it, then
            # press the skill's hotkey; if no point is free the button isn't there and nothing happens
            self.keys("f1")
            time.sleep(0.15)
            row0 = lambda im: np.array([V.card_cell(im, 0, c).mean() for c in range(4)])
            before = row0(self.snap())
            self.click(V.CARD_COLS[3], V.CARD_ROWS[1])
            time.sleep(0.15)
            if np.abs(row0(self.snap()) - before).max() > 8:   # the card switched to the learn menu
                self.keys(self.hero_skills[0])
                time.sleep(0.1)
                self.keys("esc")
                self.log(f"hero skill '{self.hero_skills[0]}' learn attempted")
                self.hero_skills.append(self.hero_skills.pop(0))
                self.skill_learned = True
        if (self.hero_queued and time.time() - self.hero_queued > 70 and self.every("revive", 30)
                and V.hero_hp(self.snap()) is None and self.afford("peasant", (100, 0))):
            self.inv = [None] * 6            # a dead hero drops nothing, but restart the bookkeeping
            # no hero portrait: the hero died; the Altar's first button revives it
            self.group(GROUP["altar"])
            time.sleep(0.12)
            # a dead hero's Revive button takes the first slot; the hero's own button trains it
            # if it was never made (both do nothing otherwise)
            self.click(V.CARD_COLS[0], V.CARD_ROWS[0])
            r, c = HERO_CELL[self.hero_key]
            self.click(V.CARD_COLS[c], V.CARD_ROWS[r])
            self.log("hero missing: revive/train at the Altar")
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
                    self.keys(key)
                    self.n_heroes = n_heroes + 1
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
                and not (self.insane and not self.built["lumbermill"])
                and not getattr(self, "castle_done", False) and self.built["blacksmith"] and self.built["barracks"] >= 1
                and food - self.peasants >= 12 and self.every("keep", 30)):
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
            elif self.afford("castle" if getattr(self, "keep_done", False) else "keep"):
                # Upgrade to Keep / Castle: hotkey U, card row 2 col 0
                self.keys("u")
                time.sleep(0.15)
                if V.card_cell(self.snap(), 2, 0).mean() < 15:
                    self.keep_started = time.time()
                    self.log(f"upgrading to {'Castle' if getattr(self, 'keep_done', False) else 'Keep'}")
        # Blacksmith upgrades: swords, gunpowder, plating (top row); unavailable ones do nothing
        if not defending and self.built["blacksmith"] and self.afford("upgrade", (500, 0)) and self.every("upgrades", 60):
            self.group(GROUP["blacksmith"])
            for c in (0, 1, 2):
                self.click(V.CARD_COLS[c], V.CARD_ROWS[0])
                time.sleep(0.1)
            self.log("blacksmith upgrades queued")
        # Healing potions from the Arcane Vault (sold only to a hero next to it, so just try:
        # the gold only drops if the sale went through)
        inv = self.inventory()
        heals = sum(1 for x in inv if x in ("potion", "regen"))
        if self.built["vault"] and self.every("buy_items", 12) and None in inv:
            mana = V.hero_mana(self.snap())
            if heals < 1 and self.afford("potion"):
                self.buy_item("potion" if getattr(self, "keep_done", False) else "regen")
            elif (getattr(self, "keep_done", False) and "tp" not in inv and self.afford("tp")):
                self.buy_item("tp")          # Town Portal: the hero's way out of a lost fight
            elif heals < 2 and self.afford("potion", (200, 0)):
                self.buy_item("potion" if getattr(self, "keep_done", False) else "regen")
            elif mana is not None and mana < 0.5 and "clarity" not in inv and self.afford("peasant"):
                self.buy_item("clarity")     # mana for Water Elemental / Storm Bolt
        # Scout Towers -> Guard Towers (hotkey G on the tower card)
        if (self.built["tower"] + self.built["tower2"] > getattr(self, "guard_towers", 0) and self.afford("guardtower")
                and self.every("guardtower", 20)):
            # towers have no control group (8 is the builder): click each known tower directly
            for view, p in self.bpos.get("tower", []) + self.bpos.get("tower2", []):
                self.set_view(view)
                self.click(*p)
                time.sleep(0.12)
                if V.card_cell(self.snap(), 2, 0).mean() > 15:      # Guard Tower button (row 2, col 0)
                    self.click(V.CARD_COLS[0], V.CARD_ROWS[2])
                    time.sleep(0.15)
                    if V.card_cell(self.snap(), 2, 0).mean() < 15:  # card emptied: upgrade running
                        self.guard_towers = getattr(self, "guard_towers", 0) + 1
                        self.log("tower -> Guard Tower")
                        break
            self.home_view()
        # Priests (Heal is on autocast by default): one every 25 s up to ~6 alive
        if self.built["sanctum"] and cap - food >= 2 and self.afford("priest", (100, 0)) and self.every("priest", 25):
            self.group(GROUP["sanctum"])
            self.click(V.CARD_COLS[0], V.CARD_ROWS[0])
            self.log("train priest")
        if (not defending and self.built["townhall2"] and getattr(self, "exp_peasants", 0) < 5 and cap - food >= 1
                and self.afford("peasant") and self.every("exp_peasant", 16)):
            self.group(GROUP["townhall2"])
            self.keys("p")
            self.exp_peasants = getattr(self, "exp_peasants", 0) + 1
            self.peasants += 1
            self.log(f"expansion peasant #{self.exp_peasants}")
        nb = self.built["barracks"]
        if nb and self.every("barracks_ready", 20) and not getattr(self, "barracks_ok", False):
            # trained units only come from a finished Barracks: its card shows the Footman button
            self.group(GROUP["barracks"])
            time.sleep(0.1)
            self.barracks_ok = V.card_cell(self.snap(), 0, 0).mean() > 15
        if nb and not getattr(self, "barracks_ok", False):
            nb = 0
        interval = 8 if defending else (5 if self.rush or self.insane else 12)
        if nb and cap - food >= 2 and time.time() - self.timers.get("unit", 0) > interval / nb:
            reserve = (100, 0) if self.built["altar"] and not self.hero_queued else (0, 0)
            if (not (self.rush and not getattr(self, "pushed", False))
                    and self.built["blacksmith"] and self.built["barracks"] >= 1 and not getattr(self, "keep_started", None)
                    and not getattr(self, "castle_done", False) and food - self.peasants >= 12):
                reserve = (360, 210)   # save for the Keep/Castle once there is an army to defend with
            elif getattr(self, "keep_done", False) and not self.built["sanctum"]:
                reserve = (150, 140)   # save for the Arcane Sanctum
            if getattr(self, "saving_for", None):
                c = COST[self.saving_for]
                reserve = (max(reserve[0], c[0]), max(reserve[1], c[1]))
            if (self.exp_mine_mm and not self.built["townhall2"] and self.built["barracks"] >= 1
                    and not any(p["kind"] == "townhall2" for p in self.pending)
                    and (getattr(self, "force_expand", False) or not self.camp_near(self.exp_mine_mm))):
                c = COST["townhall2"]           # the expansion is due: units wait for its Town Hall
                reserve = (max(reserve[0], c[0]), max(reserve[1], c[1]))
            if defending:
                reserve = (0, 0)       # every coin into units while the base is attacked
            # Castle + Lumber Mill + Blacksmith unlock Knights: from then on every other order is a
            # Knight (the winning Insane AI's late army); before that Footmen and Riflemen alternate
            k = getattr(self, "n_units", 0)
            knights_ok = getattr(self, "castle_done", False) and self.built["lumbermill"] and self.built["blacksmith"]
            if knights_ok and k % 2 == 0 and self.afford("knight", reserve):
                unit = "knight"
            elif (self.built["blacksmith"] and k % 2 and self.afford("rifleman", reserve)
                  and not (self.insane and getattr(self, "n_footman", 0) < 8)):
                unit = "rifleman"
            elif self.afford("footman", reserve):
                unit = "footman"
            else:
                unit = None
            if unit:
                self.group(GROUP["barracks"])
                # rich: queue two (each Barracks in the group gets one)
                n = 2 if (self.res.get("gold") or 0) > 450 else 1
                # keep the (single) Barracks' queue full: up to 3 orders when the gold is there
                n = max(1, min(3, (self.res.get("gold") or 0) // 200))
                for _ in range(n):
                    self.keys({"knight": "k", "rifleman": "r", "footman": "f"}[unit])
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
            if self.rush and self.attacking:
                # the push keeps going: lumber-worker Militia (and towers) hold the base meanwhile
                if not getattr(self, "militia", None):
                    self.call_militia("base raided during the push")
                return False
            if not getattr(self, "defending", False):
                self.defending = True
                self.log("base under attack: army home")
                if army_food < 16 and not getattr(self, "militia", None):
                    self.call_militia("base under attack")
            self.summon_elemental()
            if self.every("bolt", 6) and self.bolt_enemy_hero():
                return True
            if self.every("defend_order", 4):
                self.creep_tgt = None
                self.army_order(home)
                if not getattr(self, "hero_retreat", False) and V.hero_hp(self.snap()) is not None:
                    self.keys("f1", "a")          # the hero fights at home too
                    self.click(*home)
                rx, ry = self.rally
                self.home_view()
                self.drag(rx - 0.1, ry - 0.13, rx + 0.1, ry + 0.13)
                if not V.card_empty(self.snap()):
                    self.keys("ctrl+9" if getattr(self, "army_grouped", False) else "ctrl+3", "a")
                    self.army_grouped = True
                    self.click(*home)
            return True
        if getattr(self, "defending", False) and time.time() - self.last_threat > 15:
            self.defending = False
            self.log("threat gone")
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
        if self.hero_key != "a" or getattr(self, "hero_retreat", False) or not self.every("elemental", 20):
            return
        if V.hero_hp(self.snap()) is None:
            return
        self.keys("f1", "w")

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
            self.army_order(p, attack=False)     # right-click on the stunned hero = attack it
            self.log(f"Storm Bolt on an enemy hero at {tuple(round(a, 2) for a in p)}; army focuses it")
            return True
        return False

    def hero_safety(self, img):
        """The AI focuses heroes: walk the hero home when it is low, let it rejoin when healed."""
        hp = V.hero_hp(img)
        if hp is None:
            return
        # the bar flickers while the hero is hit, so healing must be seen on several reads
        self.hp_hist = (getattr(self, "hp_hist", []) + [hp])[-6:]
        away = bool(self.attacking or getattr(self, "creep_tgt", None))
        if (hp < 0.4 and away and "tp" in self.inventory() and not getattr(self, "hero_retreat", False)
                and self.every("tp_use", 10)):
            self.town_portal(hp)
        if hp < 0.35 and not getattr(self, "hero_retreat", False):
            self.hero_retreat = True
            self.retreat_t = time.time()
            self.log(f"hero hp {hp:.0%}: retreating")
        elif (getattr(self, "hero_retreat", False) and len(self.hp_hist) >= 4 and min(self.hp_hist[-4:]) > 0.65
              and time.time() - self.retreat_t > 8):
            self.hero_retreat = False
            self.log("hero healed: rejoining")
        if hp < 0.4 and self.every("potion_use", 6):
            self.drink_potion()
        mana = V.hero_mana(img)
        if mana is not None and mana < 0.3 and self.every("clarity_use", 20):
            self.use_item(("clarity",))
        if getattr(self, "hero_retreat", False) and self.every("hero_home", 4):
            self.keys("f1")
            self.click(*V.minimap_to_frac(*self.cam), button="right")

    def inventory(self):
        """What the first hero carries, slot by slot (bought items fill the first free slot)."""
        if not hasattr(self, "inv"):
            self.inv = [None] * 6
        return self.inv

    def buy_item(self, kind):
        """Buy at the Arcane Vault (only works with a hero next to it; the gold drop tells)."""
        cell = {"potion": POTION_CELL, "regen": REGEN_CELL, "clarity": CLARITY_CELL, "tp": TP_CELL}[kind]
        gold0 = self.res.get("gold") or 0
        self.group(GROUP["vault"])
        time.sleep(0.12)
        self.click(V.CARD_COLS[cell[1]], V.CARD_ROWS[cell[0]])
        time.sleep(0.4)
        g = V.read_resources(self.snap()).get("gold")
        if g is not None and gold0 - g >= 60:
            inv = self.inventory()
            inv[inv.index(None)] = kind
            self.res["gold"] = g
            self.log(f"bought {kind}; carrying {[x for x in inv if x]}")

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

    def town_portal(self, hp):
        """Read the Town Portal scroll before the hero's health gets critical: the hero (and the
        units around him) teleport to our base after ~3 s. Target: our base on the minimap."""
        inv = self.inventory()
        slot = inv.index("tp")
        self.keys("f1")
        time.sleep(0.1)
        r, c = divmod(slot, 2)
        self.click(V.INV_COLS[c], V.INV_ROWS[r])
        time.sleep(0.15)
        targeting = V.in_placement_mode(self.snap())
        self.click(*V.minimap_to_frac(*self.cam))   # target: our base (a plain camera move if no cursor)
        self.view_dirty = True
        if not targeting:
            self.log("Town Portal: no target cursor seen (clicked the base anyway)")
        inv[slot] = None
        self.hero_retreat = True                # heal at home, rejoin when healthy
        self.retreat_t = time.time()
        self.creep_tgt = None
        self.log(f"hero hp {hp:.0%} away from base: Town Portal home")

    def drink_potion(self):
        self.use_item(("potion", "regen"))

    def army(self, food):
        army_food = food - self.peasants
        tgt = self.attack_target()
        rx, ry = self.rally
        img = self.snap()
        defending = self.defend(img, army_food)
        self.hero_safety(img)
        if defending:
            return
        if not self.attacking:
            if army_food < self.wave_size:
                self.creep(army_food)
            if army_food >= self.wave_size:
                if getattr(self, "army_grouped", False):
                    # survivors of earlier waves / defence may stand elsewhere: send them too
                    self.army_order(tgt)
                # the rally units become group 3 the first time, group 9 (latest batch) after that
                g = 9 if getattr(self, "army_grouped", False) else 3
                if self.bind_army(g) or self.bind_rally(g):
                    self.army_grouped = True
                    self.group(g)
                    self.keys("a")
                    self.click(*tgt)
                self.attacking = time.time()
                self.pushed = True
                self.wave_peak = army_food
                self.creep_tgt = None
                self.log(f"ATTACK wave (army food {army_food}) -> {self.targets[self.target_i]}")
            return
        self.wave_peak = max(getattr(self, "wave_peak", 0), army_food)
        if (army_food < (0.4 if self.rush else 0.55) * self.wave_peak and army_food >= 4
                and time.time() - self.attacking > 20):
            # the fight is going badly: save what is left instead of feeding it to the AI
            # back to the rally point (home view is up), where the next wave is gathered from
            self.home_view()
            self.army_order(self.rally, attack=False)
            self.keys("f1")
            self.home_view()
            self.click(*self.rally, button="right")
            self.attacking = False
            self.retreated = time.time()
            self.wave_size = min(max(self.wave_size, army_food) + self.wave_step, 60)
            self.log(f"RETREAT: army food {army_food} of peak {self.wave_peak}; next wave at {self.wave_size}")
            return
        if army_food < 4:
            self.attacking = False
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
            self.keys("f1")
            if getattr(self, "hero_retreat", False):
                self.click(*V.minimap_to_frac(*self.cam), button="right")
            else:                                       # the hero fights with the wave (needs XP)
                self.keys("a")
                self.click(*tgt)
        if self.every("reinforce", 20):
            # new units gathered at the rally point join the wave (and the wave group)
            self.drag(rx - 0.1, ry - 0.13, rx + 0.1, ry + 0.13)
            if not V.card_empty(self.snap()):
                self.keys("ctrl+9", "a")
                self.click(*tgt)
        if (getattr(self, "skill_learned", False) and not getattr(self, "hero_retreat", False)
                and time.time() - self.attacking > 25 and self.every("clap", 9)):
            if self.hero_key == "m":
                self.keys("f1", "c")      # Thunder Clap
        if self.every("sweep", 100) and time.time() - self.attacking > 90 and not self.tgt_seen:
            self.target_i = (self.target_i + 1) % len(self.targets)
            self.log(f"sweeping to {self.targets[self.target_i]}")
