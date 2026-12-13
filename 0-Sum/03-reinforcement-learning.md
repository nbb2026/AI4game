# Reinforcement-learning game agents: what eight open-source projects actually do

These notes come from reading the source of eight open-source RL game projects (shallow clones, code read but never
run). The question behind them is a practical one: could reinforcement learning help a bot that works only from
screenshots, OCR and SendInput, like `1-Game/1-War3/w3bot`, and if so, where?

For each project I wrote down how the game is exposed to the learner, what the agent observes, what it can do, how it
is rewarded, which algorithm and network it uses, and what compute or results the repo itself reports. Every claim
points to a file. A number marked "not stated in the repo" may well be in the project's paper, but I didn't verify it.

The main finding comes first because it shapes everything else. **None of these projects learns from a real game
running in real time on a desktop.** Each one has a simulator it controls fully: an emulator, a modified engine, a
game rewritten in Python or Rust, or an engine plugin. It can reset that simulator instantly, run it faster than real
time, run dozens of copies at once, and read the true game state for the reward. That is the gap a screen-reading bot
has to close before RL becomes practical.

---

## 1. PWhiddy/PokemonRedExperiments: PPO on a Game Boy emulator

**Environment access.** The game runs inside the PyBoy emulator, wrapped as a Gymnasium `Env`
(`v2/red_gym_env_v2.py`, class `RedGymEnv`). `reset()` loads a saved emulator state (`init.state`), so every episode
starts after the intro with no menu navigation. Training runs headless (`window="null"`), and
`v2/baseline_fast_v2.py` launches **64 emulator processes** in parallel through `SubprocVecEnv`.

**Action space.** `Discrete(7)`: down, left, right, up, A, B, Start (`valid_actions`). One action presses a button,
holds it for 8 emulator frames, releases it, and then advances until `action_freq` = 24 frames have passed
(`run_action_on_emulator`). At the Game Boy's ~60 fps that is about 0.4 s of game time per decision, the same idea as
"frame skip" elsewhere.

**Observation space (v2)**, a `Dict` (lines 95–106):
- `screens`: the last 3 frames, grayscale, downscaled 2× to 72×80 (`render`, `update_recent_screens`)
- `health`: party HP fraction, read from RAM
- `level`: sum of party levels, Fourier-encoded into 8 sines (`fourier_encode`)
- `badges`: 8 bits from RAM address `0xD356`
- `events`: every event-flag bit between `0xD747` and `0xD87E`, about 2,500 bits
- `map`: a 48×48 crop of a global "visited tiles" map around the player (`get_explore_map`)
- `recent_actions`: the last 3 actions

The pixels are only one input among several. Most of the useful state comes from **reading emulator RAM**.

**Reward (v2).** `get_game_state_reward` builds a dictionary of progress scores, and the step reward is the change in
their sum since the previous step (`update_reward`):

| Term | Formula (before the global `reward_scale` = 0.5) |
|---|---|
| event | 4 × (max number of event flags set so far, minus those set at the start) |
| heal | 10 × Σ (HP fraction gained)², only when party size is unchanged |
| badge | 10 × badges |
| explore | 0.1 × `explore_weight` (0.25) × number of unique (x, y, map) tiles visited |
| stuck | −0.05 once the current tile has been visited ≥ 600 times |

Level and opponent-level rewards are commented out in v2. Because the reward is the difference of a progress score,
it is dense, and it never pays twice for the same progress, since the `max_*` trackers only go up.

**v1 vs v2 exploration.** v1 (`baselines/red_gym_env.py`) rewarded *visual novelty*. Each downscaled frame was
flattened and inserted into an `hnswlib` nearest-neighbour index if its L2 distance to every stored frame was greater
than `sim_frame_dist` = 2,000,000 (`update_frame_knn_index`), and the reward grew with the index size
(`get_knn_reward`). v2 swapped this for counting unique map coordinates read from RAM. The README says v2 "trains
faster and with less memory" and "reaches Cerulean".

**Algorithm and network.** Stable-Baselines3 PPO with `MultiInputPolicy` (SB3's built-in combined CNN + MLP
extractor). Settings: `n_steps = ep_length // 64` = 2,560, `batch_size` = 512, `n_epochs` = 1, `gamma` = 0.997,
`ent_coef` = 0.01. An episode is `2048 * 80` = 163,840 steps (`baseline_fast_v2.py`), which at 0.4 s per step is about
18 hours of game time per episode. v1 used `CnnPolicy`, 16 environments and `gamma` = 0.998
(`baselines/run_baseline_parallel_fast.py`).

**Compute and results.** No wall-clock time is given in the repo. The checkpoint names show the scale:
`baselines/session_4da05e87_main_good/poke_439746560_steps.zip` (about **440 million steps**, v1) and
`v2/runs/poke_26214400.zip` (about 26 million steps, v2). The README links a follow-up paper (arXiv 2502.19920) and
PufferAI's `pokegym`.

**Takeaways.**
- Exploration rewards (novel frames, then novel coordinates) do most of the work in a long, sparse game.
- The reward signals that actually work are the ones read from **memory**: event flags, badges, coordinates.
- A small penalty for staying on one tile too long (`stuck`) is a cheap guard against the agent idling.
- Starting every episode from a save state skips the slow, useless intro. This is the cheapest kind of curriculum.

Aside: `jippity-6-test/README.md` is a newer harness for an LLM playing a romhack through screenshots and button
presses only ("no reading memory or rom"). It is not RL, but it is the closest thing in the repo to how a screen bot
works.

---

## 2. kwai/DouZero: Deep Monte-Carlo for Dou Dizhu

**Environment access.** The whole game is reimplemented in Python (`douzero/env/game.py`). Legal moves come from
hand-written rules (`douzero/env/move_generator.py`, `move_detector.py`). There is no screen and no external game.

**Observation.** `douzero/env/env.py` (`_get_obs_landlord`, `_get_obs_landlord_up/down`) builds two inputs:
- `x`: a flat feature vector. For the landlord it holds its own hand, the union of the other players' unseen cards,
  the last move, the cards each opponent has played so far, one-hot cards-left counts, a one-hot bomb count, and the
  **candidate action**. Every card set is a 54-dim encoding (`_cards2array`: a 4×13 count matrix plus 2 jokers).
  The landlord's `x` is 373-dim and a peasant's is 484-dim (`douzero/dmc/models.py`, `dense1` input sizes).
- `z`: the last 15 moves reshaped to 5×162 and fed to an LSTM (`_action_seq_list2array`).

**Action space.** Dou Dizhu has more than 27,000 possible plays (see rlcard below). DouZero sidesteps that number by
**scoring each legal action instead of having one output per action**. It builds one `x` row per legal move and the
network outputs a single Q-value per row (`dense6 = Linear(512, 1)`). The move with the highest value is played, with
ε-greedy exploration (`exp_epsilon` = 0.01, `arguments.py`).

**Reward.** Terminal only (`_get_reward`, `env.py` lines 97–118). With the `adp` objective the landlord gets
+2^bombs for a win and −2^bombs for a loss; with `wp` it is ±1. Peasants receive the negated value
(`dmc/utils.py`, `act`).

**Algorithm: Deep Monte-Carlo (DMC).** The training target for every (state, action) a player took is simply that
game's final return (`target_buf[p].extend([episode_return for _ in range(diff)])` in `dmc/utils.py`), and the loss is
the mean squared error between predicted Q and that return (`compute_loss` in `dmc/dmc.py`). There is no bootstrapping
and no TD learning. Each seat has its own model: `LandlordLstmModel` and `FarmerLstmModel` are
LSTM(162→128) followed by a 5×512 MLP. The structure follows TorchBeast: actor processes (`num_actors` = 5 per
device) fill shared-memory buffers (`batch_size` 32 × `unroll_length` 100), learner threads train with RMSProp
(lr 1e-4), and the new weights are copied back to the actors.

**Compute and results.** The README abstract says it was trained from scratch "in a single server with four GPUs",
beat the existing Dou Dizhu AIs "in days of training", and ranked first on the Botzone leaderboard among 344 agents.
CPU training works too (`--actor_device_cpu --training_device cpu`). Windows can only use CPU actors, because CUDA
tensors can't be shared between processes there (README, "Issues in Windows").

**Takeaways.**
- When there are many legal actions, **encode the action as an input** and let rule code list the legal moves.
- Plain Monte-Carlo returns plus large-scale self-play were enough. No fancy algorithm was needed.
- The README links community projects (`DouZero_For_HLDDZ_FullAuto`, `DouZero ResNet`). Judging by the name, the
  first is a full-auto bot for the Huanle Dou Dizhu client, i.e. screen-reading glue around a policy trained in
  simulation. I did not read that repo.

---

## 3. datamllab/rlcard: a toolkit of card-game environments

**Environment access.** Card games written in Python (`rlcard/games/*`), each wrapped by an `Env` subclass
(`rlcard/envs/*.py`). The state is a dictionary with `obs` (a numpy array), `legal_actions`, `raw_obs` and
`raw_legal_actions` (README, "What is state in RLCard"). `env.run()` plays a whole game and returns trajectories and
payoffs (`rlcard/envs/env.py`).

**Games and sizes** (README table): Blackjack, Leduc Hold'em, Limit and No-limit Hold'em, Dou Dizhu, Mahjong, UNO,
Gin Rummy, Bridge. The table lists the action space as 10^0 for Blackjack and Leduc, and 10^4 for Dou Dizhu and
No-limit Hold'em.

**Observation examples.**
- Mahjong: a 6×34×4 tensor (`rlcard/envs/mahjong.py`, `state_shape`). Planes are the hand, the table and each
  player's melds, encoded per tile type (34) × copies (4).
- Dou Dizhu: the same 54-dim card encoding as DouZero (`docs/games.md`, "State Encoding of Dou Dizhu").

**Action space lesson (`docs/games.md`, "Action Encoding of Dou Dizhu").** The full action space is **27,472**.
Older RLCard versions shrank it to 309 abstract actions by making the kicker fuzzy (for example "33344" becomes
"333 \*\*"). The newer version doesn't abstract; it encodes each action as 54-dim features fed to the network, which is
DouZero's approach.

**Reward.** Terminal payoffs: Blackjack and UNO are ±1, Mahjong gives +1 to the winner and −1 to the others,
Hold'em pays in big blinds, Bridge counts tricks plus a contract bonus (`docs/games.md`, "Payoff" sections).

**Algorithms.** DQN and NFSP (`examples/run_rl.py`), CFR with chance sampling (`examples/run_cfr.py`, which needs
`allow_step_back`), and DMC (`examples/run_dmc.py`, a port of DouZero). The DQN in `rlcard/agents/dqn_agent.py` is
an MLP (`mlp_layers=[64,64]` in the example). It masks illegal actions to −∞ before taking the argmax and uses ε-greedy
over legal actions only (ε from 1.0 to 0.1 over 20,000 steps). The repo also ships rule-based baselines
(`doudizhu-rule-v1`, `uno-rule-v1`, and others; README "Model zoo").

**Results seen.** `docs/toy-examples.md` shows DQN on Blackjack improving its average payoff from about −0.44 to
about −0.08 within 500 episodes, against a random-policy baseline. Nothing larger is reported in the repo.

**Takeaways.** Use rlcard as a sandbox to learn the basics (masking, terminal rewards, self-play against
rule-based agents) on a laptop in minutes. Its design choice of an `obs` + `legal_actions` dictionary is a good
template for any discrete-decision bot.

---

## 4. Equim-chan/Mortal: riichi mahjong, offline RL from game logs

**Environment access.** `libriichi` is a fast mahjong engine written in Rust with a Python binding
(`libriichi/src/`). The docs claim up to 40K hanchans (full games) per hour on an RTX 4090 with a Ryzen 9 7950X,
batch size 2000 (`docs/src/index.md`). Outside the simulator, Mortal speaks the **mjai** protocol, JSON events on
stdin/stdout (`mortal/mortal.py` reads events for one player ID, 0–3; `libriichi/src/mjai/`). That protocol is how it
plugs into other front-ends, such as `mjai-reviewer`.

**Observation.** A 2-D float tensor of shape `(C, 34)`: C feature channels over the 34 tile types. Version 4 has
1012 channels (`libriichi/src/consts.rs`, `obs_shape`). The encoder in `libriichi/src/state/obs_repr.rs` includes
**hand-computed features**, such as single-player discard and tsumo EV / win-probability tables
(`sp_tables.rs`; comments around lines 566–643: "best ev discard", "best win prob discard"). An "oracle" variant also
sees 217 extra channels of hidden information (`oracle_obs_shape`).

**Action space.** 46 discrete actions: 37 discard/kan-tile choices, riichi, 3 chi types, pon, kan, agari (win),
ryukyoku, pass (`consts.rs`, `ACTION_SPACE`). Each state comes with a legality mask.

**Network.** `mortal/model.py`. `Brain` is a 1-D ResNet with channel attention over the 34 tile positions, ending in a
1024-dim feature. `DQN` is a dueling head: Q = V + A − mean(A) over legal actions, with illegal actions set to −∞. The
example config uses 40 blocks × 192 channels (`config.example.toml`, `[resnet]`), but the file warns that "most values
are dummy placeholders". A separate `GRP` network (a GRU over per-round score features) predicts the final placing.

**Reward.** `mortal/reward_calculator.py`. After each round (kyoku), the GRP network estimates the probability of
finishing 1st/2nd/3rd/4th. The reward for that round is the **change in expected placement points**,
`exp_pts[1:] - exp_pts[:-1]`, using placement points `pts` (defaults `[3, 1, -1, -3]`; the example config uses
`[6, 4, 2, 0]`). So the agent is paid for improving its expected final rank, not for the raw score.

**Algorithm.** `mortal/train.py`. The Q target is a Monte-Carlo return, `gamma ** steps_to_done * kyoku_rewards`,
with `gamma` = 1 in the example config. The loss adds three terms:
- MSE between Q and that target
- a **CQL** term (`logsumexp(Q) − Q(a_taken)`, weight `min_q_weight` = 5) when training **offline from logs**
  (`[dataset] globs = ['/path/to/dataset/**/*.json.gz']`)
- an auxiliary next-rank cross-entropy

There is also an `online` mode with a server/client setup (`server.py`, `client.py`) in which self-play games are
generated with Boltzmann exploration (`boltzmann_epsilon` 0.005, `boltzmann_temp` 0.05).

**Hybrid rule.** `enable_rule_based_agari_guard` (`libriichi/src/agent/mortal.rs`, around line 321): if the network
chooses to win (action 43) but the rule-based check says not to, the second-best action is played instead. The
learned policy is wrapped in a rule-based safety net.

**Results.** `docs/src/perf/strength.md` reports a **1v3 duplicate** setup, where each set of 4 games reuses the same
seed so the walls are identical and luck cancels out. Against the akochan AI, Mortal "3.1" averaged +1.89 rank points
per game and akochan −5.67, over 13,152 games as challenger (39,456 Mortal seats); deal-in rate 11.3% vs 13.0%.
Training time is not stated in the docs I read.

**Takeaways.**
- **Learning from logs (offline RL / imitation) is a valid starting point.** You don't have to start from random play.
- Reward the thing you care about (final rank) through a learned predictor, so every round gets a credit signal.
- A fair comparison needs duplicate seeds.
- Feed the network hand-engineered features where they are cheap (EV tables) instead of hoping it rediscovers them.
- Keep a rule-based veto on top of the learned policy.

---

## 5. suragnair/alpha-zero-general: AlphaZero-style MCTS for any two-player board game

**Environment access.** You subclass `Game.py` and implement `getInitBoard`, `getNextState(board, player, action)`,
`getValidMoves`, `getGameEnded`, `getCanonicalForm`, `getSymmetries` and `stringRepresentation`. **The search needs a
perfect forward model**: `MCTS.search` calls `game.getNextState` to imagine future moves.

**Observation.** The board as a 2-D array, always shown from the current player's side (canonical form). Symmetries
(rotations and flips) are used for data augmentation.

**Action space.** A fixed-size vector `getActionSize()` with a validity mask. `MCTS.py` multiplies the policy by
`valids` and renormalises.

**Reward.** Only the game result from `getGameEnded`: +1 for a win, −1 for a loss, a small value for a draw.

**Algorithm** (`Coach.py`, `MCTS.py`, `main.py`):
- Self-play with MCTS (`numMCTSSims` = 25 per move, PUCT with `cpuct` = 1). Moves are sampled in proportion to visit
  counts for the first `tempThreshold` = 15 moves, then chosen greedily.
- Each position is stored as (board, π from visit counts, final result z).
- The network is trained on that data, then a **new network is kept only if it wins ≥ 60% of 40 arena games**
  against the previous one (`updateThreshold`, `arenaCompare`).

**Network.** `othello/pytorch/OthelloNNet.py`: four 3×3 conv layers (512 channels, batch norm), then FC layers of
1024 and 512, with a softmax policy head and a tanh value head.

**Compute and results.** README: 6×6 Othello, about 80 iterations × 100 self-play games × 25 simulations per move,
"took about 3 days on an NVIDIA Tesla K80". It is compared against random and greedy baselines in a plot.

**Notable extra: `rts/`.** A toy RTS on an 8×8 grid with gold, workers, barracks, infantry and a town hall
(`rts/README.md`). Actions are one-tick grid moves (move, gather, return, attack, train, build, heal). The README
reports that a damage-based game end "was not returning any good results". The game ends on a timeout of 200 ticks,
and the winner is decided by a score built from money and unit health. Even a heavily simplified RTS needed a hand-made
evaluation function to learn anything.

**Takeaways.** MCTS is very strong when you have an exact simulator of a turn-based game, and useless without one.
A screen-reading bot can't run `getNextState` on Warcraft III.

---

## 6. Farama-Foundation/ViZDoom: Doom from pixels

**Environment access.** A fork of the ZDoom engine with a C++ API and Python bindings (`src/`, `AGENTS.md`). It can
run off-screen and in synchronous mode, where the game waits for each action. The README claims "up to 7000
frames/steps per second in sync mode, single-threaded on a modern CPU". Asynchronous modes run at a fixed 35 tics per
second (`docs/api/python/enums.md`). Gymnasium environments live in `gymnasium_wrapper/`.

**Scenarios = small tasks.** Each scenario is a `.wad` map with a script plus a `.cfg` file that sets the buttons,
game variables, `living_reward`, `death_penalty`, timeout and resolution (`scenarios/*.cfg`;
`docs/environments/default.md`). Examples:

| Scenario | Buttons | Reward |
|---|---|---|
| BASIC | move left/right, attack | +106 for the kill, −5 per shot, −1 per tic; timeout 300 tics |
| DEFEND THE CENTER | turn left/right, attack | +1 per kill, −1 for death; ammo is limited, so the agent must learn not to waste it |
| HEALTH GATHERING | turn left/right, forward | +1 per tic alive, −100 for death |
| MY WAY HOME | turn, forward, strafe | +1 for reaching the vest, −0.0001 per tic |

**Observation.** The screen buffer, plus optional depth, **labels** (per-pixel object IDs), automap, audio,
notification text and game variables such as ammo and health (README "Features"; the observation wrapper in
`examples/python/learning_stable_baselines3.py`).

**Action space.** Binary buttons, exposed as `Discrete(n)` combinations or `MultiBinary`, plus continuous "delta"
buttons such as mouse turning, exposed as `Box` (`gymnasium_wrapper/base_gymnasium_env.py`, lines 85–126). The docs
recommend the MultiBinary variants, because Doom is meant to be played with several buttons held at once.

**Algorithms in the examples.**
- `examples/python/learning_stable_baselines3.py`: SB3 PPO with `MultiInputPolicy`, images resized to 60×80,
  16 environments, `frame_skip` 4, `n_steps` 128, lr 1e-3, rewards ×0.01, **1M timesteps** by default.
- `examples/python/learning_pytorch.py`: a dueling DQN on 30×45 grayscale frames (four small conv layers of 8–16
  channels), `frame_repeat` 12, 5 epochs × 2,000 steps, replay memory 10,000, batch 64.
- `examples/python/shaping.py`: a shaping reward kept in a map-script variable (USER1 grows by 100 per medkit picked
  up), read through game variables and added to the base reward.

**Takeaways.**
- Even this "pixels only" platform relies on the engine for the reward and for fast synchronous stepping.
- Training is done on **tiny, purpose-built scenarios**, not the full game.
- Frame skip (4–12) and very small images (30×45 to 60×80) keep the sample count and network size manageable.
- The labels buffer exists because perceiving objects from pixels is the hard part.

---

## 7. google-research/football: Google Research Football

**Environment access.** A C++ football engine (based on Gameplay Football) with a Python Gym environment
(`gfootball/env/football_env.py`). It can run without rendering. The README says the environment takes "a single
action per 100 ms". Scenarios are Python scripts that place players and set the episode rules
(`gfootball/scenarios/*.py`). For example, `academy_empty_goal_close.py` sets `game_duration = 400` and ends the
episode on a score, on the ball going out of play, and on loss of possession.

**Observation** (`gfootball/doc/observation.md`):
- `raw`: ball position, direction and rotation; positions, directions, fatigue, cards and roles of every player;
  score, steps left, game mode
- `simple115_v2`: a 115-float vector
- `extracted` (SMM): four 72×96 "minimap" planes (left team, right team, ball, active player). The PPO example uses
  this, stacked over time (`--state extracted_stacked`)
- `pixels` / `pixels_gray`: a downscaled 72×96 frame

**Action space.** 19 discrete **high-level** actions: 8 directions, long/high/short pass, shot, sprint, release
direction or sprint, slide, dribble, release dribble (`observation.md`, "Default action set"). The pass target is
chosen automatically from the movement direction, and shots always aim at goal. Action set v2 adds
`action_builtin_ai` = 19, which hands control to the game's own AI for that step
(`gfootball/env/football_action_set.py`).

**Reward.** `scoring` gives +1 or −1 per goal. `checkpoints` (`CheckpointRewardWrapper` in
`gfootball/env/wrappers.py`) splits the distance to the opponent's goal into 10 zones and pays +0.1 the first time the
controlled player carries the ball into each zone. A goal pays out any checkpoints not yet collected, so the total is
capped.

**Algorithm and network.** OpenAI Baselines `ppo2` (`gfootball/examples/run_ppo2.py`) with `gfootball_impala_cnn`
(`examples/models.py`: IMPALA-style residual conv stacks of 16/32/32/32 channels, then FC-256). The paper's
reproduction script `repro_checkpoint_easy.sh` trains on `11_vs_11_easy_stochastic` with
`scoring,checkpoints` reward, 16 environments, `nsteps` 512, **50M timesteps**.

**Compute and results.** The repo provides trained checkpoints for `11_vs_11_easy_stochastic` and
`academy_run_to_score_with_keeper` but no wall-clock time. That is in the paper (arXiv 1907.11180), which I didn't
check.

**Takeaways.**
- **Academy scenarios** are small, self-resetting drills, the football version of ViZDoom's mini-maps.
- High-level actions (an automatic pass target) cut the learning problem down a great deal.
- `builtin_ai` as an action is a clean hybrid: the agent can hand back control to the scripted AI.
- The checkpoint reward is a capped, one-time progress bonus, the same idea as Pokemon's "max progress so far".

---

## 8. edbeeching/godot_rl_agents: RL through a game-engine plugin

**Environment access.** A Godot add-on plus a Python package. In the game you add an `AIController2D/3D` node and
implement four GDScript methods: `get_obs()`, `get_reward()`, `get_action_space()` and `set_action()`
(`docs/CUSTOM_ENV.md`). A `Sync` node exchanges JSON messages with Python over **TCP port 11008**
(`godot_rl/core/godot_env.py`: `DEFAULT_PORT = 11008`, `_send_as_json`, `_get_json_dict`, message types
`action` / `reset` / `close`). Python can launch an exported game binary with `--speedup` and `--action_repeat`
(`_launch_env`), or attach to a game running in the editor. Several environment copies run inside one executable;
the JumperHard example uses 16 per executable (`docs/EXAMPLE_ENVIRONMENTS.md`).

**Observation.** Whatever `get_obs()` returns: usually a short float vector, plus sensors. The sensors are
`RayCastSensor` (a cone of rays that can report object class), `GridSensor` and `CameraSensor`
(`docs/NODE_REFERENCE.md`). In Ring Pong, the tutorial game, the observation is just the ball's position and velocity
relative to the paddle, 4 floats.

**Action space.** Named discrete and/or continuous actions declared in `get_action_space()`, mixed if needed.
JumperHard has a discrete jump plus continuous turn and move.

**Reward.** Set by game code (`ai_controller.reward += 1.0` when the ball hits the paddle in Ring Pong). JumperHard
pays a dense reward for getting closer to the next platform, +10 for reaching it and −10 for falling.
`docs/GENERAL_TIPS.md` explains three shaping options for "reach a goal":
1. A negative reward proportional to the distance, with the warning that it can teach the agent to end the episode
   early.
2. A reward for the change in distance.
3. A reward only when the agent beats its best distance so far, which helps when obstacles mean it has to move away
   from the goal first.

The same file advises normalising observations to about ±1 and using positions relative to the agent.

**Algorithms.** Wrappers for SB3, Sample Factory, RLlib and CleanRL (`godot_rl/wrappers/`). The SB3 example
(`examples/stable_baselines3_example.py`) runs PPO with `MultiInputPolicy`, `n_steps` 64, lr 3e-4,
1M timesteps by default. It can export the model to **ONNX** so the game itself runs inference without Python
(`Sync` node "Onnx Inference" mode). Imitation learning from recorded human demos goes through the `imitation`
library (`docs/IMITATION_LEARNING.md`, `examples/sb3_imitation.py`).

**Compute and results.** No numbers beyond the defaults.

**Takeaways.** This is the cleanest picture of what an RL-ready game looks like: the game itself provides compact
observations, a reward hook, a reset hook, a speed-up and many copies of itself. Every item on that list is something
a screen bot has to fake from outside.

---

## Comparison table

| Project | Env access | Observation | Action | Reward | Algorithm | Compute / scale (as stated in repo) |
|---|---|---|---|---|---|---|
| PokemonRedExperiments | PyBoy emulator, save-state reset, headless, 64 processes | 3×72×80 gray frames + RAM features (HP, levels, badges, event bits, visited-map crop) | Discrete(7) buttons, 24 frames per action | Δ of progress score: events, badges, heal, unique tiles; stuck penalty (all from RAM) | PPO (SB3), CNN+MLP | Checkpoints at ~440M steps (v1), ~26M (v2); no wall-clock given |
| DouZero | Game reimplemented in Python; rule-based move generator | 54-dim card encodings (373/484-dim) + LSTM over last 15 moves | Score each legal move (action as input) | Terminal ±2^bombs (ADP) or ±1 | Deep Monte-Carlo, self-play, 3 seat models | 4 GPUs, "days"; #1 of 344 on Botzone |
| rlcard | Python card games; `obs` + `legal_actions` dict | Game-specific tensors (Mahjong 6×34×4, Dou Dizhu 54-dim) | Discrete with legal mask (Dou Dizhu 27,472 or 309 abstract) | Terminal payoffs | DQN, NFSP, CFR, DMC | Toy: Blackjack DQN improves in 500 episodes |
| Mortal | Rust emulator (libriichi); mjai JSON protocol for real clients | (1012, 34) feature planes incl. hand-computed EV tables | 46 discrete with mask | Δ expected rank points per round via GRP network | Offline DQN + CQL from logs; optional online self-play | Emulator 40K games/h (4090 + 7950X); beats akochan in 1v3 duplicate |
| alpha-zero-general | Hand-coded `Game` class with forward model | Canonical board array | Fixed vector + valid mask | Win/loss/draw | AlphaZero MCTS + self-play + arena gating | 6×6 Othello: ~3 days on a K80 |
| ViZDoom | Modified Doom engine, sync mode, off-screen | Screen (+ depth, labels, automap, audio, variables) | Binary buttons (Discrete/MultiBinary) + continuous deltas | Per-scenario script: kills, living reward, death penalty | PPO / DQN examples | Env up to 7000 steps/s; example 1M steps |
| Google Research Football | C++ engine, Gym env, scenario scripts | Raw state / 115 floats / 4×72×96 minimap / pixels | 19 high-level actions (+ built-in-AI action) | Goals ± checkpoint progress bonus | PPO2 (IMPALA CNN) | Repro: 50M steps, 16 envs |
| godot_rl_agents | Godot plugin, TCP JSON, speedup, many envs per binary | Whatever the game sends: vectors, raycasts, grid, camera | Declared discrete/continuous | Game-code hook; shaping tips | PPO etc. via SB3/SF/RLlib/CleanRL; ONNX export; imitation | Example default 1M steps |

---

## Common patterns

1. **A simulator the learner fully controls.** Every project can reset instantly (save states, scenario scripts, a
   re-dealt hand), run faster than real time (headless emulators, sync mode, `speedup`, a Rust engine) and run many
   copies at once (64 PyBoys, 16 environments per Godot binary, multi-process actors). Sample counts run from about
   10^6 (ViZDoom and Godot examples) through 5×10^7 (Football) to 4×10^8 (Pokemon v1).

2. **Rewards come from true game state, not from pixels.** Pokemon reads RAM, ViZDoom and Godot use script hooks,
   Football and the card games use the engine. Even "pixels-only" ViZDoom gets its reward from the engine.

3. **Observations are compact and pre-digested.** The usual tricks: very small images (30×45 to 72×96), grayscale,
   2–4 stacked frames, minimap planes, or plain feature vectors. Mortal and DouZero use no pixels at all, and Mortal
   adds hand-computed features. Godot's tips: normalise to ±1 and use relative coordinates.

4. **Actions are made coarse and legal.** Frame skip or action repeat (4–24 frames, or 100 ms per step). High-level
   macro actions (Football's auto-targeted pass). Masks over illegal actions (rlcard, Mortal, AZG). Scoring
   candidate actions instead of one output per action (DouZero). The legal-move list always comes from rule code.

5. **Reward shaping is a difference of progress, paid once.** Pokemon pays the change in a "max progress so far"
   score, Football's checkpoints are collected once, and Godot's third option pays only for beating the best distance.
   Small per-step costs (ViZDoom `living_reward`, Pokemon `stuck`) stop the agent dawdling. Godot's tips warn that
   constant negative rewards can teach it to die early.

6. **Small drills before the full game.** ViZDoom scenarios, Football academy, save-state starts in Pokemon, and the
   tiny 8×8 RTS in AZG. Nobody learns full 11-a-side football or full Doom from scratch as a first step.

7. **Simple algorithms at scale.** PPO for real-time games; Monte-Carlo value regression for card games (DouZero,
   Mortal with `gamma` = 1); MCTS only where an exact forward model exists.

8. **Hybrids with rules are normal.** Rule move generators (DouZero, rlcard), a rule veto (Mortal's agari guard),
   "let the built-in AI decide" (Football `builtin_ai`), rule-based baselines to train and test against (rlcard model
   zoo, akochan). Learning from logs or demonstrations is a first-class option (Mortal offline training, Godot
   imitation).

9. **Careful evaluation.** Arena gating (AZG: keep the new net only if it wins ≥ 60%), duplicate seeds (Mortal 1v3),
   fixed evaluation decks (DouZero `generate_eval_data.py`).

---

## Lessons for our bots

### Where w3bot stands compared with these projects

| Requirement | What the RL projects have | What w3bot has today |
|---|---|---|
| Reset | Instant (save state, script) | `deploy/w3.sh restart`: quit, score screen, lobby, new game. Seconds to tens of seconds, through menus |
| Speed | Faster than real time, headless | One War3 window running in real time on one PC, shared with Genshin |
| Parallel copies | 16–64+ | 1 (one screen, one mouse) |
| True state for reward | RAM, engine hooks | Only what is on screen: OCR of gold/lumber/food, minimap squares, health bars, selection-panel names |
| Step rate | Hundreds to thousands per second | A few decisions per second at best (each step needs a capture + OCR + input) |
| Episode length | Seconds to minutes (drills) | A full game, about 15–30+ minutes |

A rough budget makes this concrete. The smallest training runs above use about **10^6 steps** (ViZDoom and Godot
example defaults). At 3 decisions per second on one real-time game, 10^6 steps is about 93 hours of continuous play,
before counting resets, crashes and the hours the PC is busy with Genshin. Football's 5×10^7 would take years. **So
end-to-end RL for "play Warcraft III" from the screen is not realistic for us.** Our build order, economy split,
defence trigger and wave logic should stay rule-based. They already encode knowledge that an RL agent would need
millions of games to rediscover.

### Where RL (or something close to it) could help

Look at what the successful projects train on: short episodes, a dense signal, a small action set, observations
already reduced to a few numbers, and a cheap reset. Parts of our bots that fit that description:

1. **Tuning the rule bot's own parameters (the best value for effort).** w3bot already exposes `first_wave`,
   `wave_step`, `peasants`, the retreat thresholds (50% / 70% HP) and the camp-difficulty thresholds (12 / 30 army
   food). Treating these as a **black-box optimisation or bandit problem** with whole-game win/loss (or score-screen
   numbers) as the signal needs tens to a few hundred games, not millions of steps. This isn't deep RL, but it is the
   part of RL that fits a real-time, one-instance game. Use a fixed map and AI difficulty and alternate settings, in
   the spirit of Mortal's duplicate evaluation.

2. **Micro drills on a custom map: the ViZDoom/Football "scenario" pattern.** One example is "hero + 6 Footmen vs one
   creep camp": learn when to pull back a wounded unit, whom to focus, and when to Thunder Clap. Warcraft III comes
   with a World Editor and map triggers, so in principle a custom map can do what ViZDoom's `.wad` scripts do:
   re-spawn the fight when it ends and show a score, for example on a leaderboard that we OCR. That gives us
   reset-by-trigger and a readable reward without touching game memory. I haven't checked how practical this is in
   1.24–1.27; it is a hypothesis to test. Even then, each episode is tens of seconds in real time, so the budget is
   roughly 10^3–10^4 episodes. That suits a **small policy over a feature vector** (unit HP fractions and positions
   from health bars, hero HP and mana, cooldown flags) with a handful of macro actions (focus the lowest-HP enemy,
   pull back unit *k*, cast, attack-move). It does not suit a CNN on pixels.

3. **Timing sub-skills: fishing, rhythm, QTE-style bars (Genshin).** These have second-long episodes and a clear
   success/fail signal on screen. But the control is usually low-dimensional, such as "press when the marker is in
   the zone", and BetterGI already handles fishing with YOLO detection plus rules (`1-Game/1-Genshin/BetterGI-notes.md`).
   For such tasks, **tuning a threshold or a small controller by search** is usually cheaper and more reliable than
   RL. RL only pays off if the dynamics are hard to model by hand, for example a tension bar with hidden physics, and
   resets are cheap.

4. **Card and board mini-games: the DouZero/Mortal pattern.** If a target game is turn-based with discrete actions,
   don't learn from the screen at all. Train or reuse a policy in a **reimplemented simulator** (rlcard, DouZero,
   Mortal's mjai) and use the screen bot only for perception (OCR or templates turning the screen into a game state)
   and input. The community `DouZero_For_HLDDZ_FullAuto` project linked from DouZero's README seems to be exactly
   this (I didn't read it).

5. **Learning from logs or demonstrations instead of from scratch.** w3bot writes `bot.log` and debug screenshots,
   and `observe.py` records AI-vs-AI games. Mortal shows that offline training on logged games works (with CQL to
   stay close to the data), and Godot ships an imitation-learning path. A realistic first learned component is
   **behaviour cloning** of some decision the rule bot or a human already makes, then checking whether it generalises
   better than the hand-written rule.

### Where rule-based logic is better (keep it)

- **Macro strategy and build orders.** Long horizons, sparse win/loss, and full games are expensive. Our rules
  already encode expert knowledge.
- **Anything with hard constraints:** placement validity, "never take miners off gold", control-group hygiene, menu
  handling. The RL projects themselves use rules here (legal-move generators, masks, Mortal's veto).
- **Perception.** OCR, colour masks, YOLO and templates are supervised or hand-tuned, not RL. When perception fails,
  the fix is better perception, not a policy.
- **Safety and recovery:** retreat at low HP, defence-first mode. Keep these as overrides even if a learned module is
  added, as Mortal does with its agari guard and Football with `builtin_ai`.

### What a minimal RL experiment on a real PC game needs

A checklist, adapted from what these repos provide and we would have to build ourselves:

1. **A Gym-style wrapper around the live game.** `reset()` → observation, and `step(action)` → (observation,
   reward, terminated, truncated, info), built on `winio.py` (capture, SendInput) and `vision.py` (OCR, masks).
   Model it on `RedGymEnv` or Godot's `GodotEnv.step`.
2. **A fixed decision period.** For example act every 250–500 ms and keep each action short, the same idea as
   Pokemon's `action_freq` and ViZDoom's `frame_skip`. Measure capture → decide → input latency and keep it well below
   the period.
3. **A compact observation from the existing vision layer.** Use 10–50 normalised numbers (Godot tips: about ±1 and
   relative to the hero or army centre), not raw frames. Add a tiny downscaled crop only if needed (ViZDoom works at
   30×45).
4. **A small macro action set with a legality mask.** About 5–15 actions, each expanding into a SendInput sequence.
   Mask actions the rules know are impossible, as rlcard and Mortal do.
5. **A reward read from the screen.** A change in on-screen quantities: health bars (ours vs theirs), units alive,
   gold or lumber deltas, or a custom-map score. Pay progress once (a "best so far" difference, as Pokemon and
   Football do), add a small per-step cost, and a terminal bonus for winning the drill.
6. **A reliable reset and a watchdog.** A custom-map trigger, a quick restart, or a save/load. Detect stuck episodes
   (Pokemon's `stuck` idea) and broken states (dialogs, toasts, alt-tab) and abort the episode instead of learning
   from garbage.
7. **Small, simple learners.** SB3 PPO or DQN with an MLP of about [64, 64] (rlcard's DQN size) runs on CPU, so the
   PC's resources go to the game.
8. **A rule baseline and fair evaluation.** Always compare against the current rule logic on the same scenario, and
   use arena-style gating (AZG) before letting a learned module into the real bot.
9. **A budget check before starting.** Steps per second × hours per day you can run it. If the drill can't produce
   about 10^4–10^5 steps in a few days, shrink the task, cut the action set further, or switch to parameter search or
   imitation.
10. **Offline only.** Single-player against the computer, as the w3bot README already requires.

### Bottom line

RL succeeds in these repos because each one owns a fast, resettable, parallel simulator with perfect reward signals.
For our screen-reading bots that infrastructure is missing, and building it costs more than the learning does. The
practical order is:

1. Keep the rules.
2. Tune their parameters with search over whole games.
3. Use imitation or offline learning from our own logs for narrow decisions.
4. Try true RL only on a short, self-resetting drill (a custom-map micro fight, or a timing mini-game) with a
   feature-vector observation and a handful of macro actions.
5. For turn-based card or board games, train in a simulator (rlcard, DouZero, Mortal) and let the screen bot handle
   only reading and clicking.
