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


def restart_mission(hwnd, race="human"):
    """In game: Menu (F10) -> End Game (E) -> Quit Mission (Q) -> score screen OK (O) -> back in
    the Custom Game lobby -> pick the race again -> Start. (The built-in "Restart" can come back
    with the race on Random, so the lobby route is used.)"""
    winio.focus(hwnd)
    winio.tap("esc")          # close the in-game menu if it is already open
    time.sleep(0.5)
    for k, wait in (("f10", 0.8), ("e", 0.8), ("q", 3.5), ("o", 3.5)):
        winio.tap(k)
        time.sleep(wait)
    new_custom_game(hwnd, race, from_main_menu=False)


def leave_finished_game(hwnd, race="human"):
    """After a victory/defeat dialog: Quit (Q) -> score screen OK (O) -> lobby -> new game."""
    winio.focus(hwnd)
    for k, wait in (("q", 3.5), ("o", 3.5)):
        winio.tap(k)
        time.sleep(wait)
    new_custom_game(hwnd, race, from_main_menu=False)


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
