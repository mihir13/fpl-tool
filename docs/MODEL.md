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
| Goals | goal points by position x rate x minutes | per-90 xG blended 10% with goals; shrunk to last season (n0=4) and position average (n0=2); x opponent defensive weakness x venue | first-choice penalty taker: +0.05 xG per 90 (`pen_xg90`) |
| Assists | 3 pts x rate x minutes | per-90 xA blended with assists; same shrinkage; x opponent weakness x venue | |
| Clean sheet | 4 pts GK/DEF, 1 pt MID | Poisson P(0 conceded) on opponent xG = league avg x their attack x our defence x venue; x P(60+) | opponent xG x `cs_scale` 0.91: predicted .271 vs actual .273 (GW5-16; see Quick wins) |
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

## Quick wins (22 Dec 2026)
Leak-free replay, GW5-16. Reproduce with `python scripts/quickwin_evidence.py` and `python scripts/backtest.py`. One part-season:
the differences in r and RMSE below are all within noise.

| | RMSE 1 GW | r 1 GW | r 3 GW | r 5 GW | RMSE 5 GW | bias | top25 |
|---|---|---|---|---|---|---|---|
| before | 2.706 | .382 | .507 | .550 | 7.497 | -0.102 | 4.89 |
| after | 2.706 | .382 | .507 | .551 | 7.515 | -0.038 | 4.83 |

**Clean sheets (`cs_scale` 1.0 -> 0.91).** Predicted rate .240 -> .271, actual .273 (220 team-matches); Brier .1940 -> .1929.
It also lowers the goals-conceded deduction, which uses the same opponent xG. Alone it costs r .001 and top25 0.06.

**Penalty takers (`pen_xg90` 0.05).** Only FPL's first-choice taker gets it. Takers: residual (actual - predicted) +0.57 -> +0.40,
RMSE 3.843 -> 3.821 (224 player-weeks); all players RMSE 2.7064 -> 2.7048. Smaller than a penalty's full worth because past
penalties are already in their xG. The sweep kept improving up to 0.12, but a team only earns about 0.10 penalty xG a game,
so the rest is likely general under-rating of good players. Weak evidence: among players who played 60+, takers beat their
projection by about the same as everyone else (+1.14 vs +1.02, se 0.30, before this change). Taker order is today's, not as it
was at the time (mild hindsight). The bump does not pass to the deputy when the first choice is out.
Corner and free-kick takers showed no extra residual: no set-piece term.

**Betting market (`odds.py`, off — backtested, does not help yet).** The full ingest caches football-data.co.uk's results CSV
(played matches) and `fixtures.csv` (coming matches) in `data/odds/`; both files' columns verified against the live site
22 Dec 2026 (160 played matches priced; `fixtures.csv` held no Premier League rows that day — it only lists imminent matches,
so live pricing may arrive late in a gameweek). Setting `FPL_MARKET_WEIGHT` (0-1) blends their implied expected goals into
live projections. Backtest 22 Dec 2026 (`scripts/odds_test.py data/odds`, leak-free replay GW5-16, all 110 matches priced):

| weight | RMSE | r | bias | team-goal loglik/side | CS Brier |
|---|---|---|---|---|---|
| 0 | 2.7058 | .3816 | -0.038 | -1.4659 | .1940 |
| 0.25 | 2.7079 | .3799 | -0.051 | -1.4690 | .1944 |
| 0.5 | 2.7112 | .3774 | -0.062 | -1.4744 | .1951 |
| 0.75 | 2.7155 | .3741 | -0.073 | -1.4821 | .1962 |
| 1.0 | 2.7211 | .3700 | -0.083 | -1.4920 | .1975 |

Every weight hurts: squared error rises monotonically (w=0.25: +0.0120/player, 80% bootstrap range +0.0026 to +0.0218,
better in only 4/12 weeks; even w=0.1 worsens team-goal loglik). The market's implied goals correlated less with actual
goals than the model's own (r .24 vs .34 over 220 team-sides) — part-season noise or the average pre-match prices lagging
team news; either way there is no evidence to switch it on. **Keep `FPL_MARKET_WEIGHT=0`.** Re-run the test after GW25ish
with a bigger sample before reconsidering.

**Free Hit bench (`optimiser.ONE_WEEK_BENCH` 0.01 -> 0.2 outfield, `ONE_WEEK_BENCH_GK` 0.04).** A bench player scores only when
a starter does not play. Likely starters (60+ in 2 of the last 3) then missed: GK 3.7%, DEF 12.1%, MID 9.4%, FWD 9.5%. With ten
outfield starters at 10%, the 1st/2nd/3rd substitute is needed with P = .65/.26/.07 (mean .33); 0.2 allows for team news known
at the deadline. GW17 example (fresh 100.0m): XI+captain 60.24 -> 59.82, outfield bench projection 6.5 -> 9.7.
Valuation still counts the bench as 0, so shown Free Hit gains can be slightly lower. Wildcard and multi-week squads keep
`BENCH_WEIGHT` 0.1.

**What "Show best Free Hit team" returns.** The top Free Hit option of `strategy.build` is `optimiser.solve` for that one
gameweek (flag: the request carries `{"gw": g, "chip": "freehit"}` in `chips`). It maximises
XI xP + captain xP + 0.2 x outfield bench xP + 0.04 x reserve keeper xP, within sale values plus bank and at most three per club,
on the projections after the top-10k nudge (`tiers.crowd_adjust`). The response's `objective` field states the weights, budget
and risk mode, and the Transfers page prints them. So the XI alone can be slightly below the highest XI money can buy: the
difference pays for substitutes. The "up to N changes" squads are listed after it. Its `score` / `gain` are something else (the
chip's worth against using free transfers, bench not counted) and rank the chip, not the squad. Outside Balanced mode players are
re-weighted by ownership (`rank.risk_adjust`) and the squad is not the highest-points one. The Bench Boost or Free Hit weeks
saved for other gameweeks do not change it; transfers planned for earlier weeks do (they change the squad and budget you hold).
The pitch views use the same nudged projections; the player market list does not.

**Projection refresh.** A full ingest stamps `proj_stamp`; the running app checks each minute and rebuilds its saved
projections when the stamp changes. The half-hourly price refresh (`--prices`, and `/api/refresh`) stamps it too when a player's
status or chance of playing differs from what the last rebuild saw (news wording alone does not count), at most once per
`FPL_NEWS_REBUILD_MIN_MINUTES` (55); a change inside that window is picked up by a later refresh. `FPL_NEWS_REBUILD=0` turns this
off. Cron runs log "news rebuild requested/deferred" to `data/prices.log`; the app logs each rebuild and its duration to the
service journal.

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

## Decision backtest (does following the tool beat simple alternatives?)
`python scripts/decision_evidence.py` (about 20 minutes; needs `data/` with one team's cached picks, history and transfers).
GW5-16 of one season, one manager's squads. Run 22 Dec 2026.

**Verdict: not shown.** The tool is clearly better than picking on recent form. It is not shown to be better than captaining
Haaland, rolling transfers over 5 weeks, or (season-long) the naive form policy. Treat every number as weak evidence.

**Method.** A decision for gameweek g sees rounds before g, that week's prices (element history `value`) and no news flags; the
bootstrap is rebuilt per week so today's injury flags and prices cannot reach the model (`tests/test_decisions.py` checks that
rewriting GW10 onward leaves the GW10 view unchanged). Transfers are the app's own top-ranked option (`strategy._build`, 5-week
horizon, real bank, selling prices and free transfers, hits charged). Every squad, whoever picked it, is scored the same way: XI,
captain and bench order from that week's projections, then FPL autosubs and vice-captain on actual minutes.
Ranges are 80% bootstrap over weeks.

### Captain (mean points, not doubled; 12 weeks)
| picker | own 15: mean / top-3 / regret | top 25 by points so far: mean / top-3 / regret |
|---|---|---|
| tool (top projected) | 6.67 / 5 / 5.25 | 5.58 / 3 / 6.67 |
| highest price | 6.75 / 7 / 5.17 | 6.75 / 3 / 5.50 |
| Haaland if available | 6.75 / 7 / 5.17 | 6.75 / 3 / 5.50 |
| best last-5 form | 5.00 / 5 / 6.92 | 4.33 / 0 / 7.92 |
| actual captain used | 6.25 / 5 / 5.67 | - |
| pool average | 4.13 / - / 7.78 | 4.02 / - / 8.23 |

Tool minus Haaland: -0.08 (-1.00 to +1.00) in the own squad, -1.17 (-2.00 to -0.33) in the top 25. Tool minus form: +1.67
(+0.25 to +3.17) and +1.25 (-0.42 to +2.83). The tool picked Haaland in 9 (own) and 8 (top 25) of 12 weeks; the gap is the few
weeks it moved off him.

### Transfers, one decision at a time (from the real squad at each deadline, then both squads held still)
| horizon | decisions | tool - roll | tool - form | form - roll |
|---|---|---|---|---|
| 1 GW | 12 | +2.42 (+1.25 to +3.58), won 9 lost 1 | +2.75 (+1.00 to +4.50) | -0.33 (-1.75 to +1.08) |
| 3 GW | 10 | +3.30 (+1.00 to +5.40), won 8 lost 2 | +5.80 (+2.09 to +9.60) | -2.50 (-5.70 to +0.60) |
| 5 GW | 8 | -0.88 (-5.12 to +3.38), won 4 lost 4 | +9.62 (+1.62 to +17.25) | -10.50 (-16.75 to -4.38) |

Form = sell and buy for the biggest rise in mean points over the last 5 weeks, one free transfer a week. The tool never took a hit.

### Transfers, following one policy every week to GW16 (total points)
| from | roll | naive form | tool | real squads, same XI rule | real score |
|---|---|---|---|---|---|
| GW5 | 701 | 707 | 683 | 687 | 697 |
| GW7 | 534 | 574 | 630 | 552 | 572 |
| GW9 | 447 | 471 | 458 | 444 | 466 |
| GW11 | 329 | 357 | 346 | 337 | 355 |

The tool beat rolling from 3 of 4 starts, naive form from 1 of 4, and the real squads (same XI rule) from 3 of 4. The GW7 start
supplies most of its margin. The four runs overlap, so they are not four samples. "Real score" includes a Triple Captain worth
13 at GW16; the replays play no chips.

### Chips (descriptive only: one decision per chip)
Window treated as closing at GW16 (the app looks to GW19). "Rule" = play in the week with the highest projection left, which is
what the Planner's schedule does for one chip, without its field-ownership correction.

| chip | mean gain over 12 weeks | best week | rule's week |
|---|---|---|---|
| Bench Boost | 11.4 | 23 (GW12) | 20 (GW13) |
| Triple Captain | 6.7 | 13 (GW7) | 13 (GW7) |

Do not read the rule's result as skill: projected and actual weekly gain barely correlate (r +0.06 and +0.16), and projections
are nearly flat without doubles (bench 10.2 to 13.7 against actual 3 to 23). A looser rule (play once now >= 0.85 x the best
later week) played both in GW5 for 5 and 6. Wildcard and Free Hit were not tested.

### Limitations
- One season, one manager, 12 weeks; a single haul moves any mean here. The same swap often recurs in consecutive weeks of the
  per-decision table, and the 3 and 5 GW windows overlap, so the ranges are too narrow.
- **In-sample parameters:** model settings (half-lives, `cs_scale`, `pen_xg90`, FPL rating weight) were chosen on these same weeks,
  which flatters the tool.
- Mild hindsight: team strength ratings, penalty order, players' clubs and fixture dates are today's.
- Not the whole live tool: no injury news (which would help it), no top-10k crowd nudge, rank re-ordering, chips or saved plan.
- Scoring holds squads still after one move in the per-decision table, although the app plans later free transfers.

Recheck after GW25 or so. Until then there is no case here for changing the live model.

## Known gaps (build order)
1. (done: distributions and haul probability) Next: Monte Carlo rank distribution from these.
2. (done: risk modes, Monte Carlo) Next: tune gamma against what actually moves rank.
3. (done: chip planner) Next: DGW/BGW appear around GW20+, recheck then; calibrate EVENT_BOOST and SURGE against past DGW weeks.
4. Price-change value, free-transfer value, press-conference/team news. Re-backtest the betting-market weight on a bigger sample (see Quick wins: it hurt at GW5-16).
5. Forecast edge is overstated (about +12/GW vs ~+7 historically): shrink toward history.
