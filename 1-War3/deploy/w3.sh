#!/usr/bin/env bash
# Mac-side helper: drive the bot on the Windows PC over SSH.
#   deploy/w3.sh push            copy the code to the PC and (re)start the control server
#   deploy/w3.sh shot [out.png]  screenshot the game and copy it here
#   deploy/w3.sh <ctl args...>   pass anything else to ctl.py (info, click, key, bot start, ...)
set -euo pipefail
HOST=${W3_HOST:-winpc}
PY='"%USERPROFILE%\AppData\Local\Programs\Python\Python311\python.exe"'
HERE="$(cd "$(dirname "$0")/.." && pwd)"

run() { ssh "$HOST" "$@" 2>&1 | iconv -f GBK -t UTF-8 -c; }

case "${1:-}" in
  push)
    ssh "$HOST" "if not exist w3bot mkdir w3bot" >/dev/null
    scp -q -r "$HERE/w3bot" "$HERE/deploy" "$HOST:w3bot/"
    run "powershell -NoProfile -ExecutionPolicy Bypass -File w3bot\\deploy\\start.ps1"
    ;;
  shot)
    # deploy/w3.sh shot [out.png] [--full]
    out=shot.png; flag=""
    for a in "${@:2}"; do [[ $a == --* ]] && flag="$a" || out="$a"; done
    resp=$(run "$PY w3bot\\w3bot\\ctl.py shot $flag")
    if grep -q '"error"' <<<"$resp"; then echo "$resp" >&2; exit 1; fi
    scp -q "$HOST:w3bot/w3bot/shot.png" "$out" && echo "$out"
    ;;
  *)
    # Quote JSON arguments for cmd.exe
    args=""
    for a in "$@"; do args+=" \"${a//\"/\\\"}\""; done
    run "$PY w3bot\\w3bot\\ctl.py$args"
    ;;
esac
