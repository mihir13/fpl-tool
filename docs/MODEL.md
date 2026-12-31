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
| Appearance | 1 pt (<60 min), 2 pts (60+) | P(60+), P(sub), recency-weighted (half-life 2 GW); expected minutes for returns = recency-weighted mean of minutes played | availability news scales via `_missing_share` |
| Goals | goal points by position x rate x minutes | per-90 xG blended 10% with goals; shrunk to last season (n0=4) and position average (n0=2); x opponent defensive weakness x venue | |
| Assists | 3 pts x rate x minutes | per-90 xA blended with assists; same shrinkage; x opponent weakness x venue | |
| Clean sheet | 4 pts GK/DEF, 1 pt MID | Poisson P(0 conceded) on opponent xG = league avg x their attack x our defence x venue; x P(60+) | calibrated: predicted .247 vs actual .271 |
| Goals conceded | -1 per 2 goals (GK/DEF) | same opponent xG | |
| Saves | 1 pt per 3 saves (GK) | saves/90 x opponent attack x venue | |
| Bonus | 1-3 pts | bonus/90 (shrunk) | not opponent-adjusted |
| Defensive contribution | 2 pts when threshold hit (DEF 10, MID/FWD 12) | recency-weighted hit rate when 60+ | |
| Cards | -1 yellow, -3 red | yellow/90 | |

Bans: "Suspended until 2 Jan" means out before that day and free from it (checked GW14-17: 0 of 10 played before, 9 of 10 on it).
Matches already missed through a ban (read from his cards) are left out of the minutes estimate, and so is a match cut short by his
own red card: they say nothing about his place. GW14-17 with the news known at the time: players back from or near a ban scored 3.13, projected
1.94 before and 2.54 now (54 cases, RMSE 3.61 -> 3.43; no change overall). A small sample, so check it again later.
Injuries keep the gradual return, even with an expected date: those dates were not reliable enough to beat it.

Stand-in keeper: when a club's usual keeper is flagged out for the next gameweek, the fit deputy is projected to start it (that week only).

Cover for absentees: when outfield players are flagged out, their team-mates' minutes for the next gameweek rise (by 12% at most) until the club's
minutes add up to a full team. GW14-17: clubs added up to 827 of the 894 minutes really played before this; the error fell in all four weeks,
mostly for players projected 1-4 points. Four weeks is a short test, so check it again later.

Team strength (attack, defence, venue): all finished matches, half-life 8 GW, goals 40% / xG 60%, shrunk (k=4), then
iteratively adjusted so each team is rated against the quality of opposition it actually faced (`opp_adjust`).

Tested and rejected (kept off, with the evidence):
- Top-10k transfer nudge (`tiers.CROWD_SHRINK`, on until GW18): fitted on managers chosen for their rank at GW13, so their earlier moves
  were bound to look good. LiveFPL readings GW15-17: -2.4 +- 2.4 points per unit of share moved, against +4.9 fitted.
- Overall net transfers: looks strong without injury flags (better in 8 of 9 weeks), nothing once the real flags are used (GW14-17).

Backtests replay each week with the injury flags and FPL team ratings saved before its deadline (kept from GW14), and with neither
before that (`backtest.known`, `backtest.blind`). Figures dated before GW18 used today's ratings and so flatter the rating blend: with
the ratings of the time it gained nothing over GW14-17 (RMSE 2.792 with, 2.791 without). Four weeks is too few to change the weight.
- Player-level opponent adjustment of past goals/xG/assists (`player_opp_power`): no gain at GW+1, +3 or +5 (r .3726 to .3731;
  .5004 to .4996-.5002; .5377 to .5367-.5375).

Measured accuracy (backtest, leak-free, GW5 onward): r .373 at GW+1, .50 at the 3-GW sum, .54 at the 5-GW sum. Single-gameweek
points are mostly noise, so decisions should lean on a 3-5 GW view.

### Layer 1b: points distribution (`dist.py`)
Same inputs as the factor ledger, but the *shape* instead of the mean. Three minute states (60+, sub, not used). Goals and assists
Poisson with an uncertain-rate mixture (mean-preserving); goals conceded Poisson so clean sheet and conceded points are tied; saves
Poisson; defensive contribution and cards Bernoulli; bonus conditional on goal involvement and tilted to match the model's mean bonus.
Availability mixes in a blank. Double gameweeks convolve the two fixtures. Output per player per GW: `haul` (P of 9+ points) and `sd`.

Backtest (single-fixture players, GW5 onward; the calibration factors were fitted on this same data, so these are in-sample):

| projected pts | P(9+) model, calibrated | P(9+) actual | sd model | sd actual |
|---|---|---|---|---|
| 0-2 | .021 | .022 | 2.07 | 2.26 |
| 2-3.5 | .062 | .064 | 2.94 | 2.92 |
| 3.5+ | .145 | .129 | 3.70 | 3.54 |

Raw (uncalibrated) the model understates hauls by about 1.6x and sd by 7%; `HAUL_CAL`/`SD_CAL` correct that (the haul factor fades from 1.6 to 1.0 between 3.5 and 5 projected points, because at 4.5-5.5 the full factor over-called: .23 vs .07 actual, only 59 cases). Top-end hauls are therefore the least certain number here. The mean stays within 0.02
of the projection. Used by: rank variance (`rank.pvar`), armband options, differentials.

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

### Risk modes (`rank.GAMMA`, `rank.risk_adjust`, `strategy.build(risk=...)`, `GET /api/modes`)
A mode is a price on variance versus the field. Owning player i changes your relative sd by about (1 - e_i) sd_i; not owning him
leaves you exposed by e_i sd_i (e = effective ownership). The difference (1 - 2 e_i) sd_i is positive for differentials and negative
for template players, so each player's projection gets one linear term: `xP + gamma (1 - 2 e) sd`.

| mode | gamma | effect |
|------|-------|--------|
| safe | -0.15 | pulls toward the template (high effective ownership) |
| balanced | 0 | points only (rank ordering, variance as tie-break) |
| differential | +0.12 | rewards low-owned, high-upside players |
| punt | +0.30 | strongly rewards variance |

The adjusted score drives candidate search (optimiser, single swaps) and the order of the list; `pts_score`, `rank_exp` and
`rank_gain` always use real points. Free Hit variance is measured over the same window as every other option (its week plus
your own squad for the rest). Today (GW14, 1-week-old calibration): safe gives up about 0.7 xP versus balanced, punt about 1.6 xP.
Gamma values were chosen so a mode costs a few points, not a squad (0.6 once swapped Haaland for Barry, -13 xP).

### Chip planner (`chipplan.py`, `GET /api/chips`)
Value of chip c in gameweek g = my gain - P(a random manager plays c in g) x field gain. My gain uses your real squad
(Bench Boost = bench points; Triple Captain = one extra captain score; Free Hit = best one-week squad minus yours; Wildcard = best squad
over the window minus yours). One chip per gameweek: the schedule is the best assignment of held chips to distinct weeks, and the
"use now / wait" call needs now >= 0.85 x the best later week.
- **Field use** comes from `chip_plays` in the game data: share already used this half, the hazard of the rest (average of the last
  six gameweeks), a deadline surge before the half's chips expire (x1.5, x2.5, x4 in the last three weeks; assumption), and a boost
  when a week has doubles (BB/TC) or blanks (FH) (assumption, `EVENT_BOOST`).
- **Field gain** is measured on a template squad (most-owned players; cheap most-owned bench).
- **Rules (checked online, Dec 2026):** two of each chip, first set expires at the GW19 deadline, second set from GW20, one chip a week.
  No double or blank gameweek is scheduled before GW19, so today every week is a single-fixture week.
- **Finding:** with no doubles, only 1-5% of managers play any chip in a given week, so the field correction is small (<=0.7 points) and
  chip timing is driven by your own squad. The field matters when doubles and blanks appear: that is when the model's boost applies.
- **Known weakness:** the template bench is probably too strong (field Bench Boost gain ~12 vs a typical real bench), which overstates the
  field's side slightly. It is multiplied by a small play rate, so the effect on timing is small.

### Monte Carlo rank (`montecarlo.py`, `GET /api/montecarlo`)
4,000 simulated futures over the horizon. Each player's result is drawn from his own distribution (layer 1b, spread widened by
`SD_CAL`); one set of draws scores every option, so options are compared on the same futures. Your points use the XI, captain and
chip chosen ahead of time from projections (no hindsight). The field's points are scale x ownership x the same draws. Final rank =
N (1 - Phi((your total - (field mean + field points)) / field sd)); the edge shrink is one constant for every option.
- Output per option: rank p10/p50/p90, places gained versus rolling (mean, p10, p90) and the probability of beating a roll.
- Check against the closed form (GW14, 5 GWs): mean places gained 67.4k / 67.6k / 66.4k (sim) vs 66.7k / 66.1k / 64.2k (closed form).
- Shown in the app under each option when no plan is in progress. First call builds the player distributions (about 14 s), then cached.
- **Team shocks (added):** teammates are linked by a Gaussian copula with two shocks per club and week (goals scored, goals conceded
  via the opponent). Measured this season: defender-defender .53, keeper-defender .65, attacker-attacker .11, opposing outfield -.16;
  the simulation reproduces .55 / .63 / .13 with marginals unchanged (`LOAD_DEF`, `LOAD_ATT`). Effect: holding several defenders
  from one club is riskier than independence suggested (3-transfer option fell from +49k to +31k expected places).
- **Haul tail (added):** `dist.calibrate` reshapes each pmf (regions <=2, 3-8, 9+) so P(9+) matches the calibrated haul chance with the
  mean exactly unchanged: 2.1% / 6.1% / 12.1% vs actual 2.2% / 6.3% / 15.1% (bands 0-2, 2-3.5, 3.5-4.5). Spread now 2.07 / 3.01 / 3.74
  vs actual 2.26 / 2.92 / 3.54, so the old spread stretch is gone.
- Limits: the field is its expected squad plus a normal spread; double-gameweek fixtures share one shock per week.

### Top-manager reference (`tiers.py`, `scripts/sample_rivals.py`, `GET /api/tiers`)
What the top 1k and top 10k actually hold, from a sample of real squads read from the public FPL API (no names stored; `data/rivals/`,
never committed). The league standings give ranks 1-10,000 directly: pages are sampled in three bands (ranks 1-1,000, 1,001-5,000,
5,001-10,000), a few managers from each, each weighted by how many managers his band stands for. About 60 pages x 2 managers; one
request per 1.1 s, so roughly 15 minutes for the whole job (a deeper "top 100k" needs random managers and ~80 minutes, so it is off).
- Output: share of the tier holding each player, effective ownership (captain counts 2), captaincy share, your overlap with the tier, the players
  they hold and you don't, players you hold and they rarely do. Always shows the effective sample size and the +- error (about +-10 points
  at 25 managers, +-5 at 100).
- Cross-check against LiveFPL's public top-10k table (GW13): Haaland 96% owned here vs 164% EO there (95% owned + captaincy), Rogers 87 vs 87%,
  Tavernier 79 vs 79%, Van Hecke 87 vs 79%, N.Jackson 62 vs 74%: within the stated error.
- Not yet used by the rank layer: risk modes still define "template" by overall ownership.

## Calibration log (Dec 2026, GW4-12; small samples, treat as soft)
| Setting | Evidence | Applied |
|---------|----------|---------|
| Edge over field (`rank.EDGE_SHRINK`) | Projected edge of your actual squads +7.8/GW vs realised +6.3/GW (ratio .81, n=9). Week-to-week the two are uncorrelated (r -.15): single-week edge is noise. | forecast edge x0.8 (level only, never changes the order of options) |
| Triple Captain field rate (`chipplan.TC_SLOPE`) | Observed TC hazard vs the week's top projected points: r .76 (slope 1.3/pt; 0.8 without GW7). | slope 0.8, centred on 5.8 pts |
| Bench Boost, Free Hit, Wildcard field rate | Hazard vs template bench: r .48 / -.47 / -.72, n=9. No usable signal. | none (flat hazard) |
| Deadline surge `SURGE`, double boost `EVENT_BOOST` | No finished first-half deadline or double gameweek yet this season. | assumptions stay; recheck at GW19/20 |
| Risk gammas `GAMMA` | Cannot be backtested (needs rival managers' squads). Cost check only: safe gives up ~0.7 xP, punt ~1.6 xP vs balanced. | unchanged (judgement) |
| Level of projections | Your squads projected 51.7 vs actual 57.7; field 43.9 vs 51.3 (autosubs, bench and ownership hindsight not modelled). Both sides are low by similar amounts, so the edge is fine; absolute totals are not. | none |

## Known gaps (build order)
1. (done: distributions and haul probability) Next: Monte Carlo rank distribution from these.
2. (done: risk modes, Monte Carlo) Next: tune gamma against what actually moves rank.
3. (done: chip planner) Next: DGW/BGW appear around GW20+, recheck then; calibrate EVENT_BOOST and SURGE against past DGW weeks.
4. Price-change value, free-transfer value, press-conference/team news, penalty takers.
5. Forecast edge is overstated (about +12/GW vs ~+7 historically): shrink toward history.
