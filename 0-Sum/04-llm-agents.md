# LLM-driven game agents: how the model is wired into the loop

Notes from reading seven open-source projects (shallow clones, code read only, nothing run). The question
behind every section: **where does the language model sit in the game loop, what does it see, what can it
do, how fast is that loop, and what happens when it is wrong?** The last part turns this into a design
for our own bots: the rule-based Warcraft III bot (`../1-Game/1-War3/`, screenshots + OCR + colour masks +
SendInput) and BetterGI-driven Genshin (`../1-Game/1-Genshin/`).

Commits read (2026-11-30):

| Repo | Commit | Date | Language |
|---|---|---|---|
| MineDojo/Voyager | `55e45a8` | 2023-07 | Python + JS (Mineflayer) |
| mindcraft-bots/mindcraft | `e1c1fc3` | 2026-10 | JS (Mineflayer) |
| fuxiAIlab/CivAgent | `bd72fa0` | 2025-03 | Python (+ Unciv.jar via jpype) |
| davidhershey/ClaudePlaysPokemonStarter | `2ab0551` | 2025-04 | Python (PyBoy) |
| AkshitIreddy/AI-Plays-God-of-War | `220ed9a` | 2023-06 | Python |
| sonpiaz/4x-game-agent | `de7f073` | 2026-03 | Python (ADB) |
| RudAns/MaaAssistantWZWXQ | `0c86151` | 2026-11 | Python (MaaFramework, ADB/win32) |

The seven fall into three groups:

- **The game exposes structured state through an API** (Voyager, mindcraft: Mineflayer bot API;
  CivAgent: the Unciv save file; Pokemon: emulator RAM). The LLM gets clean text, and the hard part is
  the action interface and error recovery.
- **Screen only, LLM in the loop** (God of War, 4x-game-agent). Perception is CV (YOLO, OCR, pixel
  classifiers). The LLM is either a per-event chooser (GoW) or a rare strategist/fallback (4x).
- **Screen only, LLM out of the loop** (WZWXQ). An LLM labels decision points offline and a small
  model trained on those labels runs live at ~80 ms. This is the closest match to our real-time setting.

---

## 1. Voyager (MineDojo) — code-writing agent with a skill library

Minecraft via Mineflayer. Four GPT roles, all in `voyager/agents/`, glued by `voyager/voyager.py`.

### State → text
- The JS side (`voyager/env/mineflayer/lib/observation/*.js`) returns an event list ending in an
  `observe` event: biome, time, voxels (set of block names within 8×2×8 around the bot,
  `voxels.js`), entities sorted by distance, health, hunger, position, equipment, inventory, plus chat
  and error events produced while the last program ran.
- `ActionAgent.render_human_message` (`agents/action.py`) flattens this into a fixed list of
  labelled lines: `Code from the last round`, `Execution error`, `Chat log`, `Biome`, …, `Task`,
  `Context`, `Critique`. No images at all.
- Chests seen so far are kept in a small "chest memory" and rendered as their own section.

### Action interface: generate a JS function
- The model must answer `Explain / Plan / Code` (`prompts/action_template.txt`,
  `action_response_format.txt`). Code is one `async function name(bot)` that may call helpers.
- `process_ai_message` parses the code with Babel, picks the last async function, insists it takes a
  single `bot` parameter, and executes `await name(bot);` in the Mineflayer process.
- The model is fenced in by **high-level primitives** (`voyager/control_primitives/*.js`:
  `mineBlock`, `craftItem`, `smeltItem`, `placeItem`, `killMob`, `exploreUntil`, `useChest`) and by
  rules in the prompt: "Use `mineBlock(bot, name, count)` to collect blocks. Do not use `bot.dig`
  directly", "Do not write infinite loops or recursive functions", "`maxDistance` should always be 32
  … Do not cheat."

### Loop
- `learn()`: curriculum proposes a task → `rollout()` runs up to `action_agent_task_max_retries = 4`
  iterations of *generate code → execute → critic → feed back* → on success the code becomes a skill.
- Each iteration is one GPT-4 call for code plus one for the critic, then however long the program
  runs in game (request timeout `env_request_timeout = 600` s). It is a minutes-per-task loop, not a
  control loop. Mineflayer handles all low-level motion (pathfinder, collectblock plugin).
- Failure inside the environment (exception) → hard reset that restores inventory, equipment and
  position from the last observation (`voyager.py`, `learn()` `except` branch).

### Self-verification
- `CriticAgent` (`agents/critic.py`, `prompts/critic.txt`) gets the *post-execution* state (inventory,
  equipment, health…) and the task, and returns JSON `{reasoning, success, critique}`. Few-shot
  examples teach it to count inventory ("2 oak logs and 2 spruce logs … add up to 4 wood logs").
- Any `onError` event short-circuits to failure without asking the model.
- The critique is written into the next action prompt as `Critique: …`.
- `reset_placed_if_failed` can give back blocks placed during a failed attempt.

### Skill library
- `SkillManager` (`agents/skill.py`): a successful program is stored as code + a GPT-3.5-written
  description (`prompts/skill.txt`: "summarize the function in no more than 6 sentences"). The
  description is embedded (OpenAI embeddings) into Chroma.
- Retrieval: top-k (5) skills by similarity to `context + summarize_chatlog(events)`; their full code
  is pasted into the system prompt under "Here are some useful programs". All skills' code is also
  loaded into the JS runtime so new code can call old skills.
- Re-learning a skill with the same name stores `nameV2`, `nameV3` (see `skill_library/trial1/` for a
  released library: `craftIronPickaxe.js`, `craftIronPickaxeV2.js`, …).

### Automatic curriculum
- `CurriculumAgent` (`agents/curriculum.py`, `prompts/curriculum.txt`) sees the state plus completed
  and failed tasks and must return one task in a fixed grammar ("Mine [quantity] [block]", "Craft …").
  Key constraints: next task "should not be too hard", "should be novel", and avoid tasks that "require
  visual confirmation from the screen" (because the critic can only check inventory-like state).
- A QA side-channel (gpt-3.5): step 1 asks 5–10 Minecraft questions about the situation, step 2
  answers them; answers are cached in a second Chroma DB and become the `Context` of the task.
- Hard-coded overrides: inventory ≥ 33/36 slots → forced "deposit useless items into a chest" task;
  difficulty is peaceful until 15 tasks are done (`voyager.py reset()`).
- "Warm-up" gates hide observation fields until enough tasks are completed (`default_warmup`).

### Models and cost
- GPT-4 for action, curriculum and critic; gpt-3.5-turbo for QA and skill descriptions; temperature 0.
- `FAQ.md`: about 160 iterations with GPT-4 cost "around 50 USD"; GPT-3.5 is "highly" discouraged.

**Take-away:** the loop is *propose task → write program against high-level primitives → execute →
verify from state → keep the program*. Everything works because the API gives exact state and the
primitives hide motor control.

---

## 2. mindcraft — chat agent with commands, reflexes and optional code

Multi-model Minecraft companions (Mineflayer). Main files: `src/agent/agent.js`, `src/agent/modes.js`,
`src/agent/commands/*.js`, `src/agent/coder.js`, `src/agent/self_prompter.js`,
`src/agent/history.js`, `src/models/prompter.js`, `profiles/defaults/_default.json`.

### State → text
- Prompts are templates with placeholders (`_default.json`): `$STATS` is filled by running the
  `!stats`, `!entities`, `!nearbyBlocks` query commands (`prompter.js`), `$INVENTORY`,
  `$COMMAND_DOCS`, `$MEMORY`, `$EXAMPLES` (few-shot conversations selected by embedding similarity).
- Vision is off by default (`settings.js` `allow_vision: false`). When on, `!lookAtPlayer` /
  `!lookAtPosition` render the bot's view (prismarine-viewer camera), send it to a vision model with
  the `image_analysis` prompt, and return **a text description** into the conversation
  (`src/agent/vision/vision_interpreter.js`). The image never stays in context.

### Action interface: two tiers
1. **Commands** — `!name(args)` in the reply, parsed by one regex (`commands/index.js`). About 50
   commands (`commands/actions.js`, `queries.js`): `!collectBlocks`, `!craftRecipe`, `!goToPlayer`,
   `!attack`, `!goal`, `!stop`, … Everything after the first command is truncated; an unknown command
   produces a system message `Command X does not exist.` and the loop continues.
2. **`!newAction(prompt)`** — code generation, disabled unless `allow_insecure_coding` is on. `coder.js`
   asks for a JS code block against `skills.*` / `world.*`, then:
   - lints it: calls to functions not in the skill docs are rejected ("These functions do not exist"),
     then ESLint;
   - inserts `if(bot.interrupt_code) {…return;}` after every statement so it can be stopped;
   - runs it inside an SES `Compartment` (`library/lockdown.js`);
   - on exception, appends the output and error and retries, up to `MAX_ATTEMPTS = 5`.
- The "skill library" here is **hand-written** (`library/skills.js`, `world.js`); only their docs are
  retrieved by embedding (`skill_library.js getRelevantSkillDocs`, `relevant_docs_count: 5`). Nothing
  is learned.

### Reflexes ("modes") under the LLM
`modes.js` is the most relevant file for a hybrid bot. A mode is a small function run every tick of a
300 ms update loop (`agent.js`, `INTERVAL = 300`), in priority order: `self_preservation` (water,
lava, fire, low health → flee), `unstuck`, `cowardice`, `self_defense`, `hunting`,
`item_collecting`, `torch_placing`, `elbow_room`, `idle_staring`. Each declares which actions it may
interrupt (`interrupts: ['all']` or `['action:followPlayer']`). The file header: "a mode is a function
that is called every tick to respond immediately to the world" and update functions "should *not* be
awaited longer than ~100ms".

When a mode interrupts an LLM-chosen action, the agent is re-prompted automatically:
`(AUTO MESSAGE)Your previous action '…' was interrupted by <mode>. Your behavior log: … Respond
accordingly.` Mode narration ("I'm on fire!") is collected into a behaviour log that is flushed into
the history before the next LLM call.

### Loop and latency
- Event driven: a chat message (or self-prompt) → up to `max_commands` LLM turns, each followed by the
  command's result as a system message, until the model answers without a command.
- `SelfPrompter` (`!goal`) loops "You are self-prompting with the goal: '…'. Your next response MUST
  contain a command…", sleeps `cooldown` 2 s between turns, stops after 3 replies with no command.
- `cooldown: 3000` ms in the default profile = minimum gap between LLM calls (`prompter.js`).
- `bot_responder` prompt lets a busy bot decide `respond` / `ignore` when another bot talks to it.
- `action_manager.js` detects "Fast action loop" / "Infinite action loop" and cancels resumes;
  `code_timeout_mins` bounds generated code.

### Memory
- `history.js`: keeps `max_messages: 15` turns; when full, the oldest 5 are summarised by the
  `saving_memory` prompt into a memory string capped at 500 characters ("Prioritize preserving
  important facts, things you've learned … Do Not record stats, inventory, or docs!"). Full history
  is also appended to a JSON file. `!rememberHere` stores named places.

### Models
- Profiles for ~20 providers (`src/models/*.js`): e.g. `profiles/claude.json` → `claude-sonnet-4-6`,
  `andy.json` → `gpt-5.4-mini`, `andy-4.json` → a community fine-tune served by Ollama. Different
  models can be set for chat, code, vision and embedding.

**Take-away:** LLM picks *named high-level commands*; a 300 ms reflex layer below it handles danger and
being stuck, and tells the LLM when it overrode it. Code generation is the escape hatch, with linting,
interrupt points, a sandbox and retries.

---

## 3. CivAgent (NetEase Fuxi) — LLM diplomat inside a 4X game

A modified Unciv calls a Flask "AI server" at decision points; the LLM decides diplomacy, trade, chat,
tech and production. Files: `deployment/ai/ai_server.py`, `civagent/skills.py`,
`civagent/civagent.py`, `civagent/templates/*.mu`, `civagent/utils/prompt_utils.py`,
`civsim/simulator/simulator.py`.

### State → text
- Input is the Unciv save (`gameinfo` JSON) posted by the game or loaded by game id.
- Prompts are Mustache templates (`chevron`) composed in `prompt_utils.generate_prompt`:
  `guideline.mu` (persona: "You are a simulation of a player in 'Civilization 5' … You don't know you
  are a simulation", civ trait and dialogue tone) + `environment.mu` (known civs, friends, wars, event
  history by round, tech/culture/military/overall strength of every civ) + `analysis.mu` (the agent's
  own inner state from Redis: relationships, goals) + the task template.
- Chinese output is forced by appending `reply_in_chinese.mu`.

### Action interface: JSON over a closed decision space
- `skill.mu`: choose N skills from a fixed list (`CHAT`, `CHAT_TO_ALL`, `BUY_LUXURY`, `DECLARE_WAR`,
  `COMMON_ENEMY`, `SEEK_PEACE`, `RESEARCH_AGREEMENT`, `MUTUAL_DEFENSE`, `FORM_ALLY`) with explicit
  activation rules in the prompt (e.g. DECLARE_WAR needs "poor" relations and higher military
  strength), returned as JSON with `type`, `target`, `params`, `dialogue`.
- `development.mu`: pick one technology and one production per city from lists computed by the
  engine (`getTechToResearchAvailable`, `getProductionToBuildAvailable`).
- `check_skill_availability` (`skills.py`) is the validator: the skill type must exist, the target
  must be a known civ, no duplicates, luxury must actually be held, and pact-type skills obey a
  cooldown stored as "diplomatic records" in Redis.

### Verification by simulation
- `simulation_evaluate` runs the real Unciv engine (jar via jpype) **10 turns ahead** with the
  proposed deal applied (`simulator.predicted(…, turns=10)`), and compares overall civ strength.
- In `reply_trades_from_skills`: clear gain → accept; small non-negative change → ask the LLM again
  with the numbers (`simulated_decision.mu`: "This is the change in strength after using the {{skill}}
  … {{civ_strength_old}} -> {{civ_strength_new}}"); loss → reject. The LLM only arbitrates the
  uncertain middle.
- `doublecheck.mu` classifies a human's reply as yes / no / continue (bargaining) / none (off topic).
- Bargaining itself is a search over trade states with an evaluation function (`civagent/search.py`),
  not free LLM haggling.

### Loop, latency, memory
- Turn-based, so latency is not critical. Even so, `ai_server.py` only lets one robot civ use skills
  per turn (`turns % robot_nums == robot_index`), not before turn 5 (`use_skills_turns`), and can
  **pre-compute next turn's decision asynchronously** (`get_early_decision` with `is_async`, results
  cached in Redis, recomputed early if a war was declared).
- Memory: event history from the save, inner state (relationships, goals) in Redis, chat logs.
- `reflection.mu` updates `analysis`, `emotions`, `long_term_goals`, `short_term_goals`,
  `relationships`, with the constraint "The change in relationships should be gradual and incremental".

### Models
- `config.yaml` defaults every civ to `deepseek`; adapters for OpenAI-compatible APIs, Ollama and a
  NetEase internal endpoint (`civagent/utils/*_llm_utils.py`). The README notes that in strategy games
  "most decisions within these games do not necessitate immediate responses".

**Take-away:** the LLM chooses among *engine-enumerated legal options*, output is JSON, a rule
validator filters it, and a forward simulator scores it, with the LLM only deciding the close calls.

---

## 4. ClaudePlaysPokemonStarter — minimal screenshot + RAM tool-use loop

Small reference agent (`agent/simple_agent.py`, `agent/emulator.py`, `agent/memory_reader.py`,
`config.py`).

### State → model
- After every action the tool result contains: a PNG screenshot upscaled ×2 **and** a text block read
  from emulator RAM (`get_state_from_memory`): player/rival name, money, location, coordinates,
  "Valid Moves" (from the collision map), badges, inventory, current dialog text, party with HP,
  moves and PP.
- `get_collision_map` builds a 9×10 ASCII map (█ wall, · path, S sprite, arrow = player facing) but in
  this starter it is **only logged**, not sent to the model.

### Action interface: tool calls
- `press_buttons(buttons: [a|b|start|select|up|down|left|right], wait: bool)`; each press is held
  10 frames then waits 120 frames (`emulator.press_buttons`).
- Optional `navigate_to(row, col)` (`USE_NAVIGATOR`): the model picks a grid cell; A* on the collision
  map (`emulator.find_path`) produces the button presses. This is the "LLM picks the goal, code does
  the motion" split in its smallest form.

### Loop, memory, cost control
- One `messages.create` per step, with the tool result appended. History grows until
  `max_history = 60` messages, then the model is asked for a summary (`SUMMARY_PROMPT`: milestones,
  decisions, objectives, location, team, plans) and the whole history is replaced by
  `CONVERSATION HISTORY SUMMARY …` + a fresh screenshot.
- Prompt caching: `cache_control: ephemeral` on the last two user turns each call.
- Model `claude-3-7-sonnet-20250219`, temperature 1.0, max_tokens 4000 (`config.py`).
- No verification layer: the next screenshot + RAM text is the feedback. Errors in the loop are raised.

**Take-away:** the simplest workable pattern for turn-based games: screenshot + authoritative state
text in every tool result, a tiny tool set, and summarise-and-reset for long runs.

---

## 5. AI-Plays-God-of-War — LLM as a move chooser over YOLO (cautionary example)

Four short files: `functions/play.py`, `functions/agent.py`, `functions/keys.py` (DirectInput scan
codes), plus training helpers.

- **Perception:** `pyautogui.screenshot()` every frame; two custom YOLOv8 models (`Kratos.pt`,
  `enemy.pt`) trained from videos auto-labelled by a person detector (`dataset.py`, README steps 1–4).
- **Movement is rules:** walk toward the first detected enemy box with 1-second W/A/S/D presses;
  rotate the camera when nothing is detected.
- **LLM only picks the attack:** when an enemy is "close" (`abs(dx) < 50 or abs(dy) < 50`),
  `llm_agent(screen)` writes the frame to disk, captions it with `nlpconnect/vit-gpt2-image-captioning`,
  and asks Cohere `command-xlarge-beta` (temperature 1.2) a one-shot prompt: "Enemy NPC near Main
  character, choose move light attack, heavy attack or dodge back. Situation: Monster with a sword near
  Kratos Move: light attack Situation: {caption} Move:". The answer is compared by exact string to
  `"light attack"`, `"heavy attack"`, `"dodge back"`.
- Things visible in the code that a real bot must avoid: the captioning pipeline is constructed inside
  `llm_agent` on every call; an LLM round trip sits inside a melee combat loop; the generic caption
  carries almost no tactical information; the raw completion is matched without trimming or
  validation; `boxes[0]` is used as "nearest". No memory, no verification.

**Take-away:** putting an LLM call in the per-frame combat path does not work; the useful part of this
repo is the cheap YOLO labelling trick, not the LLM wiring.

---

## 6. 4x-game-agent — local perception first, LLM as rare strategist and fallback

Mobile 4X (Kingshot) over ADB. Core in `agent/` (`adb.py`, `ocr.py`, `template_match.py`,
`reflection.py`, `llm.py`, `dashboard.py`), game in `games/kingshot/` (`engine.py`,
`state_machine.py`, `world_model.py`, `workflow_engine.py`, `prompts.py`, `knowledge.py`).

### Layers (`docs/architecture.md`, `engine.py` docstring)
```
L5 STRATEGIC AI   LLM vision review (every 30 min)
L4 WORKFLOWS      scripted tap sequences with verification
L3 WORLD MODEL    persistent state + timer predictions
L2 STATE MACHINE  screen detection + popup handling
L1 PERCEPTION     pixel classify (<100 ms) + OCR
```

### Loop (`V8Engine.run_cycle`, every ~5 s; `get_sleep_interval` shortens to 2 s near a timer)
1. Screenshot + fast pixel screen classifier; popup → dismiss and return.
2. On the home screen, full OCR at most every 60 s → world model (levels, power, timers).
3. Unknown screen → `ensure_home()`.
4. P0: idle queues (builder / research / training) → workflow; 3 consecutive failures of a queue →
   skip it for 10 minutes.
5. P1: periodic chores (collect every 5 min, alliance help 10 min, red dots 30 min, …).
6. P2: strategic review every `STRATEGIC_INTERVAL = 1800` s.

### Where the LLM is used
- **Strategic review** (`prompts.py STRATEGIC_PROMPT`, Sonnet): screenshot + knowledge + memory →
  JSON `{screen, power_visible, tc_level_visible, builders_idle, research_idle, training_idle, goal,
  goal_description, first_step}`. In `engine._strategic_review` the `goal` is only logged; what the
  code actually uses are the `*_idle` flags, which **correct the world model** (e.g. mark research
  inactive). So the LLM works as a periodic sanity check on the cheap state estimate.
- **Tactical fallback** (`TACTICAL_PROMPT`, Haiku): only when a scripted workflow fails
  (`engine._ai_fallback` → `workflow_engine.ai_guided_task`, max 10–15 steps). Each step: screenshot,
  popup check first, then one JSON action `tap(x,y) | wait | done` with `target` and `reason`;
  coordinates are given on the compressed image and rescaled. Three waits in a row end the attempt.
  The prompt carries hard-won game rules: "NEVER use 'back' action — it triggers a QUIT GAME dialog",
  "If stuck on a popup after 3+ attempts, try 'done' and let the strategic brain re-plan".
- JSON parsing is defensive (`agent/llm.py _parse_json`): strip code fences, fall back to the outermost
  `{…}`, and on failure return `{"action": "wait"}` rather than crash.

### Verification and memory
- Workflows wait for the expected screen (`_wait_for_screen`, 5 s timeout, handling popups while
  waiting) and update the world model; `_run` records success/failure in `ReflectionLog`
  (`agent/reflection.py`, "CRADLE/Reflexion pattern") and logs the last failure before retrying.
- `world_model.py` persists building levels, timers, cached building positions, daily flags, lessons.

### Models and cost
- `config.yaml`: `claude-sonnet-4-20250514` (strategic), `claude-haiku-4-5-20251001` (tactical).
- `docs/cost-analysis.md` claims ~$6/month 24/7 versus ~$864/month for a screenshot-every-3-s Haiku
  loop (their estimates, not measured here).
- Caveat seen in the code: `engine.py` imports `game.screen`, `perception.ocr`, `core.world_model`,
  `brain.claude_vision`, and `prompts.py` imports `brain.strategy`; none of these paths exist in the
  repo, and the comments in `prompts.py` ("every ~60s", "every ~3s") disagree with the engine. Read
  it as an architecture write-up rather than runnable code.

**Take-away:** the economics argument for a hybrid: deterministic workflows handle the routine, the LLM
looks at a screenshot only when the scripts fail or on a long timer, and its output is narrow JSON.

---

## 7. MaaAssistantWZWXQ — screenshot-only, real-time, LLM distilled into a small policy

An auto-chess style mobile game (《王者万象棋》) played in ranked matches from screenshots only
(MuMu emulator, ADB/win32), no pausing, no memory reading. The README reports 1,100+ ranked games,
Silver → 至尊星耀 I, average place 3.95 of 8, top-3 rate 36.7% (their numbers). Main code:
`tools/live_match_agent.py` (live driver; dry run by default, `--execute` to act),
`agent/perception/*`, `agent/decision/laya_policy.py`, `agent/decision/cgnet_policy.py`,
`agent/actions/executor.py`, `agent/actions/tap_gate.py`, `tools/laya/*`. (`agent/main.py` is a
MaaFramework AgentServer entry where Laya is still `enabled=False`.)

### Why no LLM at runtime
README: models that can reason about the position are slow; one LLM call takes "数秒到数十秒" (seconds
to tens of seconds) while a round has dozens of decision points under countdowns. So: **"大模型负责准确，
Laya 负责速度"** — the big model is responsible for accuracy, the small one for speed.

### Perception (10 small models)
- Screen classifier (26 classes), D-FINE-M board-occupancy detector, level-badge reader, unit
  identifier (84 classes), hand-strip and hand-art classifiers, equipment counter, awakening readers,
  and OCR: PP-OCR det/rec models run directly with onnxruntime instead of the framework's OCR
  (`agent/perception/onnx_ocr.py`), TensorRT FP16, 91 ms per frame vs 2,612 ms built-in (README).
- "宁缺勿错" (better unread than misread): card names are decoded against the closed set of 925 card
  names (`tools/ocr/ctc_closed.py`), because reading *another real card* leads to a legal but wrong
  decision; failing to read lets the decision layer back off, re-read, or open the detail view.
- Labels without hand-drawing boxes: old method's output as draft, game invariants (population
  ledger, levels never decrease, awakening lights in fixed order), readings transferred from better
  views (detail panel) to worse views of the same object, and only samples where the evidence agrees.
- Per-frame perception + decision: p50 48–88 ms, p90 95–130 ms (README table, RTX 3060).

### Decision: questions as text, answered by a fine-tuned Laya
- Every decision point is a **typed question**: `{type: choice | noul | score, instructions,
  criteria: {option_key: option_text}}` plus a `state` text (`agent/decision/questions.py` early
  version; `tools/laya/build_dataset.py` `*_point` functions for the current one).
  `laya.system_one(state, {"q": question})` returns calibrated probabilities per option
  (`laya_policy._ask`).
- `tools/laya/facts.py` is a "facts engine": "老师花 10 分钟能推出来的结论" (what the teacher would work
  out in 10 minutes) is computed and written into the question, so the student can answer in ~60 ms.
  Only **facts** are written ("what will happen"), never "should"; unreadable values are written as `?`.
- **Train/serve parity:** the online question text is generated by the same functions as the
  training set; each checkpoint pins its feature version (`F.ACTIVE = feature_version`). A live
  "simulator prefix" was switched off because the training data didn't contain it
  (`SIM_PREFIX_LIVE = False`, comment dated 2026-10-17).
- Division of labour (`laya_policy.py` docstring): card picks / talents / lord boosts decided by Laya;
  shop actions by Laya with rules only enforcing hard constraints (can't afford, no space, button not
  on screen); deploy/merge/equip/sell/auction mechanics remain rules. Illegal candidates are removed
  **before** asking the model (e.g. carry candidates that `apply_carry` would reject). README: 95.8%
  of questions executed Laya's top choice; 0.5% fell to the second choice because the top was illegal.
- Guards around the model: at most 3 paid refreshes per round (`PAID_REFRESH_CAP`), "stop buying" is
  overridden when a lot of energy is left (`STOP_SPARE_MAX`), answer cache keyed by the question text.
- A second model, **CGNet** (0.57 M params, `cgnet_policy.py`), handles relation-heavy questions
  (choosing the main carry, economy tempo): objects (units, cards, talents, options) embedded from a
  card graph, 110 relation channels as attention bias, pointer output over options. Laya was better on
  shop questions, CGNet on carry questions, so they split by question type.

### The LLM: offline teacher with a living labelling guide
- `tools/laya/build_dataset.py`: "老师 = Claude（Opus 5.5）按标注规范给出的软分布 + 理由" — the teacher is
  Claude, giving a **soft distribution over options plus reasons**, following a labelling guide. The
  rule engine's choice is kept only as a reference field `rule_choice`, never as a label.
- `tools/laya/label_batches.py`: exports decision points as Markdown batches (hiding the rule engine's
  choice and the final placement), 10% duplicated for a second independent labelling to measure
  label consistency, then merges and validates the annotator's JSONL. I found no API client in the
  repo; labels come back as files. The teacher sees exactly the student's input text ("逐字同源").
- `GUIDE_VERSION` carries a long changelog (g4 … g9zza): each round of teacher disagreements and
  play-style rulings becomes a new guide section. Health and placement were removed from the
  teacher's view ("血量是结果，不是局面结构" in the README for CGNet).
- DAgger-style loop: every live decision is written to `run_dir/laya_points.jsonl` in the training
  format, with the model's distribution, the rule's choice, what was executed and why
  (`laya_policy._log`), so the model's own mistakes become the next labelling batch. ~30k of 73,512
  logged questions carry teacher labels (README).
- Evaluation (`tools/laya/train.py`, README): split by whole match; metric **tmass** = teacher
  probability mass on the option the model chose (partial credit for a reasonable second choice);
  several test sets compared pairwise; a new version replaces the old unless clearly worse. Lesson
  recorded in the README: rank is very noisy (std ≈ 1.7 per game), so dozens of games cannot separate
  two model versions; decide on offline sets.
- `agent/decision/interim_rules.py`: a registry of **temporary value rules** the code imposes on
  the model, each with `where`, `why`, `teach` (how the model should learn it) and `remove_when`.
  "凡是规则层替模型做的价值判断 … 一律在这里登记一个开关" — every value judgement the rule layer makes on
  the model's behalf must be registered with a switch.

### Execution and verification
- `tools/live_match_agent.py verify_drag`: after a drag, one screenshot + hand-strip OCR (~100 ms) —
  success means the card count in hand went down. Special cases are documented in comments: lord
  skill cards stay in hand after use, two-stage cards are only "lifted" until a target is tapped; a
  wrong verdict previously caused good board cells to be blacklisted ("等于我们自己把能用的格子和牌一个个毒死").
- `_equip_forged` documents three versions of the success check: v1 "I clicked" (logs said ✅ while
  nothing happened), v2 "equipment count went up" (incomplete observation → extra wrong drags), v3
  "the popup is gone" (with a fixed popup detector).
- `agent/actions/tap_gate.py`: every hard-coded fallback tap is checked against the screen classifier;
  the point is only tapped on screens it was measured for (`SAFE_TAPS`). Motivation in the header:
  generic fallback points "害人" at least 7 times (e.g. blind board taps in battle 184 times). Every
  tap, blocked or not, goes to `clicks.jsonl` with the screen class before and ~1 s after.

**Take-away:** if the game is real-time, use the LLM where time is free (offline labelling, writing
the facts the question needs, reviewing mistakes) and run a small, calibrated, fast model live. Keep
rules for legality, perception and execution only, and make every action prove it happened.

---

## Comparison

| | State given to the model | Action interface | Decision loop rate | Memory / skills | Model(s) |
|---|---|---|---|---|---|
| **Voyager** | API state → labelled text lines (inventory, blocks, entities, errors, chat, critique) | Generated JS function over high-level primitives; executed whole | One task per several GPT-4 calls; minutes per task, ≤4 attempts | Learned skill library (code + LLM description, Chroma retrieval), QA cache, completed/failed task lists | GPT-4 (action, curriculum, critic), GPT-3.5 (QA, descriptions) |
| **mindcraft** | Query commands → text stats/inventory; optional view → vision model → text | `!command(args)` from ~50 commands; optional linted, sandboxed JS (`!newAction`) | Event/self-prompt driven, ≥3 s between calls; reflex modes every 300 ms | 15-turn window + 500-char summarised memory; hand-written skill docs retrieved by embedding; saved places | Any of ~20 providers per role (chat / code / vision / embedding) |
| **CivAgent** | Unciv save → Mustache prompt sections (persona, environment, inner state, task) | JSON choice from engine-enumerated options; rule validator; 10-turn simulator check | Turn-based; one robot civ per turn; async precompute | Event history, relationships/goals in Redis, diplomatic records with cooldowns | DeepSeek default; OpenAI-compatible, Ollama |
| **Pokemon starter** | Screenshot (×2) + RAM text (location, valid moves, party, dialog) in every tool result | Tool calls `press_buttons`, optional `navigate_to` (A*) | One LLM call per step, as fast as the API returns | Full history ≤60 messages, then LLM summary replaces it; prompt caching | Claude 3.7 Sonnet |
| **God of War** | Screenshot → YOLO boxes (for rules) and image caption (for the LLM) | One word: light attack / heavy attack / dodge back | LLM call each time an enemy is "near", inside the combat loop | None | Cohere command-xlarge-beta + ViT-GPT2 captioner |
| **4x-game-agent** | Pixel classifier + OCR → world model; LLM gets a screenshot + context | Strategic JSON (goal, idle flags); tactical JSON tap/wait/done | Engine every 2–15 s; strategic LLM every 30 min; tactical only on workflow failure (≤15 steps) | Persistent world model, reflection log of failures, cached building positions | Claude Sonnet 4 (strategic), Haiku 4.5 (tactical) |
| **WZWXQ** | 10 small CV models + closed-set OCR → state; facts engine → question text | Typed multiple-choice questions → option probabilities; rules execute | Perception+decision p90 ≈ 95–130 ms; Laya ≈ 80 ms per question | Logged decision points (DAgger), labelling guide versions, interim-rule registry, card graph | Live: fine-tuned Laya (55 M) + CGNet (0.57 M); offline teacher: Claude Opus 5.5 |

---

## Common patterns

1. **The model never touches raw input.** Every project that works gives the model a vocabulary of
   *meaningful* actions: Voyager's `mineBlock` (not `bot.dig`), mindcraft's `!collectBlocks`, CivAgent's
   `SEEK_PEACE`, Pokemon's `navigate_to`, WZWXQ's option keys. The only exceptions are the Pokemon
   `press_buttons` tool (a turn-based game that waits) and 4x's tactical `tap(x,y)` (a fallback of last
   resort, capped in steps). God of War shows the cost of skipping this.

2. **Authoritative state as text beats pixels.** Voyager, mindcraft and CivAgent send no images by
   default; Pokemon sends the image *plus* RAM text; mindcraft turns images into text before they enter
   the history; WZWXQ's student sees only text. Where there is no API (4x, WZWXQ), local CV builds the
   state first and the LLM is the exception.

3. **Closed action sets, validated outside the model.** JSON with enumerated values (CivAgent, 4x),
   regex-parsed commands with an existence check (mindcraft), Babel parse + signature check (Voyager),
   legality filtering *before* asking (WZWXQ). A rejected answer is fed back as text ("Command X does
   not exist", lint errors, critique) rather than crashing.

4. **Verify from state, not from "I sent it".** Voyager's critic checks inventory; 4x workflows wait
   for the expected screen; WZWXQ checks that the card left the hand or the popup closed, and wrote down
   how the naïve check lied. Where state can be measured, checks are code; the LLM critic is only
   needed when the success criterion is fuzzy.

5. **Two speeds, and the slow one never blocks the fast one.** mindcraft's 300 ms modes vs ≥3 s LLM
   turns; 4x's 5 s engine vs 30-min strategist; CivAgent's async precomputed decisions; WZWXQ moves
   the slow model offline entirely. When the fast layer overrides the slow one, it says so
   (mindcraft's AUTO MESSAGE).

6. **Bounded retries with escalation.** Voyager 4 attempts per task then a new task; mindcraft 5
   code attempts, 3 no-command self-prompts; 4x skips a queue for 10 min after 3 failures and gives
   the tactical LLM at most 15 steps; WZWXQ falls back to the second option or to rules.

7. **Memory = small rolling summary + durable structured stores.** mindcraft 500 chars, Pokemon
   summary-and-reset; structured facts live in code-owned stores (Voyager skills and task lists,
   CivAgent Redis records, 4x world model and reflections, WZWXQ point logs).

8. **Prompts are mostly constraints learned from failures.** "Do not cheat", "NEVER use back", "change in
   relationships should be gradual", "don't pretend to act, use commands immediately", WZWXQ's guide
   changelog. Every rule is a recorded failure; WZWXQ formalises this with `remove_when`.

9. **Distillation is the way to real time.** Only WZWXQ does it, but it is the only screenshot-only
   real-time project here with strong results: log decision points in a fixed text format, label them
   with a strong model offline (soft labels + reasons), train a small model on the same text, deploy,
   log its decisions, repeat.

---

## Lessons for our bots: an LLM over the fast CV executor

### What our bots already have (and what the repos say to keep)
- `w3bot` already plays at screen speed: OCR resources in ~5 ms, minimap reading, colour masks,
  placement checks ("Cancel only" = pending placement), confirmation by clicking and reading the name,
  defence-first reflex, hero retreat thresholds, wave fallback at 55% of peak.
- It already has the slow-layer hook: the control server (`w3bot/server.py`, JSON lines on
  127.0.0.1:8765) with `{"cmd":"bot","action":"status"}` and `{"cmd":"bot","action":"order",
  "opts":{…}}`; `Bot.do_orders` (`w3bot/bot.py`) understands `wave`, `creep`, `build`, `peasants`,
  `expand`, `target` (with a 120 s lock), `attack`, `retreat`. `status()` returns `state`, `res`,
  `peasants`, `gold_workers`, `built`, `pending`, `attacking`, `wave_size`, `hero_queued`, `result`,
  `elapsed`, and the last 15 log lines.
- The Genshin side runs BetterGI's one-dragon on a schedule (`1-Game/1-Genshin/scheduler/run-onedragon.ps1`)
  and already coordinates with w3bot through the same status call.

So the LLM does **not** need to see the game every frame or move the mouse. It should set the
*parameters and targets* of a bot that already executes well, notice when the bot's beliefs are wrong
(like 4x's idle-flag correction), and take over carefully when a scripted flow is stuck.

### Architecture

```
            ┌─────────────────────────── slow, async (seconds) ───────────────────────────┐
            │ Strategist (LLM)          Recoverer (vision LLM, rare)     Teacher (offline)  │
            │ every 45-60 s game time   only on "stuck" events           labels logged      │
            │ or on events              ≤ 8 steps, then give up          decision points    │
            └──────▲───────────┬──────────────▲──────────┬─────────────────────▲───────────┘
          snapshot │   orders  │      incident │  steps   │       decisions.jsonl│
                   │ (validated)               │(validated)                     │
            ┌──────┴───────────▼──────────────┴──────────▼─────────────────────┴───────────┐
            │ Gateway: builds snapshots, validates + rate-limits orders, checks results,    │
            │ logs everything; never blocks the executor                                    │
            └──────▲───────────┬───────────────────────────────────────────────────────────┘
                   │ status    │ order queue (TTL)
            ┌──────┴───────────▼───────────────────────────────────────────────────────────┐
            │ Fast executor (existing w3bot / BetterGI): perception, reflexes, macros,      │
            │ build placement, defence-first, hero safety, focus guard, instant stop        │
            └──────────────────────────────────────────────────────────────────────────────┘
```

Rules for the split (from mindcraft modes, 4x layers, WZWXQ's rule charter):
- The executor owns **legality, perception, execution and safety reflexes**. It may override any
  order (defence, hero below 50% HP) and must report that it did.
- The LLM owns **value judgements that change slowly**: tech path, when to expand, wave size, creep or
  push, which enemy base to hit, hero choice for the next game, how to recover from a strange screen.
- Every value rule hard-coded in the executor that the strategist might later own goes in an
  `interim_rules` registry with `why` and `remove_when` (WZWXQ), so rules and planner don't fight
  silently.

### Interface 1: the snapshot (executor → strategist)

Text, compact, labelled, derived from things w3bot already measures (Voyager/Pokemon style). One
optional image: the minimap crop, which carries the spatial picture far more cheaply than a full frame.

```json
{
  "t": 612, "game_clock": "10:12", "state": "playing",
  "res": {"gold": 845, "lumber": 210, "food": 38, "cap": 50, "upkeep": "low"},
  "economy": {"peasants": 12, "on_gold": 5, "on_lumber": 6, "idle": 1, "expansion": "none"},
  "buildings": {"town_hall": "keep", "barracks": 2, "altar": 1, "blacksmith": 1,
                "arcane_vault": 1, "farms": 6, "towers": 0, "pending": ["arcane_sanctum"]},
  "army": {"food": 24, "units": {"footman": 6, "rifleman": 4}, "group3": 10, "group9": 0,
           "attacking": false, "wave_size": 40, "peak_this_wave": 0},
  "heroes": [{"kind": "mountain_king", "level": 3, "hp_pct": 82, "alive": true, "potions": 2}],
  "creeps": [{"id": "c3", "colour": "orange", "mm": [41, 77], "status": "alive"},
             {"id": "c5", "colour": "green", "mm": [60, 30], "status": "cleared"}],
  "enemy": {"seen_clusters": [{"mm": [150, 40], "size": 7, "age_s": 35}],
            "near_base": false, "est_start": [160, 30]},
  "minimap_ascii": "16x16 grid: W own, E enemy, Y mine, g/o/r creeps, . empty",
  "recent_events": ["597 wave fell back at 52% of peak", "604 enemy seen near expansion mine"],
  "last_orders": [{"id": "o7", "opts": {"creep": true}, "status": "done", "t": 540}],
  "interim_rules_active": ["army_first_build_order"]
}
```

- Add a coarse ASCII minimap (Pokemon's collision-map idea, which the starter computed but did not
  send) built from the minimap colour masks w3bot already uses. Text is cheaper and more reliable than
  asking a vision model to read a 200 px minimap.
- Include `last_orders` with outcomes so the model sees its own effects (Voyager's "Code from the last
  round" + "Critique").
- Keep raw log lines but cap them (mindcraft cuts the behaviour log to 500 chars).
- Snapshot values that couldn't be read are `"?"`, never guessed (WZWXQ facts engine).

### Interface 2: orders (strategist → executor)

A closed schema, a superset of today's `do_orders` keys, sent as a tool call with JSON schema
(Claude tool use) so free text can't leak through. Each order carries a reason and a time-to-live.

```json
{"orders": [
  {"op": "set_wave", "food": 34, "ttl_s": 180, "why": "enemy army small, push before their castle"},
  {"op": "build", "kind": "lumber_mill", "why": "towers next"},
  {"op": "creep", "camp": "c3", "why": "orange camp near expansion, army 24 food"},
  {"op": "attack", "target_mm": [150, 40], "ttl_s": 120, "why": "expansion with no towers"},
  {"op": "expand", "why": "mine guard cleared"},
  {"op": "retreat", "why": "..."},
  {"op": "note", "text": "enemy is Orc, many grunts, prefer riflemen + priests"}
]}
```

Gateway validation before anything reaches `bot.orders` (CivAgent `check_skill_availability`,
WZWXQ legality filter):
- op in the enum; `kind` in the build table; `camp` id exists and isn't cleared; `target_mm` inside
  the minimap; `food` within [8, cap].
- Affordability and prerequisites checked against the snapshot (no Castle before Keep).
- Rate limits: at most N orders per call, no `attack`/`retreat` flip-flop within 30 s, `expand` once.
- Rejections are returned to the model in the next call as `rejected: [{order, reason}]`
  (mindcraft's "Command X does not exist" pattern), not silently dropped.
- `note` orders go to memory only; they don't change behaviour.

Better still, follow WZWXQ and **enumerate the legal options first** and ask the model to choose:
"Next building: [lumber_mill, arcane_sanctum, scout_tower, farm]", "Creep target: [c3 orange 4 min
walk, c7 green 1 min walk, none]". Choices are easier to validate, log and later distil than free
orders.

### Interface 3: results (executor → strategist)

Each order gets a postcondition the executor already knows how to check (verify from state):
- `build` → the building confirmed by click + name OCR within its build time + slack.
- `creep` → camp marker pixels gone twice in a row (the existing rule).
- `attack` → army group on the minimap moved toward the target; wave result (peak, fallback %).
- `expand` → second Town Hall confirmed.
Result record: `{"id": "o9", "status": "done|failed|overridden|expired", "detail": "..."}`.
`overridden` carries the reflex that won ("defence: enemies near base"), like mindcraft's AUTO MESSAGE.

### Loop timing and latency budget
- Strategist calls are **asynchronous**: a gateway thread snapshots, calls the API, validates, and
  pushes orders into the queue; the executor reads the queue at its own pace (today `do_orders` runs
  in the main loop). No executor code ever awaits the model.
- Cadence: every 45–60 s of game time, plus event triggers (first enemy sighting, wave ended, hero
  died, enemy near base ended, Keep/Castle finished). A 20-minute game is then ~20–40 calls.
- Precompute like CivAgent: after a wave starts, ask "what after this wave" so the answer is ready
  when the wave ends.
- Staleness: orders carry the snapshot `t` they were based on; the gateway drops orders older than
  ~2 snapshots or whose preconditions no longer hold.
- Use prompt caching for the static part (rules of the game, unit table, our build tables, the
  playbook) as the Pokemon starter does with `cache_control`; only the snapshot changes per call.

### Memory
- **In-game:** rolling summary capped at ~500 characters (mindcraft) + the structured snapshot; no
  growing chat history. The model's own `note` orders are the summary input.
- **Across games — a playbook, not code:** Voyager's skill library translates for an RTS into
  parameter sets and opening variants (`first_wave`, hero, creep thresholds, expand timing) keyed by
  situation (map, enemy race, AI level), with outcomes. After each game, one offline call writes a
  short lesson ("enemy Orc expanded at 8:00 with no towers → attack it") into the playbook, retrieved
  next game by map/race (simple keys are enough; no vector DB needed for a few hundred entries).
- **Reflections of failures** (4x `ReflectionLog`): per order type, the last failures and success
  rate, included in the prompt when that order type is about to be chosen.

### Error recovery: the Recoverer (War3 menus and Genshin/BetterGI)

Triggered only by the executor's watchdog: no progress for N seconds (BetterGI log silent, task
timeout), unknown screen class for >K frames, a failed menu step (`newgame` didn't see the next menu),
or a known error string in a log. Modelled on 4x's tactical fallback and Pokemon's tool loop, with the
safety gates from WZWXQ:

```json
{"incident": "bettergi_task_stalled", "task": "daily_domain", "since_s": 240,
 "log_tail": ["...last 20 lines..."],
 "screen": "<downscaled screenshot 960x540>",
 "ocr": [{"text": "确认", "box": [1120, 610, 1200, 650]}, {"text": "退出", "box": [...]}],
 "allowed": ["click_text", "press", "wait", "restart_task", "abort"],
 "forbidden_hint": ["never press Alt+F4", "never click 退出游戏", "do not spend Primogems or resin refills"],
 "steps_left": 8}
```

Action tool schema:
- `click_text(text, nth=0)` — the gateway finds it in the OCR list and clicks the box centre; refuses
  if the text isn't on screen. Prefer this over raw coordinates (WZWXQ: OCR-located taps are runtime
  positions; 4x needs rescaling and still misses).
- `click_xy(x, y)` only on a 1920×1080 grid and only on screen classes where that region is
  whitelisted (WZWXQ `SAFE_TAPS`).
- `press(key)` from a whitelist (`esc`, `f`, `enter`, `space`, …) — never quit combinations.
- `wait(seconds ≤ 5)`, `restart_task(name)` (hand back to BetterGI/w3bot), `abort(reason)`.
- After every step: new screenshot + OCR + screen class; the step result is "screen changed from X to
  Y" (verify from state). Three no-change steps or `steps_left == 0` → `abort`, log the evidence
  frames, notify.
- A deny-list in code, not just in the prompt (4x put "NEVER use back" in the prompt; for anything
  that spends currency, quits, or deletes, the gateway must refuse regardless of the model).
- Every incident and its step sequence is logged; incidents that recur become a new deterministic
  rule in the executor (the 4x / WZWXQ cycle: LLM fallback finds the fix once, code keeps it).

For War3 the same Recoverer covers menu and score-screen flows (`menu.py` restart/newgame when a dialog
differs from what OCR expects) and "bot is alive but stuck" (army idle at rally for minutes, peasants
idle while gold is high).

### Distillation path (WZWXQ applied to War3)
1. Log every strategist call as a decision point in a fixed text format: snapshot text, the enumerated
   options, the model's choice and reason, what the executor did, and the later outcome (wave result,
   game result, time to Castle). Same functions generate the text online and offline.
2. Offline, ask a strong model to label a sample of these points with a **distribution over options +
   reasons**, following a written guide that grows a section every time labels disagree or a game
   shows a mistake. Hide the outcome from the labeller if we want "good decision" rather than
   "lucky decision" labels; use outcomes only for analysis. Duplicate ~10% to measure consistency.
3. Train something small on the same text: start with gradient-boosted trees or a tiny classifier
   over the structured snapshot for each question type (wave size bucket, next building, creep vs
   push). Only if that plateaus, a text model like Laya.
4. Deploy the small model as the live chooser; keep the LLM as a shadow labeller on its decision
   points and for novel situations; compare with tmass-style metrics on held-out *games*, not single
   decisions, and don't trust win-rate over a few dozen games.
5. Delete interim rules as the model learns them.

### Concrete first steps
1. Extend `Bot.status()` into the snapshot above (add army composition, hero HP/level, creep list,
   enemy clusters, ASCII minimap, last orders with results). No LLM yet; it pays off for debugging.
2. Add order ids, TTL, postconditions and result reporting to `do_orders`; add the `overridden`
   status when defence-first or hero retreat preempts an order.
3. Write the gateway as a separate process on the Mac or PC that talks to the existing control server
   (127.0.0.1:8765); start it in **shadow mode** — it asks the model, validates, logs what it *would*
   order, and sends nothing (WZWXQ's dry run, `live_match_agent.py` without `--execute`).
4. Compare shadow orders with what the rules did over 10–20 games; enable the order types where the
   model is clearly better (likely: wave timing, creep vs attack, expansion timing), one at a time.
5. Build the Recoverer for BetterGI first: the failure is rare, latency doesn't matter, the action set
   is tiny, and the payoff (a daily run that finishes instead of hanging) is easy to measure.

### Pitfalls the repos demonstrate
- An LLM call inside the combat loop (God of War) — any per-frame or per-engagement decision must be
  rules or a small model.
- Prompt-only safety (4x's "NEVER use back") — enforce in the gateway.
- Train/serve text drift (WZWXQ switched off a live prefix for this) — one function renders snapshots
  for both.
- "Clicked" ≠ "done" (WZWXQ `_equip_forged` v1) — every order needs a measured postcondition.
- Verifiers that are themselves wrong poison state (WZWXQ blacklisting good cells after false
  failures) — make "can't tell" a valid result (`verify_drag` returns `None`).
- Unbounded history (Pokemon summarises at 60 messages; mindcraft keeps 15) — snapshot + short summary
  instead of conversation.
- Free-form outputs — enumerate options; parse defensively and default to "do nothing" on parse
  failure (4x `_parse_json` returns `wait`).
- Judging versions by a handful of games (WZWXQ: per-game rank std ≈ 1.7) — keep offline decision sets.
