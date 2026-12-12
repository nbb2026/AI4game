#!/usr/bin/env bash
# Play game after game against the built-in AI until a deadline, then stop the bot.
#   deploy/marathon.sh 05:00 [insane|normal|easy] [bot-options-json]
# Every 30 s: if the bot is not playing, start the next game (from the score screen, from a
# game in progress, or by relaunching War3) and start the bot. One line per finished game goes to
# logs/marathon.log. Refuses nothing itself: the bot's own guards (Genshin running, etc.) apply.
set -uo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
W3="$HERE/deploy/w3.sh"
DEADLINE=${1:?deadline HH:MM}
AI=${2:-insane}
OPTS=${3:-'{"hero":"m","insane":true}'}
LOG="$HERE/logs/marathon.log"
mkdir -p "$HERE/logs"

end=$(date -j -f "%H:%M" "$DEADLINE" +%s)
[ "$end" -le "$(date +%s)" ] && end=$((end + 86400))      # tomorrow
say() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }
# the bot also stops itself at the deadline (stop_at), in case this Mac sleeps or SSH drops
OPTS=$(python3 -c "import json,sys;o=json.loads(sys.argv[1]);o['stop_at']=int(sys.argv[2]);print(json.dumps(o))" "$OPTS" "$end")
say "marathon until $(date -r "$end" '+%F %T') vs $AI, opts $OPTS"

state() {
  # bot state; "nobot" when the server has no bot yet; "window not found" when War3 is closed;
  # "unreachable" when the PC does not answer (then just wait)
  "$W3" bot status 2>/dev/null | python3 -c "import json,sys
try:
    d=json.load(sys.stdin)
    print(d['status'].get('state','') if d.get('status') else 'nobot')
except Exception: print('unreachable')"
}
war3_open() { "$W3" info 2>/dev/null | python3 -c "import json,sys
try: print('yes' if json.load(sys.stdin).get('hwnd') else 'no')
except Exception: print('unknown')"; }
# Genshin/BetterGI shares this PC's screen: never send a key while it runs
genshin() { ssh "${W3_HOST:-winpc}" 'tasklist /NH' 2>/dev/null | grep -Eqi 'YuanShen|GenshinImpact'; }

last=""
while [ "$(date +%s)" -lt "$end" ]; do
  # logs/marathon.hold: leave the PC alone (used while new code is being installed)
  if [ -e "$HERE/logs/marathon.hold" ]; then sleep 10; continue; fi
  st=$(state)
  if [ "$st" = nobot ] && [ "$(war3_open)" = no ]; then st="window not found"; fi
  case "$st" in
    playing*|setup*|waiting*|starting*|paused*) last=$st; sleep 30; continue ;;
    unreachable) [ "$st" != "$last" ] && say "PC not answering: waiting"; last=$st; sleep 30; continue ;;
  esac
  if genshin; then
    [ "$last" != genshin ] && say "Genshin is running: waiting for it to close"
    last=genshin; sleep 30; continue
  fi
  case "$st" in
    "done: victory"*)
      # the goal: leave the victory screen up for the user and stop playing
      say "VICTORY: $st - marathon ends here"
      exit 0 ;;
    "done: defeat"*)
      say "game over: $st"
      "$W3" "{\"cmd\":\"nextgame\",\"ai\":\"$AI\"}" >/dev/null
      sleep 20
      "$W3" bot start "$OPTS" | tr -d '\n' | sed 's/^/start: /' | tee -a "$LOG"; echo ;;
    *"window not found"*)
      say "no game ($st): relaunching War3"
      "$W3" launch >/dev/null; sleep 30
      "$W3" "{\"cmd\":\"newgame\",\"ai\":\"$AI\"}" >/dev/null; sleep 20
      "$W3" bot start "$OPTS" | tr -d '\n' | sed 's/^/start: /' | tee -a "$LOG"; echo ;;
    *)
      # stopped, or an error inside a game: start a fresh game from it
      [ "$st" != "$last" ] && say "bot state '$st': restarting the game"
      "$W3" "{\"cmd\":\"restart\",\"ai\":\"$AI\"}" >/dev/null
      sleep 20
      "$W3" bot start "$OPTS" | tr -d '\n' | sed 's/^/start: /' | tee -a "$LOG"; echo ;;
  esac
  last=$st
  sleep 30
done
"$W3" bot stop >/dev/null
say "deadline reached: bot stopped"
