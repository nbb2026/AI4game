"""Screen reading for Warcraft III 1.24-1.27 (classic UI): resources, selection, placement, map features.

All positions are fractions of the game's client area, measured from real screenshots of the
Chinese 1.24 client. The classic UI stretches with the window, so fractions hold at any size.
"""
import asyncio
import re
import threading

import cv2
import numpy as np

# ------------------------------------------------------------- UI layout ---

PLAY = (0.0, 0.05, 1.0, 0.72)            # x0, y0, x1, y1 of the 3D view above the console
RES = {"gold": (0.59, 0.67), "wood": (0.69, 0.78), "food": (0.80, 0.89)}
RES_Y = (0.005, 0.035)
NAME_BOX = (0.38, 0.795, 0.62, 0.845)    # selected unit/building name
CARD_COLS = [0.795, 0.85, 0.905, 0.96]   # command card 4x3 grid centres
INV_COLS = [0.666, 0.713]           # hero inventory (2 x 3), left of the command card
INV_ROWS = [0.838, 0.899, 0.962]
CARD_ROWS = [0.8125, 0.885, 0.955]
MINIMAP = (0.012, 0.757, 0.187, 0.985)
IDLE_BOX = (0.005, 0.655, 0.052, 0.71)   # idle-worker button (appears top-left of console)
CENTER_BOX = (0.25, 0.25, 0.75, 0.6)     # where victory/defeat dialogs show up


def crop(img, box):
    h, w = img.shape[:2]
    x0, y0, x1, y1 = box
    return img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]


# ------------------------------------------------------------------- OCR ---

_ocr_local = threading.local()


def _engine(lang):
    cache = getattr(_ocr_local, "eng", None)
    if cache is None:
        cache = _ocr_local.eng = {}
    if lang not in cache:
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine
        cache[lang] = OcrEngine.try_create_from_language(Language(lang))
    return cache[lang]


def ocr(img, lang="en-US", scale=3):
    """Windows' built-in OCR (no extra installs beyond the winrt bindings)."""
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter
    eng = _engine(lang) or _engine("en-GB")
    img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    bgra = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
    h, w = bgra.shape[:2]
    dw = DataWriter()
    dw.write_bytes(bgra.tobytes())
    sb = SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.BGRA8, w, h,
                                                BitmapAlphaMode.PREMULTIPLIED)

    async def run():
        return await eng.recognize_async(sb)
    return asyncio.run(run()).text


def _num(s):
    s = s.replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1").replace(" ", "")
    m = re.search(r"\d+", s)
    return int(m.group()) if m else None


def read_resources(img):
    """-> dict(gold, wood, food, food_cap); missing values are None."""
    h, w = img.shape[:2]
    out = {}
    for name, (x0, x1) in RES.items():
        txt = ocr(crop(img, (x0, RES_Y[0], x1, RES_Y[1])))
        if name == "food":
            m = re.search(r"(\d+)\s*/\s*(\d+)", txt.replace(" ", ""))
            out["food"], out["food_cap"] = (int(m.group(1)), int(m.group(2))) if m else (None, None)
        else:
            out[name] = _num(txt)
            # Windows OCR sometimes returns nothing for a short number at one scale (e.g. the
            # lumber "100" at 3x) but reads it at another
            for s in (4, 5):
                if out[name] is not None:
                    break
                out[name] = _num(ocr(crop(img, (x0 + 0.03, RES_Y[0], x1, RES_Y[1])), scale=s))
    return out


def selected_name(img):
    """Name of the single selected unit/building (Chinese client), '' if multi/none."""
    return ocr(crop(img, NAME_BOX), lang="zh-Hans-CN", scale=2).replace(" ", "")


MSG_BOX = (0.1, 0.64, 0.62, 0.72)   # game error messages ("not enough gold", "can't build there")


def message_text(img):
    return ocr(crop(img, MSG_BOX), lang="zh-Hans-CN", scale=2).replace(" ", "")


def center_text(img):
    return ocr(crop(img, CENTER_BOX), lang="zh-Hans-CN", scale=1).replace(" ", "")


# --------------------------------------------------------- command card ---

def card_cell(img, r, c, half=0.012):
    h, w = img.shape[:2]
    x, y = CARD_COLS[c], CARD_ROWS[r]
    return img[int((y - half * 1.6) * h):int((y + half * 1.6) * h), int((x - half) * w):int((x + half) * w)]


def in_placement_mode(img):
    """While placing a building, the card is empty except a red Cancel button bottom-right."""
    # (a building under construction also shows a lone Cancel, but with a Rally button at (1,3))
    lit = [card_cell(img, r, c).mean() for r in range(3) for c in range(3)] + [card_cell(img, 1, 3).mean(),
                                                                               card_cell(img, 0, 3).mean()]
    cancel = card_cell(img, 2, 3).astype(int)
    redness = (cancel[..., 2] - cancel[..., 1]).mean()
    if max(lit) < 15 and redness > 30:
        return True
    # at night the whole console is dimmed (the Cancel button can be as dark as ~17): then compare
    # it with the empty cells, which are pitch black
    return max(lit) < 4 and cancel.mean() > 8 and redness > 4


def under_construction(img):
    """Selected building is a construction site: nothing on the card but Cancel (bottom right),
    plus possibly the Rally Point button (row 1, col 3) for unit-producing buildings."""
    lit = [card_cell(img, r, c).mean() for r in range(3) for c in range(3)] + [card_cell(img, 0, 3).mean()]
    cancel = card_cell(img, 2, 3).astype(int)
    redness = (cancel[..., 2] - cancel[..., 1]).mean()
    return max(lit) < 15 and (redness > 30 or cancel.mean() > 8 and redness > 4)


def card_empty(img):
    return max(card_cell(img, r, c).mean() for r in range(3) for c in range(3)) < 12


def idle_worker_shown(img):
    return crop(img, IDLE_BOX).mean() > 55


# ---------------------------------------------------------- map features ---

def _play_mask(shape):
    h, w = shape[:2]
    m = np.zeros((h, w), np.uint8)
    x0, y0, x1, y1 = PLAY
    m[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)] = 1
    # top-centre day/night clock and the hero icon column
    m[:int(0.1 * h), int(0.44 * w):int(0.56 * w)] = 0
    m[:, :int(0.06 * w)][int(0.55 * h):] = 0
    return m


def _blobs(mask, min_area):
    n, _, st, c = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    return sorted(((int(st[i, 4]), (float(c[i][0]), float(c[i][1]))) for i in range(1, n)
                   if st[i, 4] >= min_area), reverse=True)


def find_gold_mine(img):
    """The gold pile on a mine is a saturated yellow blob. -> (fx, fy) or None."""
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    m = (hsv[..., 0] >= 18) & (hsv[..., 0] <= 32) & (hsv[..., 1] > 150) & (hsv[..., 2] > 180)
    m &= _play_mask(img.shape).astype(bool)
    m = cv2.dilate(m.astype(np.uint8), np.ones((15, 15), np.uint8))
    b = _blobs(m, int(0.00015 * h * w))
    if not b:
        return None
    _, (x, y) = b[0]
    return x / w, y / h


def tree_mask(img):
    """Pine/tree canopy colours (green-teal). Tuned on winter and summer tilesets."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    hh, ss, vv = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    winter = (hh >= 75) & (hh <= 115) & (ss > 80) & (vv > 8) & (vv < 200)   # teal snowy pines + shade
    summer = (hh >= 35) & (hh < 75) & (ss > 100) & (vv > 20) & (vv < 140)   # dark green canopies
    m = winter | summer
    m &= _play_mask(img.shape).astype(bool)
    m = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    return cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))


def find_tree_target(img, home, avoid=(), min_dist=0.2):
    """A tree pixel near `home` (fx, fy), inside a dense patch, not close to points in `avoid`."""
    h, w = img.shape[:2]
    m = tree_mask(img)
    dens = cv2.blur(m.astype(np.float32), (41, 41))
    ys, xs = np.nonzero((dens > 0.6) & (m > 0))
    if len(xs) == 0:
        return None
    fx, fy = xs / w, ys / h
    d = np.hypot(fx - home[0], (fy - home[1]) * 1.3)
    ok = d > min_dist
    for ax, ay in avoid:
        ok &= np.hypot(fx - ax, (fy - ay) * 1.3) > 0.15
    if not ok.any():
        return None
    i = np.argmin(np.where(ok, d, 9))
    return float(fx[i]), float(fy[i])


def tree_candidates(img, home, avoid=(), n=16, min_dist=0.12, spacing=0.035):
    """Several canopy points near `home`, nearest first and spread apart, to be validated in game."""
    h, w = img.shape[:2]
    m = tree_mask(img)
    dens = cv2.blur(m.astype(np.float32), (31, 31))
    ys, xs = np.nonzero((dens > 0.5) & (m > 0))
    if len(xs) == 0:
        return []
    fx, fy = xs / w, ys / h
    d = np.hypot(fx - home[0], (fy - home[1]) * 1.3)
    ok = d > min_dist
    for ax, ay in avoid:
        ok &= np.hypot(fx - ax, (fy - ay) * 1.3) > 0.15
    order = np.argsort(np.where(ok, d, 9))
    out = []
    for i in order:
        if not ok[i]:
            break
        p = (float(fx[i]), float(fy[i]))
        if all(np.hypot(p[0] - q[0], p[1] - q[1]) > spacing for q in out):
            out.append(p)
            if len(out) >= n:
                break
    return out


def build_spots(img, home, mine=None, step=(0.05, 0.065)):
    """Candidate building spots ordered by distance from the town hall, avoiding trees and the
    mining path between town hall and gold mine."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    blocked = (tree_mask(img) > 0) | (hsv[..., 2] < 45)   # trees, plus unlit forest/cliffs/black mask
    dens = cv2.blur(blocked.astype(np.float32), (61, 61))
    h, w = img.shape[:2]
    spots = []
    x0, y0, x1, y1 = 0.05, 0.1, 0.95, 0.68
    for fy in np.arange(y0, y1, step[1]):
        for fx in np.arange(x0, x1, step[0]):
            if dens[int(fy * h), int(fx * w)] > 0.05:
                continue
            if abs(fx - home[0]) < 0.12 and abs(fy - home[1]) < 0.17:
                continue  # on the town hall
            if mine is not None:
                if abs(fx - mine[0]) < 0.14 and abs(fy - mine[1]) < 0.17:
                    continue
                # keep the mining path wide open: a corridor around the hall-mine line and the whole
                # box between them (a farm there makes every miner walk around it)
                if _seg_dist((fx, fy), home, mine) < 0.14:
                    continue
                if (min(home[0], mine[0]) - 0.03 < fx < max(home[0], mine[0]) + 0.03 and
                        min(home[1], mine[1]) - 0.03 < fy < max(home[1], mine[1]) + 0.03):
                    continue
            spots.append((float(fx), float(fy)))
    spots.sort(key=lambda p: np.hypot(p[0] - home[0], (p[1] - home[1]) * 1.3))
    return spots


def _seg_dist(p, a, b):
    p, a, b = map(np.asarray, (p, a, b))
    ab = b - a
    t = np.clip(np.dot(p - a, ab) / max(np.dot(ab, ab), 1e-9), 0, 1)
    return float(np.linalg.norm(p - (a + t * ab)))


# ---------------------------------------------------------------- minimap ---

def minimap_to_frac(mx, my):
    """Minimap-relative (0..1) -> client fraction."""
    x0, y0, x1, y1 = MINIMAP
    return x0 + mx * (x1 - x0), y0 + my * (y1 - y0)


def frac_to_minimap(fx, fy):
    x0, y0, x1, y1 = MINIMAP
    return (fx - x0) / (x1 - x0), (fy - y0) / (y1 - y0)


def minimap_self(img):
    """Centroid of our own units/buildings, which the classic minimap draws as white squares.
    The 1-px white camera rectangle is removed with a morphological opening."""
    mm = crop(img, MINIMAP)
    white = (mm.min(axis=2) > 235).astype(np.uint8)
    white = cv2.morphologyEx(white, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    b = _blobs(white, 4)
    if not b:
        return None
    h, w = white.shape
    # biggest cluster: weight blobs near the largest one (the base), ignore stray scouts
    _, (bx, by) = b[0]
    pts = [(a, x, y) for a, (x, y) in b if np.hypot(x - bx, y - by) < 0.15 * w]
    tot = sum(a for a, _, _ in pts)
    return sum(a * x for a, x, _ in pts) / tot / w, sum(a * y for a, _, y in pts) / tot / h


def minimap_mines(img):
    """Gold mines are drawn as filled yellow discs on the minimap. -> list of (mx, my)."""
    mm = crop(img, MINIMAP)
    hsv = cv2.cvtColor(mm, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 0] >= 20) & (hsv[..., 0] <= 35) & (hsv[..., 1] > 150) & (hsv[..., 2] > 180)).astype(np.uint8)
    h, w = m.shape
    n, _, st, c = cv2.connectedComponentsWithStats(m)
    out = []
    for i in range(1, n):
        x, y, bw, bh, area = st[i]
        if area >= 12 and area / float(bw * bh) > 0.55:   # filled disc, not the outlined house icon
            out.append((float(c[i][0] / w), float(c[i][1] / h)))
    return out


HERO_HP_ROW = (0.0047, 0.1105, 0.052, 0.1125)   # health bar under the hero portrait (top-left)


def hero_hp(img):
    """Hero health fraction from the bar under the hero portrait, None if no hero icon."""
    bar = crop(img, HERO_HP_ROW)
    if bar.size == 0:
        return None
    hsv = cv2.cvtColor(bar, cv2.COLOR_BGR2HSV)
    # per column: saturated bar colour (green/yellow/red), not black and not snow behind a missing icon
    lit = ((hsv[..., 1] > 140) & (hsv[..., 2] > 90)).mean(axis=0) > 0.5
    if lit.sum() < 2:
        return None
    return float(lit.mean())


HERO_MANA_ROW = (0.0047, 0.1180, 0.052, 0.1210)  # blue mana bar right under the health bar


def hero_mana(img):
    """First hero's mana fraction from the blue bar under its portrait, None if no hero icon."""
    bar = crop(img, HERO_MANA_ROW)
    if bar.size == 0:
        return None
    hsv = cv2.cvtColor(bar, cv2.COLOR_BGR2HSV)
    lit = ((hsv[..., 0] >= 100) & (hsv[..., 0] <= 130) & (hsv[..., 1] > 120) & (hsv[..., 2] > 90)).mean(axis=0) > 0.5
    return float(lit.mean())


def _hue_near(hh, hue, tol=10):
    d = np.abs(hh.astype(int) - hue)
    return np.minimum(d, 180 - d) <= tol


def minimap_threat_near(img, own, own_hue=0, radius=0.15):
    """Enemy units (any saturated player colour except ours and gold yellow) or the cyan 'under
    attack' ping close to our base on the minimap. Our own units are drawn white, and our red rally
    marker is excluded by hue, so no enemy colour has to be known in advance."""
    mm = crop(img, MINIMAP)
    hsv = cv2.cvtColor(mm, cv2.COLOR_BGR2HSV)
    hh = hsv[..., 0]
    # not gold, not our colour, and not grass green (lit grass near the base is saturated too)
    # (orange/yellow 5-38 also covers the creep-camp markers if that display is ever on)
    m = ((hsv[..., 1] > 170) & (hsv[..., 2] > 120) & ~((hh >= 5) & (hh <= 38)) & ~_hue_near(hh, own_hue, 8)
         & ~((hh >= 38) & (hh <= 88)))
    h, w = m.shape
    n, _, st, c = cv2.connectedComponentsWithStats(m.astype(np.uint8))
    # units are small squares; a big blob is terrain
    area = sum(st[i, 4] for i in range(1, n)
               if st[i, 4] <= 60 and np.hypot(c[i][0] / w - own[0], c[i][1] / h - own[1]) < radius)
    return area >= 4


def minimap_enemy_target(img, own, min_dist=0.2, own_hue=0, return_hue=False):
    """Where to attack: the biggest cluster of saturated player-coloured squares on the minimap
    away from our base (our own units are drawn white; gold mines/the neutral icon are yellow).
    Buildings that were seen once stay on the minimap, so this finds the enemy base and its
    expansions. -> (mx, my) or None."""
    mm = crop(img, MINIMAP)
    hsv = cv2.cvtColor(mm, cv2.COLOR_BGR2HSV)
    hh = hsv[..., 0]
    m = ((hsv[..., 1] > 170) & (hsv[..., 2] > 120) & ~((hh >= 15) & (hh <= 38))
         & ~_hue_near(hh, own_hue, 8) & ~_hue_near(hh, 86, 6))   # not gold/neutral, not us, not pings
    h, w = m.shape
    n, lab, st, c = cv2.connectedComponentsWithStats(m.astype(np.uint8))
    pts, hues = [], []
    for i in range(1, n):
        area = st[i, 4]
        x, y = c[i][0] / w, c[i][1] / h
        if 3 <= area <= 600 and np.hypot(x - own[0], y - own[1]) > min_dist:
            pts.append((area, x, y))
            hues.append(float(np.median(hh[lab == i])))
    if not pts:
        return (None, None) if return_hue else None
    best, best_score = None, 0
    for _, x, y in pts:
        near = [(a, px, py) for a, px, py in pts if np.hypot(px - x, py - y) < 0.15]
        score = sum(a for a, _, _ in near)
        if score > best_score:
            tot = sum(a for a, _, _ in near)
            best = (sum(a * px for a, px, _ in near) / tot, sum(a * py for a, _, py in near) / tot)
            best_score = score
    if best_score < 40:
        return (None, None) if return_hue else None
    return (best, float(np.median(hues))) if return_hue else best


def camera_on_minimap(img):
    """Centre of the white camera rectangle on the minimap, minimap-relative. None if not found."""
    mm = crop(img, MINIMAP)
    white = (mm.min(axis=2) > 200).astype(np.uint8)
    ys, xs = np.nonzero(white)
    if len(xs) < 10:
        return None
    h, w = white.shape
    return float(xs.mean() / w), float(ys.mean() / h)


CREEP_TOGGLE = (0.208, 0.886)   # minimap button that shows neutral creep camps


def _camp_mask(img):
    mm = crop(img, MINIMAP)
    hsv = cv2.cvtColor(mm, cv2.COLOR_BGR2HSV)
    hh, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    green = (hh >= 45) & (hh <= 80) & (s > 140) & (v > 85)
    orange = (hh >= 7) & (hh <= 20) & (s > 140) & (v > 100)
    red = ((hh <= 6) | (hh >= 172)) & (s > 140) & (v > 85)
    return green, orange, red


def minimap_camps(img_on, img_off):
    """Neutral creep camps: the discs that appear on the minimap when the creep display is on
    (green = weak, orange = medium, red = strong). Comparing with the same minimap with the
    display off leaves only the camp markers. -> list of (mx, my, level 1..3)."""
    on, off = _camp_mask(img_on), _camp_mask(img_off)
    out = []
    for level, (a, b) in enumerate(zip(on, off), 1):
        m = (a & ~cv2.dilate(b.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)).astype(np.uint8)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        h, w = m.shape
        n, _, st, c = cv2.connectedComponentsWithStats(m)
        for i in range(1, n):
            x, y, bw, bh, area = st[i]
            if area >= 12 and 0.4 < bw / max(bh, 1) < 2.6 and area / float(bw * bh) > 0.5:
                out.append((float(c[i][0] / w), float(c[i][1] / h), level))
    return out


def camp_marker_pixels(img_on, img_off, x, y, r=0.03):
    """How many camp-marker pixels (any level colour, present only with the display on) lie within r
    of (x, y). Works even when our own units' white dots sit on top of the disc."""
    on, off = _camp_mask(img_on), _camp_mask(img_off)
    m = np.zeros(on[0].shape, bool)
    for a, b in zip(on, off):
        m |= a & ~b
    h, w = m.shape
    ys, xs = np.nonzero(m)
    return int((np.hypot(xs / w - x, ys / h - y) < r).sum())


def unit_bars(img, box):
    """Number of unit health bars (short green/yellow/red horizontal strips; buildings have much
    longer ones) inside box = (x0, y0, x1, y1) in client fractions. Needs the game option that
    always shows health bars."""
    sub = crop(img, box)
    hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 1] > 150) & (hsv[..., 2] > 120) & (hsv[..., 0] <= 70)).astype(np.uint8)
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    W = img.shape[1]
    return sum(1 for i in range(1, n)
               if 0.006 * W <= st[i, 2] <= 0.05 * W and 4 <= st[i, 3] <= 7
               and st[i, 4] > 0.8 * st[i, 2] * st[i, 3])   # solid strips; a full unit bar is ~0.045 W


def wood_workers(img, avoid=(), n=6):
    """Screen positions (fx, fy) of units standing at the tree line: a unit health bar with trees
    right next to it, away from the given points (mine, Town Hall). Returns the unit's body
    position (just below its bar), best candidates first."""
    sub = crop(img, PLAY)
    hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 1] > 150) & (hsv[..., 2] > 120) & (hsv[..., 0] <= 70)).astype(np.uint8)
    cnt, _, st, c = cv2.connectedComponentsWithStats(m)
    H, W = img.shape[:2]
    h, w = m.shape
    trees = cv2.blur((tree_mask(sub) > 0).astype(np.float32), (81, 81))
    out = []
    for i in range(1, cnt):
        bw, bh = st[i, 2], st[i, 3]
        if not (0.006 * W <= bw <= 0.05 * W and 4 <= bh <= 7 and st[i, 4] > 0.8 * bw * bh):
            continue
        x, y = c[i][0], c[i][1]
        uy = min(y + 0.04 * H, h - 1)               # the unit stands below its bar
        dens = trees[int(uy), int(x)]
        fx, fy = PLAY[0] + x / w * (PLAY[2] - PLAY[0]), PLAY[1] + uy / h * (PLAY[3] - PLAY[1])
        if dens > 0.15 and all(np.hypot(fx - a[0], fy - a[1]) > 0.15 for a in avoid):
            out.append((dens, float(fx), float(fy)))
    out.sort(reverse=True)
    return [(x, y) for _, x, y in out[:n]]


def creep_display_on(img):
    """True if the minimap currently shows creep-camp discs (four or more filled green/orange/red
    discs; without the display there are none)."""
    n = 0
    for m in _camp_mask(img):
        m = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        k, _, st, _ = cv2.connectedComponentsWithStats(m)
        n += sum(1 for i in range(1, k) if st[i, 4] >= 12 and 0.4 < st[i, 2] / max(st[i, 3], 1) < 2.6
                 and st[i, 4] / float(st[i, 2] * st[i, 3]) > 0.5)
    return n >= 4


def hero_bars(img):
    """Screen positions (fx, fy) of heroes in the play area: health bars longer than a normal
    unit's (whole bar, green part plus the black empty part: ~0.05-0.075 of the screen width vs
    ~0.045; the client shows no mana bars). A few big units match too. Returns the body position
    (just below the bar)."""
    sub = crop(img, PLAY)
    hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
    hh, s_, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    hp = ((s_ > 150) & (v > 120) & (hh <= 70)).astype(np.uint8)
    n, _, st, _ = cv2.connectedComponentsWithStats(hp)
    H, W = img.shape[:2]
    h, w = hp.shape
    out = []
    for i in range(1, n):
        x, y, bw, bh, area = st[i]
        if not (4 <= bh <= 7) or area < 0.8 * bw * bh:
            continue
        # whole bar: green run, then the dark (lost health) run on the same row
        row = y + bh // 2
        x2 = x + bw
        while x2 < min(w, x + int(0.09 * W)) and (hp[row, x2] or v[row, x2] < 50):
            x2 += 1
        full = x2 - x
        if not (0.049 * W <= full <= 0.075 * W):
            continue                       # units ~0.045 W, heroes (and a few big units) longer
        bx, by = x + full / 2, min(y + 0.045 * H, h - 1)
        out.append((full, float(PLAY[0] + bx / w * (PLAY[2] - PLAY[0])), float(PLAY[1] + by / h * (PLAY[3] - PLAY[1]))))
    out.sort(reverse=True)                 # longest bars (heroes) first
    return [(x, y) for _, x, y in out]


def unit_positions(img):
    """Body positions (fx, fy) of all units with a unit-sized health bar in the play area."""
    sub = crop(img, PLAY)
    hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 1] > 150) & (hsv[..., 2] > 120) & (hsv[..., 0] <= 70)).astype(np.uint8)
    n, _, st, c = cv2.connectedComponentsWithStats(m)
    H, W = img.shape[:2]
    h, w = m.shape
    out = []
    for i in range(1, n):
        bw, bh = st[i, 2], st[i, 3]
        if 0.006 * W <= bw <= 0.075 * W and 4 <= bh <= 7 and st[i, 4] > 0.8 * bw * bh:
            x, y = st[i, 0] + 0.0225 * W, c[i][1] + 0.035 * H
            out.append((float(PLAY[0] + x / w * (PLAY[2] - PLAY[0])),
                        float(PLAY[1] + min(y, h - 1) / h * (PLAY[3] - PLAY[1]))))
    return out
