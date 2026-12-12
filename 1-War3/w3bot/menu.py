"""Menu navigation for the classic (1.24-1.27) client. Coordinates measured on the Chinese client."""
import time

import winio

# Custom Game screen
RACE_DROPDOWN = (0.319, 0.337)      # player 1 race dropdown
RACE_ITEMS = {"random": 0.384, "human": 0.4075, "orc": 0.431, "undead": 0.455, "nightelf": 0.479}
RACE_X = 0.295
AI_DROPDOWN = (0.16, 0.378)          # player 2 slot (computer) dropdown
AI_ITEMS = {"easy": 0.472, "normal": 0.496, "insane": 0.52}
AI_X = 0.09


def _click(rect, fx, fy):
    x, y, w, h = rect
    winio.click_screen(x + fx * w, y + fy * h)


RIGHT_PANEL = (0.68, 0.12, 0.99, 0.95)   # menu buttons on the main / single-player / lobby screens
# Words that identify each screen. Only characters Windows OCR reads reliably in the menu font
# (it reads 自定义 as 自定立, so "Custom Game" itself is useless as a marker).
SINGLE_PLAYER = ("战役", "存档", "录象")       # Campaign / Load Saved Game / View Replay
LOBBY = ("开始", "高级")                        # Start Game / Advanced Options


def _screen_has(rect, words, box=RIGHT_PANEL):
    import vision
    img = winio.grab(rect)
    txt = vision.ocr(vision.crop(img, box), lang="zh-Hans-CN", scale=1).replace(" ", "")
    return any(w in txt for w in words)


def _press_until(hwnd, rect, key, words, tries=4, wait=2.5):
    """Tap `key`, then wait until the next screen shows one of `words`; tap again if it doesn't.
    Menu panels slide in, and a key pressed during the animation is dropped, so a fixed sleep is
    flaky (BetterGI does the same with WaitForElementAppear + retry instead of fixed delays)."""
    for _ in range(tries):
        winio.focus(hwnd)
        winio.tap(key)
        t = time.time()
        while time.time() - t < wait:
            time.sleep(0.4)
            if _screen_has(rect, words):
                return True
    raise RuntimeError(f"menu: pressed {key!r} {tries}x but never saw {words}")


def restart_mission(hwnd, race="human", ai=None):
    """In game: Menu (F10) -> End Game (E) -> Quit Mission (Q) -> score screen OK (O) -> back in
    the Custom Game lobby -> pick the race again -> Start. (The built-in "Restart" can come back
    with the race on Random, so the lobby route is used.)"""
    winio.focus(hwnd)
    winio.tap("esc")          # close the in-game menu if it is already open
    time.sleep(0.5)
    for k, wait in (("f10", 0.8), ("e", 0.8), ("q", 3.5), ("o", 3.5)):
        winio.tap(k)
        time.sleep(wait)
    new_custom_game(hwnd, race, from_main_menu=False, ai=ai)


def leave_finished_game(hwnd, race="human", ai=None):
    """After a victory/defeat dialog: Quit (Q) -> score screen OK (O) -> lobby -> new game."""
    winio.focus(hwnd)
    for k, wait in (("q", 3.5), ("o", 3.5)):
        winio.tap(k)
        time.sleep(wait)
    new_custom_game(hwnd, race, from_main_menu=False, ai=ai)


def new_custom_game(hwnd, race="human", from_main_menu=True, ai=None):
    """Main menu -> Single Player (S) -> Custom Game (G) -> pick race -> Start (S).
    Uses whatever map and computer opponent were selected last time."""
    winio.focus(hwnd)
    rect = winio.client_rect(hwnd)
    if from_main_menu:
        if not _screen_has(rect, LOBBY):                 # not already in the lobby
            if not _screen_has(rect, SINGLE_PLAYER):     # not already in Single Player
                _press_until(hwnd, rect, "s", SINGLE_PLAYER)     # main menu -> Single Player
            _press_until(hwnd, rect, "g", LOBBY)                 # Single Player -> Custom Game lobby
        time.sleep(0.5)
    if ai:
        _click(rect, *AI_DROPDOWN)
        time.sleep(0.6)
        _click(rect, AI_X, AI_ITEMS[ai])
        time.sleep(0.5)
    names = {"human": "人族", "orc": "兽族", "undead": "不死", "nightelf": "暗夜", "random": "随机"}
    for _ in range(4):
        _click(rect, *RACE_DROPDOWN)
        time.sleep(0.8)
        _click(rect, RACE_X, RACE_ITEMS[race])
        time.sleep(0.8)
        if _race_is(rect, names[race]):
            break
    winio.tap("s")


def _race_is(rect, want):
    """OCR the player-1 race box in the lobby and compare."""
    try:
        import vision
        x, y, w, h = rect
        img = winio.grab(rect)
        box = vision.crop(img, (0.28, 0.325, 0.36, 0.35))
        txt = vision.ocr(box, lang="zh-Hans-CN", scale=3).replace(" ", "")
        return any(ch in txt for ch in want)
    except Exception:
        return True


# In-game menu: F10 -> Options (O) -> Gameplay (G). Measured on the Chinese 1.24 client.
HEALTH_BOX = (0.371, 0.510, 0.3876, 0.5346)     # inside of the "always show health bars" checkbox
HEALTH_CLICK = (0.3787, 0.5213)
SPEED_BAND = (0.37, 0.185, 0.63, 0.207)         # game speed slider track
SPEED_FAST = (0.6197, 0.1962)                   # right end of the track = fastest


def gameplay_state(img):
    """(health bars ticked, speed knob position 0..1 along the track or None) from the Gameplay
    options screen."""
    import numpy as np
    import vision
    box = vision.crop(img, HEALTH_BOX).astype(int)
    b, g, r = box[..., 0], box[..., 1], box[..., 2]
    ticked = int(((r > 170) & (g > 140) & (b < 110)).sum()) > 12          # the yellow check mark
    band = vision.crop(img, SPEED_BAND).astype(int)
    b, g, r = band[..., 0], band[..., 1], band[..., 2]
    knob = np.where(((b > 140) & (r < 90) & (g < 130)).sum(axis=0) > 2)[0]  # the blue knob
    pos = float(knob.mean() / band.shape[1]) if len(knob) else None
    return ticked, pos


def ensure_gameplay_options(hwnd):
    """Inside a running game: make sure 'always show health bars' is on (the bot finds units by
    their bars) and the game speed is at its fastest setting (the user's rule: always fastest,
    never lowered). War3 forgets options when it is not closed cleanly. Returns what it changed."""
    import vision
    winio.focus(hwnd)
    rect = winio.client_rect(hwnd)
    title = (0.34, 0.11, 0.66, 0.17)
    changed = []
    for key, word in (("f10", "菜单"), ("o", "选"), ("g", "设置")):
        for _ in range(4):
            winio.tap(key)
            time.sleep(0.9)
            txt = vision.ocr(vision.crop(winio.grab(rect), title), lang="zh-Hans-CN", scale=2).replace(" ", "")
            if word in txt:
                break
        else:
            for k in ("esc", "esc", "esc"):
                winio.tap(k)
                time.sleep(0.3)
            raise RuntimeError(f"gameplay options: never reached the {word!r} screen (saw {txt!r})")
    ticked, pos = gameplay_state(winio.grab(rect))
    if not ticked:
        _click(rect, *HEALTH_CLICK)
        time.sleep(0.4)
        changed.append("health bars on")
    if pos is None or pos < 0.9:
        _click(rect, *SPEED_FAST)
        time.sleep(0.4)
        changed.append("speed fastest")
    ticked, pos = gameplay_state(winio.grab(rect))
    for k in ("o", "p", "r"):          # OK -> previous menu -> return to game
        winio.tap(k)
        time.sleep(0.8)
    return {"changed": changed, "health_bars": ticked, "speed_pos": pos}
