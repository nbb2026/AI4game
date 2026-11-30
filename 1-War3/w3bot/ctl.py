"""Tiny client for server.py. Usage examples (run on the PC, e.g. over SSH):

  python ctl.py info
  python ctl.py launch
  python ctl.py shot [path] [--full]
  python ctl.py click 0.5 0.5 [right] [shift]
  python ctl.py key ctrl+1 p 0.5 esc        (decimals like 0.5 are pauses in seconds)
  python ctl.py bot start|stop|status ['{"difficulty": "normal"}']
  python ctl.py '{"cmd": "drag", "x0": 0.1, "y0": 0.2, "x1": 0.4, "y1": 0.5}'
"""
import json
import socket
import sys


def send(req, timeout=120):
    with socket.create_connection(("127.0.0.1", 8765), timeout=timeout) as s:
        s.sendall((json.dumps(req) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
    return json.loads(data)


def parse(argv):
    if argv[0].startswith("{"):
        return json.loads(argv[0])
    cmd, rest = argv[0], argv[1:]
    if cmd == "shot":
        req = {"cmd": "shot", "full": "--full" in rest}
        paths = [a for a in rest if not a.startswith("--")]
        if paths:
            req["path"] = paths[0]
        return req
    if cmd == "click":
        req = {"cmd": "click", "x": float(rest[0]), "y": float(rest[1])}
        for a in rest[2:]:
            if a in ("left", "right"):
                req["button"] = a
            elif a == "double":
                req["double"] = True
            else:
                req.setdefault("mods", []).append(a)
        return req
    if cmd == "key":
        keys = []
        for a in rest:
            # decimals such as 0.5 are pauses; anything else (including digits 0-9) is a key
            keys.append(float(a) if "." in a and a.replace(".", "", 1).isdigit() else a)
        return {"cmd": "key", "keys": keys}
    if cmd == "bot":
        return {"cmd": "bot", "action": rest[0] if rest else "status",
                "opts": json.loads(rest[1]) if len(rest) > 1 else {}}
    return {"cmd": cmd}


if __name__ == "__main__":
    resp = send(parse(sys.argv[1:]))
    print(json.dumps(resp, indent=1, ensure_ascii=False))
