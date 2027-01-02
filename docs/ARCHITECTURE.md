# FloorTwin (add-on, 0.4.x)

Home Assistant add-on (add-on folder `floortwin/`, Python package
`app/floortwin/`, image `ghcr.io/jhilkert90-wq/floortwin-{arch}`) that controls
underfloor heating with the two-node model and controller C.  The legacy
add-on lives in `jhilkert90-wq/ml_heating_underfloor` and stays unchanged;
FloorTwin depends on nothing there.  Plan and phases: `plans/ROADMAP.md`; releases: `docs/RELEASING.md`; project
knowledge: `memory-bank/`.

## Cycle
1. Read all states. After the health check `_hold_status` (0.108.2) puts the last value of unavailable on/off
   entities into `states` for up to `STATUS_HOLD_S` (30 min), so every reader sees the same (also
   `blocking_changed`). `_ignore_hanging` (0.133.2) then puts "off" there for a hot-water, disinfection or booster status
   that has been on for `blocking.MAX_ON_H` (6 h) or a defrost status for `MAX_DEFROST_H` (2 h). `_standing_still` (0.134.0)
   runs before the health check, `_without_standing_still` after it puts "unavailable" there for a room sensor that stands still
   (`standstill.py`, only with `room_sensor_standstill`). Legacy lock first (0.56.0): when `outputs.legacy_active(states)` the publisher
   turns inactive before any path that publishes (off, cooling, blocking, missing sensors). Climate
   mode from `heating_control_entity` (`config.climate_mode`: heat, auto, heat_cool, on → heating, cool → cooling;
   empty → always heating, 0.56.0). `_hold_inputs` (0.133.1) puts the last target and mode into `states` once they
   have been away for `fallback_room_missing_min`. A missing outdoor temperature takes `forecast.outdoor_now` (the
   weather forecast's value now, None without a forecast); then (0.92.3) `state["last_outdoor"]` for up to
   `OUTDOOR_HOLD_S` (6 h), with a room value without an end (0.133.1); still missing → status 4. A missing room is status 4 for
   `fallback_room_missing_min`, then `_room_missing` lets the cycle send `controller.emergency_curve`
   (`not ready`, source `room_missing`, status 1). Controller "A" of the comparison
   (`row["A"]`, 0.57.0) is `cycle._actual_outlet`: FloorTwin's setpoint while sending; in shadow
   `hp_supply_setpoint_entity`, else the legacy outlet only while `legacy_active`, else the measured
   supply while the floor loop heats (no return sensor: heat > 0.3 kW and no DHW), else none.
   Prediction tracking and the report's "FloorTwin vs running heating" use it.
2. Observer update every cycle (Kalman filter on room, screed, disturbance;
   interval-mean thermal power from HA history; DHW minutes = 0 apart from a defrost's negative heat,
   0.77.0). `Measurement.missing` (0.108.2) names configured inputs without a value; for the interval after such
   a reading `observe` keeps the disturbance and `dist_slow`. `_note_sensors` calls `Observer.new_sensor` when the
   room or return entity is another one. It also keeps `dist_slow`, an
   EWMA of the disturbance over `two_node_disturbance_slow_hours` (0.41.3, reset with `rebase`);
   `forecast.horizon_inputs(carry=True)` adds `observer.disturbance_series`: the slow part (same
   sign, at most the current value) over the whole horizon plus the rest fading with the decay
   profile. 0.97.0: `_storage_plan` and `_load_forecast` pass `carry=forecast.carry_in_plan()`
   (option `disturbance_forecast`, default `fade` = True); `_comfort_start` gets the plan's gain plus
   `forecast.disturbance_steps`, the predictions along the storage plan C's gain minus it;
   controller C and the cooling planner keep `carry=True`.
3. Off → status 6; cooling → `_cooling`, status 9 or 10 (0.139.0); blocking → status 2.
4. Target = target entity. The price/PV offsets never shift it (0.13.0); they are only the
   storage planner's comfort band (`price_expensive_offset_k` below, `price_cheap_offset_k` and
   `pv_offset_k` above). `pricing.current_info` runs for the expected heat pump power and
   the price sensors; it fetches Tibber prices only with `electricity_price_enabled` and
   `storage_mode` ≠ off and computes no offsets (0.14.0); the offset sensors are published as 0
   (`applied: false`, band in the attributes; `sensor.floortwin_target_offset` was removed in 0.56.0,
the legacy `sensor.ml_heating_cost_offset` stays). `price.py` keeps the
   Tibber cache and the HP power tracker.
5. Controller C (`floortwin/controller.py`):
   * steady-state screed for the target at outdoor/gain averaged over
     2 × `cascade_slab_hours`,
   * screed target = steady + Kp·(error + I/Ti), I frozen at limits (outlet
     max, heat-pump maximum power, no-heat), during fireplace, blocking and
     grace, and while |error| > `cascade_i_zone_k` (integral zone, 0.12.0),
   * power = Cs·(target − screed)/slab_hours + (screed − room)/R;
     outlet = screed + power/(η·ṁcp), or screed − `off_margin_k` when no heat is needed.
5a. Comfort start (`floortwin/comfortguard.py`, 0.83.0, storage active): before the plan is
   solved, the room without heat over the start delay is checked against the band edge; if it
   falls below, the plan's first hour is held on (`start_hold`) and the drive gets
   `push_to = clamp_max_abs` until the compressor runs. An announced start is held below the edge
   or once the GM went half way to the start. With `comfort_start_after_fall` (0.113.0) `expected_low` (measured room, its fall,
   learned after-fall) is a further trigger; `observe` and `note` keep `rooms`, `falls`, `event(s)` in `state["comfort_start"]`
   also while it is off, and the page *Entwicklung* reads them from the state file.
5b. Heat pump drive (`floortwin/hpdrive.py`, 0.16.0): the outlet from C or the storage plan is
   adapted to the NIBE's degree-minute logic – start push (supply + GM gap / minutes left within
   `hp_start_max_delay_min`, longer for demands below `hp_min_heat_kw`; without the start sensor
   supply + 1 K + 1 K/kWh shortfall), running feedback (correction += `hp_heat_feedback_k_per_kwh`
   · (wanted − delivered) · dt, −4…+6 K), off (running: C's deep value; standing: supply −
   `hp_off_below_supply_k`). State in `controller.hp`. The start push skips the upward step limit.
   Predictions use `heating = 0` until the predicted start. With the storage plan executed the start
   deadline is the first plan hour ≥ `hp_min_heat_kw` (`plan_heat_kw`, 0.19.2).
   0.59.0: while FloorTwin sends and a storage plan exists, the prediction runs the first hour on
   the outlet model and then follows the plan's hourly heat (`_heat_path`: `baseline_heat_kw`, or
   C + `PLAN_FOLLOW_SHARE` 0.5 · (plan − C) when the plan is executed) with `tn.simulate(power=)`.
   Log row `pred_path` = `C` / `plan` / null (constant outlet: shadow, tracked legacy outlet, no plan).
   Running with heat wanted: setpoint ≥ supply − 0.5 K (≥ supply when GM > −60), correction
   anti-windup – the drive never steers the GM to the stop while heat is wanted (0.20.0).
   `hpdrive.step_limit_free` skips the step limit for start push (up, waiting), stopping (down,
   running) and soft off (up, standing); the dead band and the clamps still apply.
   Defrost (`hpdrive.defrost_update`, 0.17.0, every cycle incl. blocked ones): event from the
   defrost signal; balance += signed interval heat (`heat_pos_kwh` + `heat_neg_kwh` from
   `loadforecast.energies_from_events`, scaled to the interval) − wanted kW (at the start) · dt;
   closes at balance ≥ 0 after the signal, or after `defrost_recovery_grace_minutes`; a rest is
   statistics only (0.18.1 – the observer/C already replace it; booking it into `corr` double
   counted). Running feedback frozen and HP-power samples skipped while open.
6. Safety chain: clamp → step limit (`max_step_up_k` / `max_step_down_k`) →
   dead band → rounding.  During blocking (DHW/defrost, 0.19.1) `_blocking_setpoint` sends: no
   heat wanted (plan / C's last demand) → screed − `off_margin_k`; heat wanted → DHW: actual supply
   (GM-neutral), defrost only: the previous setpoint. 0.37.0: during DHW the demand is the planned
   heat after the expected end (`_heat_after_dhw`); with GM known (`hp_start_estimate_entity`) the
   phase is `gm_steer`: setpoint = supply + (GM − target)/15, ±10 K, no step limit, target
   `gm_target` = max(gm_start − 20, gm_start − `hp_gm_aux_start_difference` + 50), held during a
   defrost. Grace after blocking: status 5 only, the heat
   pump drive decides (no hold).
7. Model heating curve (steady state) when the observer is not ready and,
   in `active` mode, outside `active_hours` (C's integral frozen).
   Step limit and grace use the setpoint currently in HA as baseline when
   FloorTwin sends, its own previous calculation in shadow.  The shared
   `sensor.ml_heating_state` only gets legacy codes (8 → 1, 5 → 2, 9 → 6);
   the FloorTwin code is in the `floortwin_code` attribute.
8. Publish (shared sensors only in `active`, never while the legacy add-on wrote
   `sensor.ml_heating_state` within `legacy_lock_minutes`), log, save.

Prediction accuracy is tracked for the outlet that really reaches the heat
pump: FloorTwin's own when active, the legacy outlet in shadow.

## Hot water planning (`dhw.py`, `dhw_calib.py`, 0.33.0 / 0.34.0)
- 0.77.0: a charge's `heat_kwh` is the positive heat (`integrate(part="pos")`), `floor_kwh` the
  negative heat of its defrosts (taken from the floor); `el_kwh` all of it. `cop_line` (Theil–Sen
  slope over pairs ≥ 2 K apart, clipped to `COP_SLOPE_RANGE` 0.03–0.2 per K, intercept = median)
  replaces the ±4 K median for `cop_at`; `floor_draw_kw` = mean floor heat per charging hour near
  the outdoor temperature; `prepare(heat_cop=…)` gives each candidate `floor_el_kwh` (draw ÷ heating
  COP of the hour), which `candidate_cost` pays at the hour's price. `dhw_calib.RULES` 2 makes the
  calibration run once more. `stats.VERSION` 3 and `data.DATA_RULES_VERSION` 2 rebuild those stores
  with the defrost heat during DHW booked as heating.
- Every cycle (any climate mode, also while blocked): `track` follows `dhw_status_entity` (start /
  end; a run ≥ 5 min is a charge; heat and electricity integrated from the HA history at the end),
  `go_step` holds / ends a go, `demand` decides mandatory / manual / extra / none for the next window,
  (0.61.0: `manual` from the dashboard flag `dhw_manual` – `take_manual_request` sets the day state
  `manual = pending` inside today's window; it is planned like the mandatory charge, ignores the
  extra threshold and the daily maximum; `track` → `done`, `go_step` → `no_demand` (0.131.0: only with a warm tank, else `st["retry"]` and `prepare` starts no
  candidate before `retry.at`), the window end →
  `expired`, flag `dhw_manual_cancel` → `cancelled`),
  `prepare` returns `fixed_occ` / `fixed_el_kwh` (running charge or issued go) and start candidates
  (window start + whole hours, occupancy per plan hour, electricity per hour).
- The storage MILP gets the candidates as binaries `Z` with Σ Z = 1 (hard), cost per candidate
  (`candidate_cost`), `Q ≤ p_max·(1 − occ)` and `Q ≥ p_min·(on − occ)`; the end-energy row is
  relaxed by the baseline heat of the DHW hours. Outputs `dhw_index`, `dhw_start_h`, `dhw_occ`,
  `dhw_el_kwh`, `dhw_cost_eur`.
- `cycle._dhw_decide` uses the plan's choice when `storage_mode: active`, else `dhw.cheapest`;
  start offset 0 → `go_step` issues go (only `mode: active`, legacy stopped). The go entity is
  published every cycle; `row["dhw"]` is logged. Controller C gets `slab_boost` =
  `precharge_k` (≤ 1 K, lead 3 h) when it controls; the integral is frozen meanwhile. 0.130.0: `precharge_kw` picks the
  demand: `ctrl.power_kw_last` (the last one before the pre-charge) or, with `dhw_precharge_steady` (under trial), the
  steady power at the feed-forward inputs. `C.dhw_precharge` logs both (`last_kw`, `steady_kw`, `last_k`, `steady_k`).
  `cforecast.run(precharge=…)` → `ctune.simulate` raises the screed the same way, and the charge blocks the forecast at its
  own time (`charge_steps` from `dhw_choice`, `fixed_occ` while it runs), without a storage plan, too.
- `__main__` polls every 15 s; `blocking_changed` reads only the blocking entities
  (`HAClient.get_entity`) and also fires when the DHW status differs from the tracked run.
- `loadforecast.build(dhw_el_kwh=…)` replaces the learned DHW profile by the planned blocks.
- 0.34.0: `learn_drop` keeps an EWMA cooling profile [K/h per local hour] for the load and the top
  sensor (not while charging, nor within `busy_until`); `predict` / `cross_h` use it. `demand`
  plans an extra charge when the top sensor crosses the threshold before the window ends
  (`extra_from_h`); `prepare` starts candidates there and sizes each with the predicted load
  temperature. The MILP gets `U_j ≥ Z_j − on(hour before the start)` (cost = start cost), and the
  floor start rows are relaxed by the DHW share of the hour and the hour before, so a floor run
  continuing after a charge is no new start.
- `dhw_calib.py`: background job (like `copmap_job`) that rebuilds the charges and the cooling
  profiles from 30 days of history (day chunks; 0.41.3: from the applied import's start, with all
  day classes); triggered by the dashboard flag file
  `two_node_data/dhw_calibrate`, at first start and nightly at 03:40; the result file is taken over
  by `merge` in the next cycle (charges booked meanwhile are kept).
- 0.37.0 compressor preheat: `track(freq=…)` marks a charge `cold` when the compressor frequency is
  0 at DHW on and stores `cpr_on` at the first frequency > 0; the charge gets `preheat_h` and
  `off_h` (`dhw_calib.preheat` computes the same from the history). `rate_at` divides by the
  charging hours only; `preheat_at` = median preheat of cold charges near the outdoor temperature
  (start value 0.5 h; 0 without `hp_compressor_frequency_entity`). `prepare` gives each start a
  `warm` variant (occ = charge; the MILP allows it only with `on` in the hour before, `Z ≤ on`) and
  a `cold` one (occ = preheat + charge, `heat_occ` = charge only, `U = Z`); a running charge still
  preheating gets `fixed_occ` = rest of preheat + charge and `fixed_heat_occ`.
- 0.37.0 stable start: candidates at the first possible start plus full clock hours; the start
  chosen before (`st["choice"]`) is `kept` (±5 min) and its cost is lowered by `KEEP_EUR` (0.05 €)
  in the MILP and in `cheapest`. `_dhw_decide` gives go only when the previous choice was already
  due (`choice.start ≤ now`; a first "now" sets it and holds = `hold: confirm`) or no later start
  fits. (A re-solve with later starts for `band_violated`, `hold: comfort`, was removed in 0.96.1:
  since the 0.55.2 lock no real alternative was left for it.) `dhw.ranked` logs the three cheapest starts.
- 0.37.1: `storage.plan` no longer lifts `pmax_h` to the baseline; the baseline is capped at
  `pmax_h` instead (`baseline_capped_kwh`), so it stays feasible. `hpdrive.drive(max_heat_kw=…)`
  (gross profile maximum at the current outdoor temperature, `cycle._max_heat_now`) caps the
  demand; `at_gm_floor` (GM ≤ gm_start − aux difference + 10) stops the correction from rising.
  0.37.2: at the floor the running outlet is capped at supply + `GM_FLOOR_HOLD_K` (2 K) and the
  correction cut to match; `defrost_update` lowers the event's `wanted_kw` to `last_demand_kw`.
- 0.39.1: `dhw.prepare(running=True)` marks the warm candidate at start 0 `warm_now`; the
  fallback `dhw.cheapest` no longer excludes it and adds `storage_start_cost_eur` to cold
  candidates (as `U_j` in the MILP); `ranked` shows the warm start now.
- 0.39.0 15-min prices: `PriceOptimizer._raw_entries` keeps Tibber's entries as given;
  `_price_entries` stays hourly (sensors, percentiles, price-fill pairs). `mean_price(a, b)` is the
  time-weighted mean over the raw entries, `block_price` allows a block past the data while its
  middle is known, `quarter_prices(now, h)` per 15-min slot. `storage.hourly_prices` uses
  `block_price`; `storage.quarter_prices` fills slots beyond Tibber with the block's filled price.
  `plan(prices_q=…)` → `dhw.candidate_cost(…, prices_q)` spreads each block's charge electricity
  (`el_kwh[k] / heat_occ[k]` per charging hour) over the quarters it charges in. `dhw.prepare`
  offers starts on quarter hours for `QUARTER_START_H` (4 h, at least `QUARTER_MIN_GAP_H` after
  the first start), full hours beyond. `prices_q` is stored in `plan_inputs`.
- 0.39.0 sensor change: `store_meta.json` holds `entities` (`entity_map()`); `fit.run` compares
  them (`sensor_changes`), starts from an empty store without re-importing seeds and sets
  `fresh_fit_pending` until a fit is accepted; `fit_once(fresh=True)` skips `limit_step`, the
  minimum gain and the curve-change limit.
- 0.38.0 defrost marginal cost: `dfprofile.marginal_factors(t, rh, f_low, f_high)` takes steady
  heat × net factor on a 5-Hz grid, keeps the points that add net heat (Pareto), builds the lower
  convex hull of (net, steady) and returns `[[q_net_upto, factor], …]` (factor = hull slope ÷
  steady/net at the lowest point, non-decreasing, capped at `MARGINAL_MAX` 4). `net_limits` stores
  it per hour (`marginal`) and, with `storage_defrost_marginal_cost`, raises `max_kw` to the hull's
  top (most net heat at any frequency). `storage._segments` splits the pieces at the breakpoints
  and multiplies their el/kWh by the factor (both factors non-decreasing → convex); the baseline
  cost uses the same curve. `gross_for_net` already picks the lowest frequency that gives the net
  heat, so the drive asks for the gross heat of that frequency.
- 0.37.0 planning reserve: `storage.plan` raises the lower band of the room constraint by
  `storage_comfort_reserve_k` (≤ `price_expensive_offset_k`); `band` reports `low`, `low_planned`,
  `reserve_k` (0.91.0: per hour, see the uncertainty reserve under statistics). 0.109.1: the constraint still has the
  planning line `low_plan`, but `status` and `band_violation_kh` are judged against `low` (the slack of the constraint is
  not the violation); `below_band_k`, `reserve_used_kh`.

## Fireplace from its temperature (`fireplace.py`, 0.35.0)
- `read_measurement`: `fireplace` = share = clip((T − t0)/(60 − t0), 0, 2) from
  `fireplace_temp_entity`; the binary entity only when the temperature is missing.
  0.74.1: `cycle._hold_fire_temp` keeps `state["fire_temp_last"]` (`temp`, `at`) and, while the
  temperature is None, sets `m.fire_temp` / `m.fireplace` from `fireplace.held_temp(last, FIRE_RUN,
  now)` (≤ `HOLD_H` 24 h; cold stays, a fire follows `forecast_share` from `at`, turned back into a
  temperature `t0 + share·(60 − t0)`), so observer, `track`/`summary`, `fire_steps` and the plan use
  it unchanged; `row["fire_temp_held"]`, `row["fire"]["held"]`. A held "off" yields to the binary
  entity saying on.
  `active_params` replaces `gfp` by the learned `k` (`fireplace.params`), so `gains_kw` stays
  `gfp · fireplace`.
- Runtime: `forecast.FIRE_RUN` (start = first interval above t0, gaps < 1 h join; saved in the
  state as `fire_run`); `horizon_inputs` puts the share now in step 0 and
  `fireplace.forecast_share` after it (learned mean curve scaled to the share now, tail decay
  1.5 h beyond it). `row["fire"]` holds temperature, kW, age, remaining kWh / hours.
- 0.36.0: `forecast.fire_steps` is the fire input on its own; the cycle adds its hourly mean × gfp
  to the plan as `fire_kw`. `storage.plan` reports `dhw_heat_kw` (candidate heat ÷ duration × occupancy
  plus `fixed_rate_kw` × fixed occupancy); `row["storage"]` carries `fire_kw`, `dhw_heat_kw`,
  `dhw_occ`, `dhw_start_h` for the "Speicher" chart.
- Nightly (`fit.run`): `fireplace.fetch` keeps the temperature history as 10-min means
  (`two_node_data/fireplace_temp.csv`, `fit.history_days()` + 7 days, i.e. the whole import,
  0.41.3); `fireplace.learn` (over `fit.window_days()`) fits k for each t0
  of `T0_GRID` (28–56 °C since 0.44.0, 36–56 °C from 0.37.0; `t0_at_edge` when the best is on the edge) on the common fire windows (current room model) and keeps the best, then finds the
  fires and stores curves, energy, start hours (`two_node_data/fireplace.json`). `fit_once` then
  uses the temperature share in the grid and keeps `gfp` fixed at k.

## Screed storage planner (`storage.py`, shadow / active)
An hourly LP (scipy HiGHS, about 40 ms):
- **Variables per hour:** heat from the grid Qg, heat from PV Qp, convex electricity segments,
  PV electricity.
- **Room and screed** are linear in the heat (unit responses of the two-node model, checked every
  10 min).
- **Constraints:**
  - room ≥ target − expensive offset;
  - room from Qg alone ≤ max(target + cheap offset, baseline room);
  - room from all heat ≤ max(target + PV offset, baseline room);
  - screed ≤ max(`storage_max_screed_c`, baseline screed);
  - a room that is warm anyway (fireplace, sun) is therefore no violation;
  - supply ≤ `clamp_max_abs`;
  - PV heat ≤ COP · (PV − household − battery charging), see `household.py` (0.95.0);
  - stored heat at the end ≥ the baseline's.
- **Cost:** grid electricity at the hourly price, PV electricity at the feed-in tariff, plus
  `storage_comfort_weight` per K·h below the target, a large penalty for band violations and
  `storage_smoothing_eur_per_kw` (default 0.03 since 0.54.0) per kW change of the heat between hours (auxiliary variables
  W_h ≥ |Q_h − Q_h−1|; no zig-zag plans from ~1 ct price differences).
  0.45.1: with both price offsets ≤ `TRACK_BAND_K` (0.05 K), hours without PV surplus and without
  fixed DHW occupancy get K_h ≥ |Q_h − baseline_h| at `TRACK_EUR_PER_KWH` (0.05 €/kWh), so the plan
  follows controller C there (result `track_c_hours`).
  0.58.0: graduated deviation cost (`storage_deviation_cost_eur_per_kwh`, band key `deviation_cost`):
  in hours without PV surplus and without fixed DHW occupancy K_h ≥ |Q_h − baseline_h| costs
  max(track, d), K2_h ≥ |Q_h − baseline_h| − 0.5 costs 2d and K3_h ≥ |Q_h − baseline_h| − 1.5 costs
  4.5d (`DEV_TIERS`: ×1 / ×3 / ×7.5, a convex piecewise-linear cost, still an LP / MILP). Result
  `deviation_cost_hours`, `deviation_from_c_kwh`.
- **Goals (0.82.0, `storage_objective: goals`, default):** the weights above apply only with
  `weights`. With `goals` the deviation and start cost are 0 and smoothing / plan change are the
  tie-breaks `TIE_SMOOTH_EUR_PER_KW` / `TIE_CHANGE_EUR_PER_KWH`. Lexicographic solve: stage 1
  min c·x = C*; stage 2 min Σ St + Σ U (+1e-4 c) with c·x ≤ cap; stage 3 min −Σ On (+1e-3 c) with
  c·x ≤ cap and Σ St + Σ U ≤ stage-2 starts. cap = C* + min(|C*|·tol, max(0, gap)) where gap =
  controller C's € − stage 1's € (never dearer than C). Stages 2/3 have `STAGE_TIME_LIMIT_S`; a
  stage that fails keeps the stage before. Result `objective`, `cost_optimum_eur`, `tolerance_pct`,
  `stages`.
- **Soft start (0.82.0, both objectives, `storage_ramp_kw_per_h` > 0):** rows kept apart
  (`ramp_A`) so they can be dropped when infeasible (`soft_start_relaxed`): St_h ≤ On_h and
  St_h ≤ 1 − On_h−1 (St is otherwise free in stage 1 and would lift the ramp); start hour
  Q_h + (pmax − pmin − 0.2)·St_h ≤ pmax; rise Q_h − Q_h−1 − (pmin + 0.2)·St_h − pmax·Z(DHW) ≤ ramp
  (not in fixed-DHW hours); hour 0 of a running heat pump with `heat_now_kw`:
  Q_0 ≤ max(heat_now, pmin) + ramp/2. Execution: `cycle._soft_start` caps the heat sent per cycle
  (pmin + 0.2 after a start, else max(prev, pmin) + ramp·cycle/60 h; not in DHW hours).
- **Net COP per frequency (0.55.0):** hours with an `el_curve` (from `dfprofile.el_curve`: net heat
  and net COP of whole defrost cycles per 5 Hz, lower convex hull of (net kW, el kW)) take its
  slopes as the segments' kWh_el per kWh; cop0 of the hour becomes the curve's mean COP at the
  baseline heat (screed term, PV heat, reported COP). No COP line, defrost factor or
  `storage_cop_per_k` in those hours. Result `cop_source`, `el_curve_hours`.
  0.62.0: within `FROST_BLEND_K` (1 K) below `dfprofile.FROST_MAX_C` the curve's slopes are scaled so
  cop0 blends linearly into the COP line (no step at 7 °C).
- **COP:** heat above the baseline costs more electricity (`storage_cop_per_k` per K of supply);
  this is convex and modelled exactly with 0.5-kW segments. A screed above (below) the baseline
  also raises (lowers) the supply of the ordinary heat: linear cost k · Qb/COP · ΔTs per hour
  (0.15.1). The supply limit is checked at the start and the end of every hour (never stricter
  than the baseline needs). The PV/grid heat split is reported from the PV electricity used.
- **Plan vs reality / replay (`planeval.py`, 0.23.0):** reads the cycle log; `evaluate` pairs each
  plan's `room_end_of_hour[0/2/5]` with the measured room 1/3/6 h later, the first plan per clock
  hour with the mean delivered heat of the next hour, runs from the delivered heat (blocked cycles
  keep the state), per local day starts/runs and the first plan's starts/cost vs the measured cost
  (`row["energy"]` = interval energies, logged since 0.23.0). `replay` builds hourly inputs from
  the log (outdoor, gains incl. the observer disturbance, price, PV surplus, target) and runs the
  plan (MILP, current settings) and C (`simulate_heat`) hour by hour on the model. 0.82.0: the
  hour's heat limits and `el_curve` as in the control loop (`planeval._limits`); both runs are
  priced with `storage.hour_electricity` (measured curve, else the flat COP); `band` and `runs`
  let the auto-tune replay several tolerances against one C run; per run `starts_per_day` and
  `first_hour_max_kw`. 0.92.0: `comfort(devs)` per run (room − target per hour);
  `web/storage.band_variants` / `_bands` / `recommend_band` / `apply_band_variant` (actions
  `storage_bandtune`, `storage_band_apply`) replay `band` = `cheap_k` / `expensive_k` variants;
  the result has `kind: "bands"`.
- **COP vs supply (0.22.0):** `loadforecast.learn(..., supply_c)` books running intervals into
  `cop_map` (2 K outdoor × 1 K supply; supply = mean of the interval start and end readings);
  `cop_supply_fit` = energy-weighted least squares a + b·T + c·S (half-life as the COP line);
  calibrated with ≥ 4 bins, supply range ≥ 3 K, −0.4 ≤ c < 0. `supply_loss_per_k` = −c / COP,
  clipped 0.5–8 %/K, goes per hour into `storage.plan(cop_per_k=...)` (segments and screed term);
  unset hours use `storage_cop_per_k`. `copmap_job.py` (0.25.0) rebuilds `cop_map` from the HA
  history in a background thread (once while `cop_map_history` is unset, or on the dashboard's
  flag file `two_node_data/cop_map_relearn`); the result file `cop_map_history.json` is taken
  over by the control loop in the next cycle (`merge`, replaces the map). `loadforecast.build(el_plan_kwh=...)` takes the plan's
  electricity for the planned steps.
- **On/off (0.20.0):** binary `on_h` with `p_min·on_h ≤ Q_h ≤ p_max·on_h` (`hp_min_heat_kw`),
  `start_h ≥ on_h − on_h−1` (`on_−1` = compressor running now; a defrost counts as running), cost `storage_start_cost_eur` per
  start, minimum run `start_h ≤ on_k` for k = h … h+L−1 (`storage_min_run_hours`). Solved with
  `scipy.optimize.milp` (HiGHS, 8 s limit); otherwise the LP with on relaxed (`lp_fallback`).
  `run_stats` reports starts / longest run for the plan and the baseline.
- **Plan stability (0.30.0):** `prev_heat` = previous plan shifted to the current hours
  (`shift_plan`, overlap-weighted; stored in the state as `plan_prev`, used up to 2 h old);
  variables `V_h ≥ |Q_h − prev_h|` cost `storage_plan_change_eur_per_kwh · change_weights(h)`
  (1 for h < 3, linear to 0 at h = 12). `run_hours_left` (from `state.run_since`, the first cycle
  with the compressor running; unknown at start-up → 0) forces `on_h = 1` for the remaining hours of
  `storage_min_run_hours` while running. The plan starts from the observer room `x[0]`. Logged:
  `plan_change_kwh` (next 6 h), `start_withdrawn`. Offline tool: `scripts/plan_stability_sim.py`.
- **Baseline:** controller C (closed-loop simulation) as hourly blocks; it gives the expected
  saving and the room without storage (`baseline_room_end_of_hour`).
- **Prices:** the planner refreshes the Tibber cache itself before planning, so the first plan
  after a restart is not flat-priced. `PriceOptimizer.get_current_price` returns None after the
  published data (`data_end()` = last entry + its interval). `pricefill.plan_prices` (0.31.0) fills
  those hours: block mean of the Energy Price Forecast EU slots (`price_forecast_entity`, attributes
  read live) converted with a learned line (pairs of published forecast-integration price and Tibber
  per clock hour, 7 days in `floortwin_state.json` → `price_fit_pairs`), else the Tibber price 24 h
  (48 h) earlier, else the mean in `storage.plan`. Logged: `price_source`, `price_fit`. After 13:00
  local without tomorrow's prices the Tibber cache retries every 5 min (`FAST_RETRY_MINUTES`).
- **Active (`storage_mode: active`):** the plan runs before the load forecast; `cycle._plan_outlet`
  turns the planned heat of the current hour into the outlet (screed + Q/kw, or screed −
  `OFF_MARGIN_K` below `PLAN_OFF_KW` 0.05 kW). Controller C is still evaluated (integrator frozen)
  for comparison (`outlet_c`, `power_c_kw`). Re-planning every cycle is the feedback (receding horizon).
  The load forecast replaces C's heat with the plan for the planned hours (`heat_plan_kw`) only
  when the plan really controls (FloorTwin `mode: active`, inside `active_hours`, legacy add-on
  stopped – `load_forecast_from_plan` in the log); C
  continues after the plan horizon. Without a valid plan: C on the plain target.
- 0.54.0: `storage.step_heat` – the cycle applies the middle of the previous and the planned heat
  when they differ by more than 0.8 kW (rolling intermediate step; starts and stops direct).

## Hydraulic balancing (`balance.py`, `balance_job.py`, `web/circuits.py`, `balance_csv.py`, 0.20.0)
Room-by-room balancing assistant (plan: `plans/HYDRAULIC_BALANCING.md`). `balance.py` is the pure
core; `balance_job.py` keeps `balance.json` (setup, revisions, nights, summary, recommendation) and
runs from the cycle (0.133.1: `maybe_start`, in a thread of its own; `editing()` locks the store between the two
processes, and a run that finds the owner's entries changed does not write but starts again) once a day 15 min after
the night window (`Setup.night`, also over midnight; or when the dashboard left
`balance_run_now`; 0.61.1: due when no run happened since that time, not "no run today", and
today's night still missing is retried at most hourly, `RETRY_MISSING`): it fetches the night plus 3 h before from the HA history (5-min zero-order
hold, unavailable breaks the hold), evaluates the nights of the last 7 days that are not stored
and belong to a settled revision, and refreshes the summary and, with ≥ 3 valid nights, the
recommendation. A new revision (owner's readings) settles for 12 h (0.53.3; stored
revisions with 36 h are shortened on load).
- `balance_compare.py` (0.128.0, `balance_compare` under trial): `annotate` (who heated, from the cycle log, always),
  `freeze` (expected change stored in the revision as `expected`, always), `propose` / `proposal` (test change), `compare` /
  `comparisons` (before/after). Per room `y = a + b·after + c·(outdoor − mean)`, weighted by the night's drift weight, prior
  0.02 K/K on `c`, plus the controller as a column when both sides have both. `_solve` solves the linear `RoomModel` with the
  mean held in one step. Return ratio φ = (RL − T)/(VL − T) minus the median change of the untouched circuits checks the readings.
  `_learn` gives the share of the expected effect and the best coupling g (range: two standard errors).
- `Setup` (rooms with role regulate / low_priority / ignore / passive, circuits with return
  sensor, length, flow and `fully_open`, distributors with supply sensor, pump speed now/max).
- `night_record(frame, setup, target)`: per circuit heat c_p·q·(VL − RL); per room the value of the
  last hour of the window, the course relative to the mean of the regulated rooms
  (waagrecht / fällt / steigt) and a weight; energy ratio Σ circuits / Pth.
- `summarize`: weighted means, bias to the target and to the room mean, spread.
- `RoomModel`: circuit water side and floor side in series, room loss, coupling to the room mean;
  the supply is solved so the regulated mean stays (the controller's job).
- `recommend`: SLSQP optimum of the flows (caps for fully open circuits), damped half step rounded
  to 0.05 l/min, order of work, pump check (affinity law). 0.49.0: `goal` (`balance.GOALS`, stored
  as `data["goal"]`) adds λ·Σ((q_today − q)₊ / q_today)² to the spread cost (open 1.0, balanced 0.3,
  equal 0); no cap on the total (constant Δp); low-priority rooms ≤ today's flow; room shares by
  today's flows except `equal` (by length). Output `goal`, `throttled`, `opened`.
  0.51.0: `equal` solves twice – minimal spread, then the least throttling with the weighted RMS
  room deviation ≤ stage 1 + `EQUAL_RMS_TOL_K` (`optimise(..., as_open=False)` stops after stage 1;
  the result carries `stage`).
- 0.50.0: pressure coupling. `balance.apply_pressure(setup, settings, eps, q0)`: actual flow =
  setting · (1 + eps_d · (Q − Q0)/Q0), Q solved linearly (Q = (X − A·Q0)/(1 − A), A = Σ eps_d·x/Q0).
  `optimise(pressure=)` keeps the settings as variables, the room model sees the actual flows
  (`actual`); `recommend` gives `expected` per circuit and the actual `total_after`.
  `balance_job.learn_pressure(data)`: revisions with `adjusted` + `all_read`; per distributor x =
  total change, r = change of its untouched sum (≥ 0.5 l/min, |x| ≥ 2 %), eps = Σw·r·x / (Σw·x² +
  0.02²) in [−1, 0], stored in `data["pressure"]`; used by `refresh_recommendation`.
- 0.49.0: `data["excluded_nights"]` (date → note, kept apart from the night records so a redo keeps
  it); `nights_of` leaves them out (`with_excluded=True` for the list); `refresh_recommendation`
  withdraws the advice below `MIN_NIGHTS`. `export_tables(data)` (CSV / JSON texts + README) and
  `raw_nights(ha, data)` (the `night_frame`s) feed the page's ZIP export.
- 0.52.0: `balance_import.py` – heating-circuit CSV import under `<DATA_DIR>/balance_import/`
  (`files/`, `series/`, `analysis.json`, `mapping.json` series → {use, entity}, `applied/`,
  `manifest.json`). It reads with `influx_import.read_files`; the targets are the setup's room,
  return and supply sensors (`targets`, `suggest`). `Overlay` / `wrap(client)` serve the applied
  series through `get_history_bulk` inside their time (HA outside), laid over the
  `HistoryOverlay`. `balance_job.run` wraps the client and calls `evaluate_imported` (the days of
  `balance_import.coverage()`, ≤ `IMPORT_NIGHTS_PER_RUN` per run, `data["import_left"]` makes
  `maybe_run` go on next cycle; records carry `source="import"`; nights before the first state get
  `BEFORE_START`). `set_initial_since(data, day)` moves the first state's `since` and marks or
  frees the nights before / after it.
- Page setup: the tables are edited on a session working copy (`bal_work`, editor keys carry a
  version) that is only replaced on save, a changed store or a CSV import; `parse_setup_csv` /
  `setup_to_csv` read and write the whole setup as one sectioned CSV (0.32.0).

## Sun on roofs and windows (`solar.py`, 0.104.0)
Pure geometry: `position(epoch_s)` (height and the part towards the equator), `clear_sky`, `on_plane` (beam by
angle, diffuse by the visible sky), `day_yield(doy)` for south roof, north roof and window (cached),
`window_per_pv`, `gpv_start` (used by `wizard.estimate`). Constants: tilt 35°, diffuse share 0.5, performance
0.85, aperture 10.5 m², half of the windows to the east and west (0.105.0).

**Yearly course (`sun_season`, 0.105.0, under trial).** `TwoNodeParams.sun_ref` = `solar.reference(data_from, data_to)`,
set by `fit.load_set`; 0 while switched off or without a PV size, and then `gains_kw` ignores `season`. Every
caller of `gains_kw` passes `season=solar.season(times)` (checked by a test). The fits convert the current set
with `with_sun_ref` to the window they learn on. A change of `sun_ref` alone carries the disturbance over
(`Observer.transfer`). Rooms: `rooms.sun_share`, reference from `sun_window` in the model file.
`sunseason.nightly` compares both ways per calendar month (`sun_season.json`, final months are kept).

**Sun without PV (`sun_without_pv`, 0.106.0, under trial).** `solar.estimated()` = option on and no PV sensor. Live:
`sunestimate.now_kw` → `Measurement.sun_est_kw`; the model reads `Measurement.sun_kw` (estimate, else PV), logs go through
`observer.logged_sun_kw`. Forecast: `forecast.sun_steps` with `_WEATHER_CACHE["sky"]`. Electricity keeps
`pv_kw`. Nightly: `sunestimate.nightly` keeps the raw clearness in `two_node_data/sun_estimate.csv.gz` (meta in
`sun_estimate.json`); `fit.run` then hands `sunestimate.apply(store)` to every learning step, the saved store keeps the
measured PV. Parameter files carry `sun_estimated`; on a mismatch `load_set` takes `two_node_gpv`.

**PV outage (0.105.0).** `data.prepare` drops days whose PV stayed at 0 from morning to evening.

## Installation assistant (`wizard.py`, 0.19.0)
Pure functions: `HouseData` → `estimate()` (U = heat load / (θ_design − NAT) × 0.8, Cs = 0.556·A·d,
R = 1/(h·A), Cr = area × construction factor, gfp, gpv, q0 = s0 = 0, η = 1), `checks()`,
`heating_curve()`, `step_room()`. Dashboard page Einstellungen → Einrichtung (the Übersicht links there
while there is no data); *Übernehmen* via `supervisor.save_options`.
Checked on the owner's house: Cr +1 %, Cs +1 %, R +7 %, U −2 % vs the fit.

## Language (`i18n.py`, `locale/en.json`, `web/static/i18n.js`, 0.78.0)
- German is the source language. Every visible text is written in German and wrapped in
  `t("…")` (Python) or `tr("…", [args])` (JavaScript); texts defined in tables are marked with
  `N_("…")` and translated where used. `locale/en.json` maps the German text (the key) to English;
  a missing key falls back to German. `tests/test_i18n.py` checks that every literal has an entry,
  that no entry is unused, and that placeholders and tags match.
- `i18n.lang_of(code)`: `de*` → German, everything else → English. `t(text, **kw)` translates and
  then formats; `num(v, digits)` and `dec(text)` give the decimal comma (German) or point
  (English) and the typographic minus.
- Language of a request: the context variable `i18n.LANG`, set by the pure-ASGI
  `LanguageMiddleware` in `web/server.py` from the header `X-FloorTwin-Lang`, else the query
  `lang`, else the system language. Background threads (`web/jobs.py`, the storage replay) run in
  `contextvars.copy_context()`, so their messages use the language of the request that started
  them.
- System language: Home Assistant's `GET /api/config` → `language`, cached for an hour and kept in
  `language.json` in the data folder. Used for sensor names and status texts (`outputs.py`) and
  for texts stored by background jobs (balancing nights, trend labels and pump advice are stored
  as German keys and translated when shown; formatted reasons keep the language they were
  computed in).
- Every view cache (`web/storage._cached`, `web/model._EVAL_CACHE`, `web/statsview`) has the
  language in its key.
- Dashboard: `index.html` loads `./api/i18n.js` (`window.FT_I18N = {system, en}`), then
  `static/i18n.js` and `app.js`. `i18n.js` picks the language (the HA user's profile language from
  the parent frame's `home-assistant` element, else the parent's `selectedLanguage`, else the system
  language, else the browser), defines `tr`, `N_`, `decMark`, sets `<html lang>` and wraps
  `fetch` so every request carries `X-FloorTwin-Lang`. Data keys (balancing columns, role and
  wizard choice values) stay German; their labels are translated.

## Web dashboard (`web/`, 0.63.0)
- Processes (`run.sh`):
  - `python3 -m floortwin.web` runs uvicorn with one FastAPI app on 3001 (ingress) and 8099
    (direct), in one process (`FLOORTWIN_WEB_PORTS`);
  - the control loop `python3 -m floortwin` runs beside it; both restart on exit.
  - The two processes share no module state, only files in the data folder. 0.92.1: the MQTT
    link lives in the control loop, which writes `mqtt_status.json`; the dashboard's
    `mqtt.status()` reads it.
  - 0.71.0: the Streamlit dashboard (`dashboard/`, served at `/legacy` through a proxy) was
    removed; streamlit, plotly and websockets left the image (httpx stays a test dependency for
    FastAPI's `TestClient`).
- `web/data.py`: read-only readers over the cycle log.
  - `_tail_lines` reads the log backwards in chunks; `last_cycle(need)` and
    `recent_cycles(hours)` build on it.
  - Views: `now_view`, `timeline(hours)` (history plus the newest storage plan, band from the
    price offsets) and `loop_view` (the blocks of the control-loop diagram). `newest_plan` ends the plan
    when the heating curve takes over, the heating is off or the plan is an hour old (0.134.0).
- `web/hp.py` (0.64.0): views for the Verlauf and Wärmepumpe pages.
  - `history(hours)`: per-cycle series bucketed to at most 600 points, plan values as a series
    shifted by +1 h, and range statistics (heat energy skips log gaps over 30 min);
  - `freqlimit_view(hours)`: the cycle series with the old page's masking (only `limiting` /
    `shadow`, delivered ≥ 0) plus the learned `freqlimit` state;
  - `hp_view()`: `hpprofile.summary`, bin means, curves for `REPORT_TEMPS`, the frequency
    histogram, `heat_limits` and `dfprofile.net_limits`, the min-heat hint;
  - `defrost_view()`: `dfprofile.summary` and `defrost_live` of the newest row.
  - A broken profile or state file gives `available: false`, never an error.
- `web/hotwater.py` (0.65.0): `dhw_view(hours)` (the newest `dhw` block, `dhw.manual_state`, the
  tank history and the planned window) and `notes` (standstill start, preheating, held go, GM
  steering).
- `web/circuits.py` (0.65.0): `circuits_view()` from `balance_job` without pandas: phase, summary,
  recommendation, rooms, circuits per distributor, nights, revisions, the per-night trend and the
  coupling text.
- `web/model.py` (0.66.0): `fit_view()` (`report.fit_headline`, `next_run`, `param_table`,
  `describe_changes`, `history_table` as `{columns, rows}`, and `compare_view()` from
  `fit_compare.json`), `evaluation(days)` (`load_log` + `summarize_floortwin` +
  `explain_floortwin` + `accuracy_table`; days in 1, 3, 7, 14, 0 = all; cached 5 min per range
  because it reads the whole log) and the fit actions.
- `web/storage.py` (0.68.0): `storage_view()` (the newest plan row: KPIs, plan calmness over
  24 h, price and heat-limit captions, the plan as hourly columns `{"t": [...], "heat": [...]}`,
  the band and the form fields), `simulate(body)` (`storage.simulate` on `plan_inputs.json` with
  the band clamped to `storage_texts.BAND_LIMITS`), `apply_band`, `savings(days)` and
  `planeval_view(days)` (cached 5 min per range; ranges count back from the newest log row),
  `copmap()` and `cop_relearn()`, and the replay: `start_replay` runs `planeval.replay` in a daemon
  thread of the web process, `replay_state()` gives running / progress / result / error;
  (0.82.0) `start_autotune` runs the same job with `tune=True` (`_tune`: C once, then the plan at
  `TUNE_TOLERANCES`; `recommend` = the largest step saving ≥ `TUNE_KNEE_STARTS_PER_EUR` starts per
  € a day, else 0 % with the reason, using the C run), `apply_tolerance` writes
  `storage_cost_tolerance_pct`; (0.82.1) the tune range is `TUNE_DAYS` (default 14, 31 = whole
  log), `planeval.coverage` describes the period, `eta_s` in the state is the remaining time from
  the pace so far. The
  texts and limits live in `storage_texts.py`.
- `web/status.py` (0.69.0): `status_extras()` – switched circuits (`valves.load_profile`), the
  daily profile and airing (`gains.load_profile`, `observer.airing`), the fireplace (`fireplace.load`
  / `curve`) and the glossary; the texts live in `status_texts.py` (`fire_text`, `valve_lines`,
  `GLOSSARY`); (0.71.0) the frequency-limit paragraphs of `freqlimit_view()["now"]` come from
  `freqlimit_texts.freqlimit_block` (moved out of the removed Streamlit page). `why.explain(row, lock_minutes)` starts with the legacy-lock
  and `storage_fallback` sentences.
- Actions (0.65.0): `POST /api/action/<name>`, with `name` one of `dhw_manual`,
  `dhw_manual_cancel`, `dhw_calibrate` or `balance_run`; (0.66.0) `fit_now` (fit flag file),
  `compare_run` (`fit.request_compare`), `fit_window_long` / `fit_window_short`
  (`supervisor.save_options({"two_node_fit_use_import": …})`); (0.67.0) every action gets the
  JSON body (a dict, else 400) and runs in the thread pool: `wizard_apply`, `import_analyse`,
  `import_save`, `import_apply`, `import_remove`, `import_delete_file`, `seed_delete_file`,
  `forget_off`, `balance_setup`, `balance_goal`, `balance_lock`, `balance_reading`; (0.68.0)
  `storage_apply`, `cop_relearn`, `storage_replay`; (0.82.0) `storage_autotune`,
  `storage_tolerance_apply`; (0.69.0) `fire_relearn` (fit flag); (0.70.0)
  `hp_learn`, `defrost_learn` (background jobs), `hp_min_heat_apply` (value from `hp_view`, never
  from the body), `hp_freq_reset`, `balimp_select`, `balimp_delete` (uploads only), `balimp_analyse`,
  `balimp_apply` (mapping validated against `analysis.json` and the setup's sensors), `balimp_clear`,
  `balance_since`, `balance_raw_export` (background job).
- `web/jobs.py` (0.70.0): background jobs in daemon threads of the web process, one per name
  (`start(name, fn, text)` refuses a second while one runs); a job returns `(ok, message[,
  payload])`, `GET /api/jobs` gives every state, the payload (the raw-data ZIP) stays in memory
  until the next run. Used for reading the HA history on demand (`hpprofile.update`,
  `dfprofile.update`, `balance_job.raw_nights`).
- `web/settings.py` (0.67.0): the wizard form and `wizard_preview` (pure, both ports), the import
  view (files, analysis, mapping, job status, manifest, days per month), the mapping validation
  against `analysis.json`, and `upload_target` (allowed kinds and extensions, base name only).
- `web/setup.py` (0.94.0): the setup check (`checklist()`: sensors, weather, supply/return swap,
  model, cycle age, mode, output follow check, legacy add-on), `summary()` for the overview,
  `candidates()` / `save_sensor()` for the sensor picker. `web/sensors.py` (0.102.0) is the catalogue
  behind both: kind, plausible range, topic and purpose of every entity option FloorTwin reads. States come from Home Assistant when the
  web process has the Supervisor token (cached 30 s), else from `health.json`. `place_upload()`
  in `web/settings.py` moves an uploaded fit grid (`influx_import.detect_layout` → `fit_grid`)
  to `two_node_data/seed/`, so one upload area serves the history import and the start data.
- `web/circuits.py` (0.67.0): `edit_view` and the edit actions; the setup tables and CSV live in
  `balance_csv.py`, the import texts in `import_texts.py`.
- Uploads (0.67.0): `POST /api/upload/<import|seed|balance>?name=` (the dashboard uses `import`
  for history and fit grids since 0.94.0) takes the raw file as
  `application/octet-stream` (no `python-multipart`), streams it to `<name>.part` with a 1-GB
  limit (413) and renames it when complete; ingress only.
- Front end (0.67.0): `editTable` / `readTable` for editable tables, `COLLECT[name]` builds an
  action's body, `data-reload` re-renders with the message on top; `busy()` (unsaved form or a
  focused input) stops the minute refresh and the resize re-render.
  - The route depends on `require_ingress` and refuses anything that is not
    `Content-Type: application/json` (415), so a cross-site form cannot trigger it.
  - Each action only writes a flag file the control loop picks up, or saves what the form shows.
  - `dhw.manual_state` moved from the dashboard to `dhw.py`; the server checks it before it
    requests a manual charge.
- `web/why.py`: `explain(row)` turns the cycle row into German sentences (`{"key", "text"}`).
  Pause hours are shown in the container's local time.
- `web/server.py`:
  - `create_app(legacy_url, transport)`;
  - `GET /api/now|why|timeline|loop|meta|health`, and (0.64.0) `history|freqlimit` with
    `?hours=` (1–168) and `hp|defrost`, and (0.65.0) `dhw|circuits` plus `POST /api/action/<name>`,
    and (0.66.0) `fit`, `evaluation?days=` and `export?days=` (the ZIP of `export.build_zip`,
    behind `require_ingress` because it holds the options), and (0.67.0) `settings`,
    `POST wizard/preview`, `POST upload/<kind>`, `POST balance/parse-csv` and
    `balance/setup.csv`, and (0.68.0) `storage`, `storage/savings?days=`, `storage/copmap`,
    `storage/planeval?days=`, `storage/replay` and `POST storage/simulate` (ingress only: a full
    plan solve), and (0.69.0) `status_extras`, and (0.70.0) `jobs`, `balance/export.zip` and
    `balance/export_raw.zip` (both behind `require_ingress`; the raw one 404 until its job ran);
    `POST upload/balance` stores into `balance_import.files_dir()`;
  - static files under `/static` (ECharts 5.5.1 vendored in `static/vendor/`, Apache-2.0).
- Ingress guard: `is_ingress` = client in `ingress_hosts()` (172.30.32.2, plus
  `FLOORTWIN_INGRESS_HOSTS`) and server port = `FLOORTWIN_INGRESS_PORT` (3001). Every write endpoint and every download
  with options or house data requires it.
- `app.js` is one script without modules, so every top-level function name must be unique (`test_no_function_name_twice`).
- Front end: `static/index.html`, `app.css` (dark and light tokens) and `app.js` (hash routing,
  refresh every 60 s, `liveTick` every 15 s for `/api/now`, relative URLs so it works under the ingress path). The SVG flow and loop
  diagrams are drawn in JS; the timeline uses ECharts with three grids on one time axis.

## Live values on the pages (0.120.0)
- `web/live.overlay(row)`: copy of the newest cycle row with the measured fields from `setup.live_states()` (one request per
  10 s, lock, 30 s pause after a failure), read with `observer.read_measurement`; `row["live"]` = `ts`, `hz`, `gm`, `defrost`.
  `ts` stays the cycle's. A sensor without a value keeps the cycle's; no states or an error = the logged row.
- `live.row()`, `current_live()`, `point(rows)` (last chart point), `window_state(fst)`, `rooms_now`, `sensors`. The views stay
  functions of a row, so a new view only has to take `live.row()` instead of `data.last_cycle()`.
- `livefile.py`: `cycle.freq_tick` writes `live.json` each minute (limit, tick, running window); display only, the control never
  reads it. Used while younger than 3 min and newer than the cycle.
- Actions and checks that depend on what the control did (`settings`, `setup`, `storage`) still read the log.

## Dashboard what-if simulation (0.18.0)
- `cycle._storage_plan` saves the plan inputs (`storage.save_inputs` → `plan_inputs.json`: params,
  room, screed, ta/gain per step, target, prices, PV surplus, COP, baseline heat).
- The dashboard re-runs `storage.simulate(inputs, band)`; `storage.plan(..., band=...)` takes
  `expensive_k`, `cheap_k`, `pv_k`, `tolerance_pct`, `ramp_kw`, `min_run_hours` (the form, 0.82.0)
  and `objective`, `comfort_weight`, `smoothing`, … overrides (defaults = options).
- *Übernehmen*: `supervisor.save_options` (POST `/addons/self/options` + options file);
  `config.reload_if_changed` (options file mtime) reloads the options at the next cycle.
- Navigation with `st.segmented_control` (the active page is known); `_refresh_watch` is a
  fragment (`run_every` 60 s) that reruns the app after a new log line unless the storage page is
  frozen (`session_state["sim"]`).

## Learned heating curve for the fallback (`building.publish_curve`, 0.100.0)
`sensor.floortwin_heating_curve` with the line as attributes (`building.curve`: steady state with q0 at
0 and −10 °C). The example automation evaluates it with the outdoor temperature of its own when
`sensor.floortwin_status` is silent or not in active mode (0.101.0: in shadow the shared outlet sensor keeps its last value). `mqtt.OUTLIVES` leaves out the availability topic for this sensor:
the other own sensors become unavailable when the add-on stops, this one is needed then. Its messages
are retained. `tests/test_building.py` runs the documented automation step by step with a small copy of Home Assistant's templates.

## Building heat load (`building.py`)
`sensor.floortwin_building_load_kw` = U · (target − outdoor) (cooling: U · (outdoor − target)),
U = fitted two-node heat-loss coefficient, no gains – the counterpart of the legacy
`sensor.ml_heating_building_curve_kw`. Published every cycle after the observer, in every mode
(own sensor only). Attributes: `net_load_now_kw` = load − current gains (`tn.gains_kw` with PV,
sun protection, fireplace, q0 and the observer disturbance), `load_with_base_gain_kw` (q0 only),
balance outdoor temperatures and the linear curve in the legacy attribute layout
(`<mode>_outdoor_temps`, `<mode>_values`, `<mode>_poly_coeffs` a4..a0, `<mode>_coef_x1/x0`).

## Analysis export (`export.py`, 0.29.0)
`export.build_zip(days)` collects the state files (data folder and `two_node_data/`), the effective
options, the cycle log of the last `days` (JSONL plus a flat CSV of scalars), derived tables
(`plan_table` of the newest plan with `hour_start`/`hour_end`, `hpprofile.summary`/`bin_means`,
`heat_limits` per outdoor °C (net via `dfprofile.net_limits` when calibrated), `dfprofile.summary`,
`loadforecast.cop_curve`, COP map) and a README. Read-only; the dashboard offers it as a download. `_write_cycles`
(0.133.2) reads the log twice, row by row: once for the JSON lines and the columns, once for the table.

## Defrost profile (`dfprofile.py`, 0.28.0)
History (same chunks as `hpprofile.update`, 13 h look-back) → minute frame (freq, heat, el,
outdoor, humidity from `HAClient.get_attribute_history(weather, "humidity")`, DHW, defrost,
evaporator, countdown) → `defrost_flags` (sensor, else negative heat ≥ 2 min) → `cycles`: end of
defrost i−1 … end of defrost i, compressor running and no DHW between, defrosts ≤ 45 min, gap
≤ 12 h. Bins `f|T|rh` hold sums (w, minutes, heat, el, Σf, ΣT, ΣfT over running minutes) so the
steady heat is recomputed with the current compressor fit: factor = heat / steady.
`net_factor` searches the bin, then any humidity class, then neighbouring bins (≥ 1.5 faded
cycles); a humidity-class bin below `POOL_WEIGHT` (12) is topped up with the other classes of the
same bin (0.55.1). 0.62.0: `net_factor` / `net_cop` read `_select_smooth`: linear between the
centres of the two neighbouring temperature bins (`_select_t`, the neighbour `exact`, i.e. no
borrowing) and between the humidity class centres `RH_CENTRES` 85 / 93 / 98 % (only classes with
own data, `_has_class`); aggregates are scaled to unit weight before mixing (`_mix`). Classes
`RH_CLASSES` 90 / 96 %; store `VERSION` 2, `migrate_v1` merges the old class bins into "na". `net_limits` scales `hpprofile.heat_limits` (which now also returns `f_min_hz`);
`cycle._heat_limits(net=True)` uses it for the plan (`heat_limits_source: profile+defrost`, factors
and humidity in the plan output); `_min_heat_now` keeps the gross minimum. `_plan_outlet` and
`_plan_for_drive` convert the net plan to gross with `gross_for_net`. Thresholds from the
evaporator/countdown events: `thresholds()`; live values: `row["defrost_live"]`.
`hpprofile.reset_frequencies()` clears `hist` only.
0.111.2: `keep_per_class` limits `events` and `cd_starts` to `MAX_PER_CLASS` (200) per 10 Hz × 2 °C; `defrosts` counts
all. A store without `events_full` gets its older events once (`add_old_events`, started by `maybe_backfill`; bins untouched,
store reloaded before the merge, a failed fetch is tried again).

## Outdoor forecast bias (`forecast.py`, 0.27.0)
`update_bias(measured, now)` (once per cycle, before the plan) books e = measured − forecast(now)
(interpolated from the cached hourly points): `now_k` = EWMA of e (20 min), `long_k` = EWMA of
`now_k` (48 h); persisted in `two_node_data/outdoor_bias.json`. `outdoor_hourly` adds
`bias_k(h) = long_k + (now_k − long_k)·exp(−h/τ)` (τ = `outdoor_forecast_bias_decay_hours`,
clamped ±5 K) to hours 1…n; hour 0 stays the measurement. Without forecast timestamps no shift.

## Heat pump load forecast (`loadforecast.py`)
Output: `sensor.floortwin_wp_load_forecast` in every mode (never the legacy sensor), in the
format of the legacy `sensor.ml_heating_wp_load_forecast`:
- state = kWh of the current hour;
- `attributes.forecast` = `[{start, value}]` for `heat_forecast_horizon_hours` hourly slots, in
  local time (Home Assistant's time zone, `location.py`, 0.79.0), starting with the current hour.

Every cycle:
1. **Interval energies.** One HA history request covers thermal power, electrical power and DHW.
   The held values are integrated exactly into heat (DHW = 0 apart from negative heat – a defrost
   during DHW takes floor heat, 0.77.0 – which is also the observer input),
   electricity while heating (≥ `hp_power_min_on_w`), electricity during DHW and standby.
2. **Learning.**
   - COP bins per outdoor temperature (`cop_bin_width_k`), decaying with `cop_half_life_days`,
     fitted as an energy-weighted line with a cap on the weight of any single bin;
   - daily DHW/standby energy per local hour (median of the last 7 complete days);
   - measured electricity per hour.
3. **Heat simulation.** The two-node model runs 48 h from the observer state with controller C in
   closed loop: feed-forward over 2 × screed time, the integral frozen at its current value,
   outlet bounds, heat from the planning model. The target is held, so no price offset is
   included. Cooling and off mean no heat.
4. **Electricity.** Heat ÷ COP(outdoor forecast) + DHW + standby. The first slot holds only the
   rest of the hour, plus the measured part.
5. **Accuracy.** The forecast for the next hour is stored once and compared with the measured
   hour (MAE and bias over the last 48 hours).

The legacy `heat_forecast_state.json` (`cop_bins` at half weight, `daily_energy`) is imported once.

## Nightly fit (`fit.py`, `data.py`)
1. **Ingest:** HA history → 10-min grid (P in kW, interval mean, DHW = 0 apart from defrosts –
   `DATA_RULES_VERSION` 2, 0.77.0, rebuilds the store once; PV in W) → persistent
   store; seeds (CSV export or the legacy store) are merged and existing rows win.
2. **Least squares** on multi-step room predictions (planning model) for cr, cs, r, u, gpv, bl,
   q0, eta, and gfp on the fireplace windows (with `fireplace_temp_entity`: gfp fixed, learned by
   `fireplace.learn`). Warm start and a weak prior; U is fixed when the
   outdoor range is < 5 K.
   0.59.0: after the fit `data.standard_errors` (Gauss-Newton, data rows only; a parameter without
   effect = inf; 0.79.0: cluster-robust sandwich over 8-h blocks of window starts, `window_blocks`,
   because overlapping windows share their errors) marks *weak* parameters: standard error > |value| (`WEAK_REL_SE`) and change from
   the prior < 2 standard errors (`WEAK_SIGNIFICANCE`). They are fixed at the prior and the rest is
   refitted (`weak_kept`, `std_err` in the result and in `params_auto.json`).
3. **Acceptance:**
   - the first auto set may be up to 2 % worse than the options;
   - later sets must improve the validation MAE after 4 h by at least 0.5 % (`MIN_GAIN`) and
     (0.79.0) the paired gain |err_cur| − |err_new| at 4 h must be at least `GAIN_Z` (1.0) times its
     standard error over 8-h blocks (`data.paired_gain`), else `not_significant`;
   - split (0.79.0): training windows end one horizon before `val_from`, validation windows start
     at `val_from` (before they started 8 h earlier and training ran into the held-out days);
   - warm-up start (0.79.0, `screed_at_start`): return + s0 of the last heating row within
     `START_LOOKBACK` (12 h), relaxed towards the room with R·Cs; none → the room temperature.
     On the owner's export neutral (4-h MAE 0.0917 → 0.0918 K): the 12-h warm-up forgets the start;
   - wind (0.79.0): `model.simulate(wind=…)` takes the wind loss at the simulated room;
   - also required: no bound hits, plausible time constants and a per-night step limit of 15 %;
   - 0.98.0: a step that would change the heating curve by more than 1 K is taken in part
     (`limit_curve`, share in `curve_step_share`). Before, the set was rejected and the same step
     came out again every night, so a house with poor start values never learned. The first fit
     (no `params_auto.json` yet, `first_fit`) runs like one after a sensor change, without limits.
   - 0.98.0: without `thermal_power_entity` the grid's `P` is flow × spread; the flow sensor is in
     `entity_map()` only then, so stores with a heat meter are not rebuilt.
4. **s0 (observer consistency):** the predictions barely depend on s0, because the screed start
   is forgotten in the 12-h warm-up, while the observer uses RLT + s0 as a screed measurement.
   - s0 is therefore estimated by replaying the runtime observer over the training data and
     bisecting s0 until the mean disturbance is 0 (`estimate_s0`).
   - It is exempt from the step limit.
   - Check: the mean disturbance on the validation days must stay within ±0.5 kW.
   - If the dynamics are not better but s0 changed, the status is `s0_updated` (dynamics kept,
     s0 corrected).
   - Guard (0.78.1): a new s0 (≥ `S0_MIN_CHANGE`) is only taken if |validation disturbance| with
     it is at most `S0_DIST_TOL` (0.02 kW) above the value with the current s0 and the same
     dynamics; otherwise the code is `s0_worse` and the current s0 stays.
   - Start disturbance (0.78.2): every written set stores `dist_start_kw`, the mean replayed
     observer disturbance of that set over the newest 24 h of the validation grid (`dist_start`,
     clipped ±`DIST_START_MAX`). The cycle passes it to `Observer.rebase(reason, dist_kw)` when
     the auto set changes (`fit.auto_dist_start`); a switch to the options or the first start
     still begin at 0. The fresh mode after a sensor change ends after any written run
     (`WRITTEN`: accepted, kv_updated, s0_updated), not only after `accepted`.
   - An auto set without `observer_dist_val_kw` (imported from legacy, or written before 0.4.1)
     triggers a fit right away, at most once a day (`needs_s0_migration`).

## Compressor power profile (`hpprofile.py`, 0.24.0)
Generic description of the compressor, independent of the heat pump's control logic:
- `update(ha)` reads the HA history (frequency, thermal power, source = brine or outdoor, DHW,
  defrost) in 1-day chunks since `last_ts` (first run: `two_node_fit_window_days`), turns it into
  1-minute samples (`data.events_to_minutes`), keeps the steady heating minutes (`steady`) and adds
  them to bins (steady = ≥ 20 min after a start, not 10 min before to 20 min after a defrost;
  `RULES_VERSION` change → store reset and relearn; 5 Hz × 2 K: sums of minutes, f, heat, T, heat²) and a 1-Hz histogram per
  temperature bin. `fade` applies the half-life `profile_half_life_days` per run (0 = none, the default since 0.41.0).
- Called from `fit.run` after the grid ingest (nightly) and once at start-up in a background
  thread (`maybe_backfill`, retried hourly while the history is not reachable).
- `fit` (weighted least squares on the bin means), `kind` (fixed speed / stepped / modulating
  from the histogram peaks), `summary` (per temperature bin: P10/P90 frequency and heat, peaks)
  and `min_heat_hint` for the dashboard page *Wärmepumpe*.
- Drive (0.26.1): running feedback = integral (`hp_heat_feedback_k_per_kwh`) + P
  (`FEEDBACK_P_K_PER_KW`); run floor GM-aware (`RUN_STOP_MARGIN_GM`, `RUN_MIN_TO_STOP_MIN`,
  `RUN_FLOOR_MAX_BELOW_K`); anti-windup `corr = min(corr_prev, max(corr, floor − raw − P))`.
  `tests/test_hpdrive.py::Nibe` is a minimal NIBE emulator (GM, stage rule DM_add 150, stage heat).
- `heat_limits(temps)` (0.26.0): per-hour `min_kw` (P10 frequency per temperature bin,
  `np.interp` over the temperature, held beyond the data) and `max_kw` (P98 frequency over all
  temperatures), both through the fit at the hour's temperature. `cycle._heat_limits` passes them
  to `storage.plan(heat_limits=…)` (per-hour `pmin_h`/`pmax_h` in the on/off constraints, segments
  and bounds; `pmax_h ≥ baseline`), they are saved with the plan inputs, used in the replay, and
  `hpdrive.drive(plan_min_kw=…)` uses the per-hour minimum for the start deadline.
- Deferred (owner): generic heat pump interface and emulator for the replay / autotune.

## Default parameters
`config.DEFAULTS` (`two_node_*`), `floortwin/config.yaml` and the `TwoNodeParams` dataclass hold
the same set: the nightly fit of 2026-12-01 on the reference installation (fireplace = BT53 ≥ 55 °C,
s0 from observer consistency). `tests/test_addon_config.py` keeps the three in sync. With
`two_node_params_source: auto` (default since 0.98.0) they are only the fallback and the start point
of the first fit.

## History import (`influx_import.py`, `history_overlay.py`, `import_job.py`, `import_areas.py`, `import_texts.py`, 0.40.0 / 0.41.0)
- Uploads: up to 1 GB per file through the web upload (`POST /api/upload/import`);
  `influx_import.save_upload` copies the uploaded file object to `files/` in 1 MB blocks via a
  `.part` file, which `list_files` hides.
- Fit store after a rebuild (0.41.3): `fit.ingest` floors its start to the 10-min grid, because
  day chunks from an unaligned start lost the row at every chunk border (`grid_index` only keeps
  complete intervals) and a window needs 20 contiguous hours. `fit.load_store` fills a single
  missing row between two valid rows by interpolation (`fill_single_holes`).
- `influx_import.read_files`: the layout comes from the first line (`detect_layout`), as does the separator
  (`_separator`); `_text` reads UTF-8 with a mark and UTF-16, `add` drops times before `EARLIEST` or in the future, a
  file that fails is `UNREADABLE` in the layouts (0.133.1). Wide files
  (`sensordaten`, `RT`, Grafana) and HA history CSVs (`entity_id,state,last_changed`) are read with
  pandas in chunks of `WIDE_CHUNK_ROWS` (`_numeric` vectorises on/off and comma decimals; values
  kept as float32 until merged); influx1/2 go through the row parser. Empty series are dropped.
  `suggest()`: configured entity first, then `NAME_HINTS` (the legacy CSV column names; only for
  configured options, helpers always).
- `influx_import`: reads InfluxDB 1.x CSV (`name,tags,time,value` with repeated headers, or tags
  and fields as columns), InfluxDB 2 annotated CSV and wide tables; series id = HA entity
  (`domain.object_id` from the `domain` / `entity_id` tags) plus the field unless it is the state.
  `analyse()` caches the series (`import/series/*.npz`) and writes `analysis.json` (unit, period,
  gaps, outliers, suggested sensor, unit factor). `build()` applies the saved mapping
  (`mapping.json`): factor, outliers (limits per kind, Hampel for room temperatures only), NaN
  markers at series gaps and global gaps, room combination (weighted mean / `weighted_median` per
  minute, a room ends after its gap time), joins, substitutes (`derive`; DHW from `Pth_WW` with
  `bridge` over dips ≤ 15 min; 0.43.1 the return valve from `helper:basement_temp` by
  `valve_from_basement` – thermostat below `cold_c` with `hyst_k`, airing after a fall of `drop_k`
  within `drop_min` until recovered or `max_min`; limits in `mapping["valve"]`; a real valve column
  wins in its own time (`join_series`), `valve_agreement` goes into the manifest), day classes (`classify_days`: heating / cooling / neutral, all days
  stored), then writes `applied/<target>.npz` (t float64 s, v float32, NaN = unavailable) and
  `manifest.json` (`intervals` per non-heating class, `heating_only`).
- `history_overlay.HistoryOverlay`: `ha.create_ha_client()` always returns it; without a manifest
  it passes everything through. `get_history_bulk`: for an entity whose target (option key,
  resolved through the current config) is in the manifest, HA rows inside the import's coverage
  are dropped and imported rows added (one row per time; the hidden classes' intervals are merged
  first, 0.41.2; state string, NaN → `unavailable`, binary → `on`/`off`,
  the state at the window start restamped to it); days of classes outside the thread's
  `day_classes` context (default: heating only, or all when `heating_only` is off) are NaN, the
  value comes back at each such run's end. A request wholly inside the coverage makes no HA call.
  `get_attribute_history` serves `openweathermap_temp_entity#humidity`. Arrays are cached per
  process and reloaded when the manifest's mtime changes.
- `import_ha.update(client)` (0.106.1; after `build`, and in `fit.run` when a changed sensor empties the store) asks
  Home Assistant itself, day by day, for each imported sensor's first real value (confirmed by the next day) and
  writes `manifest["ha"][target] = {entity, from}`. The overlay's range (`_range`) ends just before it, only while
  the entity is still the configured one. `manifest["check"]` holds the comparison of the newest common days
  (`compare`: energies 15 %, temperatures 0.15 K; days on which the sensor stands still are left out), shown by
  `import_texts.check_texts`. Manifests without `ha` behave as before; `fit._search_handover` (0.107.0) searches it at
  the start of every nightly run (`import_ha.known`) and rebuilds the store (`sensor_change.history_import =
  "home_assistant"`) when Home Assistant replaces a part (`replaced` > 0). An error changes nothing. Result in
  `fit_status.json: import_handover`; the export holds `state/import_manifest.json` (reduced) and `import_status.json`.
- **Areas** (0.108.0, option `import_areas`; `influx_import.AREAS`: house, pv, heat_pump, dhw, fireplace, statistics).
  Every reader names its area with `history_overlay.area(...)` (decorator of `fit.ingest`, `hpprofile.update`,
  `dfprofile.update`, `copmap_job.relearn`, `fireplace.fetch`, `stats.update`; context in `dhw_calib.calibrate`; without
  one: house). For an area in `manifest["separated"]` the overlay passes everything through; `pv` hides the PV sensor for
  all. `fit.import_start(area)` is None there, so every start falls back to the fit window. The choice is
  `mapping["separated"]` (`wanted_separated()`, empty while the option is off), the applied state the manifest's.
  `import_job.areas_open()` compares both every cycle and starts action `areas` (`run_areas`): only changed areas
  relearn, `manifest["pending"]` holds the failed ones (next try after `RETRY_S`). Separating the fireplace drops the
  import's fires from its state (`fireplace.forget_import`; also after "remove"), separating the statistics drops the
  import's hours (`stats.forget_import`), Home Assistant's own hours stay. Texts and amounts: `import_areas.py`.
  The job waits for a running fit and the fit for the job, because both write the same profiles.
- `import_job`: the page writes `import/apply.flag` (`apply` / `remove` / `areas`); the cycle's
  `maybe_start` runs a thread: build (or remove), `import_ha.update`, `hpprofile.update` / `dfprofile.update`
  (`since`, `reset`), `copmap_job.relearn(since)`, `dhw_calib.calibrate(since)` inside
  `day_classes(ALL_CLASSES)`, `fireplace.fetch(reset)` – every day with weight 1 (0.41.0) – and
  last `fit.request_rebuild()` + `fit.request_compare()` (meta flags + fit flag; `fit.run` treats
  the rebuild as the 0.39.0 sensor change). The fit goes last because its run updates the
  profiles incrementally too. Status per step in `import/status.json`.
- Fit with an import: `fit.history_days()` = max(window, days since the import start); the store
  keeps that + 7 days and `ingest` starts there. `fit.window_days()` is the fit window, the whole
  store with `two_node_fit_use_import`. `stride(days)` thins the window starts beyond 120 days.
  `compare_windows(store)` (run by `fit.run` when meta `compare_requested`): holdouts = newest
  validation days + `COLD_DAYS` coldest heating days (≥ `COLD_MIN_ROWS` valid rows), masked
  out of both trainings via `ok`; fits the short and the long window (same prior and start
  point), MAE 4 h on both holdouts, writes `fit_compare.json`; the fit page shows it and saves
  `two_node_fit_use_import` through `supervisor.save_options`.
- Shared defrost fallback `hpprofile.defrost_from_heat` (heat < −0.3 kW while running, ≥ 2 min),
  used by `hpprofile.minute_frame` without a defrost sensor, by `dfprofile.defrost_flags` and by
  the import's substitute.

## Files (`/config/floortwin/` = add-on config folder)
`floortwin_state.json` (+ `.bak`, `.failed`, 0.133.1), `floortwin_log.jsonl` (+ `.1`, read by `web/data._tail_lines`, `planeval.read_rows`,
`export.read_cycles`, `report.load_log` and `stats` since 0.77.1), `two_node_data/`
(store, auto parameters, fit history/status, `fit_flag`, `hp_profile.json`, `sun_profile.json`). The add-on maps this folder (0.101.0: no `all_addon_configs`) and, for the backups, `share` (0.137.0).

## Outputs (`outputs.py`, `ha.py`)
All outputs go through `outputs.Publisher` and `HAClient.set_state` (REST `POST /api/states`,
like the legacy add-on): `shared` (legacy contract, active mode only), `own` (every mode),
`status`. `outputs.own_meta(entity)` gives the metadata of an own sensor, also for the configured
ids `hp_freq_limit_entity` / `dhw_go_entity` (`unique_id` from the object id). The frequency minute
loop writes through `Publisher.own` too. `set_state` writes NaN / inf / None as `unknown`.
`tests/test_outputs_meta.py` checks every `OWN` entry (name, icon, unique id, unit, device class /
state class pairs as Home Assistant allows them).
0.88.0: `Publisher.own` sends `sensor.*` ids through `mqtt.get()` → `Link.publish_sensor`
(paho client, `loop_start` thread, last will on `floortwin/status`; discovery config once per
entity and connection, then attributes and state, all retained). The link is rebuilt when the
broker options change; a failed connection or a refused publish falls back to `set_state`.
`HAClient.delete_state` removes the old REST state before the first discovery.
`tests/test_mqtt.py` uses a fake paho client.
0.92.1: `mqtt.get()` also writes `mqtt_status.json` (`via`, host, port, source, entity count, time;
never the password) on a change, else at most every 5 min, and at once on a disconnect.
`mqtt.live()` is the state in the calling process (the control loop uses it); `mqtt.status()`
returns it in the process that called `get()` and otherwise reads the file, `via: "unknown"` when
it is missing or older than max(15 min, 2.5 cycles).

## Sensor health (`health.py`, 0.89.0)
`cycle._run_cycle` calls `health.update(ha, states, now, pub)` after the states are read and
`health.ha_unreachable(now)` in the network branch. `health.inputs()` builds the watch list from the
options and `balance_job.setup_of`. Events go to `health.json`, the notification sensor
(`Publisher.own`) and, with `notify_service`, to `HAClient.call_service` (0.133.1: `_service` asks for an answer,
which Home Assistant refuses for notify services). `units.possible` / `RANGES` judge a number; `get_state`, the check
and `convert_history` use the same limits.
`health.maybe_start_history` runs `history_stats` in a thread at most once an hour; `view()` feeds
`/api/sensors`. `FloorTwin.needs_rerun(now)` (asked by the main loop next to `blocking_changed`)
uses `HAClient.entity_exists` (True / False / None) to re-publish after an HA restart.
`tests/test_health.py`.

## Review package F (0.95.1)
Module review of DHW, freqlimit/hpdrive, dfprofile, stats, fit, balance, rooms and influx_import
(`tests/test_review_f_095.py`):
- `HAClient.get_state` returns None for a non-finite number (`nan`, `inf`); `health.BAD_STATES`
  counts them as failed. The cycle's readers already used `observer.num`, the side paths
  (`balance_job` target fallback, wind) did not.
- `dfprofile.add_cycles` skips a cycle whose mean frequency or outdoor temperature is not finite
  (outdoor sensor away for a whole cycle); `_tbin(nan)` raised and the chunk failed on every retry.
- `dhw.window` builds its times with the process zone's offset *on that date* (`_at`), not the
  fixed offset of now; `dhw.track` does not learn a charge that ended after a gap of more than
  `GAP_MAX_H` (0.5 h) between cycles (`last_temps.t` is the previous cycle); `candidate_cost` gives
  PV only to the charging minutes (`share`, `heat_occ`), not to the compressor preheat.
- `influx_import._to_epoch`: strings without a zone (`_OFFSET_RE`) are localised to
  `location.tz()` (repeated autumn hour → NaT), the rest as before (UTC / epoch numbers).
- `valves.learn_profile` / `expected_steps` use `location.tz()` per step like `sunprofile`.
- Checked without finding: hpdrive (GM arithmetic, restart `dt_h` cap), freqlimit (inputs reach it
  through `observer.num`), stats (local day bounds via naive `astimezone()`, 23/25-h days),
  balance (`cp_w` units), rooms / fit / stats with empty data. `gains.step_hours` stays in UTC by
  design (the afternoon PV term follows the sun).

## Fresh install (0.56.0)
Entity defaults are empty (except `target_outlet_temp_entity`). `config._coerce` maps a YAML
boolean of a string option back (`False` → `"off"`), and `apply` replaces an empty `data_dir` by
the default. `hpdrive.drive` adds no deficit while the delivered heat is unknown (no thermal power,
no return): the start push stays at `NO_SENSOR_BASE_K`. `tests/test_fresh_install.py` runs the
cycle with only room / target / outdoor / supply.

## Taken over from the legacy add-on
`model.py`, `data.py`, `fit.py`, `report.py`, `price.py` started as copies of
the legacy `src/two_node_model.py`, `two_node_data.py`, `two_node_fit.py`,
`two_node_report.py`, `price_optimizer.py` (ml_heating_underfloor 0.3.27).
The shared sensor contract with the legacy add-on is frozen in
`tests/fixtures/legacy_sensor_contract.json`.

## Tests
`tests/` (controller, safety chain, routes with a fake HA, closed
loop against a simulated house, cooling planner, add-on file
sync, review regressions, dashboard).  CI: `.github/workflows/build.yaml`.
The CI installs `pytest pytest-xdist pyyaml httpx jinja2` next to `requirements.txt`; `tests/test_requirements.py`
(0.88.1) checks statically that every third-party module imported under `app/floortwin` is in
`requirements.txt`, because a library present only in the CI passes every test and fails only in
the image (pyyaml was missing 0.81.0–0.88.0).

## Switched circuits (`valves.py`, 0.42.0, per circuit since 0.53.0)
- 0.53.0: per entity `valves.matched_effect(store, i)` (heating rows, no DHW / fireplace, the other
  circuits shut, outdoor 1 K × supply 0.5 K bins with ≥ 3 rows per state, ≥ 20 open h, ≥ 5 bins):
  `kv` = weighted mean of P_open − P_shut, clipped [0, 4]; `ret` = the same for the return, clipped
  [−2, 2]. For entity 0, rows before `known_from()` are left out (the data import's derived valve,
  manifest `real_from`). `learn_profile` stores `entities` (kv, ret, open_h, share, no_effect),
  `kv_total` and the hourly share of the *effective* share `effective(store)` = Σ kv_i·v_i / Σ kv_i
  (any open while nothing is learned or with one entity). With several entities the grid keeps
  `valve_<i>` (`data.grid_columns`). `fit_once` replaces `valve` with the effective share and, with
  a `kv_total`, uses it as prior and start for `kv` (`kv_anchor`; `limit_step(free=("kv",))`).
  Observer: `heating_floor` no longer depends on the valve; z = inlet − shift + s0 with shift =
  `Measurement.valve_ret_k` (Σ ret_i·open_i, runtime) or `valves.return_shift(share=)` (replay);
  σ × `VALVE_SIGMA_FACTOR` within `HOLD_S` of a flowing circuit; result `valve_return_corr_k`.
  `Measurement.valve` is the effective share, `valve_open` the list (dashboard `valve_lines`).
- Option `return_valve_entities` (comma list). `fit.entity_map` adds them as `valve0`, `valve1`, …;
  `data.grid_from_events` writes the grid column `valve` (10-min mean of "any open"); grids and
  seeds without it get 0 (`fit.upsert`, `fit.load_store`, `data.finalize`).
- Model parameter `kv` [kW]: `model.simulate(..., valve=)` subtracts `kv · valve` from the heat
  into the screed; `data.Windows` carries `valve` / `w_valve`, `screed_at_start` and `predict` use
  them. `kv` is in `FIT_NAMES` (bounds 0–4, prior scale 0.3) but fixed while the training windows'
  valve share is below `MIN_VALVE_SHARE` (2 %); the first learned value is exempt from the step
  limit. Old `params_auto.json` without `kv` load with 0.
- Observer: `Measurement.valve`; `heating_floor` is false while a valve is open, and the return is
  not used for `HOLD_S` (30 min) after the last open reading (`state["valve_t"]`); the interval's
  power is reduced by `kv · valve` of the interval start. The `observer_disturbance` replay feeds
  the grid's valve column.
- Forecasts: `valves.learn_profile` (nightly in `fit.run`) stores the open share per local hour of
  the last 14 days (`two_node_data/valve_profile.json`). Since 0.92.3 (review B1) the forecasts
  take the loss from the screed as well: `forecast.valve_steps` returns `valves.expected_steps`
  (state now for the first hour; None without kv), `horizon_inputs` leaves the room gains alone,
  and every simulation passes it as `valve=` – `loadforecast.simulate_heat` (C replay; the cascade
  gets `sink_ff` = `forecast.sink_mean_kw` over the feed-forward window and adds it to the power),
  the cycle's leads, `_comfort_start`, `_load_forecast` and `storage.plan(valve=)`, where it is a
  fixed screed load in the free response `tr_free/ts_free` (the MILP stays linear). Before, it was
  taken from the room in forecasts: with the owner's kv 0.23 kW an open valve cooled the
  predicted room within the hour instead of over the screed's hours.
- Import: target `return_valve_entities` (binary), resolved to the first listed entity by
  `influx_import.option_entity` (also used by the overlay).
- 0.43.0: kv is fixed until the valves were open `MIN_VALVE_HOURS` (20 h) in the training rows
  (`fit.fixed_params`, also used by `compare_windows`); 0.43.2 also above `MAX_VALVE_SHARE` (50 %).
  `fit.bound_hits` ignores kv = 0; when only kv / dpv hit a bound, `fit_once` refits with them fixed
  (`bound_fixed`). Cycle `_add_gross_supply` adds `supply_gross_expected` (net supply + (gross −
  net) / kw) to the plan; `_plan_outlet` always sets `plan_net_kw`. DHW keeps `LEARN_KEEP` (2000)
  charges, medians over the newest `NEAR_MAX` (60) near the outdoor temperature; fireplace
  `KEEP_FIRES` 1000.

## Defrost profile parts (0.73.0)
- `dfprofile.cycles` adds per cycle the heating phase (`run_minutes`, `run_heat_kwh`,
  `run_el_kwh`: minutes from `hpprofile.DEFROST_AFTER_MIN` after the previous defrost to this one,
  heat and electricity known) and the defrost (`dfr_heat_kwh`, `dfr_el_kwh`; `dfr_el_minutes` = the
  cycle minutes with electricity). Store `VERSION = 3`; `migrate_v2` keeps the bins with these sums
  at 0 and sets `relearn`, which makes `maybe_backfill` run `update(reset=True)` once.
  0.74.0: `VERSION = 4`; `migrate_v3` sets `relearn` again and `relearn_since(st)` = the earliest
  of `influx_import.load_manifest()["from"]`, the store's oldest event and `last_run.from`, passed
  as `since` (without it `update` starts at the fit window and the imported history is lost).
- `cop_breakdown(f, t, rh)`: `steady_cop`, `cycle_cop`, `heat_factor`, `el_factor` with
  `cycle_cop = steady_cop × heat_factor ÷ el_factor`, cycle and defrost minutes, defrost kWh.
  `web/data.cop_context(row)` evaluates it at the plan's first hour (plan Hz, outdoor, humidity);
  `web/why.cop_sentence` writes the "COP" sentence of "Warum?" (0.77.0: `_per_hour` adds one
  defrost's electricity – `defrost_el_kwh` + heat back ÷ `steady_cop` – over `cycle_min` against
  `heat_kw ÷ steady_cop`).
- `web/data.hp_state(row)` (defrost / dhw / running / off) and `current()` (newest row plus the
  newest row with controller C's values while a lock hides them) feed `now_view(row, prev)` and
  `loop_view(row, prev)`; `stale` lists the values taken from `prev`.

## Compressor frequency limit (0.44.0)
- `freqlimit.py`: `curve(temp)` = steady bin means of `hpprofile` within `NEAR_BIN_K` (3 K),
  shifted to `temp` with the fit's slope c + d·f, grouped per 5-Hz bin and made monotone (the fit
  when fewer than 2 points); `heat_at` adds the learned offset (per 2-K bin) and extends below/above
  the bins with the fit's frequency slope; `hz_for_heat` scans whole Hz in [`hp_freq_limit_min_hz`,
  `hp_freq_limit_max_hz`]. `floor_hz(f_low)` = min(the profile's P10 frequency, the lowest cap).
  `decide` returns hz / mode (`cap`, `smallest`, None) / status with hysteresis (`HOLD_HZ` 2,
  `HOLD_MIN` 30); released (max) when off, no demand, DHW, no profile; `shadow` when not sending
  (only `would_hz`). `learn` keeps a reference frequency (±`STEADY_HZ` 1), `SETTLE_MIN` 15 and
  `START_MIN` 20 after a start, averages `AVERAGE_MIN` 30, `DEADBAND_KW` 0.15, EMA 0.2.
  State in `floortwin_state.json` under `freqlimit` (`held`, `learn`, `offset`, `run_since`).
- 0.72.0: `freqlimit.plan_freqs(heat_net, temps, humidity, st, prof, off_kw)` gives the required
  whole Hz per plan hour (None below `off_kw` or without frequency entity / calibrated profile):
  net → gross with `dfprofile.gross_for_net` when `STORAGE_DEFROST_NET_HEAT` and the defrost
  profile is calibrated, then per hour one `curve(t)` + offset on a grid `floor_hz`..`max_hz`
  (np.interp, extended with the fit slope like `heat_at`, made monotone, `searchsorted`). No
  icing. The cycle stores it as `row["storage"]["freq_hz"]` and the plan sensor attribute
  `freq_hz` (try/except); `web/data.plan_hz(sto)` reads it and computes it for rows logged
  before 0.72.0. Used by `timeline()` (`hz` per plan row), `web/storage.series` (also the
  simulation), `web/hp.freqlimit_series` (`plan_hz` = first hour).
- 0.74.0: `freqlimit.rate_kw(mean, occ)` = mean ÷ (1 − occ) (occ capped at 0.95);
  `plan_freqs(..., occ=dhw_occ)` uses it per hour. The cycle stores `freq_hz_rate: True` next to
  `freq_hz`; `plan_hz` recomputes rows without it that have hot-water hours. `timeline()` gives
  `rate` per plan row and `web/storage.series` a `rate` column. `cycle._plan_outlet` drives
  min(rate, `max_heat_kw_h[0]`) when `dhw_occ[0]` ≥ `DHW_RATE_MIN_OCC` (0.1) – a running charge
  takes the blocking path and never gets here.
- 0.74.0: `storage.fire_saving(result)` = Σ fire_kw ÷ cop × price (`fire_heat_kwh`,
  `fire_el_kwh`, `fire_saving_eur`), added to the result after `fire_kw` and logged with the plan
  keys; `web/data.fire_saving(sto)` reads it or computes it for older rows (now view, timeline
  costs, Speicher KPIs). Display only: the plan already contains the fire as a disturbance.
- 0.73.0: `freqlimit.decide` also logs `base_hz` / `base_kw` (profile + offset + trim, no ice),
  `ice_full_hz` (icing extra before the `ICE_STEP_HZ` limit), `want_hz` and `kept` (hold).
  `freqlimit_texts.hz_chain(row)` turns them (with `C.plan_net_kw`, `C.power_kw`,
  `C.defrost_factor`, `storage.freq_hz[0]`) into the numbered paragraphs of `loop_view()["hz_chain"]`;
  rows without the new keys use `hz − ice_extra_hz`.
- `hpdrive.drive(freq_mode=, gm_target=)`: running with a mode, a supply and GM → `gm_steer`
  (supply + clamp((gm − target)/20, 0.5, 6) above the band, supply within ±10, supply − 0.5 below),
  correction 0. `freqlimit.gm_target` = `hp_freq_limit_gm_target` (cap) or gm_start − 20
  (smallest), at least aux start + 20 (default −325: NIBE stage 3 below gm_start − 3/4 · difference).
  0.61.2: `freqlimit.lagging(fl)` (cap mode, `freq_now_hz` ≤ cap − `LAG_HZ` 3, delivered < wanted)
  → `gm_target(..., lagging=True)` = min(option, gm_start − `MAX_STAGE_SHARE` 0.75 · difference −
  `MAX_STAGE_EXTRA_GM` 5), still ≥ aux + 20; `gm_steer(lagging=True)` pushes
  clamp(gap/`GM_LAG_TARGET_MIN` 8, `GM_LAG_PUSH_MIN_K` 1.5, 6) while gap > 0 (no hold band);
  drive info `gm_lagging`.
- Cycle `_freqlimit` (main path before the drive, blocking path with hold during a defrost and
  release during DHW, fallback path released): learn, decide, publish `hp_freq_limit_entity`.
  `_heat_limits` applies `freqlimit.adjust_limits` while enabled (plan min heat at `floor_hz`,
  `heat_limits_source` + `+freqlimit`).
- 0.48.0: 20–25 Hz range. `freqlimit.low_zone(st, temp)` (≥ `hp_freq_limit_low_zone_above_c`,
  hysteresis `LOW_ZONE_HYST_K` 0.5 in `st["low_zone"]`), `low_min_hz()`; `floor_hz(f_low, temp, st,
  low=)` = learned floor or `low_min_hz` in the zone, `min_hz` / learned floor below (the profile
  P10 `f_low` is no longer used). `decide`: in the zone mode `low` when demand + trim ≤ heat at
  `min_hz` (× ice factor, entered `LOW_HYST_KW` 0.2 below, not before `st["low_block_until"]`),
  else `cap`; `low` publishes `min_hz`, trim 0, predicted = heat at the floor; `st["last_mode"]`.
  `gm_target(est, "low")` = gm_start − `hp_freq_limit_low_gm_tolerance` (≥ aux + 20). `freqctl`: in
  `low` a settled f below the cap lowers / sets the floor (≥ low min); settled at the cap with the
  4-min heat > 0.2 kW short → `mode_switch="cap"`, cap ≤ min + 4 Hz, `low_block_until` = now +
  `LOW_BLOCK_MIN` 30; `freq_tick` writes it and sets `_fl_ctx["mode"]`. `adjust_limits`: plan min
  heat = heat at `floor_hz` per hour.
- 0.133.0: `floorline.py` (`hp_freq_limit_floor_line`): `points(prof)` from `hp_profile.json` `hist`, `hz_at`, `crossing`. `floor_hz` asks
  `line_hz` first, then `set_floor_hz` (threshold, set minimum, minima per 1 °C); `low_zone_at` likewise. `learned_floors` and
  `floor_is_set` always go by the set threshold. Pass `prof` where it is at hand.
- 0.111.1: no learning in the 20–25 Hz range. `floor_hz` returns `low_min_hz()` there;
  `learned_floors(st)` filters the steps from the threshold up, `drop_set_floors` removes them,
  `floor_is_set(temp)` stops both learners. `floor_line(st)` feeds the chart. This replaces the
  special cases of 0.48.0 (floor learned in `low`), 0.55.1 and 0.55.2 (25-Hz entries).
- 0.55.1: `floor_hz` ignores a learned value of exactly `min_hz` inside the zone (it was learned at
  the 25-Hz cap before the threshold moved). A floor above the cap is learned only when the cap has
  held `freqctl.FLOOR_CAP_SINCE_MIN` 10 (minute loop) / `SETTLE_MIN` (`learn`, `st["cap_since"]`).
- 0.55.2: `low_zone` drops entries ≤ `min_hz` at or above the threshold; lowering to ≤ `min_hz` in
  the zone pops the entry. `hpdrive.gm_steer(mode="low")` rises with −clip(gap/20, 0.5, 3) K.
  `dhw.prepare`: `LOCK_H` 0.5 – a kept start this close keeps only its candidates (`locked`); a kept
  start in the past matches the first candidate; `_dhw_decide` confirms only when the previous
  start is more than `KEEP_MATCH_S` ahead.
- 0.48.0: dashboard `timerange.py` – `resolve(choice, dates, now)` (presets end now; `Datum` = whole
  local days (HA time zone), end ≤ now) and `pick(key, default)` (segmented control + `date_input`, state
  `tr_<key>`). `report.load_log(path, since, until)`, `planeval.read_rows(path, since, until)`,
  `app._freqlimit_series(start, end)`; used by Verlauf, Wärmepumpe (freqlimit), Speicher savings,
  Plan gegen Wirklichkeit, Log-Auswertung (`PERIODS` removed).
- 0.47.0: `freqctl.tick` (pure) from `FloorTwin.freq_tick`, called by `run_forever`'s 15-s poll at most
  every `TICK_S`; context `_fl_ctx` from the last `_freqlimit` (status, mode, cap + since, wanted,
  temp, sending, blocking). State `st["ctl"]` (ring buffer, run_since, recovery, last sample /
  trim), `st["trim_kw"]` used by `decide` (hz_for_heat(demand + trim)); a written cap updates
  `st["held"]`, the control entity (`_freqlimit_control` with `_Active`) and the cap sensor.
- 0.46.0: `freqlimit.learn(..., evap=, cap=)`: frequencies rounded to whole Hz; settled = within
  `STEADY_HZ` (2.5) of the previous cycle; blocked only by DHW, the defrost and
  `DEFROST_RECOVERY_MIN` after it (`st["last_defrost"]`), no longer by the defrost balance.
  Icing: `_learn_ice` keeps the mean gap (source − BT16) per 2-K bin and a decayed regression of the
  relative heat on the gap above it (slope pulled to `ICE_PRIOR` 0.032 with `ICE_PRIOR_SAMPLES`);
  `ice_factor` scales live heat; `decide(..., evap=)` adds the icing part of the cap (≤ `ICE_STEP_HZ`
  more per cycle). Floor: `_learn_floor` per 1 °C (whole Hz) from caps ≤ min + 15 Hz with a settled
  frequency > cap + 2.5 Hz; `floor_hz(f_low, temp, st)` and `adjust_limits` use it. History for the
  charts: `st["log"]`, `st["ice"]["samples"]`; the cycle row adds `freq_now_hz`, `delivered_kw`.
  Airing: `data.window_steps()` from `two_node_airing_window_min`; the observer uses it. The fit
  (0.60.0) has its own threshold: `fit.prepare_fit_grid` = `data.prepare(g,
  two_node_fit_airing_drop_k, steps=DIP_LOOKBACK)` (one hour), used by `fit_once`,
  `compare_windows` and `gains`. `fit_once` adds `val_mae_all_current/new` (validation windows
  with `dip=False`, information only), `n_val_all` and `airing_windows_dropped`;
  `report.all_windows_note` shows them (warning above `AIRING_DROPPED_WARN` 20 %).
- 0.45.1: `freqlimit.learn(..., why=)` keeps the reason it waits in `st["learn"]["blocked"]`
  (`start`, `dhw`, `defrost`, `off`, `no_data`, `inactive`, `freq_change`); `freqlimit.learn_status`
  (read-only) gives `ref_hz`, `steady_min`, `avg_min`, `next_in_min`, `start_left_min`, `last` for
  `info["learn"]` and the dashboard's learning paragraphs.
- 0.45.0: `cycle._freqlimit_control` sets `hp_freq_limit_control_entity` via `HAClient.set_number`
  (`<domain>/set_value`, no `return_response`) to `info["hz"]` clamped to the entity's min / max /
  step; only with `pub.active`, only when |state − target| ≥ 0.5; switched off: one release write
  (`state["freqlimit"]["control_written"]["release"]`), then nothing.
- Same release (0.44.0): `hpprofile.STEADY_WINDOW_MIN` 10; `fireplace.T0_GRID` from 28 °C; DHW
  `_preheat_samples` drops preheats < `PREHEAT_MIN_VALID_H` (direct starts), `preheat_at` = median
  of valid charges within ±`NEAR_K` (≥ `LEARN_MIN`) else `preheat_prior` (45 → 15 min over 0…20 °C).

## Airing, room dropouts, daily gain curve, afternoon PV (0.43.0)
- `data.prepare(g, drop_k)` (fit, comparison, gain curve): `repair_rt_dropouts` interpolates room
  jumps ≥ `RT_JUMP_K` that return within `RT_JUMP_STEPS`; `dip_mask` flags rows from a fall of
  `drop_k` within `DIP_LOOKBACK` (60 min) until the room is back within `DIP_RECOVER_K` or
  `DIP_MAX_STEPS` (3 h). `window_starts` drops windows with a dip from `DIP_LOOKBACK` before the
  start to the end of the horizon. The store itself is unchanged (no new column).
- Observer `_room_usable`: same rule live on the `obs` history (`state["dip"]` = reference and
  start). While in a dip the room row is left out of the update, `x[2]` is restored and the slow
  mean is not updated; at the end the room state is set to the measurement. Live the dip ends
  after `OBSERVER_DIP_MAX_STEPS` (6 = 1 h, 0.76.2) at the latest; on that timeout the room is set to
  the measurement without a Kalman room update (`state["dip_timeout"]`, `x[2]` restored). A single jump of
  `RT_JUMP_K` against the last reading is skipped once (`state["rt_skip"]`). `observe` reports
  `room_measured` and `airing`. 0.123.0: a fall over the threshold is also reported as `airing_fall` = `fall_k`, `own_k`
  (`own_fall_k_per_h` over `TREND_H` before the window × window) and `slow`; with `two_node_airing_own_trend` (under trial) a
  `slow` one starts no dip. 0.133.0: `above_model` when the room is at or above the predicted one; with
  `two_node_airing_not_above_model` it starts no dip and ends one under way. `development.airing_results` reads it from the cycle log. The replay `observer_disturbance_series` leaves dip rows out.
- `gains.py`: `fit_coefficients` fits `N_HARMONICS` (3) sine/cosine pairs of the UTC hour to the
  training windows' errors (finite-difference sensitivities with `data.predict(..., extra_gain=)`,
  ridge); `learn_profile` (nightly in `fit.run`, after the fit) checks the validation MAE 4 h
  (`MIN_GAIN` 1 %) and writes `two_node_data/gain_profile.json` (`coef`, `hourly_kw`, `active`).
  `forecast.horizon_inputs` adds `expected_steps` and passes `value_now` to
  `observer.disturbance_series(profile_now=)`, which takes it out of the fading part (not with
  `two_node_profile_observer`, see *Daily pattern in the observer*).
  A first version from observer innovations swung by 2–7 kW (room sensor resolution) and was
  replaced.
- Model: `dpv` and `model.afternoon(epoch)` (1 after `SOLAR_NOON_UTC_H` 11.5); `gains_kw(...,
  afternoon_share=)` uses `gpv + dpv·afternoon`. Passed by `data.Windows.pm`, the observer (time of
  the interval start), `forecast.horizon_inputs`, the cycle's current gains and `planeval`.
  `fixed_params` fixes dpv unless both halves of the day have `MIN_SUN_SHARE` (5 %) steps above
  `SUNNY_KW`. `NEW_PARAM_KEYS` (kv, dpv) may be missing in stored sets and are exempt from the step
  limit while 0.

## Wind (0.76.0)
- `wind.py`: `wind_speed_entity`, unit conversion to m/s (`TO_MS`, unknown unit = m/s),
  `now_ms` for the live value, `history_factor` for fit history.
- Model: `TwoNodeParams.uw`; `model.wind_gain(p, wind, room, outdoor)` = −uw·max(0, wind)·(room −
  outdoor), added as a gain. The fit (`data.Windows`) uses the measured room temperature at the
  step start (`rt_prev`), the observer its state, `forecast.horizon_inputs` and the cycle the current
  room temperature, `planeval` the logged one.
- Forecast: `ha.get_hourly_forecast_wind` (weather entity, `wind_speed_unit`, default km/h) is
  cached with the outdoor forecast; `forecast.wind_steps` blends the measured value into it over 3 h.
- Fit: grid column `wind`; `uw` in `FIT_NAMES` (0–0.05, prior scale 0.005) and `NEW_PARAM_KEYS`;
  `fixed_params` fixes it without a sensor or with `MIN_WIND_SHARE` (0.5) / `MIN_WIND_MS` (0.5 m/s)
  not met. A sensor change that only adds or swaps wind rebuilds the store without a fresh fit.
- Import: `influx_import` target `wind` (column hint `Wind`, 0–250).
- `report.wind_note(fit)` (0.76.1) explains `uw` on the fit page (share, mean, bound / weak / fixed).
- PV in the charts (0.76.1): `storage.hourly_pv_kw` (gross; `hourly_pv_surplus_kw` subtracts the
  household) goes into the plan result as `pv_kw` and the log; web timeline `pv` (measured) /
  `pv_fc`, storage series `pv_fc`, Verlauf rows `pv` and `wind`.

## PV forecast shift (`pvshift.py`, 0.80.0)
- `maybe_learn(log_path, now)` (from `FloorTwin._log`, once per UTC day): reads the log (+ `.1`) of
  the last 14 days, pairs `C.pv_forecast_w[h-1]` of a row at t (moved back by the row's
  `C.pv_shift_min`, so the learned lag is that of the raw forecast and does not feed back) with
  `meas.pv_kw` at t + h + lag (± 10 min), skipping dark pairs (< 50 W both); MAE per lag −60…+90 min.
  The best lag is taken if it beats 0 by ≥ 3 % with ≥ 300 pairs on ≥ 5 days (`reason`: learned,
  no_clear_gain, too_little_data). State `pv_forecast_shift.json` in the fit data folder.
- `forecast._pv_series` adds `pvshift.shift_min()` (option `pv_forecast_shift_min`, else learned)
  to every timestamp, so `pv_hourly_w` and `storage` use it alike. `web/model.pv_shift_view` →
  one line on the fit page.

## PV forecast profile (`pvprofile.py`, 0.96.0)
- `maybe_learn(log_path, now)` (from `FloorTwin._log` after `pvshift`, once per UTC day): reads
  the rows through `pvshift._rows` (raw times, `C.pv_forecast_raw_w` preferred, rows before 0.96.0
  `C.pv_forecast_w`), pairs the forecast at raw t + h with `meas.pv_kw` at t + h + current shift
  (± 10 min), skipping dark pairs; per local clock hour (`location.tz()`) f = (Σm + k·F̄)/(Σf + k·F̄)
  with k = 20, clipped 0.3–1.0 (only lowered), 1 below 30 pairs or 5 days. State
  `pv_forecast_profile.json` (factors, per-hour n/days/means, `reason`).
- `forecast._pv_series(states, raw=False)` multiplies each value by `pvprofile.factor_at(t)` after
  the time shift; `pv_hourly_w(..., raw=True)` gives the uncorrected values for the log column
  `C.pv_forecast_raw_w`, which `pvshift._rows` also prefers. Option `pv_forecast_profile`
  (`auto`/`off`). `web/model.pv_profile_view` → second line of the fit page's PV card.

## Missing heat (`missingheat.py`, 0.97.0)
- `Observer.observe` returns `corr_screed_kw` = cs·Δ/dt, `corr_room_kw` = cr·Δ/dt of the Kalman
  correction and `corr_h`; None for `SETTLE_S` (3 h) after `reset`/`rebase` (`state.settle_t`).
- `maybe_learn(log_path, now)` (from `FloorTwin._log` after `pvprofile`, once per UTC day): `learn` =
  time-weighted mean of corr_screed + corr_room + disturbance over 7 days (≥ 60 h, ±0.5 kW);
  `evaluate` = hindcast of the last 14 days on the 10-min grid with measured inputs
  (`model.simulate`, one start per 30 min, at most 3 missing steps): today's forecast against one
  with the row's `missing_heat_kw` at the screed instead of the disturbance, so only values known at the start count; per lead (6/12/24 h) MAE, bias, 5 %
  quantile and `best_share` (share of the correction that would have fitted best); `verdict`.
  State `missing_heat.json`. `web/model.missing_heat_view` → card on the fit page.
- `in_plan()` (0.121.0, `two_node_missing_heat`, under trial) = `current_kw()` unless switched off, `better` is False or
  `carry_in_plan()` is off. `forecast.plan_disturbance_steps` then returns `room_steps` = kw · (1 − e^(−t / (r · cs))), the room's
  share of heat added at the screed. Used by `horizon_inputs(plan=True)` (`_storage_plan`, `_load_forecast`) and the room
  prediction along the plan; `_comfort_start` and controller C keep `disturbance_steps`. `valve_steps(plan=True)` passes
  `steady` to `valves.expected_steps`, which holds the state when `valve_profile.json` → `steady.hours` ≥ `STEADY_H` (48 h);
  `_steady` takes a median over `GLITCH_ROWS` first (0.121.1).

## Lowering log (`lowering.py`, `lowering_log`, 0.112.0, observation only)
- `maybe_update(log_path, now)` from `FloorTwin._log`, once per UTC day while switched on: `read_log` (only from the last known
  entry on) → `collect` → `judge`; appended to `lowering_log.jsonl` in the fit's data folder. `low_point(row)` decides whether a plan
  starts a lowering. The next lowering starts after the low point of the last one; an unfinished one waits for the next day.
- `judge` uses that `model.simulate` is linear: the effect of a cause is the simulation of its difference (measured − planned)
  from zero. `kind` is `lowering` or `check` (one plan per 2 h, 6 h ahead).
- 0.116.0: `high_point` finds raises (`kind` = `raise`, `source` = `pv` or `grid`), judged by the same `judge`.
- 0.116.0: `violations.py`, `kind` = `violation`: `edges` (band of a cycle, `rooms.target_ref` + the offsets), `find` → `react`
  (batched linear simulation: latest reaction `react_h`, hours saved from the start on) → `_judge` (plan of that time:
  `verdict` `yes`/`forecast`/`no`/`open`, `why`, `avoid_h`, the causes plus `target_k`). `hours` is a fraction there.
  A feature's `results` may have further tables in `more` (`renderDevelopment`).
- 0.117.0: `overshoot.py`, `kind` = `overshoot`: `collect` finds the heating stops from `energy.heat_kwh` per cycle; a pause
  still running waits for the next day. `hours` is the time to the highest room, `pause_h` the time looked at.
- `storage.valve_share` (24 hourly means of the expected open share) is in the cycle row for it.
- The dashboard runs in its own process and only reads the file (`records`, again when it changed).

## Sun protection course and household profile (`sunprofile.py`, `household.py`, 0.95.0)
- `sunprofile.hourly_share(store, now)`: per local hour of day Σ(PV·sun)/Σ PV over the fit store's
  last 28 days (`PROFILE_DAYS`); None where the hour of day had < 1 kWh PV (`MIN_PV_KWH`).
  `learn_profile(store)` runs in `fit.run` after the valve profile (`summary["sun_profile"]`) and
  writes `sun_profile.json` in the fit data folder; `load_profile()` caches by mtime.
- `sunprofile.expected_steps(n, step_h, sun_now, now)`: the state of now for `HOLD_H` (1 h), then
  the learned share of each step's hour of day (None → the state of now).
  `forecast.horizon_inputs` puts this series into `gains_kw` instead of the constant `m.sun`, so
  controller C's lead, the storage plan (`loadforecast.simulate_heat`), the comfort start and the
  plan evaluation all see it.
- `household.update(state, now, house_kw)` (from `cycle`, when `household_power_entity` is set):
  `house_kw` = max(0, house W − heat pump W)/1000, also logged as `meas.house_kw`; per local hour of
  day the plain mean until 1/(n+1) < 1/(14·6), then the exponential mean (memory ≈ 14 days).
  Kept in `floortwin_state.json` under `household_profile` (`kw`, `n` per hour).
- `household.hourly_kw(state, now, hours)`: the learned hour with ≥ 18 samples, else
  `household_power_offset_kw`. `battery_room_kwh(states)` = capacity · (1 − SoC/100);
  `after_battery(surplus, room)` fills the battery first, hour by hour, capped by
  `battery_charge_max_kw` (0 = none). `storage.hourly_pv_surplus_kw(…, state)` chains them.
- `web/status.profiles_view()` → `status_extras()["profiles"]` (`sun_pct`, `house_kw`,
  `house_fixed_kw`) for the two bar charts under "Gelernte Einflüsse".
- Not done (review P3): wind loss along the simulated room instead of the room of now. With
  uw ≈ 0.0044 kW/(m/s·K), 8 m/s and a 0.5 K deviation the difference is ≤ 0.02 kW; the owner's
  fit has uw = 0.

## Airing after a fire, heat carrier, spread (0.80.0)
- Observer: `fire_t` in the state (fireplace share > `FIRE_ON_SHARE`); no airing start within
  `AIRING_AFTER_FIRE_H` (2 h). `data.dip_mask(..., fire=)` blocks dip starts within
  `AIRING_AFTER_FIRE_STEPS` (12) after a burning row; `prepare` passes the grid's `fireplace`.
- `model.kj_per_l_k()` (option `heat_carrier`, `HEAT_CARRIER_FACTOR`) for `m_cp`, the observer's
  power fallback and `balance.cp_w()`; `model.floor_min_spread_k()` (option, ≥ 0.3 K) for
  `Measurement.heating_floor` and the grid's `heating` column.

## Units and location (`units.py`, `location.py`, 0.79.0)
- `units.convert(entity, value, unit)` for the configured inputs only (`POWER_KEYS`, `TEMP_KEYS`,
  `FLOW_KEYS`; FloorTwin's own sensors are kW and stay as they are). `HAClient.get_state` converts
  live values from the state's attributes; `get_history_bulk` converts the history with
  `HAClient.unit_of` (the entity's current unit, cached, because history is fetched without
  attributes). `dfprofile.live` reads its evaporator state directly and converts too.
- `location.apply(cfg)` takes `time_zone`, `longitude`, `latitude`, `currency` from `GET /api/config` (at start
  in `__main__` and whenever `i18n` asks for the language), saves `location.json`, and sets the
  process `TZ` (so every `astimezone()` is HA local time; `FLOORTWIN_KEEP_TZ` skips it in tests).
  `location.tz()` replaces the fixed Europe/Berlin (load forecast, reports, balancing nights,
  circuits); `solar_noon_utc_h()` = 12 − longitude/15 replaces `model.SOLAR_NOON_UTC_H` (kept as the
  fallback value); `currency_symbol()` replaces € in `i18n.t` and, via `FT_I18N.currency`, in `tr()`
  and the dashboard's unit labels.

## Heating-curve cost and statistics (0.75.0)
- `storage.curve_heat(u, q0, target, outdoor)` = max(0, U·(target − outdoor) − q0);
  `storage.curve_cost(result, u, q0, target)` sums it over the plan hours ÷ the plan's `cop` × `price`
  (`curve_heat_kw`, `curve_heat_kwh`, `curve_el_kwh`, `curve_cost_eur` only when every hour has a
  price, `savings_vs_curve_eur` = curve − `plan_cost_eur`). The cycle adds it after `fire_saving`
  and logs the totals with the plan keys; `storage.simulate` adds it for the what-if.
  `web/data.curve_cost(sto, target)` reads it or computes it for older rows with `active_params()`.
- `firesave.py` (0.136.0, under trial): `update` runs in the statistics' background thread after `stats.update`, `savings` per hour from `stats.summary` (`known`), `totals` per
  period, `fires` for the cards; only measurements are stored, the learned values are applied when read. `heats_tank` keeps a fire out of `dhw.learn_drop`.
- `stats.py`: `update(ha, now, since, reset)` reads `thermal_power_entity`,
  `power_consumption_entity`, `outdoor_temp_entity`, `dhw_status_entity` in daily chunks
  (`fit.parse_history`, `data.events_to_minutes`) and stores per UTC hour `hh`/`hw`/`eh`/`ew`
  (kWh heating / hot water heat and electricity; signed heat, hour scaled from ≥ 30 valid minutes),
  `es` (standby: el below `hp_power_min_on_w` outside hot water; store version 2, 0.75.2)
  and `ta` in `two_node_data/stats_hours.json` (`last_ts` → incremental; first run from the import
  manifest's `from`). `maybe_update` starts it in a thread at most hourly (relearn flag
  `stats_relearn` → `reset`), skipped while the profile backfills run.
- `stats.on_cycle(row, now, price_entries, log_path)` (from `FloorTwin._log`): once
  `backfill_from_log`, then per clock hour `p` (price from the Tibber cache, else the plan's
  `price[0]`), `c` (`baseline_heat_kw[0]`), `cop` (`cop[0]`), `tg` (target) – first row of the hour
  wins – in `two_node_data/stats_plan_hours.json`. `c` is kept but no longer used (0.75.2).
- `stats.replay_pending(log_path, now)` (every cycle, cheap once yesterday is done): for each
  finished local day of the log (+ `.1`) without a replay, `replay_day` puts the logged room,
  screed, outdoor and heat (`energy.heat_kwh`) on the 10-min grid, backs out the gain from the room
  equation (`cr·dTr/dt − (Ts−Tr)/r + u·(Tr−Ta)`), runs `loadforecast.simulate_heat` (controller C,
  integral 0) from the first state, steps the real and the C heat through `model.step` and adds
  `cs·ΔTs + cr·ΔTr` of the end states to C (spread pro rata). Result per hour → `cr`; per day →
  `replay_days[day]` (`c_kwh`, `c_raw_kwh`, `stored_kwh`, `actual_kwh`, `status`). < 80 % coverage
  or a gap > 1 h → `too_little_log`.
- 0.79.0: `replay_day` also runs `simulate_curve` (supply = target + R·Q + Q/kw with
  Q = max(0, U·(target − Ta) − q0), clipped to the outlet bounds, against the day's backed-out
  gains) with the same stored-heat correction → `cv` per hour, `curve_kwh` per day; `summary` uses
  `cv` before `storage.curve_heat`. Days replayed before 0.79.0 (no `curve_kwh`) are redone once
  while the log covers them. Store version 4 adds `sur` (PV surplus kWh per hour, PV −
  household offset); `hour_price(price, feed_in, sur, el)` prices the covered share at the feed-in
  tariff for actual, curve and C alike.
- 0.90.0: `simulate_curve` and `cv` are gone – the curve is `storage.curve_heat` every hour
  (blind to sun and fire). `replay_day(points, p, start, end, measured)` takes the real heat per
  step from `stats_hours.json` `hh` (by hour key) and marks a day `implausible` when
  |stored| > 50 % of the real heat; `replay_pending` redoes days with an older `REPLAY_VERSION` and
  drops old days outside the log whose `actual_kwh` misses the measured heat by > 20 %.
  `ElModel(curve).el(q, ta)` = `dfprofile.el_of(q, el_curve)` in frost (limits from
  `hpprofile.heat_limits`, cached per 0.5 K, fading into the COP line as in the plan) else
  q ÷ `cop_at`; `day_factors` = measured eh ÷ model el of hh per day. Store version 5: `hc` / `ec`
  (cooling minutes from `heating_control_entity` via `_mode_events`, plus `cooling_fallback`).
  `summary` adds `curve_actual_eur`, `c_actual_eur`, `c_days`, `hours_possible`,
  `fixed_price_hours`, cooling fields; `storage.flat_price()` = `fixed_price_eur_kwh` or 0.30; the
  plan's curve cost prices its PV share at the feed-in tariff.
- 0.91.0: `record_row` also keeps `fo` (mean of the plan's `outdoor` over `ff_hours()` = 2 × screed
  time), `sv` (`savings_eur_per_day`) and `mx` (`max_heat_kw_h[0]`); `replay_pending` re-reads the
  log rows for them before replaying. `replay_day(…, forecast)` → `forecast_offsets` (per hour with
  `fo`: forecast − real outdoor mean over the window, held over the hour, ±5 K) →
  `loadforecast.simulate_heat(…, ff_offset)` adds it to the feed-forward's outdoor mean;
  `ff_share` / `ff_err_k` per day; `REPLAY_VERSION` 3. `summary` per replayed day:
  `split_day` (timing = real el × (C's mean price − real mean price), quantity = (C el − real el) ×
  C's mean price; they add up to the saving), `shift_bound` (greedy: C's heat from the dearest
  hours into the cheapest hours' headroom `mx − cr`, ÷ the day's AZ), mean `sv` →
  `save_timing_eur`, `save_qty_eur`, `save_bound_eur`, `save_planned_eur`.
- 0.91.0 uncertainty reserve: `forecast.update_bias` keeps `var_k2` (EWMA over 48 h of
  (now_k − long_k)²), `forecast.sigma_k()` = its root. `storage.plan(…, ta_sigma_k)` with
  `storage_reserve_k_per_k` > 0: reserve per hour = `storage_comfort_reserve_k` + k·σ·
  `dear_hours_in(price)` (hours passed in the run above the mean price; PV hours count at the
  feed-in tariff), clipped to `price_expensive_offset_k`; `band` adds `reserve_max_k`,
  `forecast_sigma_k`. The cycle passes `forecast.sigma_k()` and saves it with the what-if inputs.
- `stats.summary(period)` (day 31 / month 13 / year 5, local time): energy, AZ = heat ÷ el, actual
  cost, curve cost (current `active_params`, `loadforecast.cop_curve` at the hour's outdoor),
  controller C cost from `cr` and savings, standby; curve and C use the COP line × the day factor
  `_day_cop_scale` (measured heating el ÷ el the line expects, clipped 0.4–1.6); costs None below
  `PRICE_COVER` (0.9) priced hours.
  `web/statsview.view` caches it 60 s for `/api/stats`; action `stats_relearn`.

## Room models (`rooms.py`, `web/roomsview.py`, 0.84.0)
- `rooms.nightly(ha, store)` runs in `fit.run` after the ingest (`room_control_mode` not off):
  `ingest` (HA history of the setup's room sensors → 10-min grid, `rooms_grid.csv.gz`, 60 days),
  `fit_all` (`clean` → deviation from the store's `RT` → `fit_room`: Huber IRLS, τ clip, 7-day 3-h
  validation) → `rooms_model.json`.
- `cycle._room_control` (before the storage plan, heating only): reads the room sensors, filters
  the deviations (`live_update`, state `rooms_live`, per room `{d, epoch, miss, hist}`; restart on a new model or a lasting, steady gap), builds the horizon inputs
  (0.86.0: with a 5th column `am`, 1 before local noon, for rooms with a PV split)
  (`horizon_inputs`: fireplace course, PV, previous plan heat, outdoor), `target_shift` → row
  `rooms`, sensor `sensor.floortwin_room_weighted`; in `active` it sets `self.room_shift`, which
  `target_eff` (C), `_comfort_start` and `storage.plan(target_shift=…)` use.
- 0.87.0: `rooms.nightly` adds `balance_input` (`balance_input()`: daily `day` / `corr` / `night`
  means per room, scatter, chosen source) to `rooms_model.json`; `balance_job.refresh_recommendation`
  calls `room_model_summary`, which (option `balance_room_source = room_model`) swaps the summary's
  room temperatures for `rooms.balance_temps(since=settle_until)` via `balance.with_room_temps`.
- Weights live in `rooms_weights.json` and (0.85.0) the rooms' own target offsets in
  `rooms_offsets.json` (`rooms.offsets()`: stored, else the setup's `target_offset_k`), not in
  the circuit setup, so the Heizkreise page and the balancing are untouched. The action
  `rooms_weights` saves both. `/api/rooms` (`roomsview.rooms_view`), actions `rooms_weights` and `rooms_mode`
  (writes the option through `settings.expert_save`); page `raeume` in the Diagnose menu.

## Features under trial (`development.py`, 0.98.0)
`FEATURES` lists each one with its option, on / off value, version, texts, results and target place.
`settings.expert_view` leaves these options out; `development.switch` saves through `expert_save`.
`tests/test_development.py` compares `config.DEFAULTS` with `tests/fixtures/released_options.json`:
an option that is not released must be in `FEATURES` and off by default, a released one needs an
expert group (the list `other` of the old exceptions is closed). `Feature.results` (0.99.0) is a
callable that returns `{text, columns, rows}` or None; `view()` calls it, an error only hides the table.

### Second parameter set (`heatbalance.py`, 0.99.0)
`fit.run` calls `heatbalance.fit_once` after `fit.fit_once`. Both use `fit.window_grid`; the second one
passes `criteria(...)` as `extra` to `data.fit` (24-h windows with measured heat `DayWindows`, mean heat
of the 8-h windows `HeatRows`). Without `extra` the ordinary fit is bit-identical.
- `fit.balance_active()` decides which set is in charge. Every reader goes through `load_auto_params`,
  `auto_info`, `auto_dist_start`; only the fits themselves use `load_set(file)`.
- Learned per set: `fireplace.json` `k` / `k_balance` (same t0), `gain_profile.json` /
  `gain_profile_balance.json`, `dist_start_kw`; `missingheat` keeps the marker `balance` and uses only
  log rows with the matching `params_set`.
- `params_balance.json` also holds `nights` (last 14 comparisons on the held-out days).

### Change of the parameter set (`cycle.py`, 0.99.0)
`state["params_used"]` keeps the full set of the last cycle. On a new signature the observer either
starts again (`rebase`) or, with `two_node_disturbance_keep` (default on since 0.142.0), is recomputed (0.108.1):
`_replay_observer` reads the last `REPLAY_H` = 336 h of cycles (0.109.0; before 72 h; `planeval.read_rows` with `keys=`, so
that 30 MB of log need 40 MB of memory and about a second) and `Observer.replay` runs a
second filter with the new set through them, from the oldest row's state (`sd_dist` in `state` scales the
covariance to the filter's certainty then, from `REPLAY_FREE_H` = 168 h of rows on to at least `REPLAY_START_KW` = 0.1 kW;
leading airing rows are skipped). Heat of an interval =
`observer.power_kw + kv(set of that row)·valve`, because the log holds it without the valve's share. Room, airing and
prediction state of the live observer stay. Without 12 h of log: `Observer.transfer`,
`d' = d + lasting(old, Ts) − lasting(new, Ts + Δs0)` with `lasting = (Ts−Tr)/R − U·(Tr−Ta) + q0 + wind`; sun and fire
are left out on purpose. `state["dist_replay_01090"]`: the one-time recomputation after the update.

### Calm control per heating window (`heatwindow.py`, `hp_freq_limit_window`, 0.115.0, under trial)
- **State** `state["freqlimit"]["window"]`: `cur` (open window), `log` (finished ones). `minute` books every tick of
  `freq_tick`, also while the option is off; `used` marks the windows of the calm control.
- **Account:** `miss` = planned net − measured heat, defrost and recovery included, starting with the carry. `_carry` drops a
  rest that was carried in already, because the plan sees the delivered heat too.
- **Learning:** `expect` = weighted median of the length, weighted means of `factor` (heat / profile in settled minutes),
  `lost_min`, `lost_heat`. None of them contains the plan or the carry. Start values and `dfprofile` events fill in.
- **Control:** `cycle._window` hands `heatwindow.plan` as a callable to `freqlimit.decide`, which calls it only when a cap is
  decided. `freqctl.tick` returns before low-mode switch and trim while `ctx["window"]`; floor and icing are still learned.
  `hpdrive.drive(setpoint=…)` keeps the setpoint (`setpoint_kept`), `_plan_outlet` caps the rate before hot water
  (`plan_rate_full_kw` = the rate it would have had).

- **0.119.0:** `cycle._countdown` → `plan(countdown=)`; `freqctl.tick` sets `loose` (`LOOSE_HZ`), `minute(loose=)` books heat only;
  `loosefix.once` corrects the state one time (backup first, restored on an error);
  `cycle._heat_now` gives `storage.plan` the net heat (`plan_q_applied`, else measured × `dfprofile.net_factor`).
- **0.121.0:** `cur["gap"]` (a restart while `losing`) and `MIN_LOST_MIN` keep an incomplete defrost out of `lost_*`, in `_finish` and
  in `expect` (old records). Planned heat 0 with a running compressor leaves the window open and books nothing.
- **0.126.0:** `_median_length` (weighted Kaplan-Meier median; windows without a defrost are censored), `expect()["defrost"]`,
  `plan(by_plan=)` from `cycle._by_plan`: with controller C `fix` stays within ± the expected loss.
- **0.129.0:** `budget_kwh()` = option `hp_freq_limit_window_budget_kwh`, clipped to `BUDGET_RANGE`; `plan` returns it, so the texts
  name the value the cycle decided with. `development.Value` (field `Feature.values`): numbers of a feature, edited on its card
  (`dev_value`), counted by `development.options()` and therefore hidden in the expert settings until the release.
- **0.143.0:** `carry_all()` = option `hp_freq_limit_window_carry_all` and the calm control on. `_carry` returns the whole positive rest, `w["rest"]`
  keeps it through hot water (`_parked`, `PARK_MAX_H`), `plan` lifts the upper limit of `fix`; `RAISE_MAX_KW` stays. Finished windows
  get `passed_kwh` (also while off) and `carry_all` for `development.carry_results`.
- **0.144.0:** `adaptive()` = option `hp_freq_limit_window_adapt` and the calm control on. `plan` multiplies `expect()["minutes"]` by `length_factor` (from
  `_began`, `_deviation`), uses `SURE_REST_MIN` and `RAISE_ADAPT_KW`. Finished windows get `began`, `learned_min` (also while off) and `adapt`;
  `expect()` itself is unchanged, so the learned length stays free of the trend.
- **Display:** `running(st)` gives the open window like a finished one without closing it; `web/hp.windows_view` adds it.

### Correction per frequency (`heatcorr.py`, `hp_freq_limit_correction_by_hz`, 0.118.0, under trial)
- **State** in `state["freqlimit"]`: `by_hz` = `stamp` (profile's `updated_at`, minutes, bins) and `cells` (`"T|f"` → `n`, means
  `f`, `t`, `q` = measured heat, `d` = deviation from the profile); `left` = error left per way (`bin`, `hz`) and key.
- **Entry points:** `freqlimit.learn_offset` is the one place both learning loops call; it feeds both corrections and `left`.
  `offset_kw(st, temp, freq, prof)` / `offsets_kw` give the correction in force. `ensure` seeds the cells from the log and
  recomputes `d = q − profile` when the stamp differs; the cycle calls it through `freqlimit.fit_correction`.

### Presence (`presence.py`, `presence_entities`, 0.114.0, under trial)
- **Record:** `begin` (every cycle) starts `presence_history.json` when the option is new or names other entities; `ingest`
  (nightly) appends the state changes from Home Assistant's history. Nothing from before the start is read.
- **Learning:** `nightly` after the parameter sets: `fit_kw` (least squares of the windows' room errors on the deviation from the
  usual share), `check` (5 blocks left out in turn; judged on windows that start while nobody is there), `_why` decides.
- **Control:** `away_now` and `heat_kw` fill `Measurement.away` / `presence_kw`; `Observer.observe` adds the heat of the last
  input, `forecast.horizon_inputs` adds `expected_steps` (learned persistence). Replays read it from the logged `meas`.

### Delay of the walls and wind (`weatherloss.py`, `two_node_weather_loss`, 0.111.0)
- **Model:** `TwoNodeParams.lag_h`; `model.lagged` is the first-order lag of the outdoor temperature (value at the end of
  the step, NaN keeps it). It enters as a gain, `model.lag_gain = U·(Ta_lagged − Ta)`, so `ta` stays the real one everywhere.
  `lag_h` 0 is left out of `as_dict`, and everything computes as before.
- **Selection** (`choose`, every `CHOOSE_DAYS`): `FOLDS` blocked periods; training windows that reach into the held-out
  one, warm-up included, are left out. Lags `LAGS_H`, then halfway to the neighbours of the best one; with wind the best lag,
  half of it and none. Each fit is followed by its own daily pattern, or the delay would be credited with what the pattern
  explains. Fires are left out of the comparison when enough windows remain. `PRIOR_WEIGHT` is weak: the set in charge was
  learned from the held-out days too.
- **Set:** `params_weather.json` = choice, comparison (`tried`), `used`, `why`, `balance` (which set it was built on), and
  while used `params`. `fit.weather_active()` decides; `fit.set_name()` names the set in charge (`params_set` in the log,
  `missingheat.SETS`). Daily pattern in `gain_profile_weather.json`; the fire heat is that of the set underneath.
- **Runtime:** the observer keeps `outdoor_lag` `{h, v}` in its state and moves it with every sub-step; a new `h` starts from
  the logged outdoor temperatures of the last 5·`h` (`_start_walls`). The cycle puts the value into `m.outdoor_lag` (logged),
  `forecast.horizon_inputs` continues it over the forecast. Whoever computes gains from logged weather has to add it
  (`planeval.hourly_inputs`, `missingheat.evaluate`, `data.Windows.lag_gain`).

### Controller C tunes itself (`ctune.py`, `hpsim.py`, `cascade_autotune`, 0.124.0)
- `ctune.gains()` is the only source of gain, integral time and screed time (`controller.cascade`, `loadforecast.simulate_heat`,
  the cycle's feed-forward window, `stats.ff_hours`): options, or the tuned values of `controller_c.json` with the option on.
  Tuned values belong to the options they were found against (`options` in the file); others make them void.
- `prepare`: grid → `Replay`. `fit.observer_states` replays the observer; the gain that makes the model's room equation hold,
  as a 3-h centred mean, is the true one, controller C only gets the model's gains plus the observer's disturbance.
- `simulate`: runtime code in closed loop (`controller.cascade`, `hpdrive.drive`, `controller.finalize`) on
  `hpsim.HeatPump`, once per screed variant in `PLANTS`. `choose`: whole grid, `FOLDS` periods held out, two-day blocks for the
  scatter. Step `controller_c` of the nightly run; about 25 s on a PC core, a few minutes on a small computer.
- A changed integral time rescales the stored integral, so the integral part does not jump.
- `ctune.wanted()` (0.126.0): option on, no result for the options in force. `fit.maybe_start` then spawns `--controller-c`, once per
  setting and process, never next to the nightly run.
- `hpdrive.gm_limits(attrs)` is the only place that decides start, stop and additional-heat difference: sensor attribute, then option.
  `cforecast.remember_gm` keeps the sensor's values in `state["hp_gm"]`, so that the nightly replay (`hpsim.limits`) has them.
- `cascade_cop` (0.133.0): `choose` returns a second result `cop` from the same replays, `electricity` prices them with
  `planeval._limits(...)["el_curve"]` (`dfprofile.el_curve`), `_pick` is the shared choice. `gains()`: `with_cop` → tuned values → options.
- `controller.keep_start` / `start_wanted` (0.133.0, `cascade_calm`) stand before and after `calm_pause`, in the cycle and in `ctune.simulate`;
  state `ctrl["start_wanted"]`. The heat held after hot water does not count as a start.

### In time after fire and sun (`aftergains.py`, 0.145.0)
- `cycle._after_gains` runs every cycle in heating and blocking alike: `state["after_gains"]` keeps the sun's heat of 6 h, `fire_seen` and `sun_seen`; `self.aim_k` is
  0 while the option is off. `_aim_ahead` gives the same per step for `cforecast.run(lift=…)` and `_c_demand_ahead`.
- `controller.calm_pause(needed=…)` ends the held pause and sets `pause_cut`.

### Course of the forecast and snow (`foresight.py`, `snowpv.py`, 0.141.0)
- `foresight.apply` rewrites the result of `controller.cascade` in place (off, power, screed target, raw setpoint), so pause, start, hot water and
  bounds after it stay one path. Off, it runs on a copy and only fills `C.course`. `_response` (cached) is the room's answer to 1 kW per hour.
- Used by the cycle, by `controller.demand_ahead` and by forecasts through `ctune.simulate(begin=…)`; replays for the tuning use the average.
- `foresight.fire_lift_k` → `storage.plan(fire_lift_k=…)`, also in `plan_inputs.json`; `state["fire_seen"]` is the last time with fire heat.
- `snowpv.update` runs once per cycle and sets `snowpv.NOW`. `forecast._pv_series` multiplies electricity by `snowpv.factor`; with `sun=True` it gives
  the sun instead. The sun heat goes through `Measurement.sun_est_kw`, as in a house without PV. `snowpv.mask` joins `data.pv_outage`.
- `cycle._c_runs`: hours with heat of controller C's last forecast, for `dhw.cheapest(runs=…)`.

### Forecast of controller C (`cforecast.py`, 0.125.0)
- `cforecast.run` calls `ctune.simulate(begin=…)` with the measured start (room, screed, running, supply) and 24 h of own inputs from
  `forecast.horizon_inputs`; `known` is what the controller knows, `true` adds the missing heat. About 0.1 s per cycle.
- `cycle._c_forecast` writes `c_forecast` into the log row only when `C.source` is "C". `web/data.timeline` puts it into `heat` and
  `room` and the storage plan into `base` and `base_room`; `controls` says who is in charge, `hist.ctl` who was.
- During hot water `cycle._c_forecast_dhw` writes it too (0.132.0). The emulator holds the degree minutes while blocked, so with
  `cascade_after_dhw` off the forecast begins with the value they are led to.
- `controller.demand_ahead` (0.132.0) is the one place for the demand after a charge, used by `cycle._c_demand_ahead` and `ctune.simulate`;
  `controller.go_on` holds the smallest heat, `hpsim.HeatPump.after_hot_water` leads the emulator's degree minutes with the steps of
  `hpdrive.dhw_gm_push`. `ctrl["after_dhw"]`: time of the last cycle of a charge after which the heating goes on.
- `planeval.band_comfort(c_k=…)` judges each cycle by the band of its control.

### Delays of the heat pump (`hpdelay.py`, `hp_delay_in_plan`, 0.131.0)
- State `state["hp_delay"]`: samples `warm` and `runon`, the running measurement (`cross_at`, `stop_at`, `calc_min`), `pause_since`.
  `observe` runs in `freq_tick` every minute, or once per cycle without the frequency limit; hot water, a defrost and a gap over
  25 min drop the measurement. `decided` gets the drive's phase each cycle.
- `for_plan` → `storage.plan(start_delay_h, runon_h, runon_later_h, pause_left_h)`, also in `plan_args` and `plan_inputs.json`. In the MILP:
  the delay's share joins `fixed_occ` (heat limits, cost pieces, end energy) but not `fixed_in` (starts, pauses, ramp); the run-on
  `tail` belongs to `F_h` = on_{h−1} − on_h, so every pause pays it, now or later; `iX` is the early end of a decided pause.
- With a delay over the whole hour `heat_kw[0]` is 0 although the start is now: ask `start_now`. `_plan_outlet` drives the rate after
  the start, not the hour's mean.
- `hpsim.HeatPump(warm_min=…)`: forecast always, tuning with the option. `cforecast.min_heat` blends the defrost profile's net
  minimum with `heatwindow.net_kw` (own windows, a prior of 3).
- `controller.calm_pause` is the one place for controller C's pause (`ctrl["pause_since"]`), used by the cycle and by `ctune.simulate`.

### Fewer stops (`storage_defrost_due`, `storage_min_pause_hours`, `hp_gm_no_step_limit`, 0.110.0)
- `defrostdue.update` is called once per cycle by `FloorTwin._defrost_due`, before the plan, with the interval's mean heat;
  state in `state["defrost_due"]`. Factor and typical cycle loss: `dfprofile.net_factor` / `cycle_loss_kwh` at the present
  frequency. `_storage_plan` lowers the start screed of plan **and** baseline (and of `plan_inputs.json`); the outlet, the
  comfort start and the observer keep the real screed.
- Minimum pause in `storage.plan`: `on_{h−1} − on_h + on_k ≤ 1` for k < h + n, relaxed where hot water touches h…k.
- `hpdrive.gm_pulled_down(info)` (running, frequency limit, push > 0) frees the step limit upwards through
  `step_limit_free(gm_down=…)`; `_blocking_setpoint` has the phase `defrost_resume` (`last_demand_kw` 0 = "off" was sent).

### Daily pattern in the observer (`two_node_profile_observer`, 0.109.0)
`Observer.profile` holds the coefficients of `gains` (None: switched off, no active curve, or a reader without it such as
`fit.observer_disturbance_series`). The cycle sets it from `gains.observer_coef()` before anything else touches the
observer; `observe` adds `gains.value_at(profile, middle of the sub-step)` to the room's gains, the replay hands it to its
inner filter. It is not part of the observer's saved state. Everyone who uses `x[2]` as "all heat the model does not
know" has to add `value_at(profile, now)`: the cycle's current gains for the building load do, `forecast.disturbance_steps`
and `missingheat.evaluate` instead take nothing out, `planeval.hourly_inputs` adds the row's `state.profile_kw`. That key is
in the row only while the option is on, so old and new rows can stand side by side.

## Faults and recovery (0.133.1)
- `cycle.run_cycle` catches every exception of `_run_cycle`: `_cycle_failed` publishes status 7 with `at=` the last good
  cycle (`state["last_good"]`), after `ERROR_CYCLES` (3) with `health.cycles_failed` and `_free_frequency`. The third one in a
  row first tries `_other_state`: `state.set_aside()`, then the copy, then `state.fresh()`; row `state_replaced`.
- `_free_frequency(outage=)`: one release of the frequency cap through `_freqlimit(idle=True)`; an outage only after
  `CAP_HOLD_S` (30 min, `freqlimit["idle_since"]`). `_freqlimit_control` also releases its own cap when `mode` is no longer
  active, never while the legacy add-on runs.
- `config.LIMITS` / `PAIRS` act in `config.apply`; `_GIVEN` keeps the options as stored, `SWAPPED` tells the guided setup.
- `state.save`: fsync before the rename, `.bak` every `BACKUP_EVERY_S`. `Observer._sound` starts the filter again when its state is
  not three finite numbers with their covariance. `_json_safe` keeps NaN out of the log, `web/server.JSONResponse` out of the pages.
- Time: every "how long ago" that decides something is written `0 <= now - t < limit`, so a time stamp from the future (the clock was
  ahead) counts as over; `run_forever` leaves its wait when the clock goes back.
- A status that hangs (0.133.2): `blocking.hanging` counts in `state["status_on"]` = {entity: [since, last seen]};
  `state["status_hangs"]` lists the entities left out. `loadforecast.interval_energies(no_dhw=)` books the heat for the floor,
  `dhw.track(known=False)` ends the charge without learning, `health.update(hangs=)` reports it (state `hangs`),
  `web/live._overlay` shows the same, and `blocking_changed` answers yes only once it really is off. `data._hangs` and
  `dhw_calib.evaluate` leave such hours out of the history.
- A room sensor that stands still (`standstill.py`, `room_sensor_standstill`, 0.134.0, under trial): `update` runs in every cycle before the
  health check, also while the option is off. `state["room_still"]` = `first` (watched since), `since` (last new value), `flags` (found: value, since,
  used), `log` (ended ones, 400 days). `limit_h` takes `still_h` from `health.history_stats` (`longest_h`). What follows is `consequence`:
  `curve`, `room`, `value` (`fallback_room_missing_min` = 0) or None (off). `left_out(row)` names the sensors the cycle masked as unavailable; `web/live`
  and `web/roomsview` use it, so the pages agree with the control. Learning: `without(store)` in `fit.run`, `without_rooms` in `rooms.nightly` and
  `balance_job`; the stored grids are not changed.
- Logs are read with `errors="replace"` (0.133.2; `tests/test_log_rotation.py` finds a reader without it). `fit.running` ends a run
  after `MAX_RUN_H`. `config.typed` cleans entity ids.
- Tests: `tests/test_review_cycle.py` (closed loop on the simulated house in all three storage modes), `tests/test_review_parts.py`,
  `tests/test_status_hangs.py`, `tests/test_standstill.py`.

## Heartbeat (`heartbeat.py`, 0.98.0)
`__main__.run_forever` calls `beat()` around every cycle; `heartbeat.Watch` in the web process
answers `/api/health` (200 / 503) for the Supervisor's `watchdog` in `config.yaml`. The endpoint is
async and skips the language middleware, so it never waits for Home Assistant or the thread pool.

## Options, pages and price sources (0.81.0)
- **Options:** `config.BASIC` (26 keys) is the add-on's `options:` block; `schema:` lists all of
  `config.DEFAULTS`, every non-basic type ends in `?`, so Home Assistant hides it until set.
  `web/settings.py`: `expert_view()` groups the other keys (labels and help from the add-on
  translations, copied into the image as `addon_translations/`), `expert_save(body)` coerces and
  writes through `supervisor.save_options`, `expert_cleanup()` drops saved values equal to their
  defaults with `supervisor.replace_options`. 0.113.1: `EXPERT_AREAS` holds the groups by area (`EXPERT_GROUPS` is
  derived), each group of the view carries `area`; `app.js` `secCard()` / `wireKeep()` fold cards and keep their state.
- **Pages:** `app.js` `PAGES` holds five main pages and the `diag` pages of the Diagnose menu;
  `combo()` renders Plan + Speicher and Wärmepumpe + Warmwasser into one page; `ROUTES` maps the
  old hashes. `/api/meta` returns `features` (fireplace, dhw, nibe_gm, freqlimit, defrost, wind,
  valves, price_sensor); `hasFeature()` hides the Kamin page and the hot-water parts.
- **Standard / Experte (0.93.0):** `S.level` from `localStorage["ft-level"]` (`readLevel`, every
  access in try/catch; default `standard`), switched by `#st-level` in the header (`setLevel`
  re-renders). `isExpert()` gates the Diagnose menu in `renderNav` (shown anyway while a Diagnose
  page is open), `PAGES[].expertNeeds` (the plan page loads `stoCop`, `stoPe`, `stoReplay` only
  for experts), the plan table, `renderStorage` (standard: `stoKpis(D, true)` + `savingsHTML`),
  `renderHeatPump` (standard: `hpNowHTML`), the DHW "Gelernt" card and the expert settings;
  `expertHint()` links to the expert view.
- **Comfort figure (0.93.0):** `planeval.band_comfort(rows, lower_k, upper_k)` weights each log row
  by the time to the next (at most 20 min), leaves out cooling and fireplace rows and counts the
  hours below / above the band with `COMFORT_TOL_K`. `web/storage.comfort_band()` takes the
  options' band with `storage_mode: active` (at least 0.1 K a side), else ± 0.2 K;
  `comfort_view(7)` (cached 5 min) goes out in `/api/status_extras` as `comfort`.
- **Savings:** the headline is `savings_eur` / `savings_day` / `savings_vs_c_eur` (plan or actual
  against controller C without storage); the heating-curve comparison sits in `curveDetails()`.
  0.106.2: `storage.plan` reports all money for the first `SAVINGS_H` = 24 h and adds `stored_value()` of the
  heat difference at that point; the optimisation and its end condition still use the whole horizon.
  `web/storage._money_hours()` converts older rows of a 48-h plan in the savings chart.
- **Prices:** `price.PriceOptimizer.refresh_prices_if_needed` reads `config.PRICE_ENTITY` with
  `ha.get_entity` and `parse_price_sensor(state)` when set, else `tibber.get_prices`; both feed
  `_parse_price_entries` (15-min → hourly merge). `storage_texts.price_source_text` names the source.

## Guided setup and PV forecast formats (0.103.0, under trial)
- `web/guide.py`: `view()` builds the seven steps from `setup.sensor_items`, `reference_house`,
  `cycle_item` and `swap_item`; `/api/settings` returns it as `guide` (None while `setup_guide` is off).
  `requirements(states)` is the only gate to `active`: `set_mode` drops the state cache, evaluates it again
  and saves `mode` through `supervisor.save_options`; the control loop sees it in the next cycle.
- `web/guide_yaml.py` holds the two automations, German in `N_()`, English in `locale/en.json`;
  `tests/test_guide.py` compares both with the add-on documentation.
- `pvforecast.py` turns the attributes of the configured sensors into one series (UTC → W);
  `forecast._pv_series` uses it only with `pv_forecast_formats`. `note_source` runs before the PV corrections
  learn, `since()` cuts their log rows at the last change of the sensors.

## Backups (`backup.py`, 0.137.0, under trial)
- `part_of(rel)` is the only list: everything in the data folder is taken except `SKIP_*`; `settings`, `history`, `log`, else `learned`. A new data
  file is in the backup by itself; `tests/test_backup.py` demands that one left out is in `SKIP_FILES`.
- `create` writes `.tmp`, reads it again with `check` (names, SHA-256) and renames it. The dashboard process calls it directly, the control loop in a
  thread (`maybe_start`).
- Restore: `request_restore` (dashboard) → `backup_restore.json` → `run_forever` ends when `ready()` → `main` calls `os.execv` → `at_start()` restores
  before `FloorTwin` exists. So no thread, cache or old state can write over the restored files.
- `web/backups.py` is the card; the web process reads the options again when the file changed (`LanguageMiddleware`).

## Heating limit, cooling start, demand (`hvacdemand.py`, 0.138.0, under trial)
- Called from `run_cycle` (`_hvac_demand`) beside the building load, before the early returns, so it runs in heating, cooling and off.
- State `hvac_demand` in `floortwin_state.json`: hourly means of a day (`past`), `unexplained_kw`, `demand`, `since`, `changes`, `written`.
- `next_means` uses `forecast.horizon_inputs` with a measurement without fire and absence; `forecast.weather_known` / `pv_known` say whether the forecast
  reaches far enough, because both fill the rest with the value now or no sun.
- `write` is the only part that touches the heat pump; it keeps the value found before (`before`) and sets it back.

## Cooling (`coolplan.py`, `cooldrive.py`, 0.139.0, under trial)
- `_cooling_plan` runs right after `_hvac_demand` in every cycle and climate mode: learns always, plans only with one of the options on. `_cooling_control`
  runs in cooling mode instead of the heating path, so storage plan and controller C never see it.
- The house model is linear: `courses` adds the cold to the passive forecast and simulates all starts at once with numpy.
- `coolplan.wanted` turns a status sensor's "off" or "heat" into cooling mode; a thermostat is never overruled.
- State `cooling` in `floortwin_state.json`: `plant`, `error` (`k`, `n`, `open`), `dew`, `room`, `run`, `drive`. Read it only through `coolplan.state`, which
  drops damaged pieces. A restored backup forgets `drive`, `run`, `room`, `dew` (`backup.MOMENT_COOLING`).
- `cooling_was_sent` makes the first heating cycle forget the cold setpoint, so that its steps are not limited from there.
