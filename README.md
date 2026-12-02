# FPL tool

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

## Pages
`/` pitch view for every GW (played = real picks/points, future = projected XI) with a transfer + chip planner ·
`/strategies` ranked strategies for a deadline (roll, 1-4 transfers via an exact MILP, chips) and chip timing ·
`/analysis` the original transfer list.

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
