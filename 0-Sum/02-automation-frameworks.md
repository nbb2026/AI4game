# Game automation frameworks and small CV bots

Notes from reading the source of six open-source projects (plus one boilerplate), to see which
techniques and architecture our own screen-reading bots could reuse: w3bot (`../1-Game/1-War3`, Python,
mss + Windows OCR + colour masks + SendInput) and the BetterGI setup for Genshin
(`../1-Game/1-Genshin/BetterGI-notes.md`). Every repo was shallow-cloned and only read; nothing was built or
run, so statements about behaviour come from code and docs, not from tests.

| Repo | What it is | Stars / last push (GitHub API, 2026-11-30) | License |
|---|---|---|---|
| [MaaXYZ/MaaFramework](https://github.com/MaaXYZ/MaaFramework) | C++ framework, JSON "pipeline" of recognise→act nodes, many bindings | 5268 / 2026-11-29 | LGPL-3.0 |
| [MaaXYZ/MaaPracticeBoilerplate](https://github.com/MaaXYZ/MaaPracticeBoilerplate) | Starter project for a game on MaaFramework | – | – |
| [ok-oldking/ok-script](https://github.com/ok-oldking/ok-script) | Python framework: task classes, capture/input back-ends, Qt GUI, MCP server for coding agents | 875 / 2026-11-30 | Apache-2.0 + Commons Clause (no selling) |
| [SerpentAI/SerpentAI](https://github.com/SerpentAI/SerpentAI) | 2017–2020 Python "game agent" research framework (frame grabber, sprites, RL) | 6986 / 2022-11-07 (last commit May 2020) | MIT |
| [paulonteri/play-game-with-computer-vision](https://github.com/paulonteri/play-game-with-computer-vision) | ~100-line template-matching clicker for City Island 5 | 144 / 2022-12-01 | Apache-2.0 |
| [anugrhaswi/Coc-Auto-Farm](https://github.com/anugrhaswi/Coc-Auto-Farm) | Clash of Clans farmer: ADB + calibrated buttons + YOLO + EasyOCR | 43 / 2026-10-22 | MIT |
| [TrustNTE/TrustNTE](https://github.com/TrustNTE/TrustNTE) | C#/.NET 8 WPF toolbox for Neverness to Everness (triggers, YOLO combat, fishing, DPS) | 154 / 2026-11-26 | none reported by the API |

Short version: MaaFramework and ok-script are real frameworks with years of shared lessons in them
(capture/input method matrices, waiting semantics, debug tooling). The other four are single-game
programs, useful for specific tricks. None of them is an RTS bot; all of them automate menu flows,
dailies, or one repetitive mechanic.

---

## 1. MaaFramework (MaaXYZ/MaaFramework)

### Purpose and stack

A general "black-box test" automation engine that grew out of MAA (the Arknights assistant). The core is
C++ (OpenCV, ONNX Runtime, plus FastDeploy and NCNN OCR sessions), exposed through a C API with bindings
for Python (`pip install maafw`, `source/binding/Python/maa/`), Node.js, C# and others. A long list of
game projects is built on it (README_en.md lists M9A, MaaEnd, MaaYYs, MaaGumballs and ~35 more).

### Architecture

`docs/en_us/1.2-ExplanationOfTerms.md` splits a project into four parts:

- **Core** (MaaFramework itself): `Resource` (loaded bundles: pipeline JSON, images, models), `Controller`
  (screenshot + input for one target), `Tasker` (runs tasks on a resource + controller).
- **Project resources**: a *bundle* folder with `pipeline/*.json`, `image/`, `model/ocr`, `model/classify`,
  `model/detect`. Multiple bundles can be layered (later ones override nodes/images with the same name).
- **Agent**: a separate process (any language) that hosts `CustomRecognition` / `CustomAction` code and
  talks to the core over a socket (`docs/en_us/1.3-Custom&Agent.md`, `source/MaaAgentServer/`,
  `source/MaaAgentClient/`).
- **UI**: generic GUIs (MFAAvalonia, MXU, MFW-PyQt6, …) read `interface.json` (ProjectInterface V2,
  `docs/en_us/3.3-ProjectInterfaceV2.md`) to show task lists, options and controller choices.

So a typical game project is mostly JSON + PNG templates, with a little Python in an agent.

### The pipeline model (the key idea)

`docs/en_us/3.1-PipelineProtocol.md`. Each node is a JSON object:

```jsonc
"Enter Storage": {
  "recognition": "OCR", "expected": "Storage", "roi": [0, 100, 720, 300],
  "action": "Click",
  "next": ["Enter Games Submenu", "Enter Applications Submenu"],
  "on_error": ["Recover"],
  "timeout": 20000, "rate_limit": 1000, "pre_delay": 200, "post_delay": 200
}
```

Execution (`source/MaaFramework/Task/PipelineTask.cpp`, `run()` / `run_next()`):

1. Take a screenshot, try every node in the current node's `next` list **in order** against that one image.
2. The first node that recognises wins; its action runs; then its own `next` list becomes current.
3. If nothing hits, sleep until `rate_limit` (default 1000 ms) has passed since the round started, take a new
   screenshot, retry. After `timeout` (default 20 s) go to `on_error`. Note the subtle rule from the docs:
   the timeout and `on_error` belong to the *previous* node (the one whose `next` list is waiting).
4. An empty `next` ends the task. A failed action also goes to `on_error`. `PipelineTask.cpp` detects an
   "error handling loop" (an `on_error` that misses too) and ends the task as failed.

Node lifecycle (doc mermaid chart): `pre_wait_freezes → pre_delay → action (× repeat) → post_wait_freezes →
post_delay → screenshot → recognise next`. Defaults (`source/MaaFramework/Resource/PipelineTypes.h`,
`sample/resource/default_pipeline.json`): `rate_limit` 1000 ms, `timeout` 20000 ms, `pre_delay` and
`post_delay` 200 ms. A `default_pipeline.json` per bundle can override defaults for all nodes or per
recognition type.

Flow-control extras:

- **`[JumpBack]`** (`jump_back`): if a node in `next` is marked JumpBack and hits, its chain runs and then
  control *returns* to the parent node's `next` list. Implemented as a stack in `PipelineTask::run()`.
  The documented use case is interrupts: "network disconnected" dialogs, permission pop-ups, etc. You
  put `"[JumpBack]CloseAnyPopup"` at the end of a `next` list and the main flow resumes afterwards.
- **`anchor` / `[Anchor]X`**: a node can set a named anchor; later `next` lists can jump to "whoever last
  set X" (a small variable mechanism, v5.1+).
- **`max_hit`**, **`enabled`**, **`inverse`** (succeed when *not* recognised), **`repeat`**.
- **`roi` can be a node name**: recognise inside the box another node found earlier (`roi_offset` to
  shift it). `target`/`target_offset` say where to click (default: the hit box).
- **`And` / `Or`** composite recognition (v5.3); `And` sub-recognitions can name each other with
  `sub_name` and use `roi: "<sub_name>"`, e.g. "find the icon, then OCR the 100 px to its right".

### Recognition primitives

All in `docs/en_us/3.1-PipelineProtocol.md` "Algorithm Types", implemented in
`source/MaaFramework/Vision/`:

| Type | Notes |
|---|---|
| `DirectHit` | no recognition, always hits |
| `TemplateMatch` (`TemplateMatcher.cpp`) | OpenCV `matchTemplate`, default method 5 (`TM_CCOEFF_NORMED`), threshold 0.7; `method: 10001` = inverted SQDIFF_NORMED; `green_mask` (paint ignored pixels pure green); template can be a folder (all variants); results sortable (`order_by` Horizontal/Vertical/Score/Random) and indexable (`index`, negative allowed) |
| `FeatureMatch` (`FeatureMatcher.cpp`) | SIFT (default) / KAZE / AKAZE / BRISK / ORB, KNN `ratio` 0.6, min `count` 4 matched points; for scale/perspective changes, templates ≥64×64 with texture |
| `ColorMatch` (`ColorMatcher.cpp`) | `lower`/`upper` bounds in RGB, HSV or GRAY; `count` = min pixels; `connected: true` counts only the largest connected blob |
| `OCR` (`OCRer.cpp`, `OCRBatcher.cpp`) | PaddleOCR models (`det.onnx`, `rec.onnx`, `keys.txt`) under `model/ocr`; `expected` is a regex list; `replace` fixes common misreads; `condition` compares numeric capture groups (`"(\\d+)/(\\d+)"` + `"$2 > 50"`, `OCRCondition.cpp`); `only_rec` skips detection for a precise ROI; `color_filter` binarises with a `ColorMatch` node first; OCR of several ROIs is batched 4 at a time (`OCRBatcher.h`) |
| `NeuralNetworkClassify` | ONNX classifier on a fixed ROI, `labels`, `expected` |
| `NeuralNetworkDetect` (`NeuralNetworkDetector.cpp`) | ONNX YOLOv8 / YOLOv11 detector, labels read from model metadata |
| `Custom` | your code (in-process or via Agent); can return several boxes (`$all` / `$filtered`) |

Screenshots are resized before recognition: `ControllerAgent.cpp` resizes the raw image to a target
long or short side (`MaaCtrlOption_ScreenshotTargetShortSide`, the boilerplate sets
`display_short_side: 720`), and the docs say templates must be cropped from lossless 720p images. Click
coordinates are mapped back to raw resolution by the controller agent. So all JSON coordinates are in one
720p space regardless of window size.

### Waiting for the screen to settle

`pre_wait_freezes` / `post_wait_freezes` (`ActionHelper::wait_freezes`, `Task/Component/ActionHelper.cpp`):
keep taking screenshots of a target area and template-match each against the previous one; continue only
when the score stays above `threshold` (0.95) for `time` ms in a row, with its own `rate_limit` and
`timeout`. The doc warns that on flat/solid regions TM_CCOEFF_NORMED fails forever because of noise, so
point it at an area with texture or text. This is the generic replacement for "sleep 1.5 s after
opening a menu".

### Controllers

`docs/en_us/2.4-ControlMethods.md`. One controller type per platform, each with several capture and
input methods selected by bit flags; for capture "try all given methods, pick the fastest that works".

- **Win32 input** (`source/MaaWin32ControlUnit/Input/`): `Seize` (SendInput, brings the window to the
  front and moves the real cursor: `SeizeInput.cpp` calls `ensure_foreground_and_topmost`,
  `SetCursorPos`, `SendInput`), `SendMessage` / `PostMessage` (background, no cursor),
  `…WithCursorPos` (briefly moves the cursor for apps that read the real cursor position, then restores),
  `…WithWindowPos` (briefly moves the *window* under the cursor instead), `LegacyEvent`, `Interception`
  (kernel driver), `AnchoredTouch` (synthetic `WM_POINTER` touch via `InjectSyntheticPointerInput`,
  never moves the cursor or changes the foreground window, raises the window transparently for ~70 ms
  if occluded). Extra options: mouse-lock-follow for FPS/TPS games and a "background managed keys"
  guardian that keeps key state correct while idle.
- **Win32 capture** (`source/MaaWin32ControlUnit/Screencap/`): `GDI`, `FramePool` (Windows Graphics
  Capture, background, Win10 1903+), `DXGI_DesktopDup`, `DXGI_DesktopDup_Window`, `PrintWindow`
  (background), `ScreenDC`. `FramePool` and `PrintWindow` support "pseudo-minimise": a minimised window is
  made transparent and click-through, restored without activation, and captured.
- **ADB**: input via AdbShell / minitouch / Maatouch / emulator extras (MuMu, LDPlayer); capture via
  `screencap` variants, netcat, minicap (lossy JPEG, "significantly reduces template matching"),
  emulator shared memory. Also iOS (via XDeviceBridge), macOS, Linux (Wayland/PipeWire/uinput), gamepad
  emulation, PlayCover.
- **Test controllers**: `MaaDbgControlUnit` (feed images from disk), `MaaRecordControlUnit` (record
  every screenshot/action) and `MaaReplayControlUnit` (`ReplayController.cpp` replays a recording and
  `abort()`s if the pipeline diverges from it: "designed for deterministic pipeline testing").

### Custom code and the Python API

From `MaaPracticeBoilerplate/agent/my_reco.py` and `my_action.py`:

```python
@AgentServer.custom_recognition("find_smallest_number")
class SmallestNumberRecognition(CustomRecognition):
    def analyze(self, context, argv):
        for roi in rois:
            d = context.run_recognition("RecognizeNumber", argv.image,
                    pipeline_override={"RecognizeNumber": {"roi": roi, "only_rec": True}})
        ...
        return CustomRecognition.AnalyzeResult(box=rois[i], detail={...})

@AgentServer.custom_action("click_target")
class ClickTargetAction(CustomAction):
    def run(self, context, argv) -> bool:
        context.tasker.controller.post_click(x, y).wait()
        return True
```

`Context` (`source/binding/Python/maa/context.py`) can run any node's recognition on an image with a
temporary `pipeline_override`, run sub-tasks, `override_next` to change the flow at runtime,
`get_hit_count`, `set_anchor`, `wait_freezes`. Everything is asynchronous job objects
(`post_click(...).wait()`). A full-code mode also exists (`sample/python/demo1.py`: create a
`Win32Controller(hwnd, screencap_method=FramePool, mouse_method=PostMessage, ...)`, `post_screencap()`,
`tasker.post_task("Entry").wait()`), but the docs note you lose the visual editor/debugger.

### Debugging and tooling

- `MaaGlobalOption_SaveDraw`, `DebugMode`, `SaveOnError` (`include/MaaFramework/MaaDef.h`): save annotated
  images of each recognition (ROI, hits) and the screen at failure; `docs/en_us/5.1-Troubleshooting.md`
  asks for `save_draw: true` images in bug reports.
- Detailed callbacks per node / recognition / action / wait-freezes (`ContextEventSink` in
  `context.py`, `docs/en_us/2.3-CallbackProtocol.md`).
- Ecosystem tools listed in README_en.md: MaaDebugger (pipeline debugger), maa-support-extension (VS Code:
  completion, flow visualisation, screenshot toolkit), MaaPipelineEditor (visual node editor),
  MaaLogAnalyzer, maafw-cli. The boilerplate ships JSON schemas for pipeline and interface files
  (`deps/tools/pipeline.schema.json`) and a CI check (`.github/workflows/check.yml`).

### Strengths and limits

Strengths: very mature capture/input matrix for Win32 and Android, clean "recognise in order, first
hit acts, retry until timeout" semantics with error and interrupt handling, rich OCR filters
(regex + numeric condition + replace), 720p normalisation, record/replay testing, large community.

Limits for us: the pipeline is a *UI navigation* language. It is excellent for "open menu → click
button → wait → confirm" and for daily chores; it has no notion of continuous game state, timers,
economy counters or concurrent goals. An RTS brain would live almost entirely in Custom actions, so the
JSON would be a thin shell. The core is a native binary (pip wheel), and the default OCR is PaddleOCR,
not Windows OCR (custom recognition could still call Windows OCR from Python).

---

## 2. ok-script (ok-oldking/ok-script)

### Purpose and stack

A pure-Python framework (Python 3.11+) for Windows games, Android emulators and ADB devices, with a
PySide6 GUI, a headless runner and (new focus, see `README_en.md`) an **MCP server** so a coding agent
can screenshot the target, run task files against it, read logs, hot-reload and package the result.
Games built on it: ok-wuthering-waves, ok-nte, ok-duet-night-abyss, ok-end-field, ok-gf2 and others
(README). Modules (`docs/architecture.md`): `ok/core` (events, task discovery, screenshots),
`ok/task` (tasks and executor), `ok/device` (capture + interaction), `ok/feature` (templates),
`ok/ui/qt` (GUI). Install profiles: `ok-script`, `[default]`, `[qt]`, `[adb]`, `[ocr]`.

### Task model

`ok/task/task.py`, `ok/task/TaskExecutor.py`, demo in `main.py`:

- **`BaseTask`** = a one-time task (user clicks Run, or a schedule): implement `run()`; `default_config`
  dict becomes a settings form in the GUI (`config_type` for drop-downs, `config_description`).
- **`TriggerTask`** = runs repeatedly while enabled, every `trigger_interval` seconds (auto-dialogue,
  auto-pickup style). `TaskExecutor.execute()` interleaves: queued jobs first, then the next one-time or
  trigger task; a trigger returning `True` resets the trigger index (so priority restarts from the top).
- One executor thread owns the frame. `next_frame()` grabs a fresh frame; `reset_scene()` drops the cached
  frame and the per-frame `scene` cache. The executor resets the scene when >0.2 s passed since the last frame.
- **Stop/pause** are cooperative: `check_enabled()` raises `TaskDisabledException` when the task was
  disabled, a job was cancelled or another owner holds the executor; `sleep()` (`TaskExecutor.sleep`)
  sleeps in small slices, checks stop/pause, and can run a task's `sleep_check()` hook periodically during
  long sleeps (e.g. "am I dead / disconnected?"). An uncaught exception disables the task, emits a
  notification and saves an error screenshot from the last frame.
- **Exclusive ownership**: `acquire_exclusive(owner)` stops scheduled tasks while another owner (e.g. an
  MCP run) controls the executor.

### Waiting primitives

`ExecutorOperation.wait_until(condition, time_out, pre_action, post_action, settle_time,
raise_if_not_found)` → `TaskExecutor.wait_condition`: loop { `pre_action()`; `next_frame()`;
`result = condition()`; if truthy and `settle_time > 0`, require it to stay truthy for `settle_time`
seconds before returning; `post_action()`; stop at timeout }. Built on it: `wait_feature`,
`wait_click_feature`, `wait_ocr`, `wait_click_ocr`, `wait_click_box`, `wait_scene`. The
`settle_time` requirement is the same idea as MAA's wait_freezes but applied to the condition result
instead of raw pixels.

### Recognition

- **Templates** (`ok/feature/FeatureSet.py`): features are authored as COCO annotations over full
  screenshots in `ok_templates/` and exported (`generate_templates`) to one PNG per feature named
  `<name>_<W>x<H>_<x>_<y>.png` (`docs/feature-crops.md`). The name encodes the reference resolution and
  original position, so `find_one_feature` by default searches only a small window around where the
  template was cut (`horizontal_variance`/`vertical_variance`, default 0.002 of the screen), which makes
  matching fast and avoids false hits elsewhere. `adjust_coordinates` / `scale_by_anchor` rescale both
  template size and position to the current resolution, anchoring to the nearer edge (or the centre for
  `hcenter_features`/`vcenter_features`) so right-aligned HUD elements stay right-aligned at other aspect
  ratios. Options: grayscale, Canny edges, masks, custom `frame_processor`, `target_height` downscaling,
  `TM_CCOEFF_NORMED` default.
- **OCR** (`task.py: ocr()`, `TaskExecutor._create_ocr_lib`): pluggable libs `onnxocr` (PP-OCR via
  ONNX; the `[ocr]` extra pulls `onnxocr-ppocrv6`), `paddleocr`, `rapidocr`, `dgocr` (duguang). ROI in
  relative coordinates (`x, y, to_x, to_y`) or a named box; `match` takes strings or regexes; a text-fix
  table (`add_text_fix`) maps common misreads; results are `Box` objects sorted by position.
- Helpers: `calculate_color_percentage(color, box)`, `find_boxes(match=, boundary=)`, named
  `SCREEN_REGIONS` (`top_right`, `bottom_left`, …), YOLO integration mentioned in the README.

### Capture and input back-ends

`ok/device/capture_methods/`: `windows_graphics.py` (WGC, plus an HDR variant), `bitblt.py`,
`desktop_duplication.py`, `adb.py`, `nemu_ipc.py` (MuMu shared memory), `browser.py` / `browser_webrtc.py`,
`child_session.py`, `image.py` (feed files, for tests). Config lists methods in priority order, e.g.
`'capture_method': ['WGC', 'BitBlt_RenderFull']` (`main.py`).

`ok/device/interaction_methods/`: `post_message.py` (background WM_* messages, with
`WM_ACTIVATE` activate/deactivate), `pydirect.py`, `pynput.py`, `adb.py`, `browser.py`,
`child_session.py`, and a game-specific `genshin.py` (`GenshinInteraction`: posts key messages but uses
real `SendInput`/`SetCursorPos` for the mouse and restores the cursor afterwards, wrapped in
`activate()`/`deactivate()`).

**Child session** (`docs/en/child-session.md`, `ok/child_session/`): runs the game inside a second Windows
session of the same user (Win 10/11 Pro+, password sign-in). A small agent started from the Startup folder
inside that session captures with WGC and sends input with pynput there, talking to the host over
localhost with a token. The user's own mouse and keyboard are never touched. Limits noted in the doc:
direct host Win32/pynput calls don't reach the session, relative mouse moves are affected by pointer
acceleration, and startup apps also start in the child session.

### Debugging, testing, agent workflow

- Overlay: `ok/ui/overlay/win32_gdi.py`, a click-through layered Win32 window that draws the boxes tasks
  emit (`communicate.emit_draw_box(...)`, used by `ocr()` and `find_feature`) on top of the game.
- GUI pages for templates (`TemplateTab.py`, `MarkUpWindow.py`), diagnosis (`ui/qt/debug/diagnosis_page.py`).
- **Tests from screenshots**: `ok/test/TaskTestCase.py` (`set_image(path)` / `set_images(...)` then call
  the task's real recognition methods); `docs/feature-crops.md` recommends keeping the authoring
  screenshots as regression fixtures plus independent positive/negative screenshots.
- **MCP** (`docs/mcp.md`, `ok/core/mcp_server.py`, `mcp_runner.py`): tools `list_skills`/`get_skill`,
  `screenshot`, `run_task`, `get_run_status`, `stop_task`, `list_tasks`, `reload_tasks`,
  `exit_process`. Each attempt writes `logs/mcp/<run_id>/run.log`, `status.json` and screenshots; the
  task contract is "restore and verify the starting screen before every attempt". Server binds to
  loopback only with a bearer token.

### Strengths and limits

Strengths: Python like ours; very complete Windows capture/input matrix including the child-session
trick; template workflow that keeps source screenshots and position; good stop/pause discipline;
screenshot-driven tests; an agent-oriented dev loop very similar to how we already drive w3bot from the Mac.

Limits: the framework is large (the GUI alone is many thousand lines) and GUI/desktop-first; task code is
imperative Python, so it gives structure (tasks, triggers, executor) but no declarative flow like MAA;
Commons Clause licence (fine for personal use). Its "variance around original position" template search
assumes HUD elements at fixed places, which fits War3's console but not the 3D view.

---

## 3. SerpentAI (SerpentAI/SerpentAI)

### Purpose and stack

A 2017–2020 research framework "to assist developers in the creation of game agents" (README), aimed at
ML/RL experiments on any PC game. Python 3.6–3.8, Redis, Crossbar (WAMP) for IPC, `offshoot` for
plugins, Keras for context classification, PyTorch 1.5 for RL (PPO, Rainbow DQN), Tesseract for OCR,
scikit-image. Abandoned in practice (last commit May 2020).

### Architecture

- **Game plugin + Game-agent plugin** (`serpent/templates/SerpentGamePlugin/files/serpent_game.py`,
  `SerpentGameAgentPlugin/files/serpent_game_agent.py`): the game plugin knows how to launch the game,
  find its window, and defines named `screen_regions` (`"HP_BAR": (y0, x0, y1, x1)`) and an optional
  `api` class; the agent plugin registers *frame handlers* (`self.frame_handlers["PLAY"] =
  self.handle_play`). CLI (`serpent/serpent.py`): `serpent generate game`, `launch`, `play <Game>
  <Agent> <handler>`, `capture`, `train context`, `visual_debugger`, `record_inputs`.
- **Frame grabber as a separate process** (`serpent/frame_grabber.py`): grabs the window region with
  `mss` at a fixed FPS, runs an optional transformation pipeline string
  (`"RESIZE:100x100|GRAYSCALE|FLOAT"`, `frame_transformation_pipeline.py`) and pushes raw bytes into a
  Redis list trimmed to `buffer_seconds × fps` frames. Agents read frames by index
  (`FrameGrabber.get_frames([0, 4, 8, 12])`), so they always have recent history for motion/difference.
- **Main loop** (`serpent/game.py: play()`): `GameFrameLimiter(fps)` → `grab_latest_frame()` →
  if the window is focused call `game_agent.on_game_frame(frame, frame_pipeline)`, else call
  `on_pause()` once and sleep. So focus-pausing was there from the start.
- **`GameFrame`** (`game_frame.py`) lazily caches half/quarter/eighth resolution, grayscale and SSIM
  variants, plus `difference(previous)` and `compare_ssim(previous)`.

### Recognition

- **Sprites** (`sprite.py`, `sprite_identifier.py`): a sprite stores *signature colours*; identification
  modes: `SIGNATURE_COLORS` (set intersection of colour sets), `CONSTELLATION_OF_PIXELS` (a handful of
  exact pixel positions/colours), `SSIM`. Cheap and robust for pixel-art games.
- **Context classification** (`machine_learning/context_classification/`): a Keras InceptionV3 /
  Xception CNN trained on frames collected per "context" (`COLLECT_FRAMES_FOR_CONTEXT` frame handler)
  to answer "which screen am I on" (menu, level, game over).
- **OCR** (`serpent/ocr.py`): finds text candidates with a gradient + Otsu + morphological closing,
  upscales each crop 10×, binarises, runs Tesseract; `locate_string` allows fuzzy match by edit distance.
- **Object recognition** wrapper for Luminoth; RL agents in `machine_learning/reinforcement_learning/`.

### Input and debugging

`input_controllers/native_win32_input_controller.py` (SendInput with scan codes, interpolated mouse
moves, `click_sprite`, `click_string`), `pyautogui_input_controller.py`. `input_recorder.py` records
human input aligned with frames (for imitation datasets). The **visual debugger**
(`visual_debugger/visual_debugger.py`) is a separate window fed through Redis "buckets" where agent code
pushes intermediate images (masks, crops).

### Strengths and limits

Good ideas: frame grabber decoupled from the agent with a history buffer; frame-variant caching; named
screen regions on the game class; a separate visual-debugger channel; dataset collection handlers built
into the agent. Limits: heavy infrastructure (Redis + Crossbar) for what is a single-machine loop, dated
dependencies, no timeout/retry abstractions at all, effectively unmaintained.

---

## 4. play-game-with-computer-vision (paulonteri)

The whole bot is `src/game.py` (~100 lines) plus 7 PNG templates. Loop forever: for each valuable
(`cash.png`, `star.png`, `key.png`) grab the full monitor with `mss`, `cv2.matchTemplate(...,
TM_CCOEFF_NORMED)`, take points above 0.7 with `np.where`, click the first one with `pyautogui.click`,
sleep 0.3 s; then do the same for every popup close button (`close.png`, `close_big.png`,
`continue_level.png`, `yes_close_offer.png`).

Worth noting:

- The "close any popup after each action" sweep is the simplest form of MAA's JumpBack interrupt.
- It divides coordinates by `screenshot.shape / monitor size`, which handles the macOS Retina 2× case.
- Pitfalls visible in the code: no non-maximum suppression (`np.where` returns many neighbouring pixels of
  the same hit, so `number_of_clicks > 1` would click the same item repeatedly), no ROI, templates are
  reloaded from disk on every call, fixed sleeps, no stop key (`pyautogui.FAILSAFE = False`).

Useful as the minimal baseline: it shows how far plain template matching goes for a static 2D UI, and
exactly which pieces the frameworks add.

---

## 5. Coc-Auto-Farm (anugrhaswi)

### Purpose and stack

Clash of Clans resource farming on LDPlayer. Python 3.10+, Tkinter GUI, `ultralytics` YOLO (`models/best.pt`,
6 MB), EasyOCR, OpenCV, ADB. Well documented (`docs/ARCHITECTURE.md`, `CONFIGURATION.md`,
`TROUBLESHOOTING.md`).

### Architecture

`docs/ARCHITECTURE.md`:

- **ADB-only capture and input** (`adb.py: EmulatorAdb`): `adb exec-out screencap -p` and
  `adb shell input tap`, so the emulator can be minimised or in the background. The device is chosen by ADB
  port only.
- **Two kinds of screen objects** (the main design decision): fixed buttons (attack, find, next,
  surrender, confirm, return home…) are *calibrated once* by clicking them on a screenshot
  (`calibrate.py`) and stored as normalised 0..1 coordinates in `settings.json`; YOLO + OCR are used only
  for things that move per base (storages, resource values, post-battle loot). There is deliberately no
  YOLO fallback for buttons: "button layout changes … never require model retraining".
  `pinpoint.py` draws a crosshair on a live screenshot to check a coordinate.
- **Vision** (`vision.py: VisionManager`): lazy model load at Start (no cold-start stall mid-raid);
  `detect_with_details()` returns `{class: [{center, bbox}]}`; `read_number()` upscales crops shorter
  than 64 px, converts to grayscale, runs EasyOCR with an allow-list `0123456789.,KMBkmb`, then
  `parse_loot_number()` normalises "1,234,567", "650K", "1.2M".
- **Threads**: Tk main thread + one worker (`bot.py: CocBot._farm_loop`); they talk only via a
  `queue.Queue` of `{"type": "log"|"status"|...}` dicts. The worker checks `_stop_event` in every sleep
  chunk; F12 stops.

### Timing, retry, recovery

From the farm-loop description in `docs/ARCHITECTURE.md`:

- `max_retries` attempts per detection; a failed scan raises `ScanFailed` and the loop restarts from
  phase 1 (navigate) instead of killing the session.
- First resource-scan failure taps "surrender" (the row is often hidden by a dialog); later failures tap
  calibrated retry spots 1→2→3.
- A **consecutive-failure streak** counter, reset by any success, stops the session at
  `recovery.scan_restart_limit`.
- A **0-loot watchdog**: N raids in a row with zero loot (usually a desync) → notify and stop, "so a
  desync can't run silently all night".
- Post-battle scan polls until all values read non-zero or the summary is visible, keeping the *max* per
  resource across polls.
- `notify.py`: optional ntfy.sh push for errors and session end, with an emulator screenshot attached.

### Strengths and limits

A small, honest example of the "calibrated fixed UI + learned dynamic content" split, with good
watchdogs. Limits: single game, ADB-only, YOLO weights trained privately (no training pipeline in the repo).

---

## 6. TrustNTE (TrustNTE/TrustNTE)

### Purpose and stack

A C#/.NET 8 WPF (MVVM, WPF-UI) toolbox for Neverness to Everness: real-time triggers (dialogue skip,
loot pickup, monthly card, daily activity, auto-combat), independent tasks (fishing, rhythm game), a
JavaScript scripting engine (ClearScript V8), scheduler, macro recorder, developer tools, plus packet-capture
DPS meter and gacha history (SharpPcap/Npcap). Vision: OpenCvSharp4, ONNX Runtime with DirectML
(`Microsoft.ML.OnnxRuntime.DirectML`), RapidOCR (`Services/Implementations/RapidOcrService.cs`), a
custom YOLO (`Assets/NTE-CombatYOLO/Nte_RecognizeEnemy.onnx`, with the Python prototype `core.py` that
used ultralytics + PrintWindow/dxcam/WGC). Architecturally it looks like a younger sibling of BetterGI.

### Architecture

- **Capture loop** (`Services/Implementations/AutomationService.Workflow.cs`): capture → normalise to a
  logical 1080p frame (`NteRenderContextManager.SyncNteRenderFrame`; it logs a warning when the client
  aspect ratio drifts more than 0.05 from 16:9, since template matching then degrades) → game supervisor
  check → hand a clone of the frame to (a) the preview window, (b) the combat debug window, (c) the
  business triggers. Each consumer is guarded by `Interlocked.Exchange(ref _isBizRunning, 1)`: if the
  previous frame is still being processed, the new frame is **dropped** for that consumer instead of queued.
- **Triggers** (`Services/Triggers/ITaskTrigger.cs`, `TriggerManager.cs`): each trigger implements
  `OnCapture(Mat, scale)` and `DrawDebug(Mat)`. A `TriggerClass` separates **Guardian** triggers
  (never take input; disconnect detection etc., always run) from **Reactive** ones (press keys; skipped
  while any sequence task runs). `Dispatch` also has explicit yield rules (dialogue trigger yields while
  the daily-activity flow is open, so it doesn't press Esc on that panel) and accumulates per-trigger
  timing into a report (`FlushTimingReport`).
- **Task lanes** (`Services/TaskLaneCoordinator.cs`): starting a user task first stops the scheduler and
  other user tasks (bounded 2 s wait), "first started wins".
- **Game supervisor** (`Services/Game/GameSupervisorService.cs`): states Idle / Launching / Updating /
  Running / Reconnecting / Restarting / Failed; template-matches the disconnect "Retry" button in an ROI
  and clicks it; restarts a crashed game up to `MaxRestartAttempts = 3` with 15 s delay, then gives up
  and asks for a human.
- **Input router** (`Services/Implementations/InputRouter.cs`, `Helpers/Input/InputDriveType.cs`): three
  drives, Physical (SendInput), Background (window messages), Trick (a hybrid). Coordinates are logical
  1080p and mapped per call (`CoordinateMapper.LogicalToClient`). A **held-key ledger** records, for
  every key/mouse button that is down, *which drive actually sent the down event*, so `MouseUp`/`KeyUp`
  and `ReleaseAllHeldKeys` always release through the same channel ("never Down/Up mismatched"), and the
  ledger entry is written only after a successful send.
- **State machines from observation** (`Services/Fishing/FishingStateMachine.cs`): every frame derives a
  "real-time state" from what is visible (bars present → Control; otherwise analyse the scene: fish
  result, cast rod, start, interact; toast "bait empty" → sell-and-buy branch) and switches to it, with a
  miss tolerance (`_barMissCount > BarMissTolerance`), a 2.5 s grace period after entering Control, and a
  stuck rule (Control for 5 s without bars → back to Interact). Frame delay differs per state (fast while
  controlling, slow while idle).
- **YOLO** (`Services/Implementations/OnnxYoloService.cs`): ultralytics-compatible letterbox (grey 114
  padding), blob 1/255, output decoding, NMS at IoU 0.45, CPU or DirectML GPU chosen at runtime.
  `AutoCombatTrigger.cs` loads the model lazily, filters classes ("target", "LV") and logs a periodic
  diagnostic line (YOLO hit rate over the last N frames).
- **Scripting** (`Services/Scripting/JsVisionApi.cs`): `Find(template, threshold)`, `WaitFind(template,
  timeoutMs, intervalMs)`, `Pixel`, `Ocr`, `OcrRegion`, `BarRatio(x, y, w, h, color, tolerance)` (fill
  fraction of a coloured bar), `SaveShot`, with a `StopRequested` hook.

Two details seen in code worth flagging: `ScreenCapturer.Capture` maps the "WGC" mode to
`PrintWindow(hWnd, 3)` (PW_RENDERFULLCONTENT), not to the Windows Graphics Capture API, and falls back to
PrintWindow when a capture comes back empty.

### Strengths and limits

Good, concrete patterns for a real-time game: guardian vs reactive triggers, frame dropping, held-key
ledger, observation-driven state machine with tolerances, supervisor with bounded restarts. Limits:
C#/WPF, tied to one game, much of the code and comments are Chinese, no licence file reported.

---

## 7. Comparison

| | MaaFramework | ok-script | SerpentAI | play-game-cv | Coc-Auto-Farm | TrustNTE |
|---|---|---|---|---|---|---|
| Kind | framework | framework | research framework | script | single-game bot | single-game toolbox |
| Language | C++ core, Python/JS/C# bindings | Python | Python | Python | Python | C# |
| Flow model | JSON node graph: ordered `next`, `on_error`, `[JumpBack]`, anchors | `BaseTask.run()` + periodic `TriggerTask`s on one executor | per-frame handler callback | infinite loop | worker loop with phases | per-frame triggers + independent tasks + state machines |
| Waiting | `timeout` + `rate_limit` per round, `wait_freezes` (pixel stability) | `wait_until(cond, time_out, settle_time)` | none (fixed FPS) | `sleep(0.3)` | polls with retries | `WaitFind`, per-state frame delay |
| Template match | yes (+green mask, multi-template, sort/index) | yes (COCO-authored, position+variance, anchor scaling) | sprites (colour sets, pixel constellations, SSIM) | yes (basic) | no (calibrated coords) | yes |
| Feature match | SIFT/KAZE/AKAZE/BRISK/ORB | – | – | – | – | – |
| Colour | `ColorMatch` RGB/HSV/GRAY, largest blob | `calculate_color_percentage` | signature colours | – | – | `BarRatio`, colour ROIs |
| OCR | PaddleOCR ONNX (+WeChatOCR), regex, numeric condition, replace | onnxocr / paddle / rapid / dgocr, regex, text fixes | Tesseract | – | EasyOCR + allow-list | RapidOCR |
| Neural nets | ONNX classify + YOLOv8/11 detect | YOLO integration | Keras CNN context classifier, RL | – | ultralytics YOLO | ONNX YOLO (DirectML) |
| Resolution | resize to 720p short side | per-feature anchor scaling from reference res | fixed window region | Retina divide | normalised coords | logical 1080p, warns off 16:9 |
| Win capture | GDI, WGC FramePool, DXGI, PrintWindow, ScreenDC; pseudo-minimise | WGC, BitBlt, DXGI, child session | mss | mss | – (ADB) | PrintWindow, BitBlt, screen |
| Win input | Seize/SendInput, Send/PostMessage (+cursor/window tricks), Interception, synthetic touch | PostMessage, pydirect, pynput, child session | SendInput | pyautogui | – (ADB) | SendInput, messages, hybrid; held-key ledger |
| Android | ADB, minitouch, Maatouch, emulator shared memory | ADB, MuMu IPC | – | – | ADB | – |
| Debugging | save_draw, save_on_error, callbacks, debugger/editor/log analyser, record/replay controllers | overlay, template GUI, screenshot tests, MCP run dirs | Redis visual debugger, dashboard | commented-out imshow | log every tap, pinpoint tool, ntfy screenshots | live preview, combat debug view, timing report, dev tools |
| Activity | very active | very active | dead since 2020 | done | active | active |

---

## 8. Lessons for our bots

### What w3bot already does that the frameworks also do

- **Fractions of the client area** for every UI position (`w3bot/vision.py` header: "The classic UI
  stretches with the window, so fractions hold at any size"). Same idea as Coc's normalised calibrated
  coordinates and MAA's/TrustNTE's single logical resolution. No change needed; War3's classic UI stretches,
  so ok-script's edge-anchored scaling is unnecessary here.
- **Focus guard, release-all, instant stop** (README "Sharing the PC"): matches SerpentAI's focus pause,
  ok-script's `check_enabled()`/`TaskDisabledException`, TrustNTE's `ReleaseAllHeldKeys`. w3bot's
  `Stopped(BaseException)` is the same design as ok-script's exception-based stop.
- **OCR debouncing**: `Bot.step()` ignores a 1000+ jump in gold/wood unless it repeats. MAA's `replace` /
  `condition` and ok-script's text-fix table are the declarative versions of the same defence.
- **Remote control + hot patch** (`server.py`, `ctl.py`, `{"cmd":"hotpatch"}`): very close to ok-script's
  MCP loop (`screenshot`, `run_task`, `reload_tasks`, per-run logs). We built the same thing by hand.
- **Confirming by observation**: placement accepted when the command card shows only Cancel; camp cleared
  only when its marker is gone twice in a row. That is TrustNTE's "derive state from the frame, with
  tolerance" pattern.

### Concrete ideas to borrow (roughly in order of value for effort)

1. **A `wait_until` helper with settle time, used instead of fixed sleeps.** `bot.py` has 78 `sleep(`
   calls and `menu.py` 9. Port ok-script's `wait_condition` almost literally:
   `wait_until(cond, timeout, pre_action=None, settle=0, interval=0.1)` → capture, evaluate, require the
   result to hold for `settle` seconds, run `pre_action` (e.g. re-press the key) between tries, return the
   result or `None`. Use it after selecting a building (wait until `selected_name()` reads the expected
   name), after placement clicks (wait until `in_placement_mode()` changes), and in menus. Add MAA's
   `wait_freezes` variant (template-match a textured ROI against the previous frame until stable) for
   "panel finished sliding in". Every wait raises `Stopped` on stop, like ok-script's `sleep()`.

2. **Declarative recognition specs.** Gather each recognised thing into one table, MAA-node style:
   `{"name": "card_cancel", "roi": (...), "kind": "color"|"ocr"|"template", "params": {...},
   "expected": "...", "threshold": ...}`, with a single `recognize(img, spec) -> Hit(box, score, text)`.
   Benefits: one place to tune thresholds; specs can be dumped into debug images automatically (point 3);
   specs can be tested offline (point 4). The BetterGI notes already list this as "worth considering".

3. **Annotated debug images on every miss.** MAA's `save_draw` / `save_on_error` and ok-script's
   `emit_draw_box` + overlay: draw the ROI (blue) and hits (red) with names and scores. w3bot saves a plain
   screenshot every 8 s (`save_debug`). Cheap upgrade: when a wait times out or a confirm fails, save the
   frame with all specs that were evaluated drawn on it, plus a JSON line with their scores. A live overlay
   (ok-script `ok/ui/overlay/win32_gdi.py`, a click-through layered window) is possible later, but the
   window must not cover the minimap or command card.

4. **Offline regression tests from saved screenshots.** ok-script's `TaskTestCase.set_image()` and MAA's
   Dbg/Replay controllers show the value. `w3bot/logs/` already holds hundreds of real frames. Pick ~30
   (menus, placement mode, under construction, each minimap state, victory/defeat), record the expected
   outputs of `vision.py` functions, and run them with pytest. All colour-mask and minimap code is pure
   numpy/OpenCV and would run on the Mac; only Windows OCR needs the PC (or a recorded OCR stub). This
   catches threshold regressions before a 40-minute game does.

5. **Interrupt handlers checked before the main step (MAA `[JumpBack]`, TrustNTE Guardian triggers).**
   Give `step()` a short ordered list of *guards* that run first on each frame and may take over:
   victory/defeat dialog, F10 menu or chat box open, "not enough gold/food" message, toast covering the
   card, camera not parked. Each guard returns "handled" or "not mine". This replaces ad-hoc checks spread
   through `bot.py` (e.g. `endcheck` every 5 s) and matches the "return to normal game view" recovery that
   BetterGI-notes.md lists as not done yet. Keep a clear split like TrustNTE: guards that only observe
   (always run) vs guards that press keys (never while a multi-step routine like building placement holds
   the input).

6. **Watchdogs and streak counters (Coc-Auto-Farm, TrustNTE supervisor).** Add: "no economic progress"
   (gold+wood+food unchanged for 3 min while not defending) → save annotated frame, re-park camera, re-run
   setup checks; "N consecutive failed placements" → stop building that kind for a while; War3 process gone
   → bounded restart via `menu.py` (TrustNTE uses max 3 attempts, 15 s apart, then gives up and reports).
   Optionally push a phone notification with the screenshot on error/finish (Coc's `notify.py` uses
   ntfy.sh; only if the user wants outbound notifications).

7. **A held-key ledger (TrustNTE `InputRouter`).** `winio.release_all()` releases everything; a ledger of
   what is actually down (and since when) also lets the focus guard release exactly those keys before
   pausing, and log a warning if a key has been held unexpectedly long (e.g. Shift stuck after an
   exception during shift-queued orders).

8. **Calibration tool instead of hand-measured fractions (Coc `calibrate.py`, `pinpoint.py`).** A small
   script that opens a saved frame, lets you click/drag ROIs by name and writes the fractions into the spec
   table, plus a "pinpoint" mode that draws given fractions on a frame. Useful when moving to another War3
   version or the Reforged UI, and for building the test fixtures in point 4.

9. **Frame handling (SerpentAI, TrustNTE).** Keep the last few frames with timestamps in a ring buffer so
   checks like "marker gone twice in a row" or "health bars moving" can compare frames without re-capturing;
   cache derived images per frame (SerpentAI's `GameFrame` half-res / grayscale; ok-script's per-frame
   `scene` cache) so several detectors don't recompute HSV of the same image. If a separate observer thread
   is ever added, drop frames when busy (TrustNTE `Interlocked.Exchange`) rather than queueing them.

10. **Only if needed: learned detectors.** w3bot finds units through health bars and colour masks. If that
    stops scaling (e.g. telling footmen from riflemen, finding enemy heroes), the cheapest proven route in
    these repos is a small YOLOv8/11 model exported to ONNX (Coc uses ultralytics directly; TrustNTE and
    MaaFramework run ONNX). `observe.py` already saves frames from AI-vs-AI games, which is exactly the
    dataset source; labelling is the real cost. SerpentAI's CNN context classifier ("which screen am I on")
    is overkill for War3, where OCR of a few texts identifies every menu.

11. **Background play (MaaFramework, ok-script).** Today w3bot uses mss (screen region, so the window must
    be visible) and SendInput (needs focus, moves the real cursor), which is why it shares the PC by taking
    turns. The frameworks offer three escapes, none verified for War3 1.24–1.27 here:
    - background capture via Windows Graphics Capture / PrintWindow (MAA `FramePool`/`PrintWindow`,
      ok-script `WGC`), which also survives a covered window;
    - background input via `PostMessage` (MAA, ok-script) or MAA's `PostMessageWithCursorPos` /
      `AnchoredTouch` variants. Whether War3's classic engine accepts posted mouse/keyboard messages, and
      whether its camera/edge-scroll logic reads the real cursor, would need a quick experiment;
    - ok-script's child session: the game runs in a second Windows session of the same user, so input there
      never touches the user's mouse. It needs Windows Pro and a password account, and is the most promising
      way to let w3bot and the user (or BetterGI) use the PC at the same time. Worth a test on the PC.

### Would porting to MaaFramework or ok-script make sense?

**MaaFramework: no for the bot, maybe for the menus.** The pipeline fits `menu.py`'s job exactly
(press S/G, wait until the next screen is recognised, retry, recover), and its OCR conditions, JumpBack
interrupts and debugger would make those flows easier to maintain. But the game itself (economy counts,
build order, waves, creeping, hero safety, defence mode) is continuous state and timing logic; in MAA it
would all be `Custom` recognition/actions in a Python agent, i.e. the existing `bot.py` wrapped in an
extra process and a C++ runtime, with Windows OCR replaced or called from custom code. Its Win32 `Seize`
input is the same SendInput + foreground approach w3bot already uses. The cost (new runtime, JSON
assets at a 720p reference, agent IPC) isn't worth it for one game with a menu flow of a few screens.
Copy the *semantics* (ordered candidates, per-round rate limit, timeout → on_error, JumpBack, wait_freezes,
save_draw) into Python instead.

**ok-script: not a full port, but the closest fit and worth mining.** It is Python, has the same "task
+ triggers + cooperative stop" shape, and its MCP loop mirrors our Mac→PC control server. Porting would
mean turning `Bot` into a `BaseTask` whose `run()` loops `step()` (or splitting guards into
`TriggerTask`s), and replacing `winio` with ok-script's capture/interaction back-ends. Gains: WGC/BitBlt
capture, PostMessage and child-session input, overlay, template tooling, screenshot tests, a GUI. Costs:
a large dependency with a Qt-first design, re-plumbing our SSH/`server.py` workflow (its MCP server binds
to loopback, so it would need an SSH tunnel), and Commons-Clause licensing (fine for personal use). Since
w3bot's recognition is colour masks and Windows OCR rather than templates, its strongest feature (COCO
template management) helps us little. Recommended: keep w3bot standalone, borrow `wait_condition`,
`sleep()`-with-checks and the screenshot test harness ideas, and run a separate experiment with
ok-script's child session (or MAA's background capture/input methods) to see whether War3 can run
without owning the user's mouse. If that works, using ok-script's capture + interaction classes as a
library inside w3bot is a smaller step than a port.

**For Genshin**, BetterGI already covers what these frameworks offer (its own trigger/task split, capture
methods, recognition objects); nothing here suggests replacing it. ok-script-based projects for other
miHoYo-style games (ok-wuthering-waves) and TrustNTE show the same architecture BetterGI uses, which
confirms the patterns in `../1-Game/1-Genshin/BetterGI-notes.md` are the common ones.

---

## File index (for re-reading)

Repos are in the scratchpad clone directory under `repos/<name>`.

- MaaFramework: `docs/en_us/3.1-PipelineProtocol.md` (pipeline, recognition, waits),
  `docs/en_us/2.4-ControlMethods.md` (capture/input methods), `docs/en_us/1.3-Custom&Agent.md`,
  `source/MaaFramework/Task/PipelineTask.cpp` (main loop), `source/MaaFramework/Task/Component/ActionHelper.cpp`
  (wait_freezes), `source/MaaFramework/Vision/*` (matchers, OCR), `source/MaaFramework/Controller/ControllerAgent.cpp`
  (resize), `source/MaaWin32ControlUnit/{Input,Screencap}/*`, `source/MaaReplayControlUnit/ReplayRecording/ReplayController.cpp`,
  `source/binding/Python/maa/{context,controller}.py`, `sample/resource/default_pipeline.json`.
- MaaPracticeBoilerplate: `assets/interface.json`, `assets/resource/pipeline/my_task.json`, `agent/*.py`.
- ok-script: `README_en.md`, `docs/architecture.md`, `docs/mcp.md`, `docs/feature-crops.md`,
  `docs/template_matching_design.md`, `docs/en/child-session.md`, `ok/task/task.py`, `ok/task/TaskExecutor.py`,
  `ok/feature/FeatureSet.py`, `ok/device/capture_methods/*`, `ok/device/interaction_methods/{post_message,genshin}.py`,
  `ok/ui/overlay/win32_gdi.py`, `ok/test/TaskTestCase.py`, `main.py`.
- SerpentAI: `serpent/frame_grabber.py`, `serpent/game.py`, `serpent/game_agent.py`, `serpent/game_frame.py`,
  `serpent/sprite_identifier.py`, `serpent/ocr.py`, `serpent/frame_transformation_pipeline.py`,
  `serpent/visual_debugger/visual_debugger.py`, `serpent/templates/*`.
- play-game-with-computer-vision: `src/game.py`, `README.md`.
- Coc-Auto-Farm: `docs/ARCHITECTURE.md`, `vision.py`, `adb.py`, `calibrate.py`, `notify.py`.
- TrustNTE: `Services/Implementations/AutomationService.Workflow.cs`, `Services/Triggers/{ITaskTrigger,TriggerManager,AutoCombatTrigger}.cs`,
  `Services/Implementations/{InputRouter,OnnxYoloService,CoordinateMapper}.cs`, `Services/Fishing/FishingStateMachine.cs`,
  `Services/Game/{GameSupervisorService,ScreenCapturer}.cs`, `Services/Scripting/JsVisionApi.cs`, `Services/TaskLaneCoordinator.cs`.
