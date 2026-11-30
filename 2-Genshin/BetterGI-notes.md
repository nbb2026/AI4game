# How BetterGI works

Notes from reading [babalae/better-genshin-impact](https://github.com/babalae/better-genshin-impact)
at commit `f58a1c3` (2026-11-30, branch `refactor/20260930`). The PC runs release **0.67.0** at `E:\BetterGI`.
Paths are relative to `BetterGenshinImpact/` in the repo.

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
  alternative backend.
- **YOLO / classifiers** (`Core/Recognition/ONNX/BgiOnnxModel.cs`): world objects (pickup / enemies),
  fish, ore, domain tree, party portraits, skill-ready (E) and burst-ready (Q) classifiers, item icons.

## 6. Map localisation and routes

- The position on the minimap comes from **SIFT feature matching** against precomputed Teyvat
  keypoints. These are split into blocks, and only the blocks around the previous position are searched.
  If the match fails or jumps more than 150 units, it falls back to a global search.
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

## Daily scheduler on the PC

`scheduler/run-onedragon.ps1` is registered as Windows task **"BetterGI Daily OneDragon"**: daily 08:00,
elevated, in the logged-in session, catches up if the PC was off, 2 h limit. It:

1. skips if Genshin is already open;
2. waits up to 90 min while w3bot is in a game;
3. restarts BetterGI with `startOneDragon`.

It logs to `%USERPROFILE%\BetterGI-Schedule\schedule.log`. A test on 2026-11-30 ran 19:11:54 → 19:15:30:
4/4 tasks, no errors, game closed afterwards.
