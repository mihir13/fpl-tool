# FPL Dugout: model spec

Goal: the highest final overall rank. Points are the means; rank is the judge. This file is the single description of how
each thing counts. If a factor is not listed here, it is not in the model. Change a factor, update its row and its test.

## Layers (each reads only from the one above; none recomputes another's job)

| # | Layer | Code | Job | Output |
|---|-------|------|-----|--------|
| 1 | Projection | `model.py` | expected points per player per fixture, split by factor | `PlayerScore.by_gw`, `explain()` |
| 2 | Valuation | `valuation.py` | what a set of players is worth in a gameweek: best XI, captain, chips | `lineup()`, `squad_xp()`, `window_xp()` |
| 3 | Options | `strategy.py`, `planner.py`, `chips.py`, `optimiser.py` | every legal move priced in points (hits, banked free transfer, chip timing) | strategies with `gain`, `hit`, `score` |
| 4 | Rank | `rank.py` | points to expected rank and risk using the field and ownership; re-orders layer 3 only | `rank_exp`, `rank_gain`, `/api/rank` |
| 5 | Presentation | `home.py`, `pitch.py`, `workflow.py`, templates | show layers 1-4; never recompute them | pages |

Rule: `valuation.py` is the only code that selects an XI or applies the captain/chip multiplier. Rank never edits projections.

## Layer 1: factor ledger (per fixture, points = sum of rows)

| Factor | How it counts | Main inputs | Notes |
|--------|---------------|-------------|-------|
| Appearance | 1 pt (<60 min), 2 pts (60+) | P(60+), P(sub), recency-weighted minutes (half-life 4 GW) | availability news scales via `_missing_share` |
| Goals | goal points by position x rate x minutes | per-90 xG blended 10% with goals; shrunk to last season (n0=4) and position average (n0=2); x opponent defensive weakness x venue | |
| Assists | 3 pts x rate x minutes | per-90 xA blended with assists; same shrinkage; x opponent weakness x venue | |
| Clean sheet | 4 pts GK/DEF, 1 pt MID | Poisson P(0 conceded) on opponent xG = league avg x their attack x our defence x venue; x P(60+) | calibrated: predicted .247 vs actual .271 |
| Goals conceded | -1 per 2 goals (GK/DEF) | same opponent xG | |
| Saves | 1 pt per 3 saves (GK) | saves/90 x opponent attack x venue | |
| Bonus | 1-3 pts | bonus/90 (shrunk) | not opponent-adjusted |
| Defensive contribution | 2 pts when threshold hit (DEF 10, MID/FWD 12) | recency-weighted hit rate when 60+ | |
| Cards | -1 yellow, -3 red | yellow/90 | |

Team strength (attack, defence, venue): all finished matches, half-life 8 GW, goals 40% / xG 60%, shrunk (k=4), then
iteratively adjusted so each team is rated against the quality of opposition it actually faced (`opp_adjust`).

Tested and rejected (kept off, with the evidence):
- Player-level opponent adjustment of past goals/xG/assists (`player_opp_power`): no gain at GW+1, +3 or +5 (r .3726 to .3731;
  .5004 to .4996-.5002; .5377 to .5367-.5375).

Measured accuracy (backtest, leak-free, GW5 onward): r .373 at GW+1, .50 at the 3-GW sum, .54 at the 5-GW sum. Single-gameweek
points are mostly noise, so decisions should lean on a 3-5 GW view.

## Layer 2: valuation
- Best legal XI from the 15 (1 GK, 3-5 DEF, 2-5 MID, 1-3 FWD). Captain is the highest projection in the XI.
- Weights per player: bench 0, XI 1, captain 2, triple captain 3, bench boost gives the bench 1. A normal week sums to 12 slots.
- Invariants (tests): matches `pitch.lineup_xp`; weights sum 12 / 13 (3xc) / 16 (bboost); window = sum of weeks.

## Layer 3: options
- Roll, exact best 1-4 transfers (mixed-integer optimiser), runner-up single swaps, Wildcard, Free Hit, Bench Boost, Triple Captain.
- Hit = 4 points per transfer beyond the free ones. A banked free transfer is worth `FT_VALUE` (1.0, fixed; known gap).
- A chip now is charged for the best later window in the half (x0.85).
- Invariants (tests): a transfer's `gain` equals the valuation difference over the horizon; `net = gain - hit`; roll gain is 0.

## Layer 4: rank
- Field: N players; mean total = sum of GW averages; sd calibrated through your own total and rank (normal curve).
- Points to ranks: dRank/dPts = N phi(z) / sd (about 27k ranks per point at rank ~1.0M).
- Ownership (`selected_by_percent`) does not change expected edge, only variance of (you minus field).
- Variance per player = 1.85 + 2.49 x projected points (backtest fit). Expected rank = N (1 - Phi((total + edge - mean) / sqrt(sd^2 + extra variance))).
- Strategies are ordered by `rank_gain` (vs rolling); the points gap decides, variance only breaks near-ties.

## Known gaps (build order)
1. Distributions and haul probability (per-factor), then Monte Carlo rank distribution.
2. Risk modes: Safe (template), Differential, Punt.
3. Chip planner: season schedule, value relative to the field's chip use.
4. Price-change value, free-transfer value, press-conference/team news, penalty takers.
5. Forecast edge is overstated (about +12/GW vs ~+7 historically): shrink toward history.
