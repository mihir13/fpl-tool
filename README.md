# FPL Dugout

Personal Fantasy Premier League assistant: loads your squad, derives bank / free transfers,
scores players over a fixture horizon and suggests transfers, captain and chip value.
Python + FastAPI + SQLite, installable PWA, private via Tailscale.

## Run
```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
FPL_TEAM_ID=123456 python -m fpl.ingest          # needs access to fantasy.premierleague.com
FPL_TEAM_ID=123456 uvicorn --factory fpl.app:get_app --port 8012
pytest                                           # offline, synthetic data
python scripts/demo.py                           # whole app on fake data, no network
```
First thing to do on a real machine: `python scripts/capture_fixtures.py` to verify every endpoint
shape (fixtures/, element-summary, entry/*) and save real samples.

## Pages (three pages and a settings drawer; deadline countdown on every page)
`/` **Home**: a checklist for the next deadline (squad health, transfers, captain, chip, prices), each marked To do / Watch / All good, with one button to apply the recommendation; shows live points, bonus and auto-subs while a GW is in progress ·
`/team` **Team**: the pitch for every GW (played = real picks, future = projected XI) with the transfer/chip planner and GW timeline; tabs **Suggestions** (ranked strategies via an exact MILP, chip timing) and **Fixtures** (difficulty grid, your clubs first) ·
`/players` **Players**: tabs **All players** (sortable table, click a row for details and price history), **Prices** (likely rises/falls, change log), **Injuries** (flags and status-change log) ·
⚙ **Settings** (top bar): bank / free-transfer override (otherwise derived from public history), refresh, reset plan.
Old URLs (`/planner`, `/strategies`, `/live`, `/prices`, `/news`, `/settings`) redirect to the new places.

## Projection model
`fpl/model.py` (v2) builds expected points per fixture from components: minutes/role, xG/xA per 90 shrunk to last
season + position, opponent attack/defence and home/away (Poisson clean sheets and goals conceded), saves, bonus,
defensive contribution, cards. Scoring values come from the game's own `game_config`.
`python scripts/backtest.py` replays GWs using only earlier data (no hindsight) against naive baselines and the
original v1 model. On GW5-12 (3045 player-GWs): RMSE 2.71 vs 2.79 (v1) / 2.90 (last-5 form); bias -0.10 vs -0.49;
correlation about 0.37 either way - weekly FPL points are noisy, so further gains need new information
(team news, set-piece roles, odds) rather than tuning. Tuning on GW5-9 did not improve unseen GW10-12, so defaults stand.

## Layout
`pitch.py` per-GW pitch data + planner candidates · `planner.py` transfer/chip plan simulation ·
`optimiser.py` MILP squad optimiser (scipy/HiGHS) · `strategy.py` strategy ranking + chip timeline ·
`fpl/client.py` cached polite API client · `ingest.py` cron job + `data_checked` gate ·
`squad.py` picks/transfers/free-transfer + bank derivation · `recommend.py` scoring + transfer search ·
`chips.py` chip availability/value · `rules.py` season rules (2026/27 values from third-party guides; confirm officially) ·
`app.py` API + page.

## Known limits / next
- Endpoints other than bootstrap-static are untested against the live API (see capture script).
- Free-transfer rules, chip halves and AFCON-style top-ups live in `rules.py`; verify them.
- Sell price is derived from transfer history; manual bank/FT overrides are on the page.
- Next: Understat xG, ILP optimiser, chip planner over multiple GWs, Telegram deadline message, sentiment.
