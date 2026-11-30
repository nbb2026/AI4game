# w3bot: a screen-reading Warcraft III bot

A Python program that plays **Warcraft III: The Frozen Throne (classic 1.24–1.27)** as **Human** against the
built-in computer AI. It works only from what is on screen, the way a person does: it takes screenshots,
reads them, and presses keys and clicks the mouse. It does not read game memory or modify the game.

> Use it only in offline single-player games (Single Player → Custom Game) against the computer. Running a bot in
> ladder/online games (Battle.net, 16对战 and similar platforms) breaks their rules and can get the account banned.

## How it plays

| Part | How it is done |
| --- | --- |
| Gold / lumber / food | Windows' built-in OCR on the resource bar (≈5 ms per read) |
| Which unit is selected | OCR of the name in the selection panel (Chinese client names, e.g. 城镇大厅, 兵营) |
| Where the base and gold mine are | White squares (own units) and yellow discs (gold mines) on the minimap |
| Camera | Parked by clicking a fixed minimap point between the Town Hall and its mine, so every stored screen position stays valid |
| Gold mine / trees on screen | Colour masks (yellow gold pile, green-teal tree canopies) |
| Building placement | Tries free spots near the Town Hall (in two camera views); the command card shows only "Cancel" while a placement is pending, which tells it whether a spot was accepted. Buildings are then confirmed by clicking them and reading their name |
| Gold mine / trees as targets | The mine is confirmed by selecting it (panel reads 金矿); trees by the peasant's Gather command, which stays in targeting mode on anything that isn't a tree |
| Where to attack | The biggest cluster of enemy-coloured squares on the minimap, else the mirrored start location |
| Economy | Exactly 5 peasants on gold, the rest on lumber (10 total; Human needs little lumber). The miners are counted on screen from their health bars on the mine–hall path. Builders (and every other job) are taken from the lumber crew or idle peasants, never from the mine; if gold drops below 5 one lumber worker is moved back. Idle peasants are put back to work (a peasant still carrying lumber first drops it off); buildings keep wide gaps so units (and the hero) never get boxed in |
| Build order | Army first: Altar → Barracks right away → hero → 2nd Barracks → Blacksmith → Keep → Arcane Vault → Arcane Sanctum (priests) → Castle → Lumber Mill → 2 Scout Towers upgraded to Guard Towers → 3rd Barracks; Blacksmith upgrades only with 500+ spare gold; farms whenever supply gets tight; the next planned building's cost is held back from unit training; a second Town Hall at the nearest gold mine once its guards are dead |
| Creeping | The minimap's creep-camp display (green / orange / red discs) is read once at the start. Between attack waves the hero and the army clear camps, weak ones first: green always, orange from 12 army food, red from 30; a camp counts as cleared only when its marker pixels are gone twice in a row; the camp guarding the expansion mine comes first once the army can take it. A camp counts as cleared when its disc disappears |
| Hero safety | Retreats home below 50 % health and rejoins above 70 %; buys Healing Potions at the Arcane Vault (two carried) and drinks one below 40 %; revived at the Altar if it dies. 2nd hero (Archmage) after the Keep, 3rd (Paladin) after the Castle |
| Defence first | When enemies show up near the base, economy and tech work stop: lumber workers (never the five miners) are turned into Militia with the peasant's own Call to Arms if the army is small, the hero and the whole army are sent home every 4 s, units train twice as fast with all the gold, and only farms needed for supply get built until the threat is gone |
| Army | Footmen + Riflemen, Knights once the Castle is up, priests from the Sanctum. The first wave leaves at 40 army food; a wave that drops below 55 % of its peak falls back to the rally point instead of dying, and the next one waits for a bigger army. The hero fights with each wave and casts Thunder Clap |

Control groups used: 1 Town Hall, 2 Barracks, 3 army, 4 Altar, 5 Blacksmith, 6 Arcane Sanctum,
7 second Town Hall, 8 towers, 9 second army group (a control group holds at most 12 units: 3 is the
first wave, 9 the latest batch from the rally point), 0 Arcane Vault. The Barracks group is rebuilt every
minute from the positions where each Barracks was confirmed, so a stray unit can never end up in it.

## Files

```
w3bot/winio.py    window lookup, screen capture (mss), SendInput keyboard/mouse
w3bot/vision.py   OCR, minimap reading, gold mine / tree detection, build spots
w3bot/bot.py      the game logic (setup, economy, construction, production, army)
w3bot/menu.py     restart the mission / start a new custom game
w3bot/observe.py  observer camera for AI-vs-AI study games (follows fights and heroes, saves frames)
w3bot/server.py   small control server that runs in the desktop session
w3bot/ctl.py      command-line client for the server
deploy/start.ps1  (PC) start the server in the logged-on desktop session
deploy/w3.sh      (Mac) copy code to the PC over SSH and drive it remotely
```

## Setup on the Windows PC

1. Python 3.11 with: `pip install mss numpy opencv-python-headless winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Globalization`
2. Windows OCR language packs for English and Chinese (Simplified) (Settings → Time & language → Language).
3. War3 at `D:\Program Files\War3` (change `WAR3_DIR` in `server.py` otherwise), default hotkeys.

Programs started from an SSH session can't see or control the desktop, so the control server is started
through an interactive scheduled task (`deploy/start.ps1`) and runs in the logged-on user's session.
Turn off Windows notifications while it plays: a toast over the game window can hide the command card.

## Running it (from the Mac)

```bash
deploy/w3.sh push                      # copy code to the PC and start the control server
deploy/w3.sh launch                    # start War3 in windowed mode (Frozen Throne.exe -window)
deploy/w3.sh newgame                   # Single Player → Custom Game → Human → Start (last map/AI)
deploy/w3.sh bot start                 # the bot plays
deploy/w3.sh bot status                # resources, buildings, recent log lines
deploy/w3.sh shot now.png              # screenshot of the game window
deploy/w3.sh bot stop
deploy/w3.sh restart                   # in a game: quit → score screen → lobby → Human → start
deploy/w3.sh nextgame                  # after a victory/defeat dialog: same, from the dialog
deploy/w3.sh '{"cmd":"move","x":338,"y":338,"w":1920,"h":1023}'   # put the War3 window back
```

The bot waits for a fresh game (5/12 food on the HUD) before it starts, so `restart` and `bot start`
can be sent back to back.

Options can be passed to the bot as JSON, e.g. `deploy/w3.sh bot start '{"hero": "a", "first_wave": 16}'`
(`hero`: `m` Mountain King, `a` Archmage, `p` Paladin; `peasants`, `first_wave`, `wave_step`, `max_minutes`).
Debug screenshots and `bot.log` are written to `w3bot/logs/` on the PC every few seconds.

Turn on *Options → Gameplay → 是否始终显示生命值条* (always show health bars) once; the setting is kept.

### Sharing the PC (ideas taken from BetterGI, see `../2-Genshin/BetterGI-notes.md`)

- **Focus guard.** Every key and click first checks that War3 is the foreground window. If it isn't,
  the bot takes the focus back (default) or, with `{"steal_focus": false}`, waits until you switch back.
  Either way it never sends input to another window. While waiting, its state is `paused: focus` and
  `bot.log` records when it paused and resumed.
- **No stuck keys.** Modifier keys and mouse buttons are always released, even if an action fails half
  way. Everything is also released when the bot starts, stops or errors.
- **Instant stop.** `bot stop` takes effect at the next key or click (well under a second), not after
  the current routine. The state becomes `stopped`, distinct from `done: victory/defeat`.
- **One automation at a time.** `bot start` refuses while Genshin is running (pass `{"force": true}` to
  override), and BetterGI's daily 08:00 task waits up to 90 min while the bot is in a game.
- **Menus wait for the screen.** `newgame` presses S/G and waits until OCR sees the next menu, then
  presses again if needed, instead of sleeping a fixed time (a key pressed while a panel slides in is
  dropped).

While the bot plays, a human (or Claude) can command it:
`deploy/w3.sh '{"cmd":"bot","action":"order","opts":{"attack":true}}'` — also `retreat`, `build` (a kind),
`wave` (army food for the next wave) and `creep` (true/false). `{"cmd":"hotpatch"}` loads edited code
into the running bot without restarting the game.

## What the built-in AI does (read from its scripts)

`tools/mpqread.py` extracts files from the game's MPQ archives (no extra installs), e.g.
`python tools/mpqread.py "D:\Program Files\War3\War3x.mpq" "Scripts\human.ai" human.ai`;
`Scripts\common.ai` (in `war3patch.mpq`) holds the shared logic. Copies are in `tools/aiscripts/`.
Normal ("中等难度") runs the same scripts as Insane with a few switches. What matters against it:

- Opening (human.ai): Altar at peasant 6, Barracks at 7–8, hero at 9, then footmen nonstop; Blacksmith,
  riflemen, Arcane Vault, **expansion right after the Vault**, Lumber Mill, two Watch Towers and a Guard
  Tower **at the expansion**; Keep, second hero at the Keep, Castle. 5 peasants on gold per mine; lumber
  peasants `6 − lumber/200` (at least 3).
- Fighting (common.ai `SingleMeleeAttack`, looped forever): defend if the town is threatened → clear the
  guards of a new expansion when needed → all-in if the enemy looks weak ("mega target") → attack an enemy
  expansion that has **no towers** (or with siege in daylight) → attack the main base only with siege in
  daylight → otherwise **creep the strongest camp its force allows** (0.8 × force; hero 4, footman 2,
  rifleman 3, knight 5) and repeat. Groups regroup at ≥50 % health and give up at 40 %; heroes and hurt
  units flee, heroes buy items, and from Normal up it **targets heroes**.

The bot now copies that: creeping starts with the hero and two footmen and continues between waves,
camp strength follows the same force rule, the expansion's guards are cleared once the army can take a
red camp, and the expansion gets two Guard Towers right away.

## Studying the computer AI

`deploy/w3.sh '{"cmd":"observe","action":"start","minutes":40}'` runs an observer camera in a LAN game
where we are an observer (create a LAN game, Advanced options: Observers = 观看者人数已满 / full observers,
Visibility = 总是可见的 / always visible; move yourself to the observer team and add two computers).
Every second it reads the minimap: where red and blue units meet it jumps the camera there and saves a
frame every 0.8 s, otherwise it follows the two heroes. Frames go to `w3bot/logs/obs/<time>/`.

What an Insane-vs-Insane Human mirror on Harrow showed (19 min, replay saved as `replay/insanehvh1.w3g`):

- Altar first; the hero leaves to creep at ~1:50, starting with the green camp next to its base, then
  orange camps by 4–5 min, and a red camp with hero + footmen + riflemen + priests by ~9 min. Melee units
  stand in front, riflemen and priests behind; badly hurt units step out of the fight.
- Heroes walk to the Goblin Merchant to buy items (17–22 items per side).
- The winner had three heroes (Archmage 5, Mountain King 4, Paladin 3; 3,883 XP vs 1,605), 79 % tech vs 38 %,
  went to 100 food despite upkeep, and won with one big attack: knights, siege and casters, killing the
  enemy heroes first and then burning the base and the half-built expansion.

## Results so far (Harrow, 1v1, Human vs computer)

- vs **Easy**: won (victory at 14:48 game time).
- vs **Normal**: not won yet. Best games: 21–40 minutes, Castle tech, three heroes, Knights, early
  attacks held with Call to Arms and Guard Towers. What still loses: Normal expands to two more gold
  mines (on Harrow it took both free corners) while the bot stays on one, so it ends up gold-starved
  with lumber piling up; Normal also clears most creep camps first, so the bot's heroes stay at
  level 1–3. Raiding Normal's expansions works partly (buildings killed, hero XP gained) but the
  bot's own expansion has not succeeded in a live game yet.
- A manual attempt (Claude clicking from screenshots) was too slow (5–10 s per action) and lost
  the early game; the "commander" orders (attack / retreat / target / build) on top of the bot work.

## Known limits

- Tuned on the 1.24 Chinese client, windowed at 1904×984, mostly on the winter map Harrow. Other tilesets
  may need the tree colours in `vision.tree_mask` adjusted; other client languages need the names in `bot.NAMES`.
- Assumes the enemy starts at the mirror position of ours (true for most 1v1 melee maps).
- No micro: the army attack-moves, and the hero casts Thunder Clap periodically while attacking.
