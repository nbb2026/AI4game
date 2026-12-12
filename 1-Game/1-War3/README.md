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
w3bot/guard.py    stuck detection, error→recovery table, incident snapshots
w3bot/menu.py     restart the mission / start a new custom game
w3bot/observe.py  observer camera for AI-vs-AI study games (follows fights and heroes, saves frames)
w3bot/server.py   small control server that runs in the desktop session
w3bot/ctl.py      command-line client for the server
deploy/start.ps1  (PC) start the server in the logged-on desktop session
deploy/w3.sh      (Mac) copy code to the PC over SSH and drive it remotely
tests/            unit tests that run on the Mac (Windows I/O faked): python3 -m unittest discover -s tests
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
deploy/w3.sh '{"cmd":"newgame","ai":"insane"}'   # pick the computer's level (easy / normal / insane);
                                                 # restart and nextgame take "ai" too
deploy/w3.sh '{"cmd":"options"}'       # in a game: health bars on, game speed at its fastest
deploy/marathon.sh 05:00 insane '{"hero":"m","insane":true}'   # game after game until 05:00, then stop
```

`deploy/marathon.sh <HH:MM> [level] [bot options]` starts the next game whenever one ends (from the
score screen, from a stopped game, or by relaunching War3), logs one line per game to
`logs/marathon.log`, and stops the bot at the deadline. The deadline is also passed to the bot as
`stop_at`, so the bot stops by itself even if the Mac sleeps. It sends nothing while Genshin is running;
`touch logs/marathon.hold` pauses it.

The bot waits for a fresh game (5/12 food on the HUD) before it starts, so `restart` and `bot start`
can be sent back to back.

Options can be passed to the bot as JSON, e.g. `deploy/w3.sh bot start '{"hero": "a", "first_wave": 16}'`
(`hero`: `m` Mountain King, `a` Archmage, `p` Paladin; `peasants`, `first_wave`, `wave_step`, `max_minutes`,
`stop_at`, `exp_army`). Three plans can be switched on: `insane` (the built-in AI's own opening plus Guard Towers at
home, the army stays at the towers after 8 minutes and counter-attacks after a held defence), `rush`
(one timing attack at `first_wave` army food) and `siege` (tower push: a crew of lumber workers builds
Guard Towers toward the enemy base while the army fights under them).
Debug screenshots and `bot.log` are written to `w3bot/logs/` on the PC every few seconds.

The bot finds its units by their health bars, so at the start of every game it opens F10 → Options →
Gameplay and makes sure *是否始终显示生命值条* (always show health bars) is ticked and the game speed
slider is at its fastest end. War3 forgets both when it was not closed cleanly; one game was lost to
that before the check existed.

Army control groups: **3** melee (footmen, knights, gryphons), **9** ranged and casters (riflemen,
priests, sorceresses); heroes are on F1–F3. New units are added with Shift+number, so a group grows
instead of being replaced (a group holds 12 units). After a Storm Bolt the ranged group focus-fires the
stunned hero while the melee group attack-moves onto him.

### Sharing the PC (ideas taken from BetterGI, see `../1-Genshin/BetterGI-notes.md`)

- **Focus guard.** Every key and click first checks that War3 is the foreground window. If it isn't,
  the bot takes the focus back (default) or, with `{"steal_focus": false}`, waits until you switch back.
  Either way it never sends input to another window. While waiting, its state is `paused: focus` and
  `bot.log` records when it paused and resumed.
- **No stuck keys.** Modifier keys and mouse buttons are always released, even if an action fails half
  way. Everything is also released when the bot starts, stops or errors.
- **Instant stop.** `bot stop` takes effect at the next key or click (well under a second), not after
  the current routine. The state becomes `stopped`, distinct from `done: victory/defeat`.
- **One automation at a time.** `bot start` refuses while Genshin is running (pass `{"force": true}` to
  override), and BetterGI's daily task (random start, 06:00–08:00) waits up to 90 min while the bot is in a game.
- **Menus wait for the screen.** `newgame` presses S/G and waits until OCR sees the next menu, then
  presses again if needed, instead of sleeping a fixed time (a key pressed while a panel slides in is
  dropped).

### Stuck detection and recovery (`guard.py`, idea from AzurLaneAutoScript, see `../../0-Sum/`)

An error inside a step no longer ends the game. A watchdog spots trouble, and one table
(`guard.RECOVERY`) says what to do about each kind:

| Kind | Detected when | Recovery | Budget (10 min / game) → then |
| --- | --- | --- | --- |
| `step_timeout` | one step still running after 120 s (checked before every key, click and screenshot) | reset | 3 / 6 → stop |
| `input_loop` | the same click outside the minimap ≥25 of the last 30 clicks within 60 s, or two alternating ≥28 (minimap clicks are orders and repeat on purpose, so they don't count) | reset | 3 / 6 → stop |
| `hud_lost` | resource bar unreadable for 20 s (menu, dialog, score screen) | reset | 3 / 5 → stop |
| `hud_frozen` | gold, lumber and food unchanged for 90 s (game paused, e.g. F10 menu) | reset | 2 / 4 → stop checking |
| `capture` | screen grab failed (`ScreenShotError: BitBlt`, which once ended a game at 670 s) | wait 10 s | 3 / 8 → stop |
| `window` | War3 window gone | — | stop at once |
| `exception` | any other error (a bug) | reset | 3 / 6 → stop |

*Reset* lets go of every key, presses Esc twice (closes the game menu and the chat box, cancels a
placement or targeting cursor) and re-parks the camera. It never presses Esc on a victory or defeat dialog.
More than 12 recoveries in one run also stops the bot. `resume` starts with fresh budgets.

Every incident (and a failed setup) saves the last 15 screenshots (one per second), the last 100 log
lines and `incident.json` (error, traceback, recent clicks, bot status) to
`w3bot/logs/incidents/<time>-<kind>/`; the newest 30 are kept. `bot status` lists recent incidents,
and `bot.log` has an `INCIDENT <kind>: ... -> <action>` line for each.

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
- vs **Insane** (night of 30 Nov – 1 Dec 2026, game speed at fastest): not won. About a dozen games,
  every one a loss, lasting 13–25 minutes.
  - Holding at home with 6–12 Guard Towers works for a long time: the computer attacks once early (held
    with towers and Militia) and then often leaves the base alone for 15–23 minutes. Its late attack
    then broke 8 towers and a 47-food army in a minute.
  - Best game: Castle, three heroes and a 68-food army at 20 minutes; half of it was lost clearing the
    expansion's red camp, and the attack at 23 minutes ended it.
  - Longest game (over an hour): 65 army food and three heroes attacked at 17:26 and fought at the
    enemy base for nine minutes with reinforcements, then the home mine ran dry at ~22:30 with no
    expansion and no gold for one (a Town Hall costs 385). The bot stood idle for 12 minutes until it
    was ordered in again; the computer finished the game much later. The bot now goes all-in by itself
    once it has been out of gold for 90 seconds, but the real fix is still open: the second Town
    Hall has to be up before the first mine is empty.
  - Counter-attacking right after a held defence (22 and 34 army food) lost both times.
  - A timing attack at 9 minutes (24 army food) came back with 5. A tower push got real towers built
    outside the enemy base, but the computer's army reached them before they were Guard Towers.
  - Why: with exactly five peasants on gold the income feeds one Barracks nonstop, about 24 army food
    at 9 minutes, and the home mine is empty at about 22 minutes. The Insane computer has roughly twice
    that and two more mines.
  - 2026-12-01 (day): the rule is five miners **per gold mine**, not five in total, so a second
    mine doubles the income and is worth taking early. Five more Insane games, all lost, each one
    exposing what kept the expansion from happening:
    - The army takes the expansion's guards (a large golem with trolls) with 30 army food, in
      about 80 s; when the hero drops below half health the try is called off and the next one
      needs 10 more food (`exp_army` option or order sets the first threshold).
    - The supply counter "21/30" was read as "2V30": the bot believed it was supply-capped, did not
      queue the hero for six minutes and built a farm every 20 s. Fixed in the reader.
    - On the snowy top-left base the "tree" detector found the grass around our own buildings (and
      at night the whole blue-lit screen). Now only large, compact forest patches count and a night
      frame is ignored.
    - Every worker that placed a building was queued "back to work" onto the **gold mine** when no
      tree was known: twelve miners and 50 lumber at 8 minutes. Fixed; a count at the mine itself
      (by health-bar area, because bars of queueing workers merge) moves extras to lumber.
    - Once the guards are dead only farms, heroes and peasants may spend ahead of the Town Hall;
      Guard Tower upgrades and research had kept taking its 205 lumber. The Castle waits too.
    - Town Hall placement: the "Low Upkeep" notice and the guards' treasure chest were both taken
      for the gold mine, and the old ring of spots mostly fell off-screen. The mine is now taken
      where a minimap click puts it, (0.51, 0.38), and every open spot from 0.36 screen widths out
      is tried, nearest first (the game accepted one at about 0.45).
    - The coin icon is sometimes read as a leading "1" for many frames ("561" as "1561"); a jump of
      1000+ is now only believed after 20 s.
    - Result of the best of these games: guards dead at 12:22, Town Hall placed at 15:10. The
      computer's main attack came at 16:43 while the army was still at the expansion, and the base
      (6 Guard Towers, 41 army food on its way back) fell in 90 s. Its main attack has come at
      16-18 minutes in every game.
    - Later the same day: the crew-built hall worked once (game 8: guards dead 12:01 after the
      army gathered short of the camp, hall finished, miners bringing gold), but the computer
      attacked the expansion about four minutes after the hall was started and killed it while
      the army stood at home; a 61-food attack with three heroes at 33 minutes came back as 24.
      The army now defends the expansion too.
    - Army rule from the user (2026-12-01): no stockpiling at home. Against Insane the army no
      longer waits at the towers for 60 food: it creeps all game, and attacks from `first_wave`
      (40) army food once the expansion is taken or given up; it retreats below 55 % of its peak.
    - Hero rule from the user (2026-12-01): survival first, Town Portal at once when health is
      low. The first hero starts with a Scroll of Town Portal in slot 1 that the bot never knew
      about; it is now used below 42 % health away from home (also while already walking back),
      checked in the slot before use, and replaced at the Vault before potions. Hero health is
      looked at every 1.5 s between the bot's other jobs instead of once per step (a step can
      take 30 s). A hero keeps his items when he dies, so the bookkeeping is no longer reset.
    - Army mix rule from the user (2026-12-01): no mass Footmen. Four Footmen first, then two
      Riflemen per Footman; with the Castle three Knights per Rifleman and no more Footmen;
      Sorceress and Priest in turn from the Sanctum, Gryphon Riders from the Aviary. The wanted
      unit is waited for instead of falling back to a Footman. Blacksmith after three Footmen,
      research from 150 spare gold, and the Castle only waits while the expansion is being paid.
    - Lumber Mill rule from the user (2026-12-01): it is placed on the free building spot nearest
      the trees the lumber workers are cutting (any camera view), not on the next free spot.
    - First version of the crew: five lumber workers walk to the expansion as soon as the guards die, build
      the hall together and become its five miners; the army goes home 45 s after the hall is
      seen; lumber workers join the defence as Militia against any attack after 13 minutes.
  - 2026-12-01 (afternoon), games 11-12 and what they showed:
    - From the bottom-right start the builder search took the gold miners one by one (the trees
      there stand next to the mine): five miners were zero after two minutes of building. No
      builder is taken from the strip between the Town Hall and the mine any more, and the mine
      is refilled when at most three miners show twice in a row (it used to wait for 0-1).
    - "Camp cleared" was wrong whenever the army could see the camp: the minimap then draws each
      creep as a dark navy dot instead of the camp's disc, and the bot read the missing disc as
      a dead camp. Three hall crews walked into the live guards. A camp now counts as dead only
      when the disc is gone and no creep dots stand there.
    - While the expansion was pending every unit had to wait for 975 gold (the hall's price was
      held back twice): 160 s without a unit and 1,017 gold unspent when the computer attacked.
    - The second and third hero never got an order or a skill. They now move with the army
      (F2/F3), learn skills, walk home below 45 % health; the Archmage summons Water Elementals
      and the Paladin casts Holy Light on the most hurt hero through its portrait.
    - The first hero's health is read off every frame the bot looks at; low twice in a row far
      from home drops whatever routine is running and reads the Town Portal scroll. The scroll
      is also used to bring the army home (or to the second hall) when a base is attacked while
      it is far away. A purchase at the Vault only counts when a bag slot fills.
    - The hall crew now leaves when the army charges the guards and waits a little short of the
      camp; the army stays on the mine until the hall stands; one crew member queues Scout
      Towers around the new hall. Four more Guard Towers at home once lumber piles up.
    - Spending: Footmen when gold piles up and lumber is short, up to four extra lumber workers
      in that case, one Blacksmith upgrade at a time, towers three and four after the Keep is
      started, buildings packed closer when a corner base runs out of room.
    - Trees at night: the moonlit snow has the pine colour; a night frame now uses a brightness
      and saturation rule instead of being thrown away.
    - The computer's race is random: Night Elf in one game, Orc in the next.
    - Game 12 (lost economically at 25 min, base never fell): the Mountain King died twice at
      the expansion's guards. First the gathering point (0.10 short of the camp marker) was
      inside the creeps' reach and he got there first; then the computer's own army walked
      into ours there. The top-right mine turned out to be the computer's second base in that
      game. A dead hero's greyed portrait was read as "5 % health", so the bot waited for him
      to walk home instead of reviving him and the army stood at home for seven minutes.
    - What follows from games 9-12: every fight in the open before the computer's first attack
      was lost, while that attack was held at the towers each time the army was home. So the
      plan against Insane is now: creep only near the base (within 0.45 of the map, 0.3 from
      14 minutes) until the first attack wave has been beaten at home, or until 18 minutes;
      the army is called home as soon as an enemy group shows on our half of the minimap or
      where it is creeping; the expansion is taken right after the beaten wave, when the
      computer's army is dead; the counter-attack needs 50 army food and either a second
      beaten wave or the second hall; a plain attack wave needs 60 (`first_wave`).
    - A hero counts as alive only when his portrait has its silver frame (red while he is
      hit); troops gather 0.15 short of the expansion's guards with the heroes behind them.
    - Game 13 (lost at 37 min, the best so far): with eight Guard Towers and the army near
      home the computer did not attack the base at all for 34 minutes. Second hall placed at
      23:39 (bottom-left mine; the computer had taken the top-right one), finished at about
      27:30 with a single builder; 66 army food and three heroes at 31:50. Then the attack
      wave was launched from where the army happened to be creeping, next to the computer's
      base: half of it and two heroes were gone in under a minute, the computer
      counter-attacked at 34 minutes and took the whole home base (the bot does not move its
      headquarters to the second hall).
    - Changes after game 13: an attack wave first gathers at home for 50 s; it then advances
      as a "fort": a crew of idle and lumber workers walks with the army to a point 0.17
      short of the target and builds four Guard Towers there (100 gold and 70 lumber each;
      lumber stood at 1,900 unused), and only then does the army go in. The same advance is
      used for the expansion mine. Casters are capped (four plus one per three Barracks
      units), camps within 0.42 of the computer's start are never creeped, the expansion
      window opens at 14.5 minutes instead of 18, home towers go to twelve late in the game,
      and tower spots at the second hall come from a ring around it.
    - The third hero that the Altar's lower-left button makes on this client is a Blood Mage,
      not a Paladin (`HERO_CELL` needs checking against `logs/altar_card.jpg`).
  - In every 1v1 game here we started top-left or bottom-right with the computer in the opposite
    corner; the other two corners are expansion mines behind red camps, and the computer's units were
    met at the bottom-left one in every game an army went there.
- A manual attempt (Claude clicking from screenshots) was too slow (5–10 s per action) and lost
  the early game; the "commander" orders (attack / retreat / target / build) on top of the bot work.

## Known limits

- Tuned on the 1.24 Chinese client, windowed at 1904×984, mostly on the winter map Harrow. Other tilesets
  may need the tree colours in `vision.tree_mask` adjusted; other client languages need the names in `bot.NAMES`.
- Assumes the enemy starts at the mirror position of ours (true for most 1v1 melee maps). Harrow is not
  exactly symmetric, so its two Town Hall positions are listed in `Bot.KNOWN_STARTS`.
- Gold and lumber are read by OCR. A misread used to stick (the bot believed 2,741 gold for a whole game
  while it had ~300); a jump is now accepted as soon as the next reading lands near it.
- No micro: the army attack-moves, and the hero casts Thunder Clap periodically while attacking.
