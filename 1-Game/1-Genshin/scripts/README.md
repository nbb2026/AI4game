# BetterGI JS scripts

Our own scripts for [BetterGI](https://github.com/babalae/better-genshin-impact). Each folder is installed as
`E:\BetterGI\User\JsScript\<name>\` and run through a script group of the same name
(`User\ScriptGroup\<name>.json`, see `Primogems.group.json` for the shape). A one-dragon task whose name is not
built in runs the script group of that name.

They were written against BetterGI 0.68.0 and still run on 0.69.0 (the PC's version on 2027-01-01).
All of them work from screenshots and simulated input only, at 1920×1080.

| Script | What it does | Spends |
|---|---|---|
| `Primogems` | Reads the Primogem and Intertwined Fate counts from the Wish screen and logs them | nothing (read-only) |
| `Heart46` | Daily resin step: Oceanid until 46 Cleansing Hearts are in the bag, then the domain | Original Resin only |
| `OceanidOnce` | One Oceanid fight with the same guards as `Heart46`, for testing | 40 Original Resin |
| `Level90` | Raises characters below level 90, gathers and farms what they are missing | materials, Mora, Original Resin |
| `RecoverParty` | Teleports to a Statue of the Seven and checks that all four HP bars are full | nothing |
| `RosterCheck` | Logs the stats page of the four party members | nothing (read-only) |
| `Starconch168` | Gathers Starconches every two days until the bag holds 168 | nothing |
| `TartagliaBag` | Counts Tartaglia's ascension and level-up materials in the bag | nothing (read-only) |

## Daily one-dragon order

The config 默认配置 on the PC runs, in order: 领取尘歌壶奖励 (teapot rewards), 领取邮件 (mail), **Heart46**,
合成树脂 (condense resin), 领取每日奖励 (daily reward), **Level90**, **Primogems**.

The groups `Heart46` and `Level90` each run `RecoverParty` first, then the script itself.

## Heart46

Replaces the built-in boss and domain steps, because those cannot stop at a stock target.

- Counts 净水之心 (Cleansing Heart) with BetterGI's inventory counter, up to three reads. A count is accepted when
  two reads agree and it is plausible against the last one (never lower, at most 10 higher).
- Below 46 it fights the Oceanid (纯水精灵) once per loop: `SpecifyRunCount` with `RunCount = 1`, and it refuses to
  start unless both resin-refill switches are off.
- During the fight it watches the screen itself. If the character is swimming, it stops attacking and swimming
  back to the platform comes first (`OCEAN_SHORE`). When the boss bar disappears it stops the fight, walks to the
  Trounce Blossom, presses F and closes the reward screen (`OCEAN_HANDOFF`, `ONCE_FLOWER`).
- At 46 hearts it saves `state.json` (`done: true`) and from then on spends the resin in the domain 荒废砌造坞
  with the strategy `钟离八重雷神桑多涅`, in runs of 20. It also goes to the domain when only 20 to 39 resin are
  left, which is too little for a boss. A failed domain run is retried at most twice (`DOMAIN_RETRY`).
- It reads the Original Resin from the map before and after each round. Two rounds in a row that spend nothing
  stop the script.
- Before the guild step it reads the daily commission progress in the Adventurer Handbook (F1), claims Encounter
  Point rewards that are already earned, and may run one extra 20-resin domain so that the daily reward can be
  claimed. The extra run happens at most once per game day (`commission-day.txt`).
- It can use a Transient Resin once per game day, only after finding it in the bag and reading a use count of
  exactly 1 (`transient-day.txt`).
- When it ends normally it logs `HEART46_DRAINED=<resin>` (below 20) and one-dragon goes on. If a read cannot be
  confirmed it logs `HEART46_BLOCKED`, sends no more input, and waits for you to stop BetterGI or to spend the
  resin by hand and open the map.

`state.json` to start from: `{"goal":46,"done":false,"count":0}`. The two `*-day.txt` files start empty.

## Level90

- Opens the character screen and visits each slot. For a character below 90 it records name, level and cap in
  `progress.json`, then levels up or ascends as far as the current materials allow, and records what is missing
  (`LEVEL90`, `LEVEL90_COST`, `LEVEL90_RESULT`). Screens it does not recognise are saved as PNGs and skipped.
- Gathers local specialities along pathing routes, each set at most once per 48 h: 鬼兜虫 (Onikabuto), 清水玉 (Clearwater Jade), 琉鳞石 and 微光角菌.
- Farms three bosses for ascension materials: 深邃摹结株, 秘源机兵·构型械 and 隐山猊兽, with the strategy
  `培养首领护盾`. One run at a time with the refill switches off, never below 40 Original Resin, and for two of
  them it leaves 80 resin untouched. It reads the resin from the map after every run; when a run spent nothing it
  goes back to the statue and retries, at most twice. An arena guard reads the minimap position and walks back to the arena centre (`BOSS_CENTER`); it
  stops the fight if the position is lost 10 times in a row.
- `focus.txt` picks one job for the next run (a character name, `源核1`, `猊兽2`, `材料120`, …) and is reset
  to `all` as soon as it is read.

The character names, targets and slot order in `main.js` fit one account; change them for another.
Start files: `progress.json` as `{}`, `focus.txt` as `all`. The other state files are created on the first run.

## Files that are not in this repo

These are other people's work or game art, so install them yourself.

**Pathing routes** from [babalae/bettergi-scripts-list](https://github.com/babalae/bettergi-scripts-list)
(`repo/pathing`), copied into the script folder under these names:

| File in the script folder | Route (`info.name`) | Author |
|---|---|---|
| `Level90/route1.json` … `route14.json` | `01-鬼兜虫-镇守之森-3个` … `14-鬼兜虫-八酝岛(西北侧龙骨北)-1个` | 起个名字好难的喵 |
| `Level90/jade1.json` … `jade7.json` | `B01-清水玉-沉玉谷南陵-悬练山-下方-6个` … `B07-清水玉-古茶树坡-东南-3个` | 起个名字好难的喵 |
| `Level90/scale1.json`, `scale2.json` | `01-琉鳞石-沃陆之邦七天神像东北-14个`, `03-琉鳞石-石火坠陨处-10个` | 汐 |
| `Level90/horn1.json` … `horn3.json` | `02-微光角菌-33个`, `06-微光角菌-14个`, `03-微光角菌-13个` | 幻想千岁 |
| `Starconch168/01-…` … `05-…` (names in `routes.json`) | the five 星螺 routes | 柠檬茶叶 |

**Image templates** (PNG, cut from a 1920×1080 screen):

- `Starconch168`, `TartagliaBag`: `Bagpack.png` and one PNG per item name, from the script 背包材料统计 in
  bettergi-scripts-list. `TartagliaBag` also has `CultivationItems.png`, `Materials.png` and `SliderBottom.png`.
- `Heart46`: `F.png`, `box.png` (Trounce Blossom icon), `resin.png`, `openResin.png`, `transient.png`,
  `encounter.png`. `OceanidOnce` and `Level90`: `F.png`, `box.png`.
- `Primogems`: `fate28.png` … `fate52.png`, the Intertwined Fate icon at nine sizes (28 to 52 px, step 3).

## Testing one script

`BetterGI.exe --startGroups <name>` from the desktop session, for example through a scheduled task.
The PC has two for this: **"BetterGI Level90"** and **"BetterGI RecoverParty"**. The game stays open afterwards.
