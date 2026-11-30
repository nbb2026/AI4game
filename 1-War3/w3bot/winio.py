"""Low-level Windows I/O for Warcraft III: find the window, capture it, send keys and clicks.

Everything here uses only ctypes + mss + numpy, so it runs on a stock Python 3.11 on Windows.
Coordinates passed to click helpers are fractions of the game's client area (0..1), so the
same code works at any resolution.
"""
import ctypes
import ctypes.wintypes as wt
import time

import mss
import numpy as np

user32 = ctypes.windll.user32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    user32.SetProcessDPIAware()

WAR3_CLASS = "Warcraft III"

# ---------------------------------------------------------------- window ---

def find_window():
    hwnd = user32.FindWindowW(WAR3_CLASS, None)
    return hwnd or None


def client_rect(hwnd):
    r = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, r.right - r.left, r.bottom - r.top


def window_rect(hwnd):
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def foreground_title():
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(user32.GetForegroundWindow(), buf, 256)
    return buf.value


def focus(hwnd):
    if user32.GetForegroundWindow() == hwnd:
        return True
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    # Tapping ALT lets a background process take the foreground.
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.15)
    return user32.GetForegroundWindow() == hwnd


# --------------------------------------------------------------- capture ---

import threading

_tls = threading.local()  # mss holds GDI handles that only work on the thread that made them


def grab(rect=None):
    """Return the screen region as a BGR numpy array (whole primary monitor if rect is None)."""
    sct = getattr(_tls, "sct", None)
    if sct is None:
        sct = _tls.sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
    if rect is None:
        mon = sct.monitors[1]
    else:
        x, y, w, h = rect
        mon = {"left": x, "top": y, "width": w, "height": h}
    for attempt in range(5):
        try:
            img = np.asarray(sct.grab(mon))
            return img[:, :, :3].copy()
        except Exception:
            # a capture can fail now and then (display mode change, lock screen, UAC): new handle
            if attempt == 4:
                raise
            time.sleep(0.5 * (attempt + 1))
            sct = _tls.sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()


# ----------------------------------------------------------------- input ---

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE, KEYEVENTF_EXTENDED = 0x2, 0x8, 0x1
MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE = 0x1, 0x8000
MOUSE_BTN = {"left": (0x2, 0x4), "right": (0x8, 0x10)}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
    "esc": 0x1B, "space": 0x20, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "insert": 0x2D, "delete": 0x2E, "pageup": 0x21, "pagedown": 0x22, "home": 0x24, "end": 0x23,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}
EXTENDED = {0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x21, 0x22, 0x24, 0x23}


def _vk(key):
    key = key.lower()
    if key in VK:
        return VK[key]
    if len(key) == 1:
        return user32.VkKeyScanW(ord(key)) & 0xFF
    raise ValueError(f"unknown key {key!r}")


def _key_event(vk, up):
    scan = user32.MapVirtualKeyW(vk, 0)
    flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0)
    if vk in EXTENDED:
        flags |= KEYEVENTF_EXTENDED
    i = INPUT(type=INPUT_KEYBOARD)
    i.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return i


def key_down(key):
    _send(_key_event(_vk(key), False))


def key_up(key):
    _send(_key_event(_vk(key), True))


def tap(combo, hold=0.03):
    """Press a key or combo such as 'p', 'ctrl+1', 'shift+esc'."""
    parts = combo.lower().split("+")
    pressed = []
    try:
        for p in parts:
            key_down(p)
            pressed.append(p)
            time.sleep(0.01)
        time.sleep(hold)
    finally:
        # always let go, even if something failed half way (a stuck Shift ruins every later click)
        for p in reversed(pressed):
            key_up(p)
            time.sleep(0.01)


def release_all():
    """Let go of every modifier and mouse button, in case an earlier action was cut off.
    Same idea as BetterGI's InputHub.ReleaseAll() at the start and end of each task."""
    for k in ("shift", "ctrl", "alt"):
        key_up(k)
    for down, up in MOUSE_BTN.values():
        b = INPUT(type=INPUT_MOUSE)
        b.u.mi = MOUSEINPUT(0, 0, 0, up, 0, 0)
        _send(b)


def foreground_hwnd():
    return user32.GetForegroundWindow()


def move_screen(x, y):
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    i = INPUT(type=INPUT_MOUSE)
    i.u.mi = MOUSEINPUT(int(x * 65535 / (sw - 1)), int(y * 65535 / (sh - 1)), 0,
                        MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, 0, 0)
    _send(i)


def click_screen(x, y, button="left", mods=(), double=False):
    move_screen(x, y)
    time.sleep(0.03)
    down, up = MOUSE_BTN[button]
    held = []
    try:
        for m in mods:
            key_down(m)
            held.append(m)
        for _ in range(2 if double else 1):
            a, b = INPUT(type=INPUT_MOUSE), INPUT(type=INPUT_MOUSE)
            a.u.mi = MOUSEINPUT(0, 0, 0, down, 0, 0)
            b.u.mi = MOUSEINPUT(0, 0, 0, up, 0, 0)
            _send(a)
            try:
                time.sleep(0.03)
            finally:
                _send(b)
            time.sleep(0.05)
    finally:
        for m in reversed(held):
            key_up(m)


def drag_screen(x0, y0, x1, y1):
    down, up = MOUSE_BTN["left"]
    move_screen(x0, y0)
    time.sleep(0.03)
    a = INPUT(type=INPUT_MOUSE); a.u.mi = MOUSEINPUT(0, 0, 0, down, 0, 0); _send(a)
    try:
        for t in np.linspace(0, 1, 8):
            move_screen(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
            time.sleep(0.015)
    finally:
        b = INPUT(type=INPUT_MOUSE); b.u.mi = MOUSEINPUT(0, 0, 0, up, 0, 0); _send(b)
