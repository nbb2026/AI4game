# 05 — Vision-language game agents and computer-use agents

These notes cover eight open-source projects that play games or operate a computer from screenshots with
large models. For each one: how pixels become actions, how fast that is, and what hardware it needs. The
last section says which parts could help our own bots: w3bot (Warcraft III, rule-based: screenshots + OCR +
colour masks + SendInput) and BetterGI (Genshin).

**How this was studied.** Each repo was shallow-cloned on 2026-11-30 and read only. Nothing was installed,
run or downloaded (no model weights). Paths below are relative to each repo's root, e.g.
`NitroGen/nitrogen/game_env.py`. Where the code doesn't hold a number (dataset size, benchmark scores), it
comes from the project's README or paper, and the source is named. Model names such as "GPT-5.6-Sol" or
"Qwen3.8-27B" are copied as those repos and papers print them.

Three different designs turn up:

| Design | Pixels → action | Examples here |
|---|---|---|
| **A. End-to-end policy (VLA)** | A frame goes into one network, and a chunk of controller or keyboard/mouse actions comes out | NitroGen, Gamer |
| **B. Harnessed general VLM** | Screenshot → perception text → reasoning → a structured action, which code then executes | GamingAgent, Cradle, GameWorld's "general" agents |
| **C. Planner + grounder** | An LLM decides "click the OK button", and a separate grounding model returns (x, y) | Agent-S, UI-TARS, cua's composed loops |

---

## 1. MineDojo/NitroGen — a gamepad foundation model trained on internet videos

**What it is.** A 500M-parameter model that sees a game frame and outputs gamepad actions. It is trained by
behaviour cloning on internet gameplay videos. The README warns that it "can only see the last frame" and is
"a fast-reacting system-1 sensory model". It does no long-horizon planning, does not play games end to end,
and does not handle completely unseen games without post-training (`NitroGen/README.md`). The repo holds
inference code only, about 3k lines: no training code and no dataset tooling.

### Model (code)
- **Vision encoder:** SigLIP. The config default is `google/siglip-large-patch16-256`, and the paper says
  SigLIP 2 (`nitrogen/flow_matching_transformer/nitrogen.py:42`). The last encoder layer and the head are
  handled specially when the tower is frozen (lines 293–312).
- **Action head:** a diffusion transformer (DiT) trained with **flow matching**. `get_action()` starts from
  Gaussian noise of shape `(action_horizon, action_dim)` and runs `num_inference_timesteps` Euler steps:
  `actions = actions + dt * pred_velocity` (`nitrogen.py:568–640`). The paper says 16 steps, and more
  gave no measurable gain. `get_action_with_cfg()` adds classifier-free guidance between a game-conditioned
  pass and an unconditioned one.
- **Tokens:** each frame becomes 256 visual tokens (`mm_tokenizers.py:87`), plus an optional **game-ID token**
  (`_GAME_ID_TOKEN`). At server start you choose a game from the training mapping, or leave it empty for
  unconditional play (`inference_session.py:from_ckpt`).
- **Context:** `frame_per_sample = 1` by default (`nitrogen/cfg.py`). The paper says extra past frames gave
  no benefit.
- The model is described as adapted from NVIDIA GR00T N1, with the language and state encoders removed
  (paper, model section). The commented-out `text_model` / `state_encoder` calls in `nitrogen.py` show where
  they were.

### Action space
- **Gamepad only.** `nitrogen/shared.py` lists 21 button channels (`BUTTON_ACTION_TOKENS`: D-pad, ABXY as
  NORTH/SOUTH/EAST/WEST, shoulders, triggers, thumbs, START/BACK/GUIDE, …). There are also two 2-D joysticks.
- Joysticks are scaled to [0, 1] for the model and back to [-1, 1] on decode. Buttons are thresholded at 0.5
  (`mm_tokenizers.py:216–256`). `scripts/play.py` turns axes into ±32767 and triggers into 0–255.
- START/GUIDE/BACK are zeroed unless `--allow-menu` is set (`play.py`), so the model can't open menus.
- Output is an **action chunk**: the paper says 16 steps. `play.py` executes each step for one 60 fps frame.

### Training data (paper)
- About **40,000 h** of gameplay from **1,000+ games**, filtered from 71,000 h of video by 818 creators.
- Labels come from videos that show a **gamepad input overlay**. About 300 controller templates are matched
  with SIFT/XFeat. A SegFormer, trained on 8M synthetic frames, reads joystick position (11×11 grid) and
  button state from pairs of consecutive frames. Reported accuracy: joystick R² ≈ 0.84 and button frame
  accuracy ≈ 0.96. Chunks with mostly idle input are dropped, and the overlay is masked out of the frames.

### Runtime loop (code): how it hides latency
`scripts/play.py` with `nitrogen/game_env.py`:
1. The server (`scripts/serve.py`) loads the checkpoint onto `cuda` with bf16 autocast and answers over
   **ZeroMQ** REQ/REP on port 5555. It can run on Linux, but the game must be on Windows.
2. The client captures the game window with **dxcam** (the DXGI Desktop Duplication API), resizes the frame
   to **256×256**, and sends it.
3. **The game is frozen while the model thinks.** `GamepadEnv` injects **xspeedhack** into the game
   process (`speedhack_client = xsh.Client(process_id=…)`). `pause()` calls `set_speed(0.0)`.
   `perform_action()` sets the virtual pad, unpauses, busy-waits one step (`1/(env_fps*game_speed)`),
   and pauses again (`game_env.py:509–527`). So the model's inference time never matters to the game.
4. Actions go out through **vgamepad**, a virtual Xbox 360 or DS4 controller (ViGEm driver).

The paper confirms that evaluation is synchronous, with the game frozen during prediction, and leaves
real-time play to future work. It reports **no latency or hardware figures**. Without the pause, a 16-step
chunk at 60 fps covers about 267 ms of game time. That is my arithmetic, not a measured figure, and real-time
play would need inference faster than that.

### Evaluation (paper)
- 30 tasks across 10 commercial games (5 2D, 5 3D): combat, navigation and game-specific tasks. Success is
  judged by **human raters**. Zero-shot results are per-game bars only.
- Fine-tuning on unseen games: about 10% relative gain on an isometric roguelike and about 25% on a 3D
  action RPG. In a low-data (30 h) setting, the gain reaches 52% on combat but only about 5% on
  game-specific tasks.
- Stated limits: no planning or language; data skewed toward gamepad action games; keyboard- and
  mouse-heavy genres such as strategy are underrepresented.

---

## 2. RainBowLuoCS/Gamer — a real-time keyboard/mouse VLA (miHoYo, Honkai: Star Rail)

**What it is.** The repo is a README and a placeholder `streaming-vllm/readme.md` (18 files, **no code
yet**). The serving engine is marked "Coming soon" in the TODO list. What follows comes from `Gamer/readme.md`
and the paper (arXiv 2611.18397).

### Model and training (paper)
- **Backbone:** Qwen3-VL-8B is the main policy (Sec. 7.1). Streaming-vLLM supports Qwen3-VL from 2B to 32B,
  Qwen3.5 from 0.8B to 27B, and MoE variants (30B-A3B, 35B-A3B) (Sec. 5.2).
- **Three stages** (readme "Method Overview"):
  1. **Continued pre-training (CPT).** About 2.4K h of public keyboard/mouse gameplay (VPT, D2E, OpenP2P)
     makes up 85% of tokens. The other 15% is general vision-language and embodied data. Honkai: Star Rail
     recordings add about 332 h of aligned clips, out of 11K h raw.
  2. **Sparse-reasoning SFT.** About 1K h of HSR trajectories, annotated by a frontier model with reasoning
     at the operation, subgoal and task levels, and with memory summaries.
  3. **TA-GRPO online RL.** Long rollouts are cut into segments linked by memory summaries. Rewards are
     verifiable outcomes read from **engine-side game state**, with no learned reward model. Later steps get
     more weight. Each iteration runs 128 rollouts in groups of 8 across 32 parallel game environments.
- **Action labels** come from recorded keyboard and mouse events, with timestamps corrected (Sec. 6.1). This
  is device logging, not labels inferred from video as NitroGen does.

### Action format (readme "Action Format")
Each model call plans **200 ms = 6 steps of about 33 ms** (about 30 Hz control). Observations are sampled
every 200 ms, with a 20-frame local history (paper Sec. 7.1).
```text
<think></think><|action_start|>X Y Z ; g1 ; g2 ; g3 ; g4 ; g5 ; g6<|action_end|>
```
- `X Y`: **relative** mouse displacement for the whole chunk, in thousandths of screen width and height,
  clipped to ±1000. `Z`: wheel notches, ±5.
- `g1…g6`: keys held during each 33 ms step, at most 4 per group. A key in consecutive groups stays held,
  and an empty group releases everything.
- Key naming avoids digit tokens: `0–9` become `zero…nine`, `F1–F12` become `One…Twelve`, and mouse buttons
  are `LB/RB/MB`.
- **Sparse thinking:** `<think>` is usually empty. The system prompt says to think "only when the situation
  changes significantly". The full prompt template is in the readme.

### Memory and serving (readme "Streaming-vLLM", paper Sec. 3–5)
- The context holds short-term recent rounds. At compaction time the policy writes a **memory summary**
  (about one every 16 s, per Sec. 6.3), the oldest rounds are dropped from the KV cache, and the retained
  keys get an "incremental RoPE refresh".
- **Speed tricks:** a finite-state machine proposes the fixed format tokens (speculative decoding, verified
  by the model). The first action block is dispatched before the rest has decoded. Requests are scheduled
  around action deadlines.
- **Latency:** Qwen3.5-35B-A3B on H200 went from 1306 ms per request (TP1) to **65 ms (TP4)**. On one H200,
  Streaming-vLLM answers a query in 0.08 s for Qwen3-VL-8B. The RL serving pool was **64 H200 GPUs**
  (Sec. 7.1). Nothing describes a consumer-GPU or edge setup.

### Results
- Held-out HSR tasks (readme): two side quests at 34.4/47.9% after CPT, 72.2/69.1% after SFT, and
  **80.0/83.6%** after RL. Minigame macro-average: 15.0% → 39.2% → 49.7%.
- **Real-time vs time-paused** (paper Table 5) is the most useful table for us. On MCU (Minecraft), a
  frontier API model ("GPT-5.6-Sol") scores 8.7 in real time, **73.3 points below** its score with the game
  paused. Claude-Opus-5.0 scores 8.7 (−48.0). Gamer-35B-A3B-CPT scores 65.3 (+18.6). Across the four public
  benchmarks the frontier API models average 12.7–17.6 in real time, and the two Gamer CPT models average 29.5 and 31.5.
- **Released:** only the inference engine (pending) and the CPT scaling checkpoints. The HSR data and the
  models trained on it are not released (paper Table 1).
- Limitations (Sec. 10): serving cost, and reasoning as a bottleneck. The authors propose pairing a large
  deliberative model with a fast reactive one.

---

## 3. lmgame-org/GamingAgent — harness modules + lmgame-Bench + "computer-use" game agents

Two parts: **lmgame-bench**, which evaluates models in Gym/Retro environments with the harness on or off,
and **computer_use/**, scripts that play live on your PC.

### The harness (`gamingagent/agents/base_agent.py`, `gamingagent/modules/`)
- `harness=False` → `BaseModule` only: one VLM call per step, from observation to action.
- `harness=True` → `PerceptionModule` → `MemoryModule` → `ReasoningModule`. Some games, such as Pokémon,
  force a minimal harness (`base_agent.py:96–100`).
  - **Perception** (`perception_module.py`): `observation_mode` is `vision`, `text` or `both`. Optional
    "scaffolding" such as `draw_grid_on_image` (`tools/utils.py:56`) draws a green coordinate grid over the
    screenshot. Its prompt asks for a structured JSON description and says "Do not suggest moves".
  - **Memory** (`memory_module.py`): a rolling trajectory capped at `max_memory`, 10 in the Tetris config. An
    LLM writes a **reflection** each step ("Was the last move effective? …"), and an optional **summary**
    replaces older entries.
  - **Reasoning:** returns `thought: … move: <action name>`, chosen from a fixed list of legal action names.
- Each game has `gamingagent/configs/<game>/config.yaml` (model, harness flags, max steps) and
  `module_prompts.json` (all prompts).
- **Caveat:** "text" observations often come from the game backend, not the pixels. Tetris passes the board
  matrix as text, and Pokémon Red has a RAM reader (`envs/custom_06_pokemon_red/memory_reader.py`). Some
  harness gains therefore come from privileged state.

### Live "computer-use" agents (`computer_use/games/*`)
- They capture with `pyautogui.screenshot(region=…)`, send the frame to a hosted model, and the model replies
  with **Python pyautogui code, which is then `exec()`'d** (`tetris/workers.py:482`,
  `superMario/workers.py:85`).
- **Latency workaround:** several staggered worker threads, each planning a few seconds of play.
  `num_threads = api_response_latency_estimate // (control_time + concurrency_interval)`, and the default
  latency estimate is **6 s** (`tetris/tetris_agent.py`). A "speculator" thread writes planning hints.
- The games are slowed to suit: the Tetris prompt says pieces fall "approximately 1 grid unit every 3
  seconds". The Mario prompt warns that Mario's position "most likely has moved forward when the generated
  code gets to execute".
- **Board reading:** the screenshot is cropped into 5×5-cell patches. A VLM turns each patch into a 0/1
  table, and an aggregator call merges them (`tetris/workers.py:103–245`).

### Findings (paper abstract, arXiv 2505.15146)
Without help, models struggle because of "brittle vision perception, prompt sensitivity, and potential data
contamination". Light perception and memory scaffolds are added for that reason. 13 models were evaluated.
RL on a single game is reported to transfer to unseen games and to planning tasks. I did not read the
per-module ablation numbers.

---

## 4. gameworld-project/GameWorld — a verifiable benchmark (34 browser games, 170 tasks)

### Design
- **Games run in Chromium through Playwright** (`env/browser_manager.py`). The full game library is a
  separate repo (GameWorld-Games).
- **Tasks are YAML** (`catalog/tasks/<game>/<id>.yaml`). Each has a `task_prompt` and an
  `evaluator_config.objective`, e.g. `reach: {metrics.pipes_passed: 3}` for Flappy Bird. The metrics are
  read from in-page game state (`env/game_state_tracker.py`, `env/task_evaluator.py`). Success is therefore
  **state-verifiable**, not judged by a model or a person.
- **Two agent interfaces** per game (`catalog/games/<game>.yaml`):
  - `computer_use_controls`: raw keys and clicks, an `allowed_keys` whitelist, `allow_clicks`, and
    `hold_duration`.
  - `semantic_controls`: named actions bound to low-level input, e.g. `flap → press_key Space 0.4 s` and
    `wait → 0.4 s`. Grid games use `cell_bindings`, which map a cell name to x/y
    (`agents/harness/semantic_controls.py`).
- **The game pauses during inference by default** (`runtime/runtime_config.py:20
  pause_during_inference: bool = True`, used in `runtime/coordinator.py:324`). The pause is implemented by
  injecting `env/browser_scripts/dynamic_speed_control.js`, which replaces `Date.now`, `performance.now`,
  `setTimeout`/`setInterval` and `requestAnimationFrame` with a scaled clock that can be stopped. It also
  supports a speed multiplier. Seeded randomness comes from `deterministic_random.js`.
- **Memory** formats (`agents/harness/memory.py`): `ttt`, `vvv`, or `vtvtvt` (interleaved
  screenshot/action, the default), over a configurable number of rounds.
- **Adapters** exist for many model families (`agents/mm_agents/*`). For example, `ui_tars_common/parser.py`
  maps UI-TARS's 0–1000 normalized points to pixels (line 246). Each run logs `interactions.jsonl`, and a
  monitoring dashboard is included (`tools/monitor`).

### Results (README leaderboard, "Fine-Control Protocol", 400-step limit)
The best entry is GPT-6.1-Terra: **55.3% success** with the computer-use interface and 61.2% with the
general one. Gemini-3.8-Flash reaches 36.5 / 42.4%. Qwen3.5-9B, a size you can run locally, reaches 14.5 /
17.7%. The paper abstract says even the best agent is "far from achieving human capabilities". The README
also reports that a visual harness (VISTA) lifted one model from 40.0% to 63.3%.

---

## 5. git-disl/awesome-LLM-game-agent-papers — survey list (taxonomy)

The list accompanies the ACM CSUR survey (arXiv 2404.02039) and is updated weekly (`README.md`).

- **By genre** (counts as printed): text-adventure 135, minecraft 60, sim-social 56, competition 51,
  communication 47, action 29, sim-embodied 17, cooperation 15, crafter 14, video-adventure 3, benchmark 6.
- **By mechanism:** training 160, planning 145, multi-agent 78, memory 44, vlm 37, self-improvement 34,
  prompting 28, tool-use 20, world-model 18, generation 11, role-play 9.
- The counts show where the field is: most work is text or turn-based. Pixel-in, real-time control is a
  small corner (action: 29, video-adventure: 3).

**Entries most relevant to us.** For all but Cradle I only read the titles, not the papers.
- **Cradle** (ICML 2024, `#video-adventure`). From the abstract: "General Computer Control" with screenshots
  in and keyboard/mouse code out, six modules, no game APIs. It played Red Dead Redemption 2 story missions
  of about 40 min, Cities: Skylines, Stardew Valley and Dealer's Life 2. This is the classic harnessed-VLM
  design (B) on commercial PC games.
- RTS: *SwarmBrain* (StarCraft II), *Large Language Models Play StarCraft II … Chain of Summarization*,
  *Hierarchical Expert Prompt … TextStarCraft II*, *LLM-PySC2*, *Memory-Augmented State Machine Prompting …
  for Real-Time Strategy Games*, *HLSMAC*. Going by the titles and environments, these work through text or
  API observations, not pixels.
- Real-time control: *Playing DOOM with 1.3M Parameters: Specialized Small Models vs LLMs for Real-Time Game
  Control* (2026/04), *Speculative Actions: A Lossless Framework for Faster AI Agents* (ICLR 2026),
  *Can VLMs Play Action Role-Playing Games? Black Myth Wukong*, *Atari-GPT*, *Street Fighter III real-time
  eval*.
- VLM perception: *See, Symbolize, Act: Grounding VLMs with Spatial Representations*, *PokeGym*,
  *Odysseus: Scaling VLMs to 100+ Turn Decision-Making via RL*, *BALROG*, *Orak*.

---

## 6. bytedance/UI-TARS-desktop (+ the UI-TARS model README)

**What it is.** An Electron desktop app plus a TypeScript SDK (`packages/ui-tars/*`) that drive a desktop,
a browser or Android with the UI-TARS VLM. The same monorepo also ships "Agent TARS", a general agent with
MCP tools.

### Agent loop (`packages/ui-tars/sdk/src/GUIAgent.ts`)
`operator.screenshot()` → build messages → `model.invoke()` → parse → `operator.execute()` → optional
`loopIntervalInMs` sleep → repeat. Each stage can be retried (`async-retry`). Limits: `MAX_LOOP_COUNT = 100`,
and only the last **`MAX_IMAGE_LENGTH = 5`** screenshots are kept in context
(`packages/ui-tars/shared/src/constants/vlm.ts`, `sdk/src/utils.ts:61–70`).

### Action space (`sdk/src/constants.ts` system prompt)
```
click(start_box='[x1, y1, x2, y2]')   left_double(...)   right_single(...)
drag(start_box=..., end_box=...)      hotkey(key='')     type(content='')
scroll(start_box=..., direction=...)  wait()  # 5 s      finished()   call_user()
```
The model writes `Thought: …` then `Action: …`. The action is a short pseudo-function call that a parser
reads; it is not executed as code.

### Coordinates (`packages/ui-tars/action-parser/src/actionParser.ts`)
- UI-TARS 1.0 outputs coordinates **normalized to 0–1000** (`DEFAULT_FACTORS = [1000, 1000]`).
- UI-TARS 1.5 is Qwen2.5-VL-based and outputs **absolute pixels on a resized image**. `smartResizeForV15()`
  rounds width and height to multiples of `IMAGE_FACTOR = 28` within `MAX_PIXELS_V1_5 = 16384·28·28`.
  Predictions are divided by the resized size to get back to the screen. The UI-TARS repo has a whole guide
  on this (`README_coordinates.md`); getting it wrong is the classic bug.
- Several point formats are accepted: `<|box_start|>(x,y)<|box_end|>`, `<point>x y</point>`, and box arrays.

### Operators (`packages/ui-tars/operators/*`)
`nut-js` (native desktop: `screen.grab()`, mouse speed 3600, a 100 ms sleep before clicks, paste for typing),
`browser-operator` (Puppeteer), `adb` (Android), and `browserbase` (remote browser).

### Model and results (bytedance/UI-TARS README)
- Open weights: UI-TARS 2B/7B/72B (SFT/DPO) and **UI-TARS-1.5-7B**. UI-TARS-2 was announced with a technical
  report. Local serving uses vLLM (`docs/archive-1.0/deployment.md`), or a Hugging Face endpoint.
- Grounding: ScreenSpot-V2 94.2 and ScreenSpot-Pro 61.6 for the full UI-TARS-1.5. The open **1.5-7B** scores
  ScreenSpot-Pro **49.6** and OSWorld 27.5, against 42.5 for the full model.
- Games: the full UI-TARS-1.5 scores 100 on 13 of 14 Poki browser puzzle games (0 on cubinko), against
  0–92 for OpenAI CUA and Claude 3.7. Minecraft: 0.42 average on 200 mining tasks, with thinking. The README
  says the released 7B "is not specifically optimized for game-based scenarios".

---

## 7. simular-ai/Agent-S — planner + grounder + reflection (Agent S3, S4)

### Agent S3 (`gui_agents/s3/`)
- A **Worker** (`agents/worker.py`) holds a **generator** LLM and a **reflection** LLM. History is trimmed
  to `max_trajectory_length = 8` screenshots (`flush_messages`). Each step the reflection agent comments on
  progress, and then the generator writes one line of code against an **Agent-Computer Interface**:
  `agent.click("the Save button in the top toolbar")`, `agent.type(...)`, `agent.drag_and_drop(...)`,
  `agent.open("app")`, and so on (`agents/grounding.py`, class `OSWorldACI`).
- That line is `eval()`'d (`utils/common_utils.py:31`). Inside, `generate_coords()` calls the **grounding
  model** with just: `"Query:{description}\nOutput only the coordinate of one point in your response."`
  (`grounding.py:230–246`). The first two numbers in the reply are scaled from the grounder's frame
  (`grounding_width/height`: 1920×1080 for UI-TARS-1.5-7B, 1000×1000 for UI-TARS-72B, per
  `gui_agents/s3/README.md`) to the screen. The result is emitted as a **pyautogui string**, which
  `cli_app.py` `exec()`s, followed by a 1 s sleep (line 215).
- **Text spans** are found with **pytesseract OCR** word boxes, not the VLM (`get_ocr_elements`). A **code
  agent** (`agents/code_agent.py`) can solve sub-tasks in Python or Bash instead of clicking.
- **Behavior Best-of-N** (`bbon/behavior_narrator.py`, `bbon/comparative_judge.py`): N full rollouts are
  run, each is turned into a narrated behaviour summary, and a judge picks the best.
- The recommended setup is a frontier API model (GPT-5) as planner with **UI-TARS-1.5-7B** as grounder on a
  Hugging Face endpoint.
- Results (README): OSWorld **66%** for S3 alone and **72.6%** with bBoN (human ≈ 72%). WindowsAgentArena
  50.2 → 56.6%; AndroidWorld 68.1 → 71.6%.

### Agent S4 (`agent_s4/`)
A "Builder" agent writes and evolves a small Python **tool library** (a "shadow interface") that the task
agent imports. Variants are kept by population-based evolution on held-out tasks. Reported result: OSWorld
V2 at **21.3%** with Qwen3.8-27B, a strict pass/fail score, which is 3.8× the same model with fixed tools
(`agent_s4/README.md`). The lesson fits us: better **tools** for the model often matter more than a better
model.

---

## 8. trycua/cua — infrastructure: VMs, a desktop driver, grounding loops

The repo has moved from an "agent SDK" to infrastructure (`README.md`): **Cua Spaces** (agent desktops as
VMs), **Cua Driver** (an MCP desktop-automation server), **Lume** (macOS/Linux VMs on Apple Silicon), the
`cua` SDK/CLI, **CUA-S1** (small "System 1" models, so far for form filling) and **Cua Bench**.

### The deprecated `cua-agent` (`libs/python/agent/cua_agent/`) is still the best catalogue of loops
- `loops/` holds one file per model family: `anthropic.py`, `openai.py`, `uitars.py`, `uitars2.py`,
  `gta1.py`, `holo.py`, `opencua.py`, `qwen3vl.py`, `qwen35.py`, `glm45v.py`, `moondream3.py`,
  `omniparser.py`, `composed_grounded.py`, and more. `loops/model_types.csv` marks which ones can plan a
  whole step (`predict_step`) and which can only find a point (`predict_point`): OmniParser and GTA1 are
  point-only.
- `composed_grounded.py` gives the thinking model a computer tool whose actions take an
  `element_description` ("red submit button") instead of x/y. The grounding model resolves the description
  to a point (`convert_computer_calls_desc2xy`).
- `agent.py:1047` has **`predict_click(instruction, image_b64) → (x, y)`**, grounding as a plain function.
- `benchmarks/ss-v2.py` and `ss-pro.py` score grounding models on ScreenSpot-v2/Pro and report **accuracy,
  timing and VRAM**. `benchmarks/interactive.py` takes a screenshot, asks every configured model where to
  click, and draws each answer as a crosshair. This is a ready-made way to compare grounders on your own
  screenshots.
- `callbacks/image_retention.py` keeps `only_n_most_recent_images` screenshots, the same sliding-window idea
  as UI-TARS (5) and Agent-S (8).
- Note: OmniParser / `cua-som` is AGPL-3.0, and the `omni` extra was removed for that reason.

### Cua Driver on Windows (`libs/cua-driver/rust/Skills/cua-driver/WINDOWS.md`, `docs/action-support.md`)
- `delivery_mode: "background"` (the default) never takes focus. It tries a **UI Automation Invoke** at the
  point first, then pen/touch injection only if the target window is visible there, then **PostMessage** for
  plain Win32 windows. If the input can't be delivered that way it returns `background_unavailable`.
- `"foreground"` uses **SendInput** with a brief `SetForegroundWindow`, then restores the previous window.
  The docs list this as needed for "canvas / custom-drawn surfaces with no UIA peer".
- The test ledger says plainly that its harness "does not prove raw pixel delivery to canvases or games"
  (`docs/action-support.md:87`). DirectX games are custom-drawn surfaces, so this driver adds nothing over
  w3bot's own SendInput with a focus guard.

---

## Comparison table

| | NitroGen | Gamer | GamingAgent | GameWorld | UI-TARS(-desktop) | Agent-S3 | cua |
|---|---|---|---|---|---|---|---|
| Type | VLA policy | VLA policy (VLM backbone) | Harness + benchmark | Benchmark + adapters | GUI VLM + app/SDK | Planner + grounder framework | Infra + grounding loops |
| Code released | Inference only | **None yet** (readme) | Yes | Yes | Yes (TS) | Yes | Yes |
| Weights | 500M, HF | CPT scaling ckpts only | API models | API / vLLM | 2B/7B/72B, 1.5-7B | uses others' | uses others' |
| Input | 1 frame, 256×256 | Frames every 200 ms, 20-frame window + memory text | Screenshot and/or backend text | Screenshot (+ memory) | Screenshot, last 5 kept | Screenshot, last 8 + OCR | Screenshot |
| Output | 16-step gamepad chunk (buttons + 2 sticks), flow-matched | Text: mouse dx/dy/wheel + 6×33 ms key groups | `move: <name>` or pyautogui code | Raw KB/M or semantic control | `click(start_box=…)` etc. | `agent.click("desc")` → pyautogui | Tool calls; desc → xy |
| Coordinates | n/a (sticks) | Relative, ‰ of screen | Pixels / grid | 0–1000 (UI-TARS) or pixels | 0–1000 (v1) / abs. on resized img (v1.5) | Grounder frame → screen | Per loop |
| Control rate | 60 Hz steps, game frozen while inferring | 5 Hz decisions / 30 Hz keys | Seconds per decision (6 s assumed) | Paused per step | Seconds; `wait()`=5 s | Seconds + 1 s sleep | Seconds |
| Memory / reflection | None | Summaries + KV reuse; sparse thinking | Reflection + summary | Interleaved history | Image window | Reflection agent, bBoN judge | Image retention |
| Training data | 40k h internet video, inferred pad actions | 2.4K h public KB/M + HSR logs, SFT, RL | — | Trajectory dataset released | GUI data (not in repo) | — | — |
| Hardware seen | CUDA GPU (bf16) + Windows game | H200 clusters; 64×H200 serving | API keys | Browser + API/vLLM | vLLM GPU or HF endpoint | API + grounder endpoint | — |
| Eval | 30 human-judged tasks | HSR quests; MCU/ViZDoom/OmniGameArena/GameWorld RT vs TP | lmgame-Bench (13 models) | 170 state-verified tasks | OSWorld, ScreenSpot, Poki, MC | OSWorld 72.6% | ScreenSpot harness |
| Useful to us now | Low (gamepad, injection) | Ideas only | Harness pattern | Eval + semantic controls | **Grounding model** | Planner/grounder split | `predict_click`, grounder comparison |

---

## Common patterns

1. **Shrink the observation before the model sees it.** NitroGen resizes to 256². UI-TARS smart-resizes to
   multiples of 28 under a pixel budget. GamingAgent crops into 5×5 patches and overlays grids. Agent-S adds
   OCR boxes. cua/OmniParser add detected icon regions (Set-of-Mark). Our OCR and colour masks are the same
   idea, done by hand.
2. **Action tokenisation is the main design decision.**
   - Continuous **chunks** decoded by flow matching (NitroGen): smooth stick control, no text at all.
   - A **fixed text grammar** with time slots (Gamer): `dx dy wheel ; keys×6`. Keys are renamed so digits
     never collide with numbers, and the fixed structure lets the server pre-fill format tokens.
   - **Pseudo-function calls** (UI-TARS `click(start_box=…)`, GameWorld parsers): parsed, not executed.
   - **Code** (GamingAgent's pyautogui `exec`, Agent-S `eval` + `exec`): the most flexible and the least
     safe.
   - **Semantic controls / legal-action lists** (GameWorld `semantic_controls`, GamingAgent `move:` names):
     the model picks a name and deterministic code does the input. This works best for weak models.
3. **Coordinates:** normalized 0–1000 (UI-TARS 1.0, GameWorld), absolute pixels on a resized image
   (UI-TARS 1.5), or relative mouse deltas (Gamer, for camera control). Every framework has explicit
   conversion code, and mismatched frames are the usual bug.
4. **Time is the hard part.** Every system here either **stops the game clock** (NitroGen's speedhack DLL,
   GameWorld's JS clock), **slows the game** (GamingAgent's Tetris), **plans ahead in parallel**
   (GamingAgent's staggered workers), or builds a custom serving stack (Gamer: KV reuse, FSM speculative
   decoding, early dispatch). Gamer's table puts numbers on the gap: frontier API models lose 20–70 points
   when the game doesn't pause.
5. **Memory is a sliding window of a few screenshots plus text summaries.** UI-TARS keeps 5 images, Agent-S
   8, and cua a configurable number. Long-horizon systems write summaries (Gamer about every 16 s,
   GamingAgent once memory is full).
6. **Reflection and verification.** Agent-S and GamingAgent call an LLM each step to judge whether the last
   action worked. Agent-S bBoN judges whole rollouts. GameWorld and Gamer verify outcomes from game state,
   not by asking a model.
7. **Splitting the work wins.** A planner decides *what* ("click Save"), a grounder decides *where* (x, y),
   and deterministic code does the *how* (input events). Agent-S, cua's composed loops and Gamer's own
   future-work note ("larger model for deliberative reasoning with a fast model for reactive execution") all
   arrive at this.

---

## Lessons for our bots

**The honest summary.** Nothing here replaces w3bot's rule-based core or BetterGI. Per-frame control by a
VLM is either research infrastructure (Gamer: H200s, unreleased engine) or depends on freezing the game
(NitroGen, GameWorld). For War3, NitroGen's gamepad action space doesn't fit at all. Our own data point: a
manual attempt with Claude clicking from screenshots took **5–10 s per action** and lost the early game
(`1-Game/1-War3/README.md`). That matches GamingAgent's 6 s latency assumption. The pieces that do fit are **slow
path** helpers around a fast rule-based loop.

### Usable now on one gaming PC

1. **A VLM fallback for unknown screens and pop-ups (slow path only).**
   - Trigger: OCR/template checks fail N times in a row (an unexpected dialog, a changed menu, a score
     screen in another language, a Windows toast over the game).
   - Do what GameWorld and GamingAgent do: send the screenshot plus a **whitelist of semantic actions**
     ("press Esc", "click the button whose text is X", "press S"). Ask for JSON only, validate it, and
     execute it with w3bot's existing `winio` SendInput behind the focus guard. Then **verify with OCR**,
     never trust the model's own report.
   - Never `exec` model output (GamingAgent and Agent-S do). A parsed action name is enough.
   - Menus are not time-critical, so a hosted model at several seconds per call is fine. Log every call
     (screenshot, reply, result) the way GameWorld writes `interactions.jsonl`, so a fallback that keeps
     firing can be turned into a new rule.
2. **A UI grounding model as a "find this button" function.**
   - `predict_click("the Start Game button", image) → (x, y)`, as in `cua_agent/agent.py:1047` or Agent-S
     `generate_coords`. UI-TARS-1.5-7B is the open grounder every one of these projects defaults to.
     ScreenSpot-Pro is 49.6 for the 7B, so expect misses on small icons; check with OCR or a pixel test
     after clicking.
   - Hardware: a 7B model in bf16 needs roughly 15–16 GB of VRAM for the weights alone. That is my
     arithmetic, nothing in these repos measured it. On a single gaming GPU that also renders the game,
     plan for a 4/8-bit quantized build or a remote endpoint. Running it while War3 or Genshin is in a
     fight is a bad idea.
   - Best use: **offline calibration**, not runtime. When the resolution, client language or patch changes,
     run the grounder once over saved screenshots to re-locate command-card buttons, menu items and ROIs.
     Cache the coordinates, and let the rule-based bot run at OCR speed (about 5 ms) as before.
     `cua/libs/python/agent/benchmarks/interactive.py` shows how to compare several grounders on our own
     screenshots.
   - Mind the coordinate frame (UI-TARS-1.5 smart-resize; Agent-S `grounding_width/height`).
3. **An LLM "commander" over the rule bot (hierarchical, coarse rate).** w3bot already accepts
   `order` commands (attack / retreat / build / wave / creep). A model could issue them every 20–30 s from a
   **text** state summary: resources, food, army size, minimap cluster positions, hero HP. That is the
   planner/executor split from Gamer's future-work note and Agent-S, and it keeps the model away from
   per-frame control. Text in is cheaper and more reliable than pixels, as GamingAgent's own text
   observations suggest.
4. **Use a pause when the game has one.** NitroGen and GameWorld get their scores by freezing time. We may
   not inject DLLs or JS, but single-player War3 can pause from the game's own menu (worth verifying which
   key does it). A slow planner could pause, think and resume for rare big decisions. Only do this offline
   against the AI.
5. **Borrow GameWorld's evaluation design for regression tests.** Write small task YAMLs with outcomes that
   can be checked from what the bot already reads: "Barracks confirmed by 3:00", "5 peasants on gold",
   "green camp cleared". Score bot versions on them instead of only on win/loss. Our "victory at 14:48"
   results are the same thing, at a coarser grain.
6. **Prompt and format tricks worth copying:**
   - A grid overlay before asking a VLM for positions (`GamingAgent/tools/utils.py`).
   - Sparse thinking (Gamer): act directly unless something changed.
   - A short image window (5–8 frames) plus a running text summary, rather than a long screenshot history.

### Research-only or a poor fit (for now)

- **NitroGen.** Gamepad-only, single frame, no planning, trained mostly on action games. It needs a CUDA GPU.
  Its play loop **injects a speedhack DLL into the game process** to pause it. That breaks our "never read
  game memory or modify the game" rule, and on Genshin it would also meet the anti-cheat; don't. It has no
  use for War3. For Genshin, BetterGI already does combat and navigation with a game-specific pipeline. To
  learn how it works, it could run on an offline, controller-friendly single-player game without the pause
  (real time needs inference under about 267 ms per chunk; the paper reports no speed numbers).
- **Gamer.** The best design reference for real-time keyboard/mouse VLAs (action grammar, sparse thinking,
  memory compaction, early dispatch). But there is no code yet, the HSR-trained weights are not released,
  and the published latency is on H200s with tensor parallelism. Its RL uses engine-side state that only
  the game's maker has. Read it for ideas.
- **Agent-S, UI-TARS-desktop, cua as whole agents.** Built for desktop and web productivity (OSWorld), at
  seconds per step with 1 s sleeps, 5 s `wait()`s and N-rollout judging. They are fine for automating the
  PC around the games (launching, checking BetterGI's window, reading logs), not for in-game play. cua's
  Driver background mode explicitly doesn't cover game canvases.
- **Training our own VLA** from w3bot logs. NitroGen and Gamer show the recipe: frames aligned to
  device-level input logs (w3bot knows exactly which keys and clicks it sent), action chunks, then RL on
  verifiable outcomes. A tiny behaviour-cloning model for one narrow skill is plausible (cf. the survey's
  "Playing DOOM with 1.3M Parameters"). A generalist is not plausible on one PC.

### Suggested next steps (in order of payoff)
1. Add a **logged VLM fallback** to `w3bot/menu.py` flows (restart, nextgame, unexpected dialogs) with a
   semantic action whitelist and OCR verification.
2. Build a one-off **grounding calibration script** (UI-TARS-1.5-7B or a hosted VLM) that re-derives
   button and ROI coordinates from saved screenshots when the window size or client changes.
3. Prototype an **LLM commander** that reads `bot status` text every 30 s and issues `order` commands, and
   compare its win rate against Normal AI with and without it.
4. Write 5–10 **GameWorld-style task checks** for the bot's opening so changes can be regression-tested.
