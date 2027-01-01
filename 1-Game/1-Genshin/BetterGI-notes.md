# How BetterGI works

Notes from reading [babalae/better-genshin-impact](https://github.com/babalae/better-genshin-impact)
at commit `f58a1c3` (2026-11-30, branch `refactor/20260930`), checked again on 2026-12-20 against tag `0.68.0`
(`be5eb202`, 2026-12-08). The PC ran release **0.68.0** at `E:\BetterGI` from 2026-12-19 (0.67.0 before) and has
**0.69.0** on 2027-01-01; the 0.68.0 remarks below were not checked again on 0.69.0.
Paths are relative to `BetterGenshinImpact/` in the repo.

The installed 0.68.0 is **not identical to the tagged source**: it still ships and uses PP-OCRv4 and has no
`resinUsage` setting, while the tag has only PP-OCRv6 and does have it. Where they differ, trust the PC's log and
`config.json`. See [What 0.68.0 changed](#what-0680-changed).

BetterGI is a C#/WPF app (.NET 10) that plays Genshin **only from screenshots and simulated input**.
It never reads game memory or touches game files. It needs admin rights because the game runs as admin.
It supports 16:9 only, 1920×1080 windowed is best, and HDR or screen filters break recognition.

```
 game window ──capture──► frame (normalised to 1080p) ──► recognition (templates / colour / OCR / YOLO / SIFT)
      ▲                                                              │
      └──────── SendInput / PostMessage ◄── trigger or task logic ◄──┘
```

## 1. Capture and the game window

- `GameTask/Runtime/GameRuntimeService.cs` builds a `GameRuntime`: window + capture + input backend + `SystemInfo`.
- The window is found by **process name** (YuanShen / GenshinImpact / cloud game). If it's missing and
  "linked start" is on, BetterGI launches the game (`SystemControl.StartFromLocalAsync`).
- Capture back ends (`Fischless.GameCapture`):
  - **BitBlt** (pull, GDI). The client rect is re-checked every second.
  - **Windows Graphics Capture** (push, ~62 fps, optional HDR→SDR shader).
  - **WGC v2** (GPU-packed).
  - **DWM shared surface**.
- **Resolution.** `SystemInfo.ScaleTo1080PRatio = min(W/1920, H/1080)`. Frames larger than 1080p are
  shrunk to 1080p, and smaller ones keep their size while the template images are scaled down instead.
  Every coordinate is written against 1920×1080.

## 2. Input

- `Core/Input/InputHub.cs` provides two channels over a swappable backend (Win32 / WebView / gamepad):
  - **Foreground**: `SendInput`. Needs the game in front.
  - **Background**: `PostMessage` with `WM_KEYDOWN` / `WM_LBUTTONDOWN` straight to the window. Works
    behind other windows for some features.
- **Focus guard** (`GameTask/Common/GameRuntimeExtensions.cs`). Every `runtime.Delay()` checks the
  foreground process. If it isn't Genshin, BetterGI either pauses ("当前获取焦点的窗口为…不是原神，暂停")
  or keeps re-activating the game (`RestoreFocusOnLostEnabled`).
- `InputHub.ReleaseAll()` runs at the start and end of every task, so a key can never stay held down.

## 3. Real-time triggers (things that run all the time)

`GameTask/TaskTriggerDispatcher.cs` runs a timer every **50 ms** (`AllConfig.TriggerInterval`). On each tick:

1. If the previous tick is still running, skip this one (never queue).
2. Capture a frame, then work out which UI is on screen (main world, dialogue, map…).
3. Call each enabled `ITaskTrigger.OnCapture(frame)` **in priority order**: GameLoading 999, AutoPick 30,
   AutoEat 25, QuickTeleport 21, AutoSkip 20, AutoFish 15 (exclusive while fishing), SkillCd 10, MapMask 1.

While an independent task runs, the triggers are suspended. A task can take a **lease** on one
(for example AutoPick during a gathering route) that ends when the task ends.

## 4. Independent tasks (things that take over the game)

- Contract: `ISoloTask.RunAsync(param, CancellationToken)` returns a `SoloTaskResult`
  (Success / Failed / Skipped / Unverified + reason). Tasks register through an attribute (`[SoloTaskInfo]`).
- `GameTask/TaskRunner.cs` sets up each run:
  - One task at a time (a semaphore; a second start is rejected).
  - A cancellation token wired to the stop button and hotkey.
  - Starts capture, waits for the game to be ready, suspends triggers, releases all keys, runs, cleans up.
- Waits throw on cancel, so **stop is immediate** wherever the task is.
- **Recovery**: `Common/Job/ReturnMainUiTask.cs` presses Esc up to 8 times, clicking the exit door if
  it's visible, until the main HUD is recognised. Almost every task starts and ends with it.
- **Retry**: `Common/NewRetry.cs` has `WaitForElementAppear/Disappear` and `Do(retries)`. It waits for
  the screen to show something rather than sleeping a fixed time.
- Example, *claim mail*: return to main UI → open the Paimon menu → find the mail icon → click
  "Claim All" → Esc → return to main UI → result `Unverified`, because delivery can't be proven.

## 5. Recognition

- **`RecognitionObject`** (`Core/Recognition/RecognitionObject.cs`) is one declarative request: template
  match (OpenCV, threshold 0.8, optional mask), colour range, OCR (with regex / contains matching),
  or YOLO detection. It also carries a region of interest.
- Templates are 1080p PNGs under `GameTask/<Task>/Assets/1920x1080/`. ROIs live in
  `Assets/Recognition.json` as expressions over `cw`, `ch` and scale `s`.
- **OCR**: PaddleOCR PP-OCRv6 through ONNX Runtime (CPU / DirectML / OpenVINO / CUDA), with ncnn as an
  alternative backend. The PC's 0.68.0 log shows PP-OCRv4 on the CPU instead.
- **YOLO / classifiers** (`Core/Recognition/ONNX/BgiOnnxModel.cs`): world objects (pickup / enemies),
  fish, ore, domain tree, party portraits, skill-ready (E) and burst-ready (Q) classifiers, item icons.

## 6. Map localisation and routes

- The position on the minimap comes from **template matching** by default
  (`pathingConditionConfig.mapMatchingMethod` = `TemplateMatch`, also the PC's setting). The alternative is
  **SIFT feature matching** against precomputed Teyvat keypoints, split into blocks so that only those around the
  previous position are searched. If the match fails or jumps more than 150 units, it falls back to a global search.
- The camera heading is estimated from the minimap view cone. The mouse turns the camera until it
  points at the next waypoint.
- `GameTask/AutoPathing/PathExecutor.cs` follows JSON routes (waypoint `x, y, type, moveMode, action`).
  It holds W, re-localises every frame, uses `TrapEscaper` when stuck, and runs actions at waypoints
  (fight, pick up, mine, collect…). Teleport works by opening the big map, dragging it, and clicking
  the nearest anchor.

## 7. Auto-fight

- Strategy text files (`User/AutoFight/*.txt`): one line per character, e.g. `钟离 s(0.2), e(hold), wait(0.2)`.
  The script whose names best match the recognised team is chosen.
- The team is read from the side portraits (classifier, falling back to OCR). The active character is
  the white index box. Skill cooldowns are tracked from OCR plus the E/Q classifiers.
- **Fight over?** If no enemy health bars are visible, press L (party screen). If that screen opens,
  combat has ended.

## 8. One-dragon, scheduling, scripting

- One-dragon (`GameTask/OneDragon/OneDragonTask.cs`) runs the config's task list in order. Each step
  is wrapped so one failure doesn't stop the chain. The run ends with a completion action (close game /
  app / shut down). Game login is handled by the `GameLoading` trigger: it clicks through the start
  screen, the age popup and the Welkin Moon screen.
- Command line: `BetterGI.exe startOneDragon [config]`, `--startGroups <names>`, `--pulonia-run <planId>`.
  If BetterGI is already running, only `--pulonia-run` gets acted on. `startOneDragon` just brings the
  window up, which is why the daily scheduler restarts BetterGI.
- **Pulonia** (new): task plans are trees with cron triggers that run only while BetterGI is open.
  They also add retry/timeout policy, multi-account UID checks and route cooldowns. They are meant to
  replace config groups and the old one-dragon.
- **JS scripts** (ClearScript V8) can call keys/mouse, `captureGameRegion`, `RecognitionObject`,
  pathing, YOLO, notifications, and the `dispatcher.Run*` tasks. Shared scripts come from the
  `bettergi-scripts-list` repo.
- An optional local HTTP/WebSocket/MCP service on `127.0.0.1:30648` (off by default) offers health,
  version and a live log stream.

## What 0.68.0 changed

From the [release notes](https://github.com/babalae/better-genshin-impact/releases/tag/0.68.0), only what matters here:

- **Game start**: a new window sets the display mode, resolution and monitor, and puts the game's own display settings
  back after launch. With the HDR option on, Windows Auto HDR is switched off while a game started by BetterGI runs.
- **BitBlt** (the PC's capture mode): on Windows 11 the compatibility option now only turns off windowed
  optimisation for Genshin. If the game was already running, BetterGI asks for a restart.
- **Auto Domain**: with reward recognition on, notifications list the rewards. It is off on the PC.
- **Teleport**: big-map dragging avoids the layer buttons, and there are new Snezhnaya waypoints.
- **One-dragon**: clearing stuck keys at the start no longer opens the task list's right-click menu.

In the source, the JSON strategy engine, Sandrone's handler, the one-dragon runner and the command line are the same
as in 0.67.0, so the strategy and the scheduler needed no change. The first daily run on 0.68.0 (2026-12-20,
06:22–06:31, game 7.3.0) finished all its tasks, including 4 Domain rounds, with no warnings or errors.

## What was borrowed for w3bot (`../1-War3`)

| BetterGI idea | w3bot change (2026-11-30) |
|---|---|
| Focus check before every input, pause if the game isn't in front | `Bot.ensure_focus()` gates every key and click; `paused: focus` state; `steal_focus` option |
| `InputHub.ReleaseAll()` at task start and end | `winio.release_all()`; `try/finally` around every press |
| Waits throw on cancel | `Stopped` raised at the next key or click after `bot stop` (stop now takes under 1 s) |
| One task at a time (`TaskSemaphore`) | w3bot refuses to start while Genshin runs; the BetterGI scheduler waits for w3bot |
| `WaitForElementAppear` + retry instead of fixed sleeps | `menu.py` presses S/G and waits until OCR sees the next screen |

Not done yet, but worth considering: a priority-ordered trigger table instead of the hand-ordered
`step()`; declarative recognition objects (ROI + method + threshold in one place); a
"return to normal game view" recovery routine like `ReturnMainUiTask` (Esc / F10 menus, chat box);
and an on-screen overlay that shows what the bot sees.

## Domain strategy: Zhongli, Yae Miko, Raiden, Sandrone

`strategies/钟离八重雷神桑多涅.json` is a **JSON** strategy, installed as `E:\BetterGI\User\AutoFight\钟离八重雷神桑多涅.json`
and selected in `config.json` → `autoFightConfig.strategyName` (backup: `config.json.bak-20261130-strategy`).
It uses JSON rather than txt because only JSON strategies have conditions. A txt script just replays its lines
in order, so it can't say "until the shield runs out". In 0.68.0, as in 0.67.0, Domain runs accept JSON strategies by name,
but "根据队伍自动选择" (auto-select by team) only searches txt files, so the strategy has to be named explicitly.

How BetterGI runs it (`AutoFightJsonTask`): on every pass it tries the rules in `index` order. It switches to
the rule's character and runs the **first** rule whose condition holds, then starts again from rule 1.
`since(rule)` is the number of seconds since that rule last *finished*. It starts at infinity and resets every fight.

| # | rule | character | command | condition (meaning) |
|---|---|---|---|---|
| 1 | 钟离护盾 shield | 钟离 | `e(hold)` + check it went on cooldown | `since(钟离护盾) > 17.5`: at the start of the fight, then just before the 20 s Jade Shield runs out (the switch, the hold and the cooldown check take ~2.2 s) |
| 2 | 八重三樱 totems | 八重神子 | `e` ×3 | `since(八重三樱) > since(钟离护盾)`: not yet placed since the last shield |
| 3 | 雷电战技 Raiden E | 雷电将军 | `e` | `since(雷电战技) > since(八重三樱)`: once per cycle, after the totems (her 25 s E would run out during the next ~20 s cycle, so every cycle needs it) |
| 4 | 桑多涅刷新 refresh | 桑多涅 | `e` | `since(桑多涅重击) < since(桑多涅刷新)`: a full charged attack has finished since the last refresh |
| 5 | 桑多涅重击 charge | 桑多涅 | `charge(8)` | `since(钟离护盾) < 9.5`: enough shield left for a full charge |
| 6 | 桑多涅续击 top-up | 桑多涅 | `charge(1)` | `since(钟离护盾) < 16.5`: keep attacking without running past the shield refresh |
| 7 | 等待护盾 wait | 桑多涅 | `wait(0.1)` | always: the last second before the refresh |

When the mechanic triggers is not guessed. BetterGI's own Sandrone handler (`AvatarSpecialActions.cs`,
same in 0.67.0 and 0.68.0) holds attack, aims at the nearest health bar, and ends the charge early when Fagio goes into
Power Overdrive (红温, "red-hot": 3 detections in a row, checked from 3 s on). Rule 4 then fires E, which
repairs Fagio and drains Decoding Power, and the next charge starts. This is the guides' `C E` loop.

`strategies/check_strategy.py` re-implements BetterGI's validation (names, condition grammar, `since()`
targets, command names) and simulates the rule loop with estimated durations:

```
python3 check_strategy.py 钟离八重雷神桑多涅.json 45
```

The simulator's durations are the ones measured in the real run below. It puts a shield every 20.0 s, then
totems, Raiden E, and two Charge→E cycles plus top-ups in each window. Values to tune: `17.5` (shield timing)
and `charge(8)` / `9.5` (longest charge window).

**Real Domain test, 2026-11-30 19:50–19:57** (荒废砌造坞, team 桑多涅/钟离/八重神子/雷电将军): 6 rounds, all cleared,
no errors. BetterGI loaded the JSON strategy in every round and followed the rotation exactly: shield → 3 totems →
Raiden E → Sandrone charge until red-hot (~4.2 s every time) → E → charge → E → top-ups → shield. Fights took 17–40 s.
Measured: the shield action takes 2.2 s, so the first version (refresh at 18.5) left a ~0.7 s gap per cycle
(20.7 s between shields). It is now 17.5. When no enemy was in sight, Sandrone's charge ended after 1.5 s
("未找到目标" / no target found) and the next E was spent anyway. That's harmless, but rule 4 can't tell this
early exit apart from red-hot.

Caution for tests: one-dragon starts a Domain with round count 0 (= 9999) and the global
`autoDomainConfig.resinUsage`, which defaults to *Exhaust*. A hand-written `resinUsage` entry was not picked up
(BetterGI rewrote config.json without it), so the test used all resin: 5 Condensed + 20 Original. Also,
`startOneDragon <name>` changes `selectedOneDragonFlowConfigName`, so set it back afterwards, or the daily task
runs that config. Limit test runs in BetterGI's own Domain resin settings, and check them before starting.

Caveats: the strategy is selected globally, so every BetterGI fight uses it. A team without these characters
has no usable rules and its fights are skipped. To go back, set the strategy to "根据队伍自动选择" in BetterGI.
Since late December 2026 the daily one-dragon config spends the resin through the script `Heart46`
(see [Own scripts](#own-scripts-2026-12-24-to-2027-01-01)), which uses this strategy in the domain 荒废砌造坞.

Two more JSON strategies for the same team are in `strategies/`: `纯水精灵桑多涅优先` (Oceanid: shield every
17.5 s, Sandrone's charge first) and `培养首领护盾` (the bosses that `Level90` farms: shield every 12.3 s).

## Daily scheduler on the PC

`scheduler/run-onedragon.ps1` is registered as Windows task **"BetterGI Daily OneDragon"**: daily at a
**random time between 06:00 and 08:00** (trigger at 06:00 with a 2 h `RandomDelay`, so Windows picks a new
time each day), elevated, in the logged-in session, catches up if the PC was off, 5 h limit. To change the window:

```powershell
Set-ScheduledTask -TaskName 'BetterGI Daily OneDragon' -Trigger (New-ScheduledTaskTrigger -Daily -At '06:00' -RandomDelay (New-TimeSpan -Hours 2))
```

It:

0. waits until the desktop is unlocked (see [Locked screen](#locked-screen-and-checking-the-run-2026-12-24));
1. skips if Genshin is already open;
2. waits up to 90 min while w3bot is in a game;
3. sets the Windows system volume to 0% (`scheduler/system-volume.ps1`, Core Audio API; the old level is logged).
   If this step fails, the run goes ahead anyway;
4. restarts BetterGI with `startOneDragon`;
5. waits until the run is over (BetterGI logs "一条龙和配置组任务结束", the game opens and closes again, or BetterGI
   exits; gives up after 3 h), then restores the old volume. If you changed the volume during the run, it is left
   as you set it.

Before the run and every 10 s during it, the script also stops `LenovoAppStore.exe`. On 2026-12-11 its window took
the focus 90 s into the run; BetterGI paused for 200 s, then gave up crafting Condensed Resin. Lenovo's background
services are left alone, so the window can still open, but it is closed again within seconds.

The script contains Chinese text, so it is saved as UTF-8 **with BOM**. Without the BOM, Windows PowerShell 5.1 reads
it as GBK and the log match never succeeds.

It logs to `%USERPROFILE%\BetterGI-Schedule\schedule.log`. A test on 2026-11-30 ran 19:11:54 → 19:15:30:
4/4 tasks, no errors, game closed afterwards.

### Locked screen and checking the run (2026-12-24)

BetterGI needs the real desktop: with the session locked or disconnected, capture and input fail. The script asks
Windows for the session state (`WTSQuerySessionInformation`, `WTSSessionInfoEx`) and:

- before starting, waits until the session is active and unlocked, checking every 10 s. A run that is still
  waiting at 04:00 the next morning is dropped (exit code 2), so it never overlaps the next day's run;
- after the wait, checks again that Genshin is not open, and never closes a game that may be in use;
- during the run, notes when the screen gets locked. A run that a lock interrupted is started once more after the
  unlock.

A run now counts as done only if the new part of BetterGI's log has "一条龙和配置组任务结束" **and**
"今日奖励已领取" (daily reward claimed) and no error lines. Then `schedule.log` gets `Run over: one-dragon finished.`
Otherwise it gets `Run over: unconfirmed or failed (<how it ended>); reward=<bool>; locked=<bool>.` and the task
exits with code 1. One error is ignored: the fight that is cancelled when a domain challenge is won.

### Game updates (2026-12-16)

On a version day the server refuses the old client: the game shows a notice at login, BetterGI confirms it
(it logs it as the age-rating notice) and the game quits. Both runs on 2026-12-16 (7.2.0, server on 7.3.0) ended
after 30 s with "Run over: game closed".

So before BetterGI starts, the daily script dot-sources `scheduler/update-game.ps1` and calls
`Update-GenshinIfNeeded`:

1. compares `game_version` in `Genshin Impact Game\config.ini` with the `hk4e_cn` main tag from the launcher's
   own API (`hyp-api.mihoyo.com/hyp/hyp-connect/api/getGameBranches?launcher_id=jGHBHlcOq1`). The older
   `getGamePackages` endpoint still answers but reports 5.5.0, so it is not used;
2. if older: opens the miHoYo Launcher (`D:\Program Files\miHoYo Launcher\launcher.exe`) and clicks
   **更新游戏 (Update game)** at a fixed position relative to the window (83%, 88%);
3. checks the click worked by the button's colour: yellow = Update / Start game, dark = Pause (downloading).
   If it is already dark, a download is running and it does not click, which would pause it;
4. every minute hovers the button and reads the progress panel with Windows OCR (the zh-Hans recognizer for the
   stage, the en-GB one for the percent and time left, because the Chinese one garbles digits), and writes
   `stage|percent|seconds left|time` to `%USERPROFILE%\BetterGI-Schedule\update-progress.txt` for the widget;
5. when `config.ini` reports the new version, closes the launcher. Gives up after 150 min.

The process write counters are useless for "is it downloading": at 13 MB/s download, the HYP processes
reported about 2 MB/s of writes.

The same script, run on its own, is the task **"BetterGI Game Update"** (no trigger), which the desktop widget's
**Update** button starts. It does nothing while Genshin or the daily run is running. Like the daily script it has
Chinese text, so it is saved as UTF-8 with BOM.

## Primogem reader (2026-12-12)

`scripts/Primogems/` is a BetterGI JS script: it presses F3 (Wish screen), OCRs the top-right strip
(`[primogem] 7768 [+]  [fate] 17`), logs `PRIMOGEMS=<n>` and
`INTERTWINED_FATE=<n>`, and presses Esc. Read-only, about 6 s.

Version 1.1.0 (2026-12-25) no longer takes "the first number" and "the second number" from the strip. Each
count is read from its own slot, by x position. The Fate count is accepted only if the Intertwined Fate icon is
found next to it (template match at nine sizes), so another banner's currency is not logged as Intertwined Fate.
A single digit, which OCR often misses, is matched against built-in 10×10 digit patterns. A value is logged once
more than half of up to five frames agree on it.

- Installed as `E:\BetterGI\User\JsScript\Primogems\` plus the script group `User\ScriptGroup\Primogems.json`
  (source: `scripts/Primogems.group.json`).
- Appended as the last task of the one-dragon config 默认配置 (any task name that is not built in is run as
  the script group of that name). Edit that file only while BetterGI is closed; backup of the old file:
  `User\OneDragon-默认配置.bak-20261212-primogems.json`.
- Test on its own: `BetterGI.exe --startGroups Primogems` (started from the desktop session, e.g. a one-off
  scheduled task). The game stays open afterwards.
- The Genshin card of [MacBook Desktop Widget](https://github.com/nbb2026/MacBook-Desktop-Widget) reads the newest
  counts from the last 10 daily logs.

## Own scripts (2026-12-24 to 2027-01-01)

Seven more JS scripts are in `scripts/`, described in [`scripts/README.md`](scripts/README.md):

- **Heart46** spends the daily resin: the Oceanid until the bag holds 46 Cleansing Hearts, then the domain.
- **Level90** raises the characters below level 90, and gathers specialities and farms bosses for what is missing.
- **OceanidOnce**, **RecoverParty**, **RosterCheck**, **Starconch168** and **TartagliaBag** are the smaller
  helpers and read-only checks around them.

The one-dragon config 默认配置 now runs: 领取尘歌壶奖励, 领取邮件, Heart46, 合成树脂, 领取每日奖励, Level90, Primogems.

What they have in common:

- **Counts are confirmed before they are used.** A stock, a resin value or a level is read several times and
  checked against the last known value. If it cannot be confirmed, the script does not act on it.
- **Nothing is refilled.** Boss runs are started one at a time with both refill switches off, and the script
  checks the parameters before starting. The resin is read from the map before and after.
- **The script watches the fight itself.** BetterGI's boss task runs with a cancellation token; the script
  cancels it when the character falls into water, leaves the arena or the boss bar disappears, and then does the
  swimming, the walk back or the reward pickup itself.
- **A failure stops input.** `Heart46` logs `HEART46_BLOCKED` and waits without pressing anything, because a
  thrown JS error would only make one-dragon go on to the next task.

The pathing routes and image templates the scripts load are other people's work and are not in this repo;
the README lists them.
