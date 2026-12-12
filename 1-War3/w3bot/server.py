"""Control server that runs inside the logged-on user's desktop session.

Processes started over SSH live in a separate, invisible session and cannot see or control the
desktop, so this server is started once through an interactive scheduled task (see deploy/start.ps1)
and then accepts one-line JSON commands on 127.0.0.1:8765 from ctl.py.

Commands (all coordinates are fractions of the War3 client area unless noted):
  {"cmd": "info"}
  {"cmd": "launch", "args": "-window"}
  {"cmd": "shot", "path": "...png", "full": false}
  {"cmd": "click", "x": .5, "y": .5, "button": "left", "mods": ["shift"], "double": false}
  {"cmd": "drag", "x0": .., "y0": .., "x1": .., "y1": ..}
  {"cmd": "key", "keys": ["ctrl+1", "p"]}
  {"cmd": "bot", "action": "start"|"stop"|"status", "opts": {...}}
  {"cmd": "quit"}
"""
import json
import os
import socketserver
import subprocess
import sys
import threading
import time
import traceback

import cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import winio  # noqa: E402

HOST, PORT = "127.0.0.1", 8765
WAR3_DIR = r"D:\Program Files\War3"
HERE = os.path.dirname(os.path.abspath(__file__))

_bot = {"thread": None, "bot": None}
_obs = {}


def _game():
    hwnd = winio.find_window()
    if not hwnd:
        raise RuntimeError("Warcraft III window not found")
    return hwnd, winio.client_rect(hwnd)


def _to_screen(rect, fx, fy):
    x, y, w, h = rect
    return x + fx * w, y + fy * h


def handle(req):
    cmd = req.get("cmd")
    if cmd == "info":
        hwnd = winio.find_window()
        return {"hwnd": hwnd, "rect": winio.client_rect(hwnd) if hwnd else None,
                "foreground": winio.foreground_title(),
                "bot": _bot["bot"].status() if _bot["bot"] else None}
    if cmd == "launch":
        if winio.find_window():
            return {"already": True}
        exe = os.path.join(WAR3_DIR, req.get("exe", "Frozen Throne.exe"))
        args = req.get("args", "-window").split()
        subprocess.Popen([exe, *args], cwd=WAR3_DIR)
        for _ in range(60):
            time.sleep(0.5)
            if winio.find_window():
                return {"launched": True}
        return {"launched": False}
    if cmd == "shot":
        path = req.get("path", os.path.join(HERE, "shot.png"))
        if req.get("full") or not winio.find_window():
            img = winio.grab()
        else:
            hwnd, rect = _game()
            if req.get("focus", True):
                winio.focus(hwnd)
                time.sleep(0.2)
            img = winio.grab(rect)
        cv2.imwrite(path, img)
        return {"path": path, "shape": img.shape}
    if cmd == "hover":
        # {"cmd": "hover", "x": .5, "y": .5}: move the mouse there (tooltips)
        hwnd, rect = _game()
        winio.focus(hwnd)
        winio.move_screen(*_to_screen(rect, req["x"], req["y"]))
        return {"ok": True}
    if cmd in ("click", "drag", "key"):
        hwnd, rect = _game()
        winio.focus(hwnd)
        if cmd == "click":
            sx, sy = _to_screen(rect, req["x"], req["y"])
            winio.click_screen(sx, sy, req.get("button", "left"), req.get("mods", ()), req.get("double", False))
        elif cmd == "drag":
            a = _to_screen(rect, req["x0"], req["y0"])
            b = _to_screen(rect, req["x1"], req["y1"])
            winio.drag_screen(*a, *b)
        else:
            for k in req["keys"]:
                if isinstance(k, (int, float)):
                    time.sleep(k)
                else:
                    winio.tap(k)
                    time.sleep(req.get("gap", 0.08))
        return {"ok": True, "foreground": winio.foreground_title()}
    if cmd == "move":
        # {"cmd": "move", "x": 338, "y": 338, "w": 1920, "h": 1023}: place the War3 window
        hwnd = _game()[0]
        winio.user32.SetWindowPos(hwnd, 0, req["x"], req["y"], req["w"], req["h"], 0x0004)
        return {"rect": winio.client_rect(hwnd)}
    if cmd == "restart":
        import menu
        menu.restart_mission(_game()[0], req.get("race", "human"), req.get("ai"))
        return {"ok": True}
    if cmd == "nextgame":
        import menu
        menu.leave_finished_game(_game()[0], req.get("race", "human"), req.get("ai"))
        return {"ok": True}
    if cmd == "newgame":
        import menu
        menu.new_custom_game(_game()[0], req.get("race", "human"), req.get("from_main_menu", True), req.get("ai"))
        return {"ok": True}
    if cmd == "options":
        import menu
        return menu.ensure_gameplay_options(_game()[0])
    if cmd == "bot":
        return bot_cmd(req.get("action", "status"), req.get("opts", {}))
    if cmd == "observe":
        # {"cmd": "observe", "action": "start"|"stop"|"status", "minutes": 40}
        import importlib
        import observe
        act = req.get("action", "status")
        if act == "start":
            importlib.reload(observe)
        if act == "start":
            if _obs.get("t") and _obs["t"].is_alive():
                return {"error": "observer already running"}
            o = observe.Observer(req.get("minutes", 40))
            t = threading.Thread(target=o.run, daemon=True)
            _obs.update(t=t, o=o)
            t.start()
            return {"started": True}
        if act == "stop" and _obs.get("o"):
            _obs["o"].stop()
            return {"stopping": True}
        return _obs["o"].status() if _obs.get("o") else {"status": None}
    if cmd == "hotpatch":
        # reload vision + bot and move the running bot onto the new code, keeping its state
        import importlib
        import bot as botmod
        import vision
        importlib.reload(vision)
        importlib.reload(botmod)
        if _bot["bot"]:
            _bot["bot"].__class__ = botmod.Bot
            botmod.V = vision
        return {"patched": bool(_bot["bot"])}
    if cmd == "reload":
        import importlib
        import bot as botmod
        import vision
        importlib.reload(vision)
        importlib.reload(botmod)
        return {"reloaded": True}
    if cmd == "quit":
        threading.Thread(target=lambda: (time.sleep(0.2), os._exit(0))).start()
        return {"bye": True}
    raise ValueError(f"unknown cmd {cmd!r}")


# Other screen automations on this PC. The bot drives the real mouse and keyboard, so only one of
# them may run at a time (BetterGI's single-task semaphore, applied across programs). BetterGI's
# daily scheduled task waits for this bot in turn (1-Genshin/scheduler/run-onedragon.ps1).
OTHER_AUTOMATION = ("YuanShen.exe", "GenshinImpact.exe")


def _other_automation():
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.lower()
    return [n for n in OTHER_AUTOMATION if f'"{n.lower()}"' in out]


def bot_cmd(action, opts):
    import bot as botmod
    if action == "start":
        if _bot["thread"] and _bot["thread"].is_alive():
            return {"error": "bot already running"}
        opts = dict(opts)
        busy = _other_automation()
        if busy and not opts.pop("force", False):
            return {"error": f"{', '.join(busy)} is running (Genshin/BetterGI has the screen); "
                             "start again when it is done, or pass {\"force\": true}"}
        opts.pop("force", None)
        b = botmod.Bot(**opts)
        t = threading.Thread(target=b.run, daemon=True)
        _bot.update(thread=t, bot=b)
        t.start()
        return {"started": True}
    if action == "resume":
        # continue a stopped bot mid-game, keeping all its state (no setup)
        b = _bot["bot"]
        if not b or (_bot["thread"] and _bot["thread"].is_alive()):
            return {"error": "nothing to resume"}
        t = threading.Thread(target=b.loop, daemon=True)
        _bot["thread"] = t
        t.start()
        return {"resumed": True}
    if action == "order":
        if not _bot["bot"]:
            return {"error": "no bot"}
        _bot["bot"].orders.append(opts)
        return {"queued": opts}
    if action == "stop":
        if _bot["bot"]:
            _bot["bot"].stop()
        return {"stopping": True}
    return {"status": _bot["bot"].status() if _bot["bot"] else None}


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline()
        try:
            resp = handle(json.loads(line))
        except Exception as e:
            resp = {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()}
        self.wfile.write((json.dumps(resp, default=str) + "\n").encode())


if __name__ == "__main__":
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    with socketserver.ThreadingTCPServer((HOST, PORT), Handler) as srv:
        print(f"w3bot server on {HOST}:{PORT}", flush=True)
        srv.serve_forever()
