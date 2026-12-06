# solitaire-vision-bot

[![tests](https://github.com/DavelBuilds/solitaire-vision-bot/actions/workflows/tests.yml/badge.svg)](https://github.com/DavelBuilds/solitaire-vision-bot/actions/workflows/tests.yml)

**dsbot**: a computer-vision bot for Disney Solitaire

A Python bot that watches a mobile card game running in an Android emulator, works out the
state of the board from screenshots alone, decides on moves, and (on a spare account) plays
level after level unattended. It does not hook into or modify the game: it sees only what a
player sees, through ADB screenshots, and taps the screen through ADB like a finger would.

It has three modes:

- **Advisor** (`dsbot advise`) watches the screen and prints the next move for the level you are
  playing. It never taps; you make every move yourself.
- **Collector** (`dsbot collect`) leaves the game on its home screen and taps the hourly COLLECT
  reward, for hours at a time. It taps nothing else unless you ask.
- **Auto** (`dsbot auto`) plays levels by itself, on a spare account only.

![The Advisor on a red-carpet level: it has read every card, including the tilted ones, and suggests playing 3♣ (green), then 2♣, A♥ and K♣ (yellow, in order)](docs/advisor-red-carpet.jpg)

*The Advisor on a red-carpet level. It has read every card, tilted ones included, and plans a
four-card run: 3♣ now (green), then 2♣, A♥ and K♣ (yellow). Ranks wrap round, so A plays on 2
and K on A.*

> **Disclaimer.** This is a personal project, not affiliated with or endorsed by Disney or the
> game's developer. Game names belong to their owners; the small image templates in
> `templates/` are cut from the game's screen so the bot can recognise it. Automating a game may
> be against its terms of service: use it at your own risk, and only on an account you do not
> mind losing.

## How it works

```
 screenshot (ADB) --> screen classifier --> board reader + HUD reader --> game state
                          |                                                   |
                          |                                     solver (search + playouts)
                          v                                                   |
                    orchestrator  <------------------  move, buy or give up --+
                          |
                          v
                 safety guard --> tap (ADB)       every tap, allowed or refused, logged with its screenshot
```

- **Screen classifier** (`vision/screens.py`): template anchors and a short rule chain tell the
  board, home, stage popup, rewards, pop-ups, tutorials, loading screen and event screens apart.
- **Board reader** (`vision/board.py`, `vision/reader.py`): finds every card, including tilted,
  part-covered and fanned ones, reads rank and suit by template matching, works out which cards
  cover which, and finds bonus, wild, "?" and runner cards and puzzle-piece tiles.
- **HUD reader** (`vision/hud.py`): coins, prices, the draw pile, the streak tracker, stage cost.
- **Rules engine and simulator** (`game/`): the game's rules as learned by playing (ranks wrap
  round, streaks, bonus draws, runners), plus a level generator to test solvers on thousands of
  levels.
- **Solvers** (`solver/`): V1 searches runs of plays; V2 samples the hidden cards and plays each
  candidate move out many times. Buying a wild or extra draws is weighed the same way: the chance
  the buy finishes the level against what replaying the level would cost.
- **Orchestrator** (`orchestrator/loop.py`): the main loop for Auto mode: waits for screens to
  settle, handles every screen, recovers from crashes and stalls, stops cleanly when it is lost.
- **Safety guard** (`safety.py`): every tap passes through one checkpoint that re-reads the
  screen, allows only the buttons that screen permits, checks the colour and position of the
  button, enforces spending caps, and paces taps.

## Results

- **Simulator** (rules engine, generated levels, no buying): V1 wins 44.8% of 2,000 levels;
  V2 about 48%. A later tweak (V2 breaks near-ties toward plays that turn more cards over) was
  kept only after it won more of 6,000 levels: 47.3% against 46.5%.
- **Live, unattended:** a 10-hour overnight run with no crashes or stuck screens. In the latest
  hour, with up to 6,000 coins a level allowed for buys, it won 5 of 10 levels with 504 taps
  and no refused ones. It bought twice (+5 draws each time, judged 92% and 85% likely to finish)
  and both buys finished their level; everywhere else it judged a buy not worth its price and
  gave up.
- **Tests:** 232 tests, most of them on recorded game frames.

[`DESIGN.md`](DESIGN.md) is the full engineering log: the game rules as discovered, each reader
fault found in live runs and how it was fixed and measured, the solver experiments, and the
safety rules.

## Known limits

- **One screen setup.** The templates were made in BlueStacks 5 at 1600 x 900, 240 DPI. Other
  sizes and other emulators are untested and will most likely not read.
- **Tested in WSL.** It runs from WSL on Windows. Python run directly on Windows should work
  but has not been tried.
- **New screens stop Auto.** The game adds events and tutorials often. A screen the bot has not
  seen makes it wait, press back at most twice, then stop and save the screenshot; each new
  one needs a template and a rule. Collector mode leaves event intros with no close X (the
  cooking event's COOK!) alone, where Auto taps through.
- **The solver's model is simplified.** Playouts ignore runner cards' movement, the outcome of
  "?" cards and streak rewards. The daily chase event's bonus for a run of wins is not counted
  when deciding to give up. A +4 bonus card has no template yet and counts as +0.
- **Buying is tuned on one account.** The buy-or-give-up rule's starting win rate (40% a try)
  comes from one spare account's history, and the count of losses on a level starts again
  with each run.
- **Advisor pace.** A suggestion comes about 1.5 to 5 seconds after the cards stop moving.

## What you need

- Windows 10/11 with **BlueStacks 5**, the game installed and signed in.
- In BlueStacks: **Settings > Display** set to **1600 x 900** at **240 DPI**, landscape (the
  screen templates were made at that size), and **Settings > Advanced > Android Debug Bridge** on.
- **Python 3.11 or newer**, on Windows itself or in WSL. BlueStacks' own `HD-Adb.exe` is used,
  so no separate Android tools are needed.

## Install

From the project folder:

```
python -m venv .venv
.venv\Scripts\activate          (WSL or Linux: source .venv/bin/activate)
pip install -e .
```

Keep the folder after installing: the tools read their screen templates from `templates/` and
write logs to `runs/` in it.

## Set up

Start BlueStacks, then:

```
dsbot devices
```

This lists your BlueStacks instances, which ones answer, and their names:

```
  BlueStacks App Player        Pie64      running on 127.0.0.1:5555
  BlueStacks App Player 1      Pie64_1    running on 127.0.0.1:5565
```

With one instance there is nothing to set. With several, copy `dsbot.example.toml` to
`dsbot.toml` and fill in what applies:

```toml
device = "BlueStacks App Player"        # the instance Advisor and Collector use
protect = ["BlueStacks App Player 1"]   # instances nothing may tap without --main
throwaway = "BlueStacks App Player 2"   # the only instance Auto may play on
```

An instance can be given by its window title, its instance name (`Pie64_1`) or its port. Every
command also takes `--device "<name>"` for one run. BlueStacks can move an instance's port
between restarts; names keep working when it does.

## Advisor

Open a level, then:

```
dsbot advise
```

```
[181314_969] play 10♣, then J♥
[181323_285] play J♥
[181330_102] draw (no play: draw from the pile), 16% chance a draw helps
```

Each line comes once the board has stopped moving, usually 2 to 5 seconds after your last move.
It also reads the stage cost when you open the stage, so it can say when a wild or extra draws
are worth buying; pass `--entry 2300` if you start it with a level already open.
`--solver rollout` thinks further ahead and is a little slower. `--save` keeps each frame it
gave advice on, with the advice drawn on it, in `runs/advisor/`. Stop with Ctrl+C.

## Collector

Leave the game on its home screen, then:

```
dsbot collect --hours 8
```

It looks about once a minute. When COLLECT shows, it waits a random 1 to 5 minutes, checks
the screen twice, and taps it. By default it taps nothing else, so a pop-up covering home just
makes it wait. These options let it clear what the game puts in the way, each only after the
screen has stayed up 10 to 20 seconds:

| Option | What it does |
| --- | --- |
| `--close-popups` | taps the X on offers and other pop-ups (never on the stage screen) |
| `--tap-continue` | taps through "Tap to continue" reward screens |
| `--scene-back` | presses back on the scene view to return home |

Anything else it does not recognise (an event screen with only a PLAY or COOK button, say) is
left alone, and it waits for the next COLLECT.

To stop it, press Ctrl+C, or create an empty file named `STOP` in `runs/` (delete it before the
next run). Each run logs every tap, with a screenshot, in `runs/collector/<time>/`.

To run on an instance listed under `protect`, add `--main`. That is the only way to tap a
protected instance, and only for that run.

## Auto

```
dsbot auto --minutes 60 --solver rollout
```

Plays levels on the `throwaway` instance: it picks the base stage, plays each board, gives up a
lost level and starts the next. It buys nothing by default. `--cap 6000` lets it spend up to
6,000 coins a level (and, unless `--session-cap` says otherwise, a run) on a wild or extra
draws, and only when the playouts say the buy is worth more than replaying the level;
`--reserve` keeps a minimum balance. It also claims free gifts, closes pop-ups, taps through
reward screens and the game's tutorials, waits out the loading screen, and restarts the game
if it stops responding (`--restarts`). On a screen it does not know it waits, presses back at
most twice, then stops; it also stops after 4 minutes with nothing changing. Unknown screens
are saved in `runs/auto/<time>/unknown/`. `dsbot auto --help` lists everything.

## Safety

Every tap goes through one guard (`src/dsbot/safety.py`). It checks the screen right before each
tap, allows only the buttons that screen and mode permit, checks the price of anything that
costs coins against your caps, and paces taps. Every decision, allowed or refused, is logged
with its screenshot.

## If something goes wrong

- **`dsbot devices` shows nothing running:** check Android Debug Bridge is on in BlueStacks'
  Advanced settings, then restart BlueStacks.
- **BlueStacks installed somewhere else:** set `adb` and `bluestacks_conf` in `dsbot.toml`.
- **Advisor shows `unknown` on a level:** the display is probably not 1600 x 900. Other sizes are
  not supported yet.
- **A run stops on a screen it does not know:** the screenshot is in that run's folder.

## Tests

```
pip install -e ".[dev]"
pytest
```

Most tests read recorded game frames (`tests/frames/`) and labelled data (`dataset/`), from a
spare account only. They are about 570 MB, so they come as a separate download: get
`dsbot-test-data.zip` from this repository's Releases page and unzip it in the project folder.
Without it, the tests that need it are skipped and the rest still run.

`tools/test_frames.py` rebuilds `tests/frames/` from new recordings, and `tools/test_data.py`
packs the zip; both refuse any frame from an account other than the spare one.

For how it works in depth, see [`DESIGN.md`](DESIGN.md).

## Licence

MIT, see [`LICENSE`](LICENSE). The licence covers this code, not the game or its artwork.
