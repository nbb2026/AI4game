# AI4game

Game automation for a Windows PC, and two small Mac apps.

## Games

The game automation works the way a person plays: it reads the screen and presses keys and clicks.
Nothing reads game memory or modifies game files. Everything runs on a Windows PC and is driven from a Mac over SSH.

| Folder | What it is |
|---|---|
| [`1-Game/1-War3/`](1-Game/1-War3/README.md) | **w3bot**, a screen-reading Warcraft III (1.24–1.27) Human bot that plays offline custom games against the built-in AI |
| [`1-Game/1-Genshin/`](1-Game/1-Genshin/BetterGI-notes.md) | Notes on how [BetterGI](https://github.com/babalae/better-genshin-impact) automates Genshin Impact, the daily one-dragon scheduler for the PC, and our own BetterGI scripts |

The two share one PC, one screen and one mouse, so they take turns: w3bot won't start while Genshin is
running, and the BetterGI daily task waits while w3bot is in a game.

## Mac apps

| Folder | What it is |
|---|---|
| [`2-App/MacBook-Desktop-Widget/`](2-App/MacBook-Desktop-Widget/README.md) | Desktop cards for macOS: Claude and Codex quotas, recent files, a folder tree, simulation progress, stocks and more |
| [`2-App/Ink-Mirror/`](2-App/Ink-Mirror/README.md) | Shows on the Mac what you write on a tablet, as you write it, also on top of PowerPoint slides |

Each app builds with its own `build.sh` and needs only the Xcode Command Line Tools. Ready-made versions of the widget are in the
[releases of its earlier repo](https://github.com/nbb2026/MacBook-Desktop-Widget/releases).

## Credits

**BetterGI** (更好的原神) is made by [babalae](https://github.com/babalae) and its contributors. Source:
<https://github.com/babalae/better-genshin-impact>, licensed under
[GPL-3.0](https://github.com/babalae/better-genshin-impact/blob/main/LICENSE). It is a separate program and is not
included here; this repo is not affiliated with it. What comes from it:

- `1-Game/1-Genshin/BetterGI-notes.md` describes how BetterGI works, from reading its source.
- `1-Game/1-Genshin/strategies/check_strategy.py` is a Python port of its combat-strategy checks and main loop.
- `1-Game/1-Genshin/scripts/` holds our BetterGI JS scripts (daily resin, levelling, stock counts), see its README.
- The combat strategy and the daily scheduler are written for BetterGI and need it installed.
- w3bot borrows ideas from it (focus guard, releasing all input, checked menus), not code.

## License

Copyright (C) 2026 nbb2026. Licensed under the [GNU General Public License v3.0](LICENSE), the same license as
BetterGI, except `2-App/MacBook-Desktop-Widget`, which keeps its [MIT license](2-App/MacBook-Desktop-Widget/LICENSE). `check_strategy.py` is adapted from BetterGI's code, whose copyright stays with its authors.
There is no warranty.
