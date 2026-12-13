# Image-recognition + scripted-logic game assistants

Notes from reading the source of six large open-source "assistant" bots (plus StarRailCopilot, which
shares AzurLaneAutoScript's architecture). All of them work the way our bots do: they look at the
screen, recognise UI with classic CV (template matching, colour checks, OCR, a few small ONNX models)
and drive the game with simulated input, following hand-written logic. None of them reads game memory.

The goal is to find techniques that w3bot (`../1-Game/1-War3`, Python, mss + Windows OCR + colour masks +
SendInput) and our BetterGI setup for Genshin (`../1-Game/1-Genshin/BetterGI-notes.md`) can reuse. Every
repo was shallow-cloned on 2026-11-30 and only read; nothing was built or run, so statements about
behaviour come from code and docs, not from tests. Paths below are `repo/path` relative to the repo
root.

| Repo | Game | Language / stack | Stars, last push (GitHub API) | License |
|---|---|---|---|---|
| [MaaAssistantArknights/MaaAssistantArknights](https://github.com/MaaAssistantArknights/MaaAssistantArknights) (MAA) | Arknights (Android, emulator or PC) | C++ core (OpenCV, FastDeploy PP-OCR, ONNX Runtime), C# WPF GUI, C API + many bindings | 24858, 2026-11-29 | AGPL-3.0 |
| [babalae/better-genshin-impact](https://github.com/babalae/better-genshin-impact) (BetterGI) | Genshin Impact (PC) | C# / .NET WPF, OpenCvSharp, ONNX Runtime / ncnn, ClearScript V8 for JS scripts | 18438, 2026-11-30 | GPL-3.0 |
| [moesnow/March7thAssistant](https://github.com/moesnow/March7thAssistant) (M7A) | Honkai: Star Rail (PC, cloud, Android) | Python, OpenCV, RapidOCR (ONNX Runtime / OpenVINO / DirectML), PySide GUI | 13096, 2026-11-29 | GPL-3.0 |
| [LmeSzinc/AzurLaneAutoScript](https://github.com/LmeSzinc/AzurLaneAutoScript) (ALAS) | Azur Lane (Android) | Python, OpenCV, cnocr models, many ADB capture/touch back-ends, pywebio + Electron GUI | 9847, 2026-11-30 | GPL-3.0 |
| [LmeSzinc/StarRailCopilot](https://github.com/LmeSzinc/StarRailCopilot) (SRC) | Honkai: Star Rail (Android) | Same framework as ALAS, PaddleOCR via `pponnxcr` | 4215, 2026-11-20 | GPL-3.0 |
| [ok-oldking/ok-wuthering-waves](https://github.com/ok-oldking/ok-wuthering-waves) (ok-ww) | Wuthering Waves (PC, cloud) | Python on the `ok-script` framework, onnxocr PP-OCRv6 + OpenVINO, YOLOv8 ONNX | 8742, 2026-11-28 | AGPL-3.0 |
| [OneDragon-Anything/StarRailOneDragon](https://github.com/OneDragon-Anything/StarRailOneDragon) (SR-OD) | Honkai: Star Rail (PC) | Python, shared `one_dragon` framework (also used by ZZZ-OD), ONNX PaddleOCR, YOLOv8 ONNX, PySide GUI | 1546, 2026-11-29 | GPL-3.0 |

Short version: these projects converge on the same small set of ideas. A fixed reference resolution
(1280×720 or 1920×1080) with every coordinate scaled from it; small ROIs; cheap checks first (mean
colour of a box, then template matching, then OCR, then a model); a declarative description of screens
and the clicks between them, with a path finder; every loop bounded by retry counts and timeouts;
stuck and click-loop detectors that throw typed exceptions, which a top-level runner maps to a recovery
(restart the game, go back to the main screen, notify a human). The differences are in how the
logic is written: MAA uses JSON pipelines, BetterGI and SR-OD use state machines and operation graphs,
ALAS and ok-ww use plain Python loops with helper predicates.

---

## 1. MaaAssistantArknights (MAA)

### What it automates

Arknights dailies: stage farming with sanity potions, base ("infrastructure") shift scheduling,
recruitment with tag recognition, credit shop, rewards, the roguelike modes, and "copilot" battle
scripts that deploy operators on given map tiles. It is the ancestor of MaaFramework (see
`02-automation-frameworks.md` §1), and the core is still its own engine.

### Stack and architecture

- `src/MaaCore/` is a C++ library with a C API (`include/AsstCaller.h`: `AsstCreateEx(callback)`,
  `AsstAppendTask(handle, type, params_json)`); GUIs (`src/MaaWpfGui`, `src/MaaMacGui`, `maa-cli`) and
  bindings (`src/Python`, `src/Rust`, `src/Golang`, ...) only append tasks and listen to JSON callbacks.
- Most UI logic is data, not code: about 4000 task definitions in `resource/tasks/**/*.json`, each a
  node "recognise X, then do Y, then try these next nodes". The schema is documented in
  `docs/en-us/protocol/task-schema.md`.
- Code is used where data is not enough: `src/MaaCore/Task/**` has C++ "plugins"
  (`AbstractTaskPlugin`, `verify(msg, details)`) that subscribe to the callbacks of pipeline nodes
  (e.g. `Task/Fight/MedicineCounterTaskPlugin.cpp` hooks the sanity-potion screen), plus whole C++
  tasks for complex modes (roguelike, base scheduling).

### The pipeline engine (`src/MaaCore/Task/ProcessTask.cpp`)

The run loop is short and worth copying:

1. Take a list of candidate node names. Take **one** screenshot and test the candidates in order
   (`find_first`, using `Vision/Miscellaneous/PipelineAnalyzer`); the first one recognised wins. A
   `JustReturn` node needs no recognition and must be last, so it acts as an "else" branch.
2. If nothing matches, sleep `task_delay` and retry, up to `m_retry_times`; then go to the
   previous node's `onErrorNext`, or report `SubTaskError`.
3. On a match: count executions per node. If `exec_times >= maxTimes`, go to `exceededNext`
   instead of acting (this bounds every loop, e.g. "click Start at most N times"). Otherwise
   `preDelay` → action (`ClickSelf` clicks a random point inside the matched rect, `ClickRect`,
   `Swipe`, `Input`, `Stop`) → `reduceOtherTimes` → `postDelay` → run `sub` nodes → continue with `next`.

`reduceOtherTimes` is a neat trick: when the "use sanity potion" dialog appears, it decrements the
counter of the "Start" button, because the previous Start click did not actually start a stage
(`StartButton1` / `MedicineConfirm` in `resource/tasks/tasks.json`). Node names compose:
`B@A` inherits A with `B@` prefixed to all its `next` lists, and `#self`, `#back`, `#next` are virtual
nodes, so one generic "close popup / loading" chain can be reused inside many flows. `StartUp` in
`tasks.json` documents why it uses `maxTimes: 3` on a main-screen check: the game sometimes shows a
popup a moment after reaching the main screen, so "main screen seen 3 times in a row" counts as done.

### Recognition (`src/MaaCore/Vision/`)

- `Matcher.cpp`: `TM_CCOEFF_NORMED` on RGB, with optional masks. `maskRange` ignores template pixels
  in a grey or colour range (paint the irrelevant part black and set `[1, 255]`). Masked matching
  uses an FFT path (`MaskedCcoeffMatcher`) with a cache keyed by template + mask.
- Colour-sensitive matching (`method: RGBCount` / `HSVCount`): both template and screen window are
  binarised with `colorScales` ranges, an F1 score of co-active pixels is computed (counts via
  `TM_CCORR` on the binary images plus an integral image), and the final score is
  `ccoeff × F1`. This separates icons that have the same shape but different colour (e.g. a
  selected vs unselected tab), which plain grey matching cannot. `pureColor: true` uses the colour
  score alone.
- `nmsDistance` deduplicates multi-match hits (`MultiMatcher`). `roi` (in 1280×720 coordinates)
  is encouraged on every node; `cache: true` re-checks only where the target was first found.
- Logging is tuned for threshold tuning: scores are traced only when `max_val > 0.5 && max_val >
  threshold - 0.2`, and debug builds save cropped hits with the score drawn on them.
- OCR: PP-OCR (det + rec ONNX) through FastDeploy (`Config/Miscellaneous/OcrPack.cpp`), with a
  detection-free mode (`withoutDet`, binarise with `binThreshold`, then recognise one line) for fixed
  text boxes. `ocrReplace` maps known misreads to the right text with regexes (`["千员", "干员"]`),
  `fullMatch` vs substring match.
- Small ONNX models where CV is too brittle (`resource/onnx/`): `operators_det.onnx` (operators on the
  battlefield), `deploy_direction_cls.onnx`, `skill_ready_cls.onnx` (is a skill ready).
- Battlefield geometry is **computed, not detected**: `3rdparty/include/Arknights-Tile-Pos/TileCalc2.hpp`
  plus per-level map JSONs in `resource/Arknights-Tile-Pos/` project tile coordinates to screen pixels
  using the game's camera parameters, so copilot scripts say "deploy at tile (5, 3)".

### Capture and input (`src/MaaCore/Controller/`)

- ADB: at connect time it **benchmarks every screencap method** (`RawByNc`, `RawWithGzip`, `Encode`,
  emulator-specific `MumuExtras` / `LDExtras` / `ModAvdExtras`) and keeps the fastest
  (`AdbController.cpp` ~line 748). Touch through minitouch / MaaTouch / adb input.
- Win32 (`Win32Controller.cpp`, via MaaFramework's Win32 control unit): capture by GDI, PrintWindow,
  FramePool (WGC), DXGI desktop duplication; input by SendMessage/PostMessage (with window or cursor
  position) or "Seize" (SendInput). Before a screenshot it **moves the cursor out of the way** (to the
  window's bottom-left corner) and waits 34 ms because the game draws its own cursor one frame late;
  it restores the cursor afterwards under `BlockInput` so the user's mouse motion cannot race it. For
  the main screen, which has a parallax effect, it parks the cursor at the window centre and waits
  300 ms.
- Resolution (`ControlScaleProxy.cpp`): only 16:9 and at least 1280×720 are accepted; all task data is
  in 1280×720 and clicks are multiplied by `height / 720`. Clicks land on a random point inside the
  target rect.

### Battle scripting (copilot)

`docs/en-us/protocol/copilot-schema.md`: a JSON list of actions (`Deploy`, `Skill`, `Retreat`,
`SkillUsage`, `MoveCamera`, ...) each gated by conditions that are read from the screen: `kills`
(wait until the kill counter reaches N), `cost_changes` (DP gained), `cooling` (operators on
cooldown), plus `pre_delay` / `post_delay` / timeout. This is a build order expressed as data, with
triggers taken from the HUD.

### What's clever

Data-driven nodes with execution counters and `exceededNext` make every flow terminate; plugins let
code observe the data flow without replacing it; capture-method benchmarking; cursor management for
games with a self-drawn cursor; computing positions from known geometry instead of detecting them.

---

## 2. BetterGI (babalae/better-genshin-impact)

### What it automates

Genshin Impact on PC: real-time helpers (auto pick-up, auto dialogue skip, auto fishing, quick
teleport), combat (`GameTask/AutoFight`), domains and ley lines, map path following for material
farming (`GameTask/AutoPathing`), the card game, music game, crafting, and "one-dragon" daily runs
(`GameTask/OneDragon`, and the newer task-plan system `Pulonia/`). Users extend it with JavaScript
scripts and recorded keyboard/mouse macros pulled from script repositories (`Core/Script/`).

### Stack and architecture

- WPF + CommunityToolkit.Mvvm GUI; capture in `Fischless.GameCapture/`, input in
  `Fischless.WindowsInput/` and `BetterGenshinImpact/Core/Input/`.
- Two execution models, explained in `GameTask/ITaskTrigger.cs`: **triggers** for things that must
  look at many frames in a row, and **tasks** ("SoloTask", "Job") for flows that wait and sleep.
  - `GameTask/TaskTriggerDispatcher.cs` runs a timer `Tick` (`Start(runtime, interval = 50)`, i.e. every 50 ms by default). Each tick
    captures one frame, wraps it in `CaptureContent` (with a frame index), and calls `OnCapture` on
    each enabled trigger in priority order. A trigger can be **exclusive** (only it runs) and can
    declare `IsBackgroundRunning` (runs while Genshin is not focused). Triggers are enabled by user
    config when idle, or explicitly by a running task/script via `AddTrigger`. Pause (hotkey, fights,
    teleports) skips all `OnCapture` calls but keeps trigger state.
  - Tasks run on their own thread and call `CaptureToRectArea()` when they need a frame.
- `GameTask/Common/GameRuntimeExtensions.cs`: every `Delay` first checks the pause hotkey and that the
  game window has focus, and **restores focus** before continuing; if the game exits or the runtime
  is unbound, it stops with a normal-end exception instead of sending input to a stale window.

### Capture (`Fischless.GameCapture/`)

`CaptureModes.cs` lists BitBlt, DwmGetDxSharedSurface, Windows Graphics Capture (WGC), WGC HDR and
WGC V2. Details worth knowing:

- `BitBlt/BitBltRegistryHelper.cs`: on Windows 11 BitBlt of the game window returns nothing unless the
  DirectX "window optimisations" are off; it writes `SwapEffectUpgradeEnable=0` to
  `HKCU\Software\Microsoft\DirectX\UserGpuPreferences\DirectXUserGlobalSettings`, which only takes
  effect if set before the game starts.
- `Graphics/GraphicsCaptureV2.cs`: WGC frame pool of 2, the FrameArrived callback drains the pool and
  keeps only the newest frame; frames from before a resize are dropped by a generation counter;
  optional `MinUpdateInterval` to throttle DWM. Comments credit FFmpeg's and Sunshine's WGC code.

### Recognition

- `Core/Recognition/RecognitionObject.cs`: one object describes a template match / OCR / colour check:
  ROI, threshold (0.8 default), grey or 3-channel, **mask colour** (template background painted pure
  green `(0,255,0)` is ignored), binary matching, max match count, and `DrawOnWindow` to draw the hit on
  a transparent overlay window.
- `GameTask/*/Assets/Recognition.json` (loader `Core/Recognition/RecognitionObjectJsonLoader.cs`):
  assets are declared with ROI **expressions** over the capture size, e.g.
  `"roi": "rect(cw * 685 / 1920, ch * 595 / 1080, cw * 549 / 1920, ch * 64 / 1080)"`.
- Resolution: `GameTask/Model/SystemInfo.cs` defines `AssetScale` (assets are cut at 1080p; frames
  larger than 1080p are scaled down to 1080p, smaller ones scale assets down). `GameTask/Model/Area/Region.cs`
  is a tree of regions: a crop knows how to convert its coordinates to its parent's, so
  `region.Derive(x, y).Click()` clicks the right screen pixel at any resolution.
- OCR: PP-OCRv6 det/rec ONNX (`Core/Recognition/OCR/PpOcrV6Service.cs`), with an ncnn back-end
  (`Core/Recognition/Ncnn/`) and an inference-device benchmark (`ONNX/InferenceBenchmarkCoordinator.cs`).
- YOLO / classifiers (`Core/Recognition/ONNX/BgiOnnxModel.cs`): fish, trees, world objects, mining,
  avatar side icons, Q/E-skill-ready classifiers, item and avatar grid icons, plus a Silero VAD model
  used to wait for dialogue voice lines before choosing an option (`GameTask/AutoSkip`).
- A Playwright-like API (`Core/BgiVision/BvPage.cs`, `BvLocator.cs`): `page.GetByText("前往").Click()`,
  `WaitFor(timeout)`, `ClickUntilDisappears()`, `WithRoi(...)`, `WithRetryAction(...)`. This hides the
  screenshot/retry loop behind locators.

### Map localisation (`GameTask/Common/Map/`)

- Older path: SIFT keypoints and descriptors of the whole Teyvat map are precomputed and saved
  (`Maps/Base/SceneBaseMap.cs`, `ExtractAndSaveFeature`), split into blocks; the minimap is
  KNN-matched against the block around the previous position (`KnnMatchLocal`), with a global
  fallback.
- Newer path (`Maps/Base/SceneBaseMapByTemplateMatch.cs`): the minimap is first rotated to north-up
  using the camera angle (`MiniMap/MiniMapPreprocessor.cs`), masked, then matched against several map
  layers: **rough match locally** around the last good position, widen to other layers if confidence is
  low, then an **exact match**; global search only when there is no previous position. Results carry a
  normalised confidence and are rejected below per-rank thresholds (`MatchResult.IsSuccess`).
- Camera heading from the minimap view cone (`MiniMap/CameraOrientationCalculator.cs`): the minimap is
  remapped to polar coordinates (radius 19–78 px, 360 angle bins), hue histograms inside and outside
  the cone are compared per angle, and the peak gives the heading.

### Path following and stuck handling (`GameTask/AutoPathing/PathExecutor.cs`)

The `MoveTo` loop (~lines 830–1000) is a good template for any "walk to a point" controller:

- Hold W; every frame read the position, compute distance and target heading, rotate the camera
  toward it (`CameraRotateTask.RotateToApproach`).
- Arrived when distance < 4 map units; give up after 240 s with `RetryException`.
- Distance > 500 means a misread (or a pause): count it, every 10th time call `ResolveAnomalies`
  and reset the tracker to the last plausible position, give up after 50.
- **Stuck**: once a second record the position; if the last 8 samples moved < 3 units in total,
  call `TrapEscaper` (rotate and move); three stucks on one route → retry the whole route.
- If the heading error stays > 5° for 2 s while walking, release W, turn on the spot, press W again.
- Exceptions encode the recovery: `RetryException` (count a retry), `RetryNoCountException`
  (free retry, e.g. after a user pause), `HandledException` (abandon this path),
  `NormalEndException` (stop quietly) in `GameTask/Common/Exceptions/`; `GameTask/Common/NewRetry.cs`
  wraps actions in retry loops.

### UI state machine (`GameTask/Common/StateMachine/`)

`StateMachineBase<TState, TContext>` with a README that explains the design: an enum of UI states,
`[StateDetector(state, Order)]` methods (`bool Detect(ImageRegion)`), `[StateHandler(state,
RetryTimes|RetryTimeout)]` methods returning `Success`, `SuccessTo(states)`, `Wait` or `Retry`, and one
place that registers the transition graph. Each round takes one screenshot; if the current state has
registered neighbours only those detectors run, otherwise all of them (cheap template checks first,
OCR last). After `Success` the machine waits for a neighbour state to appear; if the source state stays
visible too long, it retries the handler. This is **closed-loop confirmation** built into the framework.

### Combat scripts and input

- Combat strategies are text files (`User/AutoFight/*.txt`): one line per character, e.g.
  `钟离 s(0.2), e(hold), wait(0.2), w(0.2)`, parsed by `GameTask/AutoFight/Script/CombatScriptParser.cs`,
  with conditions and an E-cooldown tracker (`ESkillCdTracker.cs`).
- Input: `Core/Input/InputHub.cs` is the only entry point; it exposes `Foreground` (SendInput) and
  `Background` (PostMessage, `Core/Simulator/PostMessageSimulator.cs`) channels, plus gamepad and a
  "WebSdk" back-end for cloud Genshin. Walking in `PathExecutor` uses the **foreground** channel, so
  path following needs the game focused. `AGENTS.md` states the timing rule the project follows:
  wait 30–60 ms after an input before trusting the next screenshot, and space inputs so a 30 fps game
  does not drop them.

### What's clever

Trigger dispatcher vs task split; the focus/pause check inside every delay; local-then-global
localisation with explicit confidence; heading from the minimap cone; the state machine with
neighbour-only detection and "source still visible → retry"; ROI expressions in JSON; a region tree
that makes clicks resolution-independent.

---

## 3. March7thAssistant (M7A)

### What it automates

Honkai: Star Rail dailies and weeklies: stamina ("trailblaze power") spending, daily training,
assignments, mail, Forgotten Hall / Pure Fiction / Apocalyptic Shadow, Simulated Universe and
Divergent Universe, Currency Wars; it can also run the game in a cloud browser or on Android
(`module/game/adb.py`, `module/game/cloud.py`). Simulated Universe and map farming are delegated to
two other projects vendored as submodules (`3rdparty/Auto_Simulated_Universe`, `3rdparty/Fhoe-Rail`).

### Stack and architecture

- `main.py` dispatches actions (`routine`, `daily`, `power`, `universe`, ...) to task modules in
  `tasks/` (`tasks/daily/daily.py`, `tasks/power/power.py`, `tasks/weekly/...`).
- `module/automation/automation.py` (singleton `auto`) is the toolbox: `take_screenshot(crop)`,
  `find_element(target, "image"|"text"|"hsv"|"yolo", threshold)`, `click_element(...)`.
- `module/screen/screen.py` + `assets/config/screens.json` (58 screens) is the navigator.
- Timekeeping for dailies: `utils/date.py` (`is_next_x_am(timestamp, hour=4)`,
  `is_next_mon_x_am`, ...) against timestamps saved in the config (`cfg.save_timestamp(...)`), with a
  configurable `refresh_hour`.
- `AGENTS.md` is a code-review checklist for **unattended reliability**: one task failing must not
  stop independent tasks, every retry needs a count, a timeout and an exit, and failure must not be
  recorded as success.

### Capture, input, recognition

- Capture (`module/automation/screenshot.py`): **mss** of the window rect (same as w3bot), or
  `PrintWindow(hwnd, ..., 3)` for background capture. Crops are fractions of the window
  (`crop=(x, y, w, h)` in 0..1). Windows wider than 1920 are resized to 1920 and a
  `screenshot_scale_factor` is kept to map hits back to screen pixels.
- Template matching (`utils/image_utils.py: scale_and_match_template`): `TM_CCOEFF_NORMED`; if the
  score is below threshold and a `scale_range` is given, the template is retried at 0.05 steps across
  that range. Masked matching uses `TM_SQDIFF`, which the code comments admit inverts the threshold
  logic; a cautionary example of mixing score conventions.
- OCR (`module/ocr/ocr.py`): RapidOCR (PP-OCR models) on ONNX Runtime, OpenVINO or DirectML, with
  memory-pressure fallbacks and periodic `gc` because RapidOCR allocates many short-lived objects.
- **Text relative to an anchor** (`automation.py: find_min_distance_text_element`): find a source
  (text or image), then the nearest OCR box matching the target text in a given direction
  (`bottom_right`, `bottom`, ...). Good for "the number next to this icon".
- YOLO (`_yolo_preprocess` letterbox, `_yolo_postprocess`, ONNX Runtime) for a few targets.
- Background input (`module/automation/background_input.py`): window messages with a lot of care
  for a shared desktop: distinct exceptions for "window lost", "foreground changed", "mouse conflict"
  (the user moved the mouse), and waiting for the user's mouse to be idle before acting.
- `utils/pause.py: pause_guard` wraps every action method with a pause checkpoint.

### Navigation (`module/screen/screen.py`)

- `screens.json` entries: `id`, `name`, reference image (`image_path`, `image_crop`), optional
  `text_fallback`, and `actions`: for each `target_screen` a list of action strings such as
  `"auto.press_key(cfg.get_game_hotkey('hotkey_map', 'm'))"`, executed with `eval`.
- `get_current_screen`: first re-check the last known screen; otherwise take one screenshot and
  match all screen images in parallel threads (only if > 2 GB RAM is free), then OCR fallbacks;
  if nothing matches, `recover_current_screen` presses Esc, waits 2 s, and handles the known
  "disconnected / relogin" dialogs, up to 10 times.
- `find_shortest_path`: BFS over the screen graph; `change_to(target)` walks the path, and after each
  step `wait_for_screen_change` polls up to 20×0.5 s, runs optional `timeout_operations`, then
  re-plans from the current screen (`max_recursion=2`).
- `_detect_overlay_monitor_text`: when no screen is recognised it OCRs for "FPS", "GPU", "RTSS"...
  and warns the user that an overlay is covering the game. (Relevant to our toast-over-command-card
  problem.)

### What's clever

The screen graph is a JSON file that non-programmers can extend; recovery is uniform (Esc + known
dialogs); anchor-relative OCR; an explicit reliability checklist; reusing other projects for the hardest
features instead of rewriting them.

---

## 4. AzurLaneAutoScript (ALAS), and StarRailCopilot (SRC)

### What it automates

Azur Lane end to end, 24/7: campaign and event stages (with real map reading and fleet pathing),
commissions, research, dorm, Operation Siren (open world), exercises, shops. It is designed to run for
weeks, so its error handling is the most mature of the group. SRC applies the same framework to Star
Rail on Android.

### Stack and architecture

- `alas.py` is a scheduler that runs one task at a time (`run(command)`), mapping exceptions to
  recoveries; `module/config/` holds a large generated config (`argument/*.yaml` →
  `config_generated.py`), and `module/webui/` is the pywebio GUI.
- Every module is a class mixing `ModuleBase` (`module/base/base.py`) with handlers
  (`module/handler/*.py`) and its own `assets.py`.
- The code style is explicit polling loops: `while 1: screenshot; if end condition: break; if
  appear_then_click(X, interval=...): continue; ...`. No hidden async.

### Assets and recognition

- `module/base/button.py: Button(area, color, button, file)`. Assets are full 1280×720 screenshots in
  which everything except the element is painted out; `dev_tools/button_extract.py` computes the
  bounding box (`get_bbox`) and the **mean colour** of the element and generates `assets.py`, one entry
  per server language (`module/ui/assets.py` shows the result).
- Two checks per button: `appear_on(image, threshold=10)` compares the mean colour of the area with
  the stored colour (microseconds), and `match(image, offset=30, similarity=0.85)` template-matches
  inside the area padded by `offset` and remembers where it was found (`_button_offset`), so the click
  goes to the actual location. Variants: `match_binary` (Otsu), luma matching, GIF assets with
  several frames.
- `ModuleBase.appear(button, offset, interval)` (`module/base/base.py` line 212): with `interval=5`,
  a button that appeared and was acted on is **ignored for 5 s**, which stops double clicks while the
  game is still reacting. `module/base/timer.py: Timer(limit, count)` is a dual timer: it is reached
  only after `limit` seconds **and** `count` checks, which keeps timeouts sane on slow screenshots.
- OCR: small cnocr `densenet-lite-gru` models trained on the game's own fonts and a restricted
  charset (`module/ocr/models.py`, e.g. digits + capitals, 99.4 % validation accuracy), so stage names
  and counters are read reliably without a big general OCR. SRC uses PaddleOCR via `pponnxcr`
  (`StarRailCopilot/module/ocr/models.py`) and generated keyword tables for multilingual matching
  (`StarRailCopilot/module/ocr/keyword.py`).
- Map reading (`module/map_detection/`): `perspective.py` finds grid lines with Hough transforms on
  the tilted campaign map and computes the vanishing point; `homography.py` warps to a top-down view
  (`cv2.warpPerspective`) and searches tile centres and corners; `grid_predictor.py` classifies each
  tile (enemy, mystery, fleet, ...). The map is a game board, so ALAS rebuilds it as one.

### Navigation (`module/ui/page.py`, `module/ui/ui.py`)

`Page(check_button)` objects with `page.link(button, destination)`. `ui_goto(destination)` builds a
parent pointer from every page toward the destination (`init_connection`, a breadth-first spread from
the destination), then loops: screenshot → if destination check button is visible, done → else for
every known page whose check button is visible, click the link toward its parent (with `interval=5`)
→ else run `ui_additional()`, which handles every popup that can appear anywhere (confirm dialogs,
story skip, game tips, urgent commissions; `module/handler/info_handler.py`). There is an explicit
`page_unknown` that links to `GOTO_MAIN`.

### Error handling and stuck detection

- `module/device/device.py`: every `appear()` call registers the button as "being waited for"
  (`stuck_record_add`). If 60 s pass without any click (180 s for long waits such as a running battle,
  listed in `stuck_long_wait_list`), `GameStuckError` (or `GameNotRunningError` if the app is gone).
- **Click loop detector**: the last 15 clicks are kept; 12 clicks on the same button, or 6+6 between
  two buttons, raise `GameTooManyClickError`. This catches the classic "click A, screen does not
  change, click A again" and "A→B→A→B" ping-pong bugs.
- `module/device/screenshot.py`: every screenshot goes into `screenshot_deque` (a ring buffer); a
  screenshot that is the wrong size or **all black** is retaken; optional de-dithering
  (`fastNlMeansDenoising`) for emulators that dither.
- `alas.py: run()`: `GameStuckError` / `GameTooManyClickError` → save error log, restart the game;
  `GameNotRunningError` → start it; `GamePageUnknownError` → notify; `RequestHumanTakeover` → stop and
  notify; any other exception → save and notify. `save_error_log()` writes the **recent
  screenshots** (ring buffer length `Error_ScreenshotLength`, clamped to
  1–300; the docstring says 60) plus the log since the last task header to
  `./log/error/<timestamp>/`, with sensitive info blurred (`module/handler/sensitive_info.py`).
- Scheduling (`module/config/config.py: task_delay`): each task sets its own `NextRun` from
  `success` / `failure` intervals, the next server reset, explicit target times, or minutes; the loop
  runs pending tasks by priority and, while waiting, closes the game or goes to the main page
  (`alas.py` ~line 510).

### Capture and input

`module/device/method/`: ADB screencap, `ADB_nc`, uiautomator2, aScreenCap, DroidCast, scrcpy,
MuMu `nemu_ipc` (shared memory, fastest), LDPlayer `ldopengl`; touch via minitouch, MaaTouch, Hermit,
adb input. There is a built-in screenshot benchmark (`run_simple_screenshot_benchmark`).

### SRC specifics: minimap localisation (`StarRailCopilot/tasks/map/minimap/minimap.py`)

`update_position` template-matches the (pre-processed) minimap against the current area map at
several scales `[1.00 … 1.25]`, because the game zooms the minimap out while walking (≈1.20) and
running (≈1.25), keeps the best, then refines with a precise local match and sub-pixel peak fitting.
`update_direction` matches the player arrow against a pre-rendered sheet of rotated arrows;
`update_rotation` finds the view-cone edges by gradient peaks in a polar remap. Routes are Python
files with waypoints (`StarRailCopilot/route/daily/HimekoTrial.py`: `map_init(plane, position)`,
`Waypoint((587.6, 366.9)).run_2x()`).

### What's clever

Colour-first button checks; asset generation from masked screenshots; `interval` on appear; dual
timers; stuck and click-loop detectors; the error ring buffer; exception → recovery table in one
place; a Hough/homography map reader for a board-like game screen.

---

## 5. ok-wuthering-waves (on ok-script)

### What it automates

Wuthering Waves on PC (and the cloud version in a browser): auto combat for any team, auto pick-up,
auto dialogue skip, dailies, echo farming and management, domain farming, multi-account dailies. The
generic part (capture, input, OCR, template matching, GUI, scheduling) is the `ok-script` framework
(covered in `02-automation-frameworks.md` §2); here the focus is what the game project adds.

### Configuration-driven app (`config.py`)

One dict configures everything: game executable and window class (`'exe':
'Client-Win64-Shipping.exe'`, `'hwnd_class': 'UnrealWindow'`), capture methods in priority order
(`['WGC', 'WGC_HDR', 'BitBlt_RenderFull']`), input methods (`['PostMessage', 'Pynput']`),
`supported_resolution` (16:9, min 1280×720), OCR back-end (`'lib': 'onnxocr'`, OpenVINO + NPU),
`onetime_tasks` vs `trigger_tasks` (auto combat, pick-up, dialogue skip, login run as triggers),
the global hotkey table, and `child_session`: run the game in a Windows **child session** so tasks
never move the user's own mouse or keyboard. It even finds the game exe from the UserAssist registry
key (most recently run program) or the uninstall entries.

### Templates from annotated screenshots

- `assets/coco_annotations.json` is a COCO file (295 categories) of bounding boxes drawn on full
  screenshots, mostly at 3840×2160; `assets/templates/` names encode the source size and position
  (`absorb_zh_CN_3840x2160_2681_1080.png`).
- `ok-script/ok/feature/FeatureSet.py: adjust_coordinates / scale_by_anchor`: when the game runs at
  another size, each feature is scaled by `min(scale_x, scale_y)` and **anchored**: features in the
  right half keep their distance to the right edge, features named `*hcenter*` / `*vcenter*` (or
  listed in `hcenter_features`) keep their offset from the centre, the rest keep their distance to the
  left/top edge. That is how HUDs behave on ultrawide screens.
- Search area = the annotated box ± `default_horizontal_variance` / `vertical_variance` (0.2 % of the
  screen by default). `src/task/process_feature.py` pre-processes some templates (black/white,
  binarise at 220, isolate strokes) and the same transform is applied to the screen before matching.

### Combat logic

- One class per character (`src/char/*.py`, ~60 files) derived from `src/char/BaseChar.py`, created by
  `CharFactory`; `get_char_by_pos` identifies each team slot by template-matching the portrait box
  against all character templates (`find_best_match_in_box`, threshold 0.6); the combat task
  then calls `get_current_char().perform()` in a loop while `in_combat()` (`src/task/AutoCombatTask.py`).
- **Cooldowns from OCR with a timestamp** (`src/task/BaseCombatTask.py: refresh_cd / get_cd`): once
  per frame it OCRs the cooldown numbers under the skill icons (white text isolated to black, regex
  `cd_regex`), stores `{resonance, liberation, echo, time}` per character, and later computes
  `remaining = cd - elapsed`, subtracting time the game froze for animations
  (`time_elapsed_accounting_for_freeze`). So it knows the cooldowns of characters that are **not on
  screen** any more.
- The skill-row x positions are converted for ultrawide screens (`_cd_ocr_relative_x`: the HUD keeps a
  16:9 layout anchored to the right).
- `src/scene/WWScene.py`: a per-frame cache (`in_team`, `in_combat`, `cd_refreshed`) that is reset on
  every new frame, so many helpers can ask "are we in combat?" without recomputing.
- In-combat detection (`src/combat/CombatCheck.py: do_check_in_combat`) combines several signals: a
  target box, the enemy health bar, a re-target attempt with a timeout (30 s when a health bar is
  seen), task-specific end conditions, and a grace period on the cloud version, before deciding the
  fight ended.
- Echo detection uses a YOLOv8 ONNX model (`assets/echo_model/echo.onnx`,
  `src/OnnxYolo8Detect.py` / `src/OpenVinoYolo8Detect.py`).
- Popups and death: `close_revive_popup` tries the dialog buttons first and Esc only as a fallback,
  with a comment that injected Esc sometimes does not register.

### What's clever

Assets as annotations on real screenshots, with anchor-aware scaling; cooldown bookkeeping that
outlives the visible HUD; per-frame scene cache; character behaviour as small subclasses; a child
session so the bot and the user can share one PC.

---

## 6. StarRailOneDragon (SR-OD)

### What it automates

Star Rail dailies on PC as one "one-dragon" run (`config/one_stop_service_sample.yml`:
`app_order` = assignments, world patrol, echo of war, trailblaze power, simulated universe, email, ...),
including **world patrol** (walking recorded routes to kill every overworld enemy for EXP) and the
simulated universe. The `one_dragon` package is shared with ZZZ-OneDragon.

### Operation graphs (`src/one_dragon/base/operation/`)

- An `Operation` is a graph of nodes declared with decorators (example
  `src/sr_od/app/div_uni/operations/ornamenet_extraction.py`):
  `@operation_node(name='传送', is_start_node=True)` and `@node_from(from_name='传送', status='...')`
  for edges, optionally conditioned on the status string returned by the previous node.
- Each node returns `round_success / round_wait / round_retry / round_fail`
  (`operation.py` ~line 777); nodes have their own `node_max_retry_times` (default 3) and
  `timeout_seconds`; the whole operation has a timeout. Helpers like `round_by_find_and_click_area`
  and `round_by_op_result(child_op.execute())` compose operations, so a big flow is a tree of small,
  separately retried graphs.

### Screens and areas (`src/one_dragon/base/screen/`)

- `设计文档.md` (design doc) describes it: each screen is a YAML file in
  `assets/game_data/screen_info/` (e.g. `synthesize.yml`) listing named areas with a `pc_rect`, the
  expected `text` (with `lcs_percent` fuzzy match by longest common subsequence) or a template id and
  threshold, an `id_mark` flag (areas that identify the screen) and `goto_list` (screens a click
  leads to). `screen_loader.py` builds the graph and runs **Floyd–Warshall** to precompute routes
  between all screens.
- Code refers to areas by name (`ScreenGuide.OE_DIFF_DROPDOWN`), so coordinates live in one data file;
  `src/one_dragon_qt/view/devtools/devtools_screen_manage_interface.py` is the GUI editor for them.

### Capture and input (`src/one_dragon/base/controller/`)

- `pc_screenshot/`: BitBlt, PrintWindow, mss and PIL strategies; `pc_screenshot_controller.py` tries
  them in priority order ("AUTO") and keeps the first that works.
- `pc_button/`: keyboard/mouse (pynput, pyautogui), a SendInput back-end, and **virtual Xbox / DS4
  gamepads** (`virtual_gamepad_controller.py`) as an alternative input path.
- `click(pos, pc_alt=True)` holds Alt while clicking, because the PC client hides the cursor in the
  overworld (`pc_controller_base.py` line 272).

### Map and minimap (`src/sr_od/sr_map/`, `src/sr_od/operations/move/cal_pos_utils.py`)

- Character position (`cal_character_pos`) is a **cascade**: road-mask template match → special-point
  (teleport/landmark icons) feature matching that back-computes the minimap offset and votes among
  several points → grey template match → raw colour template match → retry on the whole map. The
  search is limited to a rectangle around the last position (`max_distance`), and optionally near the
  line being walked.
- Minimap scale list depends on running and on how long the character has been moving
  (`get_mini_map_scale_list`), the same zoom problem SRC handles.
- `mini_map_utils.py: is_under_attack`: draw a thin ring at the minimap edge, keep red/orange pixels,
  and `HoughCircles` for a ring of the right radius: about 1 ms to know whether an enemy has locked on.
  `get_enemy_pos` finds red enemy dots on the minimap.
- World patrol routes are YAML (`config/world_patrol/P01_KJZHT/*.yml`): planet, region, floor,
  teleport point, then a list of `move [x, y]`, `patrol`, `disposable` (break an object) steps.

### Other framework pieces

- `src/one_dragon/base/cv_process/`: an image-analysis pipeline built from YAML steps (crop, HSV/RGB
  filter, threshold, morphology, contours, filter by area/aspect/radius, template match, OCR) in
  `assets/image_analysis_pipelines/`, editable and previewed in the GUI.
- `src/one_dragon/base/conditional_operation/`: a rule engine for real-time combat (shared with
  ZZZ-OD): state recorders store when a state was last seen and a value; expressions combine states
  with AND/OR/NOT and time windows (`state_cal_tree.py`) to trigger atomic operations. I found no use
  of it inside `sr_od` itself.
- `src/one_dragon/yolo/`: YOLOv8 ONNX detection/classification helpers.

### What's clever

Operation graphs with per-node retry and timeout; screens as YAML with fuzzy text; Floyd routes; a
localisation cascade with a search window; the ring-Hough "under attack" check; colour pipelines as
data.

---

## Common patterns

### Comparison

| Topic | MAA | BetterGI | M7A | ALAS / SRC | ok-ww | SR-OD |
|---|---|---|---|---|---|---|
| Platform | Android (ADB), Win32, macOS | PC window, cloud web | PC, cloud, Android | Android (ADB) | PC, cloud | PC |
| Capture | ADB methods benchmarked; GDI/PrintWindow/WGC/DXGI | BitBlt, DWM shared surface, WGC (+HDR) | mss, PrintWindow | ADB, DroidCast, scrcpy, nemu_ipc, ldopengl | WGC, BitBlt, child session, browser WebRTC | BitBlt, PrintWindow, mss, PIL with auto fallback |
| Input | minitouch/MaaTouch; SendInput or PostMessage | SendInput (foreground), PostMessage (background), gamepad | window messages, SendInput, ADB | minitouch, MaaTouch, Hermit | PostMessage, pynput | pynput, SendInput, virtual gamepad |
| Reference res | 1280×720, 16:9 only | 1920×1080, region tree | 1920×1080, fractional crops | 1280×720 | annotation size + anchors | 1920×1080 |
| UI recognition | template (masked, colour F1), OCR, feature match | template + mask colour, OCR, YOLO | template (+scale sweep), OCR, HSV, YOLO | mean colour, template in padded area | template from COCO, OCR | template, OCR + LCS, SIFT |
| OCR | PP-OCR via FastDeploy | PP-OCRv6 ONNX / ncnn | RapidOCR | custom cnocr; PaddleOCR (SRC) | onnxocr PP-OCRv6 | ONNX PaddleOCR |
| Models | operator det, skill-ready cls | fish/tree/world/mine YOLO, Q/E cls, VAD | YOLO | grid predictor (CV) | echo YOLOv8 | YOLOv8 |
| Logic style | JSON pipeline + C++ plugins | triggers + async tasks + state machine | Python tasks + screen graph | polling loops + Page graph | task classes + triggers | operation node graphs |
| Navigation | `next` lists | state machine transitions | BFS over `screens.json` | Page links, parent pointers | helper functions | YAML screens + Floyd |
| Loop bounds | `maxTimes`, `exceededNext`, retries | `RetryTimes`, `RetryTimeout`, exceptions | 20×0.5 s waits, max_recursion | dual `Timer`, stuck/click detectors | timeouts in `wait_*` | node retries + timeouts |
| Recovery | `onErrorNext`, restart task | retry/abandon exceptions, focus restore | Esc + known dialogs | exception → restart / notify | Esc fallback, re-login task | op fail → parent decides |
| Config/UI | JSON resources, WPF | JSON configs, WPF, JS scripts | YAML config, Qt | YAML args → generated, web UI | dict config, Qt | YAML, Qt |

### Patterns that all (or most) of them share

1. **One reference resolution, scaled everywhere.** Templates are cut at one size; every ROI and
   click is converted. Odd aspect ratios are refused (MAA), or handled with anchors (ok-script) or a
   region tree (BetterGI).
2. **Cheapest check first.** Mean colour of a box (ALAS), then template matching in a small ROI, then
   OCR, then a model. State detectors are ordered by cost (BetterGI `Order`).
3. **One screenshot per decision.** Capture once, test many candidates on the same frame (MAA
   `find_first`, BetterGI state machine, ok-ww scene cache). Never re-capture inside a predicate.
4. **Declarative screen graph + path finding** (ALAS pages, M7A `screens.json` BFS, SR-OD Floyd,
   BetterGI transitions, MAA `next`). Recovery from "unknown screen" is a node in that graph (Esc,
   "go to main").
5. **Every loop is bounded**, by counts and by time, and the bound leads somewhere defined
   (`exceededNext`, `onErrorNext`, typed exceptions).
6. **Closed-loop actions.** Click, then wait for the expected next state; if the source state stays,
   retry; if clicks repeat without progress, fail (ALAS click record, BetterGI "source still
   visible", MAA `reduceOtherTimes`).
7. **Debounce actions on recognised elements** (ALAS `interval`, BetterGI pause semantics) so a slow
   game does not get the same click twice.
8. **Typed failures and a central recovery table** (ALAS `alas.py run()`, BetterGI exceptions,
   M7A reliability rules). The task code only raises; the runner decides restart / skip / notify.
9. **Evidence on failure.** Ring buffers of recent screenshots (ALAS), debug images with scores
   (MAA), overlays drawing what was recognised (BetterGI `DrawOnWindow`, M7A
   `module/automation/debug_overlay.py`).
10. **Shared-desktop hygiene.** Check focus before input, release held keys, move the cursor out of
    the capture, wait for the user's mouse to be idle, or avoid the desktop entirely (PostMessage,
    child sessions, emulators).
11. **Position tracking with a prior.** Search near the last good position, accept only confident
    results, reject jumps, fall back to a global search (BetterGI, SRC, SR-OD).
12. **Behaviour as data for the long tail.** MAA copilot JSON, BetterGI combat text files and JS
    scripts, SR-OD route YAML, M7A screen JSON. Code stays generic; content grows without releases.

---

## Lessons for our bots

### For w3bot (Warcraft III)

w3bot already does several of these things (fixed camera, OCR'd selection names as confirmation,
"command card shows only Cancel" as a placement check, focus guard, no stuck keys). The list below is
what is missing, roughly ordered by value for effort.

1. **Add ALAS-style stuck and click-loop detectors in `winio.py`.** Keep the last 15 issued commands
   (as strings like `build:farm@(x,y)`, `click:minimap(..)`, `key:T`) in a deque; 12 identical
   entries, or 6+6 alternating, raises `BotLoopError`. Separately, if no command has changed the
   game state (resources, food, selected unit) for 60 s outside a planned wait, raise `BotStuckError`.
   Map them centrally in the bot's main loop: loop error → log + skip that routine for a minute;
   stuck → re-park the camera, Esc twice, re-select groups; repeated stuck → `restart` the mission.
2. **Error ring buffer.** Instead of (or in addition to) periodic debug screenshots, keep the last
   ~60 frames in memory (`collections.deque`, downscaled PNG bytes are fine) and dump them with the
   log tail when an exception or a defeat happens (`alas.py: save_error_log`). This turns "it lost at
   23:40" into frames we can look at.
3. **Debounce per target (`interval`).** Wrap "train unit X at building Y", "build Z" and "send
   peasant to mine" so the same action on the same target is not re-issued within N seconds unless
   its verifier failed. This fixes double-queued units and double placements when the game is slow.
4. **Verify every action against an expected next state** (BetterGI `Success` → wait for neighbour;
   MAA `reduceOtherTimes`). w3bot has verifiers for placement and mine/tree targeting; extend the same
   pattern to training (queue icon appears, gold drops by the unit's cost) and upgrades, and decrement
   the attempt counter only when the verifier fails.
5. **Move the cursor off the HUD before capturing** (MAA `Win32Controller::screencap_impl`). War3
   draws its own cursor and tooltips over the command card and minimap. Park the cursor in a neutral
   spot (e.g. the top of the playfield, away from units) right before reading the command card or the
   minimap, and wait ~1 frame (MAA uses 34 ms) for the game-drawn cursor to follow.
6. **Cheap colour checks first.** For fixed HUD elements (command-card slots, the "Cancel" slot, the
   idle-worker button, hero portrait HP bar) store a mean colour and test `|mean - stored| < 10`
   (ALAS `appear_on`) before running OCR or template matching. A tiny `dev_tools`-style script that
   takes a screenshot and a rectangle and writes `{area, color, file}` into an assets file would make
   adding new checks cheap (ALAS `dev_tools/button_extract.py`).
7. **Colour-aware icon matching.** For command-card icons that differ mainly by colour or state
   (enabled vs greyed out, autocast on/off), use MAA's `RGBCount/HSVCount` idea: binarise screen
   window and template with the same HSV ranges, compute an F1 overlap, multiply by the normal
   `TM_CCOEFF_NORMED` score. It is ~20 lines with OpenCV (the `RGBCount`/`HSVCount` branch at the end of
   `Matcher::preproc_and_match` in `src/MaaCore/Vision/Matcher.cpp`).
8. **OCR hygiene.** Add an `ocrReplace`-style table for known Windows-OCR misreads of unit and
   building names (MAA), and fuzzy matching by longest-common-subsequence ratio (SR-OD
   `lcs_percent`) instead of exact equality. Cache OCR results per frame in a scene object that is
   reset on each new capture (ok-ww `WWScene`), so gold/lumber/food are read once per frame however
   many routines ask.
9. **Triggers vs tasks.** Split the loop the way BetterGI and ok-ww do: a fast frame loop (5–10 Hz)
   running prioritised triggers on one capture (enemy-near-base detector, hero HP check, potion use,
   "under attack" alert), with an exclusive flag for defence mode; and slower tasks (build order,
   creeping route, wave management) that sleep and wait. Today defence-first logic has to interrupt
   routines by hand; a trigger with higher priority that can pause tasks makes it structural.
10. **Minimap alerts and camera check.** SR-OD's `is_under_attack` (thin ring + colour range +
    `HoughCircles`, ~1 ms) suggests a similar cheap detector for War3's minimap: diff the minimap
    against the previous frame for short-lived bright marks near our base and treat that as an attack
    signal (verify first that the 1.24 client shows them in our setup). Also, the minimap shows the
    camera's view as a white outline; detecting it would let the bot **verify** that a minimap click
    really parked the camera where every stored screen position assumes, instead of trusting it.
11. **Build order as data, gated by HUD conditions** (MAA copilot `kills` / `cost_changes` /
    `cooling`; BetterGI combat scripts). Express the opening as a list of steps with conditions such as
    `food >= 7`, `gold >= 180`, `building(Barracks) done`, `minute >= 4`. Tuning against Normal (two
    expansions, creeping speed) then becomes editing a file, and different openings can be A/B tested
    without code changes.
12. **Menu navigation as a page graph.** `menu.py` (restart mission, new custom game, score screen)
    fits ALAS's `Page` model: pages = main menu, single player, custom game lobby, loading, in game,
    victory/defeat dialog, score screen, each with a check (OCR text or colour), links = key/click,
    plus `page_unknown → Esc`. `ui_goto(page_lobby)` then works from wherever the client is.
13. **Timers that count checks too.** Use a dual `Timer(limit, count)` (ALAS `module/base/timer.py`)
    for waits like "wait for the menu to slide in", so a slow frame or a hitch does not cause a false
    timeout.
14. **Capture method fallbacks.** If we ever want the PC usable while the bot plays, try WGC or
    PrintWindow capture and PostMessage input like ok-script and BetterGI, behind the same interface
    as mss/SendInput, with an "AUTO" order that falls back (SR-OD `pc_screenshot_controller.py`).
    War3 1.24's renderer may not cooperate with background capture or message input; this needs a test
    before planning on it. The child-session approach (ok-ww `config.py: child_session`) is the other
    way to avoid fighting the user for the mouse.

### For Genshin / BetterGI

1. **Write custom routines inside BetterGI, not around it.** Its JS script engine
   (`Core/Script/`, ClearScript V8), the `BvPage`/`BvLocator` API and `AddTrigger` give scripts the
   same capture, OCR, focus handling and triggers the built-in tasks use. An external Python bot for
   Genshin would have to rebuild all of that.
2. **Read its logs with its own vocabulary.** Path following logs `疑似卡死，尝试脱离...` (suspected stuck),
   `此路线出现3次卡死` (three stucks → retry route), `距离过远` (position misread), `执行超时` (240 s
   per waypoint) from `GameTask/AutoPathing/PathExecutor.cs`. A daily log check for these strings
   would tell us which routes need fixing.
3. **Foreground is required for walking.** `PathExecutor` presses W through `InputHub.Foreground`
   (SendInput), and every delay restores game focus. So Genshin routes and w3bot cannot share the
   desktop at the same time, which matches the "one automation at a time" rule in our scheduler; keep
   it.
4. **Capture mode.** If BitBlt ever returns black frames on Windows 11, the fix BetterGI itself
   applies is the `SwapEffectUpgradeEnable=0` registry value set before the game starts
   (`Fischless.GameCapture/BitBlt/BitBltRegistryHelper.cs`); WGC is the alternative.
5. **Reuse its ideas in w3bot**: the focus/pause check in every delay (already copied), the state
   machine's neighbour-only detection and "source still visible → retry", and the stuck test
   "position moved < 3 units over 8 one-second samples" (it applies directly to a War3 unit we are
   moving, measured on the minimap or by its screen position after a camera re-park).

### Things to avoid (seen in the code)

- Mixing score conventions (M7A masked `TM_SQDIFF` vs `TM_CCOEFF_NORMED` makes some thresholds
  "lower is better" and others "higher is better"; its own comment calls it out).
- `eval` of action strings from data files (M7A `screens.json`) is convenient but hides typos until
  runtime; MAA instead fails the whole chain at load time on unknown node names
  (`ProcessTask::run`, "Undefined task(s) in recognition list").
- Unbounded retries: every project that runs unattended has learned to put a count, a timeout and a
  defined exit on each loop (M7A `AGENTS.md` states it as the top review rule).
