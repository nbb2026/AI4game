# How AI plays games: overview of 37 open-source projects

Written 2026-11-30. These notes come from reading the source code of 37 GitHub repos. Each repo was
shallow-cloned and read only; nothing was built or run, so none of these techniques has been tested on our
games yet. Every claim in the detailed notes cites a `repo/path`, so it can be checked.

| File | Category | Repos |
| --- | --- | --- |
| [01-cv-script-assistants.md](01-cv-script-assistants.md) | Screen recognition + scripted logic (the bots people actually use) | MAA, BetterGI, March7thAssistant, ALAS / StarRailCopilot, ok-wuthering-waves, StarRailOneDragon |
| [02-automation-frameworks.md](02-automation-frameworks.md) | Frameworks for building such bots, plus small standalone ones | MaaFramework, ok-script, SerpentAI, play-game-with-computer-vision, Coc-Auto-Farm, TrustNTE |
| [03-reinforcement-learning.md](03-reinforcement-learning.md) | RL agents | PokemonRedExperiments, DouZero, rlcard, Mortal, alpha-zero-general, ViZDoom, Google Football, godot_rl_agents |
| [04-llm-agents.md](04-llm-agents.md) | LLMs in the game loop | Voyager, mindcraft, CivAgent, ClaudePlaysPokemonStarter, AI-Plays-God-of-War, 4x-game-agent, MaaAssistantWZWXQ |
| [05-vlm-and-computer-use.md](05-vlm-and-computer-use.md) | Pixel-to-action models and computer-use agents | NitroGen, Gamer, GamingAgent, GameWorld, awesome-LLM-game-agent-papers, UI-TARS-desktop, Agent-S, cua |

The clones are in the session scratchpad (`.../scratchpad/repos/`), which can be wiped. Re-clone with
`git clone --depth 1` to look again.

---

## The big picture

Every project sits somewhere on a trade-off between **speed and reliability** on one side and
**generality** on the other:

| Approach | Loop speed | Works on a live PC game? | Typical use |
| --- | --- | --- | --- |
| CV + rules (category 1–2) | 5–100 ms | Yes, and this is what ships | Daily tasks, farming, combat rotations, fishing |
| RL (3) | Fast at run time, but needs millions of training steps | Only with a simulator, emulator or engine hook that resets fast | Card and board games, emulators, drills |
| LLM agents (4) | 1–60 s per call | As a slow layer over code that does the real work | Strategy, diplomacy, recovering from errors |
| VLM / foundation models (5) | 65 ms on H200s up to seconds | Mostly by **pausing the game** (speedhack DLL, JS clock override) | Research, benchmarks |
| Computer-use agents (5) | Seconds per step | Desktop apps yes, game canvases not tested | Menus, launchers, pop-ups |

**What works today is a hybrid in layers:** fast, fixed perception and execution at the bottom, rules for
safety and legality, and an optional slow "brain" on top (an LLM, or a small model trained on LLM labels)
that issues high-level orders and never touches the mouse directly.

---

## Ten lessons that recur across categories

1. **Never trust that an action worked; check the screen.** ALAS ignores a button for 5 s after clicking
   it; BetterGI waits for the next state and retries; MAA undoes a run count when a click didn't take;
   WZWXQ checks that a card really left the hand; Voyager's critic checks the inventory. (01, 04)
2. **Every loop needs an exit, and stuck detection is a component of its own.** ALAS: 60 s without a
   click → `GameStuckError`; the same button clicked 12 times, or two buttons alternating 6+6 times →
   loop error; then one table maps each error to a recovery. MAA: `maxTimes` → `exceededNext`.
   TrustNTE: a supervisor restarts the game at most 3 times. Coc-Auto-Farm: repeated raids with zero loot
   → stop. (01, 02)
3. **Use the cheapest check first.** The order is: mean colour of a box, then template matching in a
   small area, then OCR, then a neural net, then an LLM or VLM. Take one screenshot per decision and cache
   results per frame. (01)
4. **Model screens as a graph.** Pages are nodes and buttons are edges; path-finding gets the bot
   anywhere, and an unknown screen always falls back to Esc or the main menu (ALAS `page.py`, M7A BFS
   over `screens.json`, StarRailOneDragon YAML). MaaFramework's `[JumpBack]` handles pop-ups and returns
   to the main flow. (01, 02)
5. **Wait on conditions, not fixed sleeps.** ok-script's `wait_until(cond, timeout, settle_time)` and
   MaaFramework's `wait_freezes` (wait until the screen stops changing). (02)
6. **Two speeds.** A fast reflex or trigger loop (hero HP, defence, dodging) runs under a slower task or
   strategy loop: BetterGI `TaskTriggerDispatcher`, ok-ww trigger tasks, mindcraft's 300 ms "modes",
   4x-game-agent's 5 s engine with an LLM every 30 min. (01, 02, 04)
7. **Give models meaningful actions, never raw input.** Successful LLM agents call `mineBlock`,
   `!collectBlocks`, `SEEK_PEACE` or `navigate_to`. RL agents use masked macro actions. God of War, where
   an LLM picks "light attack" from an image caption, shows what happens otherwise. (03, 04)
8. **Exact state as text beats screenshots for reasoning.** Voyager, mindcraft and CivAgent send no
   images. Turn what perception found into a compact text snapshot first. (04)
9. **Code checks the model.** CivAgent's LLM chooses only among options the engine lists, a rule
   validator filters them, and the game engine simulates 10 turns ahead. Mortal has a rule veto on
   winning. Keep legality, perception and safety in code. (03, 04)
10. **Distil the slow brain into a fast one.** WZWXQ plays ranked games with no LLM at run time: Claude
    labels logged decisions offline, and a fine-tuned small model (about 80 ms) plays live. This is the
    most practical route from "LLM-smart" to "real-time". (04)

---

## What this means for our projects

### w3bot (Warcraft III, `1-Game/1-War3/`)

w3bot already follows the winning pattern (screen-only CV with rules). The gaps are in robustness
infrastructure, not intelligence. Suggested order:

| # | Change | Borrowed from | Notes |
| --- | --- | --- | --- |
| 1 | Stuck/loop detector + one error→recovery table + save a ring buffer of screenshots and the log tail on error | ALAS `module/device/device.py`, `alas.py` | Highest value for effort |
| 2 | `wait_until(cond, timeout, settle)` in place of many of the 78 `sleep(` calls in `bot.py` | ok-script, MaaFramework `wait_freezes` | Faster and more reliable |
| 3 | Pytest regression tests on saved frames from `w3bot/logs/` (colour masks, minimap, OCR parsing) | ok-script tests, GameWorld-style checks | Most vision code can run on the Mac |
| 4 | One table of recognition specs (ROI, method, threshold, expected) + debug images with ROIs drawn when a check fails | MaaFramework pipeline, SerpentAI visual debugger | |
| 5 | Screen graph for `menu.py`, with guard handlers (dialog, chat box, menu) run before each `step()` | ALAS / M7A / SR-OD, MaaFramework `[JumpBack]` | |
| 6 | Split into a fast trigger loop (defence, hero HP) and slower tasks; build order as data with HUD-condition gates | BetterGI, ok-ww, MAA copilot | |
| 7 | Move the cursor off the HUD before capturing; check the minimap's camera outline to confirm the camera parked | MAA, SR-OD (untested on War3 1.24) | Small wins |
| 8 | Shadow-mode LLM strategist: reads `status` over the existing `127.0.0.1:8765` server and logs what orders it *would* give (`do_orders` keys: wave, creep, build, expand, target, attack, retreat), with reason, expiry and a success check | 4x-game-agent, CivAgent, mindcraft | Design in 04 §"Lessons" |
| 9 | Log decisions → later train a small model to replace the LLM | WZWXQ | Longer term |
| 10 | Experiment: background capture and input (WGC/PrintWindow + PostMessage, or ok-script's Windows child session) so the bot doesn't take over the PC | ok-script, MaaFramework controllers | Unknown whether War3 accepts posted input |

**RL:** End-to-end RL from the screen is not realistic. At a few decisions per second in real time, 1M
steps is 90+ hours. Realistic options are black-box tuning of existing parameters (`first_wave`,
`wave_step`, HP thresholds) over whole games, behaviour cloning from our logs, or RL only on a
self-resetting World Editor micro-fight map. (03)

**VLMs:** Too slow for control. Two uses are worth trying: a logged fallback for unknown menus, limited
to a whitelist of allowed actions and verified by OCR afterwards; and UI-TARS-style grounding run offline
to re-find button positions after a resolution or client change. (05)

### Genshin / BetterGI (`1-Game/1-Genshin/`)

- BetterGI is already among the most capable bots studied, and nothing here suggests replacing it. (01, 02)
- BetterGI path following uses foreground input and restores game focus, so **Genshin and w3bot must not
  run at the same time.** The scheduler's "skip if Genshin is open" rule stays. (01)
- Scan the daily log for BetterGI's stuck markers: `疑似卡死` (suspected stuck), `此路线出现3次卡死`
  (three stucks on this route), `距离过远` (distance too far, a position misread). Report them, or
  re-run the affected routes. (01)
- If BitBlt capture returns black frames on Windows 11, BetterGI's own fix is the registry value
  `SwapEffectUpgradeEnable=0`, set before the game starts (`Fischless.GameCapture/BitBlt/BitBltRegistryHelper.cs`). (01)
- Later: an incident-triggered LLM "recoverer" for a failed one-dragon run. It may click only text that
  OCR found on screen, uses a key whitelist, takes at most 8 steps, and dangerous actions are blocked in
  code. (04)
- NitroGen-style DLL speedhacks and anything that touches game memory are out: they break our
  screen-only rule and risk Genshin's anti-cheat. (05)

### Starting a new game bot

Start from **ok-script** (Python; the closest fit to how w3bot is written) or **MaaFramework** (JSON
pipeline; best for menu-heavy daily tasks, with a template and a visual editor). Use YOLO only for
content that moves, and calibrated 0..1 coordinates or edge-anchored templates for fixed UI (02). For
card and board games, train or borrow an AI in a simulator, and keep the screen bot for reading and
clicking only (03).
