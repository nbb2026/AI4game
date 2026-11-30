"""Observer camera for AI-vs-AI study games (LAN game, we are an observer, map always visible).

Every second the minimap is read: where red and blue units meet (a fight) the camera jumps there and a
frame is saved every second; otherwise the camera follows the two heroes in turn (a frame every few
seconds). Frames and a text log go to logs/obs/."""
import os
import threading
import time

import cv2
import numpy as np

import vision as V
import winio

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "obs")
BASES = {"red": (0.1, 0.12), "blue": (0.88, 0.9)}


def _masks(img):
    mm = V.crop(img, V.MINIMAP)
    hsv = cv2.cvtColor(mm, cv2.COLOR_BGR2HSV)
    hh, s, v = hsv[..., 0].astype(int), hsv[..., 1], hsv[..., 2]
    blue = (hh >= 105) & (hh <= 125) & (s > 170) & (v > 170)
    red = ((hh <= 5) | (hh >= 175)) & (s > 170) & (v > 170)
    return red, blue


def _pts(m):
    ys, xs = np.nonzero(m)
    h, w = m.shape
    return np.stack([xs / w, ys / h], 1) if len(xs) else np.zeros((0, 2))


def _hero(m, base):
    n, lab, st, c = cv2.connectedComponentsWithStats(m.astype(np.uint8))
    h, w = m.shape
    best = None
    for i in range(1, n):
        x, y = c[i][0] / w, c[i][1] / h
        if st[i, 4] >= 25 and np.hypot(x - base[0], y - base[1]) > 0.17 and (best is None or st[i, 4] > best[2]):
            best = (float(x), float(y), int(st[i, 4]))
    return best


def _fight(red, blue):
    """Point where red and blue pixels are closest together (within 0.05), else None."""
    r, b = _pts(red), _pts(blue)
    if not len(r) or not len(b):
        return None
    r, b = r[::2], b[::2]
    d = np.hypot(r[:, None, 0] - b[None, :, 0], r[:, None, 1] - b[None, :, 1])
    close = d < 0.05
    rn, bn = close.any(1), close.any(0)
    # a unit is ~10 minimap pixels (5 after subsampling): need units of both colours, not an icon
    if rn.sum() < 6 or bn.sum() < 6:
        return None
    p = np.concatenate([r[rn], b[bn]]).mean(0)
    return float(p[0]), float(p[1])


class Observer:
    def __init__(self, minutes=40):
        self.minutes = minutes
        self._stop = False
        self.n = 0
        self.lines = []
        self.out = os.path.join(OUT, time.strftime("%H%M%S"))   # one folder per run
        os.makedirs(self.out, exist_ok=True)

    def stop(self):
        self._stop = True

    def log(self, msg):
        line = f"{time.time() - self.t0:7.1f} {msg}"
        self.lines.append(line)
        with open(os.path.join(self.out, "observe.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def status(self):
        return {"frames": self.n, "dir": self.out, "log": self.lines[-10:]}

    def look(self, rect, p):
        fx, fy = V.minimap_to_frac(*p)
        x, y, w, h = rect
        winio.click_screen(x + fx * w, y + fy * h)
        time.sleep(0.3)

    def run(self):
        self.t0 = time.time()
        turn, last_save, last_focus = 0, 0, None
        while not self._stop and time.time() - self.t0 < self.minutes * 60:
            hwnd = winio.find_window()
            if not hwnd:
                break
            rect = winio.client_rect(hwnd)
            img = winio.grab(rect)
            red, blue = _masks(img)
            heroes = {k: _hero(m, BASES[k]) for k, m in (("red", red), ("blue", blue))}
            fight = _fight(red, blue)
            if fight:
                focus, tag, every = fight, "fight", 0.8
            else:
                k = ("red", "blue")[turn % 2]
                focus = heroes[k][:2] if heroes[k] else BASES[k]
                tag, every = f"{k}hero", 4.0
            now = time.time()
            if now - last_save >= every:
                if focus != last_focus:
                    self.look(rect, focus)
                    last_focus = focus
                # holding Alt shows every unit's health bar; released again before the next
                # minimap click so it never turns into Alt+click
                img = winio.grab(rect)
                self.n += 1
                t = int(now - self.t0)
                cv2.imwrite(os.path.join(self.out, f"{t:05d}_{tag}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 75])
                h = {k: (round(v[0], 2), round(v[1], 2)) if v else None for k, v in heroes.items()}
                self.log(f"{tag} focus {tuple(round(a, 2) for a in focus)} heroes {h}")
                last_save = now
                if not fight:
                    turn += 1
            time.sleep(0.3)
        self.log("observer done")
