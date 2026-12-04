# FPL Dugout

A personal **Fantasy Premier League** assistant that runs on your own machine or home server. It loads your squad, projects every player's points, and tells you what to do before each deadline: which transfers to make, who to captain, and when to play your chips. The aim is the highest possible **final overall rank**, not just the most points.

It is a small web app (Python + FastAPI + SQLite, with plain JavaScript pages) that you can install on your phone like an app.

> This is an unofficial hobby project. It is not affiliated with the Premier League or Fantasy Premier League. It only reads FPL's public data, at a polite rate, and never logs in or changes your team. You make every move yourself on the official site or app.

---

## Contents

1. [What it does](#what-it-does)
2. [The pages](#the-pages)
3. [Quick start](#quick-start)
4. [Configuration](#configuration)
5. [How the predictions work](#how-the-predictions-work)
6. [Why "rank" and not just "points"](#why-rank-and-not-just-points)
7. [Top-10k analysis](#top-10k-analysis)
8. [Yellow-card ban tracking](#yellow-card-ban-tracking)
9. [Running it on a home server](#running-it-on-a-home-server)
10. [Project layout](#project-layout)
11. [Tests and the backtest](#tests-and-the-backtest)
12. [Privacy](#privacy)
13. [Known limits](#known-limits)

---

## What it does

- **Projects points** for every player, for every fixture, for the next several gameweeks (GWs).
- **Reviews your team** before each deadline with a simple checklist: injuries, transfers, captain, chips, price changes.
- **Plans transfers** with an exact optimiser (not guesswork), including hits (-4 points), saved free transfers and chips.
- **Plans chips** (Wildcard, Free Hit, Bench Boost, Triple Captain) and changes its advice depending on how each chip actually works.
- **Estimates rank**, not only points: how many places a move is likely to gain, and how risky it is.
- **Shows live scores** while a gameweek is being played, including bonus points and automatic substitutions.
- **Warns about yellow-card bans** for every player, with exact FPL thresholds.
- **Gives each player a full profile page** with form, expected stats, ICT, price history, fixtures and a game-by-game log.

---

## The pages

The top bar is the same on every page and shows a countdown to the next deadline. A left-hand "rail" with your rank, bank, free transfers and chips appears on wide screens.

| Page | URL | What it is for |
|------|-----|----------------|
| **Home** | `/` | An overview of your team and the next deadline. A checklist marked *To do / Watch / All good* (squad health, transfers, captain, chip, prices) with one button to apply a recommendation. During a live gameweek it shows your running score. |
| **Team** | `/team` | Your points for the **current or a past gameweek**: the pitch with each player's points, captain and bench, plus the transfers you made that week. Picking a future gameweek takes you to Transfers. |
| **Transfers** | `/transfers` | Everything about the future. Three tabs: **Transfers** (sell and buy as on FPL, chips, ranked suggestions, insights), **Pick team** (your projected XI for any upcoming GW) and **History** (every transfer you have made). |
| **Fixtures** | `/strategy` | A fixture-difficulty grid for every club, with your clubs first. |
| **Players** | `/players` | Every player in a sortable, filterable table. Tabs for **Prices** (likely rises and falls) and **Injuries** (flags and a change log). |
| **Player profile** | `/player/{id}` | A full page for one player (see below). |
| **Settings** | gear icon | Override bank or free transfers, refresh data, reset your plan. |

### Making transfers

The Transfers page works the way FPL's does. Your squad is on the pitch and the player market sits beside it (below it on a phone).

1. Tap **✕** to sell a player. An empty slot appears and the list switches to that position.
2. Tap **+** to buy. You can also tap **+** first and then choose who makes way.
3. Free transfers, points cost and money in the bank update as you go. A complete, legal set of moves is saved to your plan; **Reset** clears the gameweek.

**Suggestions** and **Insights** sit next to the player list, and **Pick team** shows your best XI and captain.

FPL only publishes a transfer after the gameweek deadline, so the app cannot see one you have just confirmed there. Make the same move in the app and press **I've made this on FPL**; **Undo** reverses it, and after the deadline FPL's own data takes over. This covers normal transfers, not a Wildcard or Free Hit.

### Player cards and profiles

Click any player on a pitch and a card opens, split into three clear blocks:

1. **This gameweek** (highlighted): the points and a line-by-line breakdown of where they came from (minutes, goals, assists, clean sheet, bonus, defensive actions, cards and so on). For a future gameweek it shows the projection and a "why this projection" breakdown instead.
2. **Season so far**: total points, points per game, form, ownership, minutes and key stats.
3. **Price**: current price, change since the start, and transfers in and out.

**Full profile →** opens the player's own page with: projected points per upcoming fixture, a points-per-gameweek chart with a 5-game average, season stats that suit the position, the ICT index, rank among players in the same position, price history, set-piece duties, and a full gameweek log.

---

## Quick start

You need Python 3.11 or newer and internet access to `fantasy.premierleague.com`.

```bash
git clone <this repo>
cd fpl-tool

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

# Your manager ID is the number in your FPL team URL:
# https://fantasy.premierleague.com/entry/<THIS NUMBER>/event/1
export FPL_TEAM_ID=123456

python -m fpl.ingest                                   # download and process FPL data (first run takes a few minutes)
uvicorn --factory fpl.app:get_app --port 8012          # start the app
```

Open <http://localhost:8012>.

**Just want to look around?** Run the whole app on fake data with no network and no team ID:

```bash
python scripts/demo.py
```

---

## Configuration

Everything is set with environment variables. Copy `.env.example` to `.env` if you like.

| Variable | Default | Meaning |
|----------|---------|---------|
| `FPL_TEAM_ID` | none | Your FPL manager ID. Without it the app still works as a player explorer. |
| `FPL_HORIZON` | `5` | How many gameweeks ahead to project. |
| `FPL_DATA_DIR` | `./data` | Where the database and cache live. |
| `FPL_DB_PATH` | `data/fpl.db` | SQLite file. |
| `FPL_CACHE_DIR` | `data/cache` | Cached API responses. |
| `FPL_MIN_INTERVAL` | `1.0` | Seconds between live requests to FPL (be polite, keep it at 1 or more). |
| `FPL_USER_AGENT` | generic | Sent to FPL with each request. |

---

## How the predictions work

Each player's expected points (**xP**) for a fixture are built from separate pieces, then added up:

| Piece | What it estimates |
|-------|-------------------|
| **Minutes** | Chance of starting and how long they play, from recent minutes and injury news. |
| **Goals and assists** | Expected goals (xG) and assists (xA) per 90 minutes, blended with last season and the typical player in that position so small samples do not mislead. |
| **Opponent and venue** | The opposing team's attack and defence strength, and home or away. |
| **Clean sheets and goals conceded** | A Poisson model of how many goals each side is likely to score. |
| **Saves, bonus, defensive contribution, cards** | Smaller pieces with their own estimates. |

The scoring values (4 points for a forward's goal and so on) are read from FPL's own game configuration, so rule changes flow through automatically.

You can see the pieces for any player: open their card or profile and look at **Why this projection**.

The full written specification, including every layer and factor, is in [`docs/MODEL.md`](docs/MODEL.md).

### The layers

Each layer only reads from the one above it:

1. **Projection** (`model.py`): xP per player per fixture.
2. **Valuation** (`valuation.py`): what a squad is worth in a gameweek (best XI, captain, chips).
3. **Options** (`strategy.py`, `planner.py`, `chips.py`, `optimiser.py`): every legal move priced in points.
4. **Rank** (`rank.py`): turns points into expected rank and risk.
5. **Presentation** (`home.py`, `pitch.py`, templates): shows the above and never recomputes it.

---

## Why "rank" and not just "points"

Points are the means, rank is the goal. Two plans that score the same points can be very different for rank:

- Owning a player **nobody else owns** gains you places when he scores and costs you little when he does not.
- Owning a player **everyone owns** protects you: if he hauls, you do not fall behind.

So the planner prices each plan in **places gained** as well as points, and offers four styles, from safe to bold, so you can pick the amount of risk you want. A Monte Carlo simulation (`montecarlo.py`) models how correlated players (such as teammates) behave to estimate the spread of outcomes.

### Chips

Chip advice is not one-size-fits-all. If you plan a chip for a gameweek, the planner changes how it builds options:

- **Free Hit**: builds the best one-week squad for that gameweek, then your team reverts.
- **Wildcard**: treats the squad as fully flexible with no hits.
- **Bench Boost**: favours playing strong bench players, since all 15 score.
- **Triple Captain**: favours the highest-ceiling captain.

Playing a Wildcard or Free Hit keeps your saved free transfers but earns none that week, and the Free Hit cannot be played in two gameweeks running. Both are built into the planner.

It also compares the gain against the value of **waiting** for a better gameweek. That waiting value is an assumption (85% of the best later window), so treat close calls as a coin flip.

---

## Top-10k analysis

To see what the best managers do, `scripts/sample_rivals.py` samples about 120 managers from the top of the rankings (public data only, anonymised, no names stored) and records their squads, captains and chips each week.

What the app uses it for, and what it deliberately does not:

- **Used:** *weekly net buying* (which players elite managers are moving into) as a small nudge. In a backtest it pointed the right way in 7 of 7 weeks.
- **Not used for decisions:** what the top 10k *currently hold*. Once lagged properly, it added nothing beyond overall ownership. Tags like "with the top 10k" are descriptive and mostly reflect that good players are popular.
- Chip usage by the top 10k is shown for context.

It is a small sample, so it is a hint, not proof. Run it yourself with:

```bash
python -m scripts.sample_rivals
```

The output goes to `data/rivals/sample.json`, which is not committed.

---

## Yellow-card ban tracking

Yellow cards show on pitch cards, the Players table, the player card and profile, and as warnings on Home.

FPL's rule for the Premier League: reach **5** yellow cards by your club's 19th league match, **10** by the 32nd, or **15** by the end of the season, and you miss matches (1, 2 and 3 respectively). The app counts how many cards a player has, how many more trigger a ban, and how many matches are left before the cut-off. A player one card away from a ban is flagged in red.

---

## Running it on a home server

`deploy/deploy.sh` copies the project to a Linux box over SSH, sets up a Python environment, and installs:

- a **systemd service** that keeps the app running, and
- **cron jobs**: a full data refresh at 06:30 UK time every day, and a light price refresh every 30 minutes.

```bash
FPL_HOST=user@your-server ./deploy/deploy.sh
```

Optional `FPL_DIR` (default `/mnt/fpl-tool`) and `FPL_PORT` (default `8012`). Put your team ID in `.env` on the server, **not** in git.

The app is meant to stay **private**: run it on your home network or behind something like Tailscale. It has no login, so do not expose it to the public internet.

### Install it on your phone

Open the site in your phone's browser and choose *Add to Home Screen*. It is a progressive web app, so it opens full-screen, and previously loaded pages still work offline.

---

## Project layout

```
fpl/
  app.py          web server: pages and JSON endpoints
  ingest.py       downloads FPL data (daily job and price job)
  client.py       polite, cached FPL API client
  db.py           SQLite storage
  model.py        player projections (layer 1)
  valuation.py    squad value per gameweek (layer 2)
  strategy.py     ranked transfer and chip strategies (layer 3)
  planner.py      simulates a plan of transfers and chips
  optimiser.py    exact squad optimiser (MILP via scipy/HiGHS)
  chips.py, chipplan.py   chip availability and timing
  rank.py         expected rank and risk (layer 4)
  montecarlo.py   simulated outcomes with correlation
  tiers.py        top-10k comparison and flow
  profile.py      full single-player profile
  cards.py        yellow-card ban logic
  home.py, pitch.py, live.py, players.py, transfers.py   page data
  prices.py, news.py     price changes and injury news
  rules.py        season rules (free transfers, chip windows)
  templates/      home, team (also Transfers), players, player, strategy
  static/         app.js, app.css, service worker
scripts/          demo, backtest, rival sampler, fixture capture
tests/            offline test suite
deploy/           home-server deploy script
docs/MODEL.md     the model specification
```

Note that `/team` and `/transfers` share one template (`team.html`) and switch behaviour by mode.

---

## Tests and the backtest

```bash
pytest                       # offline, uses synthetic data, around 10 seconds
python scripts/backtest.py   # replays past gameweeks using only earlier data
python scripts/chip_wait.py  # tests how much a "better chip week later" really delivers (needs the top-10k sample)
```

The backtest scores the model on GW5 to GW12 (3,045 player-gameweeks) against simple baselines. The model has a lower error than the previous version and than "last 5 games of form", and less bias. Correlation is around 0.37 either way: weekly FPL points are mostly noise, so big further gains would need new information (team news, set pieces, betting odds) rather than more tuning. Tuning on early weeks did not help later unseen weeks, so defaults stay.

---

## Privacy

- Your team ID lives in the environment or a local `.env` file, which is ignored by git.
- `data/` (the database, cached API responses, and the top-10k sample) is ignored by git.
- The rival sampler stores no manager names.
- Nothing is sent anywhere except requests to FPL's public API.

---

## Known limits

- It is an aid, not an oracle. Projections are good on average, noisy week to week.
- Season rules in `rules.py` were checked against the official rules page and FPL's own data on 4 December 2026. Re-check them each new season.
- Sell prices are derived from your transfer history. If they look off, use the manual override in Settings.
- The chip "wait value" (a later chip week is counted at 85% of its promise) is only partly tested. `scripts/chip_wait.py` replays GW6 to GW12: Bench Boost came out at 0.77 and Triple Captain at 0.64, with wide error ranges, and Free Hit could not be tested because past injury news is not available. Re-run it as the season goes on.
- The top-10k signals rest on a small sample (see above).
- Live scores use provisional bonus points until FPL confirms them, so they can differ by a point or two.
- No login, no multi-user support. It is built for one manager.

- **Betting odds were tested and are switched off.** Blending bookmaker prices into team expected goals (`fpl/odds.py`) improved clean-sheet forecasts a little, but player-points error barely moved (RMSE 2.709 to 2.706 over GW5 to GW12), and it helped in GW5 to GW8 while hurting from GW9. To re-test, download the season CSV from football-data.co.uk and run `python scripts/odds_test.py <folder>`.

Ideas not built yet: richer expected-goals sources, deadline notifications, and a chart of places gained versus risk for each strategy style.
