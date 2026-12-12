# AI4game

Game automation that works the way a person plays: it reads the screen and presses keys and clicks.
Nothing reads game memory or modifies game files. Everything runs on a Windows PC and is driven from a Mac over SSH.

| Folder | What it is |
|---|---|
| [`1-Game/1-War3/`](1-Game/1-War3/README.md) | **w3bot**, a screen-reading Warcraft III (1.24–1.27) Human bot that plays offline custom games against the built-in AI |
| [`1-Game/1-Genshin/`](1-Game/1-Genshin/BetterGI-notes.md) | Notes on how [BetterGI](https://github.com/babalae/better-genshin-impact) automates Genshin Impact, and the daily one-dragon scheduler for the PC |

The two share one PC, one screen and one mouse, so they take turns: w3bot won't start while Genshin is
running, and the BetterGI daily task waits while w3bot is in a game.
