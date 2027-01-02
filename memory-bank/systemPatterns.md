# System patterns

## Sun geometry (0.104.0)
`solar.py` is the only place for sun position and irradiance on planes; "south" means towards the equator. It
depends on `location.latitude()` / `longitude()` only, never on measurements.
Sun and electricity are two things (0.106.0): the model reads `Measurement.sun_kw`, money reads `pv_kw`. New code that
needs sun heat must not read `pv_kw`, and nothing that counts kWh of electricity may read `sun_kw`.
Yearly course (0.105.0, under trial): `gpv(t) = gpv · season(t) / sun_ref`; the stored gpv always stands for the mean season
of the days it was learned on, so there is nothing to convert when the option or the PV size changes.

## Model (P3b, two nodes)
```
Cs·dTs/dt = P − kv·valve − (Ts − Tr)/R          (kv: return valves, 0.42.0)
Cr·dTr/dt = (Ts − Tr)/R − U·(Tr − Ta) + (gpv + dpv·pm)·PV_kW·(1 − bl·sun) + gfp·fire + q0 + q_dist
            pm = 1 after solar noon (11:30 UTC), dpv learned (0.43.0)
forecasts:  q_dist(k) = slow + (dist − slow − curve(now))·decay(k) + curve(k)   (daily gain curve, 0.43.0)
            with two_node_profile_observer: the filter knows curve(t), q_dist(k) = slow + (dist − slow)·decay(k) + curve(k)
P (planning) = η·ṁcp·max(0, outlet − Ts)   capped at p_max;  ṁcp = 13.2·4.186/60 kW/K
P (observer) = measured thermal power, DHW → 0, defrost negative (exact time-weighted mean)
steady state: power = U(target − Ta) − gains + sink; screed = target + (power − sink)·R; outlet = screed + power/(η·ṁcp)
              sink = kv·expected valve share (0.92.3: every forecast takes it from the screed)
```
Time constants are about 2.5 h (screed) and 45 h (house). A supply step of +2 K raises the room by
0.2 K only after about 8 h.

## Observer
A Kalman filter on [Tr, Ts, q_dist]. The room is measured. The return temperature + s0 measures
the screed while the floor is heated (supply − return ≥ 1 K). The disturbance adapts slowly
(σ 0.001 kW) and decays with τ = 3 h in forecasts, except its 12-h mean (`dist_slow`, 0.41.3),
which stays over the horizon. `disturbance_forecast` = `off` (0.97.0, not the default) leaves it out
of the storage plan and the heat forecast, never out of controller C and the comfort start. What the filter adds on average (the
missing heat) is learned by `missingheat.py`, logged only. A gap of more than 2 h restarts the observer. While a return valve
is open and 30 min after, the return is not used (0.42.0). During airing (room −0.25 K within an
hour, until back within 0.05 K, ≤ 3 h) the room is not used and the disturbance is frozen; a single
room jump ≥ 0.15 K is skipped once (0.43.0). With `two_node_airing_own_trend` (0.123.0, trial) the trend before is taken off. The fit uses `data.prepare` (room dropouts smoothed,
airing windows left out); the store is not changed.

- **Lasting values never learn from a missing input (0.108.2).** `Measurement.missing` ("pv", "heat") marks it, `observe`
  then freezes the disturbance as during airing (the interval counts whose *start* had no reading). Any new input that ends
  in the heat balance needs the same mark, also in `data.grid_from_events` (NaN, not 0) and in learners that read the log.
- **Another entity = another source.** Whoever keeps learned values stores the entity next to them and starts again on a
  change; the first run after an update only notes it. Exceptions by decision: compressor, defrost profile, statistics.
- A new observer state key belongs into `Observer.fresh()`, else it is lost at every restart (`fire_t` was).
- Parameter changes: signature (without `kv`, `dpv`, `uw`) for the reset, `_other_params_changed` for the replay;
  `params_log` holds the sets of the last 14 days (`REPLAY_H`).
- The plan's start screed may be below `x[1]` (0.110.0, `storage_defrost_due`): use `plan_args["screed"]` to repeat a plan, `x[1]` for the outlet.
- `x[2]` may be the deviation from the daily pattern (0.109.0, `Observer.profile`): a new reader that means all unknown heat
  adds `gains.value_at(profile, t)`; a reader of the log adds `state.profile_kw` when present.

- On a parameter change (signature of source + parameters stored in the state, including the
  first start after an import), the disturbance is reset to 0 with variance 0.3², keeping room and
  screed (`Observer.rebase`).

- Fireplace from its temperature (0.35.0): `Measurement.fireplace` is the heat share
  (T − t0)/(60 − t0) and `active_params` sets gfp = learned k, so `gains_kw` is unchanged;
  `forecast.FIRE_RUN` follows the fire, `horizon_inputs` uses `fireplace.forecast_share`; k / t0
  are fitted in `fireplace.learn` (nightly, before `fit_once`, which then keeps gfp fixed).
  The on/off logic below is the backup while the temperature is missing.
- Fireplace in forecasts / feed-forward (on/off backup): remaining burn time = `fireplace_duration_hours` −
  (now − `last_changed` of the fireplace entity), at least 0.5 h while on
  (`forecast.fireplace_times`).

## Controller C (app/floortwin/controller.py)
Its three settings come only from `ctune.gains()`, never from `config.CASCADE_*` directly: with `cascade_autotune` on these are the
values tuned by replay (`ctune.py` on `hpsim.py`), void as soon as one of the options changes.
With `cascade_cop` on its own result (`ctune.with_cop`) comes first. The smallest frequency comes only from `freqlimit.floor_hz`.
With `forecast_course` the demand comes from `foresight.apply`, everywhere at once: cycle, `demand_ahead`, forecasts; the tuning replays keep to the average.
The page *Entwicklung* sorts by `Feature.since` (`development.newest_first`), newest on top (owner, 2027-01-02); the order in `FEATURES` counts only within one version.
With `cascade_after_gains` controller C works with `goal` = target + `aim_k`; logs, cards and charts keep to the target (`C.error`). New uses of the target inside controller C need `goal`, too.
`pv_kw` and the PV forecast are electricity, `sun_kw` / `sun=True` the sun: with snow on the modules (`snowpv.py`) they differ.
Who heated is a property of the cycle (`C.source`: `storage` or `C`), never of today's `storage_mode`; learning and judging follow it.
"The compressor follows late" lives in `hpdelay.py` only (learned warm-up and run-on, decided pauses). `heat_kw[0]` = 0 can mean "start now,
heat later": ask `start_now`. A go without a charge is never "done" while the tank is cold (`dhw.retry`).
Degree-minute limits come only from `hpdrive.gm_limits` (sensor attribute, then option). Views ask `web/data.c_in_charge` who heats:
`heat`/`room` in the timeline are always what will happen, `base` is the comparison. The plan that still says what comes is `web/data.newest_plan`
(0.134.0): None once the heating curve heats, the heating is off or an hour has passed without a plan; `controls` is then None and `no_plan` says why.
- Feed-forward: the steady-state screed for the target, at the outdoor temperature and gains
  averaged over 2 × `cascade_slab_hours`.
- Screed target = steady + Kp·(error + I/Ti).
- Power = Cs·(target − Ts)/slab_hours + (Ts − Tr)/R.
- Power ≤ 0 → outlet = Ts − `off_margin_k` (the NIBE pauses via GM).
- Anti-windup: conditional integration; frozen at the outlet limits, at p_max, while the
  fireplace burns, during blocking, during grace, and outside `active_hours`.

## Cycle (app/floortwin/cycle.py)
1. Read states; the legacy lock comes first (0.56.0: before every path that publishes); then the
   climate mode (empty `heating_control_entity` = heating).
2. Update the observer (every cycle).
3. Route by state:
   - off → status 6;
   - cooling → planner log, status 9;
   - blocking → status 2.
4. Target = target entity. The price/PV offsets are only the storage planner's comfort band
   (0.13.0); they never shift the target, in any `storage_mode`. Since 0.45.1 a price band ≤ 0.05 K
   on both sides means "prices do not move the room": hours without PV follow controller C's heat.
5. Controller C, or the model heating curve when the observer is not ready, outside
   `active_hours`, or (0.92.3) the room has been missing for `fallback_room_missing_min`.
6. Safety chain: clamp → step limit → dead band → round → clamp again.
7. Publish, log, save.

The baseline for the step limit and grace is the setpoint currently in HA when FloorTwin sends,
and its own previous calculation in shadow.

## Faults (0.133.1)
- Nothing may keep the setpoint back or stop the cycle for good. `run_cycle` catches everything; a failed cycle publishes status 7 with
  `last_updated` of the last good cycle (`at=`), because the owner's automation judges the age of the setpoint by it. Never write a fresh
  `last_updated` without a computed setpoint.
- A stored state that makes three cycles fail is set aside (`.failed`), then the copy (`.bak`), then an empty one is tried.
- Options go through `config.LIMITS` / `PAIRS`, sensor values through `units.RANGES`: add a new option that is a divisor or a limit there, and a
  new temperature input in `RANGES`.
- What FloorTwin set in the heat pump it takes back when it stops controlling (`_free_frequency`), once, and never while the legacy add-on runs.
- Ages are compared as `0 <= now - t < limit`: a time stamp from the future counts as over. Learned per day or hour: drop what lies ahead.
- Long work (history, balancing, import) never runs in the cycle; what two processes write needs a lock (`balance_job.editing`).
- An on/off status can hang on "on" (0.133.2): whatever suspends the control needs a longest time (`blocking.max_on_h`), after which it counts as
  off, is reported and teaches nothing. The override goes into `states`, so every reader agrees.
- A value can be old without looking so (0.134.0): a room sensor that stands still is put to "unavailable" in `states` right after the health check, so
  everything below treats it as missing. Learning asks `standstill.without` / `without_rooms`; the stored grids keep what Home Assistant said.
- Read a log or any file of lines with `errors="replace"`, and never all rows of the cycle log at once (40 MB of JSON are 400 MB of objects): stream
  them, or give `planeval.read_rows(keys=)`.

## Shadow without the legacy add-on (0.57.0)
- The "actual" outlet (`row["A"]`) comes from `hp_supply_setpoint_entity`, the legacy outlet only
  while the legacy add-on runs, or the measured supply while heating. Nothing in shadow needs the
  legacy add-on; the legacy lock and the shared sensors stay for switching.

## Outputs (0.56.0)
- REST `POST /api/states` like the legacy add-on; every write goes through `outputs.Publisher`.
- Own sensors: full metadata in `OWN` (name, icon, unique_id, unit, device_class, valid
  state_class); configurable ids resolve through `outputs.own_meta`. Checked by
  `tests/test_outputs_meta.py`.
- Entity option defaults are empty (fresh install); only `target_outlet_temp_entity` keeps the
  legacy id.

## Load forecast (EOS Connect)
- Output contract = the legacy `sensor.ml_heating_wp_load_forecast`: state = current-hour kWh;
  `attributes.forecast` = hourly `{start (Europe/Berlin ISO), value (kWh el)}` starting with the
  current hour.
- Heat comes from a 48-h closed-loop simulation (model + controller C, integral frozen).
  Electricity = heat ÷ learned COP(Ta) + DHW + standby profiles.
- The learning is fed from the same interval-history request as the observer.
- Always `sensor.floortwin_wp_load_forecast` (shadow and active); the legacy sensor is never
  written (owner's decision, 2026-12-01).

## Hot water kinds (0.61.0)
- `dhw.demand` kinds: mandatory (first of the day) → manual (dashboard, pending in today's window)
  → extra (top threshold, daily maximum) → none. Manual is fulfilled by any counted charge.

## Screed storage (shadow, `storage.py`)
- Hourly LP; heat is split into grid and PV parts.
- Band from the offsets: the grid-only part ≤ +cheap, all heat ≤ +PV, room ≥ −expensive.
- Convex COP segments; terminal stored heat ≥ baseline.
- Baseline = controller C as hourly blocks.
- Objective (0.82.0): goals by default – solved in stages (cost C*, then fewest starts, then most
  run hours, each within C* + `storage_cost_tolerance_pct` and never above controller C; the hot-water start of
  the first stage is kept, 0.140.1);
  `storage_objective: weights` keeps the € weights. Soft-start rows are a separate block that may
  be dropped when infeasible; the cycle caps the heat sent by the same ramp.
- Comfort start (0.83.0, `comfortguard.py`): in `_storage_plan` before the solve. Room without heat
  over the start delay (minutes to start at `clamp_max_abs` + 10, 30–90 min) below the edge
  (target − max(expensive, 0.1)) → `start_hold` (plan row On_0 ≥ 1) and the drive's `push_to`
  = clamp max until the compressor runs. `hold_start` keeps an announced start (below the edge, or
  GM half way; `plan_prev` stores `announced_at` and `gm_at_announce`). Active storage only.
  Under trial (0.113.0, `comfort_start_after_fall`): measured room − fall × delay − learned after-fall below the edge.
- Shadow only (no effect on control).
- Known heat besides the model's sun and fire: daily pattern (`gains`), walls' delay, wind, presence (0.114.0, `presence.py`,
  under trial). Each one enters the observer AND `forecast.horizon_inputs`; a replay takes it from the logged `meas`.

## Nightly fit
- Least squares on multi-step room predictions (planning model, 12-h power-driven warm-up) for
  cr, cs, r, u, gpv, bl, q0, eta (+ gfp on fireplace windows).
- s0 is estimated afterwards by observer replay (mean disturbance 0) and is exempt from the step
  limit.
- Acceptance:
  - the first set from the options: validation MAE after 4 h ≤ 102 %;
  - later sets: ≥ 0.5 % better;
  - plus bounds, curve ≤ 1 K (0.98.0: larger steps are shortened, not rejected), time constants, step ≤ 15 %, validation disturbance within ±0.5 kW.
- Status: `accepted` | `s0_updated` (dynamics kept, s0 corrected) | `rejected` | `error`.
- 0.60.0: the fit's airing filter is `two_node_fit_airing_drop_k` (fall within one hour,
  `fit.prepare_fit_grid`), independent of the observer's airing detection; `val_mae_all_*` is
  information only (acceptance stays on the filtered windows).
- 0.59.0: weak parameters (standard error > |value| and change < 2 standard errors) are fixed at the
  prior and the rest refitted (`weak_kept`).
- Live prediction (0.59.0): first hour on the outlet model, then the plan's hourly heat
  (`power=`), only while FloorTwin sends; executed plans count with `PLAN_FOLLOW_SHARE` 0.5.

## Background history jobs (0.24.0/0.25.0)
- Long HA-history reads run in daemon threads started from the cycle, retried hourly on errors;
  results the control state needs go through a file the loop merges (single writer of the state).

## Compressor power profile (0.24.0, `hpprofile.py`)
- Describes the compressor, not its control: heat = f(frequency, source temperature), kind
  (fixed speed / stepped / modulating), min/max continuous heat per temperature bin.
- Learned from the HA history (like the fit), steady heating minutes only; persisted bins with a
  45-day half-life in `two_node_data/hp_profile.json`. Since 0.26.0 it sets the storage plan's
  per-hour min/max heat (and the drive's start deadline); `hp_min_heat_kw` is the fallback.

## Dashboard follows the executed controller (0.29.0)
- While `C.source == "storage"`, the status tiles show the plan (`plan_room_end_of_hour`,
  `plan_screed_end_of_hour`), not the HA setpoint or C's `slab_target` (kept as `slab_target_c`).
- Plan series named `*_end_of_hour` are drawn at the hour end with the measured start in front;
  hour values (heat, price, supply) at the middle of the hour.
- Plan stability (0.30.0): the previous plan lives in the state (`plan_prev`: t, heat_kw,
  start_announced); `run_since` / `run_seen_off` track the compressor run for `run_hours_left`.
- Hot water (0.33.0): state `dhw` in `floortwin_state.json` (`run`, `go`, `days`, `charges`);
  `cycle._dhw_prepare` before the storage plan, `_dhw_decide` after it (go published every cycle,
  before any early return); `dhw_prep` feeds the MILP, `dhw_el` the load forecast, `dhw_choice`
  the C pre-charge. The go is only issued with `mode: active` and the legacy add-on stopped.
- DHW 0.34.0: `st["dhw"]` also holds `drop` (24-value K/h profiles `load` / `top`), `last_temps`,
  `calib` (`at`, `charges`, `samples`, `last_error`). `dhw_calib` follows the copmap_job pattern:
  background thread writes `dhw_calibration.json`, the cycle takes it over with `merge` (never the
  thread writing the state). MILP: binaries Z plus continuous U (start from standstill).
- Plan output `gross_max_heat_kw_h` (0.32.1): compressor maximum before defrosts, drawn next to
  `max_heat_kw_h` (net, the planner's limit).
- Prices beyond Tibber (0.31.0): `pricefill.plan_prices` fills `None` hours (forecast with the
  learned line → Tibber 24 h earlier → mean in `storage.plan`); fit pairs live in the state
  (`price_fit_pairs`); `prices_known_hours` counts Tibber hours only, `price_source` per hour.
- All dashboard charts go through `dashboard/charts.show` (no zoom/pan, legend below, HH:MM axis).
- 0.48.0: every chart over past log data takes its range from `dashboard/timerange.pick(key,
  default)` (presets or a date / range); readers take `since` and `until`.
- `export.py` is read-only and builds the analysis ZIP on demand (button), never on render.

## Defrost profile (0.28.0, `dfprofile.py`)
- Whole defrost cycles (defrost end to defrost end, running throughout) give the net heat and net
  COP per frequency × outdoor temperature × humidity class. The plan works in net heat (what the
  floor gets, as the observer measures it); outlet and drive work in gross heat (what the
  compressor gives while running) – `gross_for_net` converts the executed hour.
- Brand-neutral: evaporator/countdown sensors are optional and only learned statistically.

## Outdoor forecast bias (0.27.0, `forecast.py`)
- One place (`outdoor_hourly`) for C, the plan and the load forecast: lasting EWMA + fading part.
- `outdoor_now` (sensor missing) is the forecast for now + `bias_k(0)`; `update_bias` never gets such a value (0.108.2).

## Heating can only heat
The power of controller C is clipped to 0…p_max. The planning model uses max(0, outlet − Ts),
and the load-forecast heat is ≥ 0. The integral is frozen while "no heat needed" and the room is
above the target. A steady screed below the room only means "gains exceed losses".

## Cooling (0.139.0, under trial)
Demand (`hvacdemand`) → planner (`coolplan.choose`, forecast + learned error) → control (`cooldrive`, setpoint for the degree minutes). One path for every
`storage_mode`; cold is negative. Details: `docs/ARCHITECTURE.md`.

## Invariants
- Never send while the legacy add-on wrote `sensor.ml_heating_state` within `legacy_lock_minutes`
  (detected by a missing `producer: floortwin` attribute).
- The shared sensors keep the legacy contract (`tests/fixtures/legacy_sensor_contract.json`).
  `sensor.ml_heating_state` gets legacy codes only (0,1,2,3,4,6,7); the FloorTwin code goes in
  the `floortwin_code` attribute.
- Outlet bounds win over every other step.
- Prediction accuracy is tracked for the outlet that really reached the heat pump.
- Every option exists in `config.py` DEFAULTS, in `floortwin/config.yaml` (options + schema) and
  in both translations (enforced by tests).
- Blocking (DHW/defrost) is not "send nothing" any more (0.19.1): FloorTwin sends its intent so the
  NIBE's degree minutes do not drift; the legacy lock still forbids sending.
- 0.37.0: during DHW the blocking demand is the heat planned after the expected end of the charge
  (`_heat_after_dhw`), not hour 0; with GM known the phase is `gm_steer` (P-steering of the GM to
  `gm_target`, no step limit, held during a defrost). `state["blocking_phase"]` remembers the phase.
- DHW 0.37.0: candidates carry `variant` (`warm` / `cold` / none), `charge_h`, `heat_occ`,
  `preheat_h`, `kept`; prep may carry `fixed_heat_occ`, `preheating`, `remaining_h`;
  `st["dhw"]` holds `choice` (`start`, `at`) and `cpr_last_on`; charges hold `cold`, `preheat_h`,
  `off_h`. `cycle.plan_args` / `plan_p` keep the inputs of the cycle's plan for a re-solve.

## Hydraulic balancing (0.20.0, `balance.py` / `balance_job.py`)
- Store `balance.json`: `setup` (rooms with role, circuits, distributors, pump, night window),
  `revisions` (flows + fully_open per valve state, `since`, `settle_until`, prediction of the
  recommendation it followed), `nights` (one record per date with its revision), `summary`,
  `recommendation`. Not in the add-on options (the options invariant is untouched).
- Daily from the cycle, in a thread since 0.133.1 (15 min after the night end, or `balance_run_now` from the dashboard);
  nights of the last 7 days, only those of a settled revision. The window comes only from `Setup.night` (may cross midnight).
- Heat per circuit c_p·q·(VL − RL); room value = last hour of the window; course relative to the
  regulated mean; weights 1 / 0.5 / 0.25 by drift.
- 0.128.0 `balance_compare`: a before/after comparison must compare nights of the same controller (`run.mode`), at equal weather, against
  an expectation frozen before the first night after the change (`revision.expected`). Effects are relative to the regulated rooms' mean.
- Optimiser balances the bias to the room mean with the regulated mean held (supply solved);
  per circuit water side and floor side in series; coupling g·A to the room mean (3 W/m²K);
  low priority = only "up to +0.5 K warmer"; fully open = cap; total ≤ today's (dropped in 0.49.0); half step, 0.05.
- GP1 (VVM 500) is on the flat part of its curve: the distributor is a constant-Δp source.
- 0.53.0: a quantity the room temperature cannot identify (kv) is measured directly from the heat
  balance and used as prior and start of the fit; it may be taken alone when the forecast stays as good.
- 0.52.0: imported history (data import, heating-circuit import) is always served through
  `get_history_bulk` overlays, so every evaluation reads it like HA history.
- 0.51.0: goal `equal` is two-stage (min spread, then least throttling within RMS + 0.005 K): the
  balance only fixes flow ratios, the level is chosen as open as possible.
- 0.50.0: the optimiser's variables are valve settings (meter readings at today's total); the room
  model sees the actual flows after the learned pressure coupling.
- 0.49.0: throttling has a price (goal λ, default "möglichst offen"); no total cap; locked nights
  live in `excluded_nights`, never in the night records.

## History overlay (0.40.0, `history_overlay.py`)
- `ha.create_ha_client()` always wraps the client in `HistoryOverlay`; without an applied import
  (`import/manifest.json`) it passes through. Inside an imported sensor's coverage the history
  comes from the import, outside from HA; the sensor is resolved through the current config.
- (0.106.1) The coverage ends at the first value Home Assistant has itself (`manifest["ha"]`, searched once by
  `import_ha.update`): Home Assistant always wins, the import fades out as the recorder's history grows.
- (0.107.0) A one-time migration that depends on an answer from outside needs a retry: the nightly run searches the
  hand-over as long as the manifest has none (`import_ha.known`).
- (0.107.0) Learning and live use must read the same input: the raw store holds the fireplace as on/off, every learner
  that models fire heat takes `fireplace.apply(store)` (house fit `window_grid`, rooms `_with_fire_share`).
- (0.108.0) What uses the import is decided per calculation, not per sensor: every reader of the history runs inside
  `history_overlay.area(...)`; a new reader must name its area. Choice in the mapping, applied state in the manifest, and
  the control loop makes both equal (`import_job.areas_open`), so switching the option off needs no extra code.
- (0.108.0) Learned stores that merge old and new entries need a way to forget the import (`forget_import`).
- Applying or removing an import goes through a flag and a background thread (`import_job`), like
  the other history jobs; the fit rebuild reuses the 0.39.0 sensor-change path
  (`rebuild_requested`). Profiles accept `since` / `reset`; old data are learned first and scaled
  once to `IMPORT_OLD_WEIGHT`.
- (0.41.0) The overlay serves days by class through a thread-local `day_classes` context
  (default heating only); a consumer that needs other days (DHW calibration: all; cooling later:
  cooling) wraps its call. With an import the fit store spans the whole import; the fit window is
  the owner's choice after `compare_windows` (never switched automatically).

## Compressor frequency limit (0.44.0, `freqlimit.py`)
- The cap is an own sensor (`hp_freq_limit_entity`) like the DHW go: published in every mode, but
  only a real cap while FloorTwin sends (active, no legacy lock); otherwise `hp_freq_limit_max_hz`
  with `would_hz` as attribute. Released during DHW, without demand and on errors; held during a
  defrost.
- While a cap is used the drive's delivered-heat feedback is off and the setpoint only steers the
  GM (`hpdrive.gm_steer`); the start / stop / off logic is unchanged.
- 0.61.2: when the compressor lags the cap (`freqlimit.lagging`), the GM target goes past the
  highest-stage depth and the push has no hold band above it; the aux margin (20 GM) still bounds it.
- 0.62.0: learned bins are read out smoothly (interpolation between bins and classes); the chart
  shows the planner's own COP, never a separately smoothed one.
- The plan's smallest continuous heat follows the lowest reachable frequency while enabled.
- 0.45.0: the optional control entity (`hp_freq_limit_control_entity`) is a real actuator, so it
  follows the "never send while the legacy add-on is active" invariant like the outlet setpoint:
  written only with `pub.active`, only on change.
- 0.48.0: between `hp_freq_limit_low_min_hz` and the lowest cap no cap acts – mode `low` only
  shapes the GM (gm_start − tolerance) and the NIBE picks the frequency; only that range is GM-led,
  everything at ≥ 25 Hz stays cap mode. The minute loop may leave `low` (heat short at 25 Hz) but
  never enter it; entering is the cycle's decision.
- 0.47.0: the minute loop acts only on the last cycle's decision (limiting + sending, no blocking);
  the cycle stays the only place that plans and decides the mode.
- 0.46.0: the profile stays the mean over all icing states (plan); only the live cap is scaled by
  the icing factor. Learned floor and frequencies are whole Hz.
- 0.45.1: the learning keeps why it waits (`st["learn"]["blocked"]`); `learn_status` is read-only
  and feeds the status line / attribute `learn`.

## Language (0.78.0, `i18n.py`)
- German source texts are the keys: `t("…")` / `N_("…")` in Python, `tr("…", [args])` / `N_("…")`
  in `app.js`, English in `app/floortwin/locale/en.json`. `de*` → German, else English.
- Request language: context variable `i18n.LANG` from `X-FloorTwin-Lang` (the dashboard's `fetch`
  wrapper sends the HA profile language), else `?lang=`, else the HA system language. Sensor texts
  and background jobs use the system language; background threads copy the request context.
- Every view cache has the language in its key. Data keys (CSV columns, roles, wizard choices)
  stay German; only labels are translated. `tests/test_i18n.py` keeps `en.json` complete.

## Units and location (0.79.0, `units.py`, `location.py`)
- Input sensors are converted to W, °C and l/min at the HA client (`get_state`, history via
  `unit_of`); FloorTwin's own published sensors are never converted.
- Time zone, longitude and currency come from HA's `/api/config` (with the language); the process
  `TZ` is set, so `astimezone()` means HA local time; `location.tz()` for explicit zones;
  solar noon = 12 − longitude/15 UTC; € in texts becomes the HA currency symbol.

## PV forecast shift (0.80.0, `pvshift.py`)
- Learned once a day from the cycle log; applied in `forecast._pv_series`; the log records the
  applied shift and learning takes it out again (no feedback loop).

## Learned courses per hour of day (0.95.0, `sunprofile.py`, `household.py`)
- Forecast inputs that follow a daily routine are learned per local hour of day
  (`location.tz()`), with the value of now holding for the first hour where it is measured.
- Sun protection: nightly from the fit store (`sun_profile.json`); household: every cycle into the
  state file (`household_profile`). An hour without enough data keeps the old input (state of now,
  fixed household offset).
- The PV surplus of the plan is PV − household(hour), then the home battery fills first.

## Fit acceptance (0.79.0)
- Training windows end one horizon before the held-out days; a new set needs the paired 4-h gain
  ≥ `GAIN_Z` × its block standard error; standard errors are cluster-robust over 8-h blocks.

## Features under trial (0.98.0)
New feature = option off by default + entry in `development.FEATURES` (page "Entwicklung"); switched
off, nothing changes. After the owner's release: remove the entry, give it an expert group, add it to
`tests/fixtures/released_options.json`. Places: everyday views on the main pages, sensors and house
data in the settings, options in their expert group, analysis under "Diagnose". Bug fixes, safety and
docs go straight to their place. A number that belongs to a feature under trial goes into its `values` (0.129.0), not into an entry
of its own; its default must change nothing.

Learned sets (0.99.0): `fit.balance_active()` is the only place that decides between
`params_auto.json` and `params_balance.json`; `fit.weather_active()` (0.111.0) puts `params_weather.json` on top, and
`fit.set_name()` names the set in charge. Read the set in charge through `load_auto_params` /
`auto_info`; use `load_set(file)` only inside the fits. Anything learned relative to a set needs its
own value per set.

## Options and pages (0.81.0)
- `config.BASIC` is the HA options block; the schema covers all of `DEFAULTS`, non-basic types end
  in `?` (tests/test_addon_config.py). `web/settings.expert_view/save/cleanup` edit the rest via
  `supervisor.save_options` / `replace_options`; labels from `addon_translations` in the image.
- 0.113.1: an expert option stands in the group of what it acts on (`EXPERT_AREAS`), not of the module that reads it.
  Page "Einstellungen": settings first, one-time work (setup, start values, import) folded below; setup leads while unfinished.
- Pages in app.js: `PAGES` with `diag` (Diagnose menu) and `feature` (from `/api/meta` features);
  `combo()` renders several old pages into one; `ROUTES` maps old hashes.
- `price.parse_price_sensor` normalises sensor attributes to `{start_time, price}` for
  `_parse_price_entries`; `price.price_source()` names the source.

## Room models (0.84.0, `rooms.py`)
- The house model stays on the reference sensor; each room only models d = T_room − T_ref
  (first order, inputs fire, PV kW, heat kW, outdoor − reference). Nightly in `fit.run`, live in
  `cycle._room_control` before the storage plan.
- target_ref(t) = target − Σ w·(d̂ − offset)/Σ w, clipped; `active` feeds it to C (`target_eff`),
  the comfort start and `storage.plan(target_shift)` (band and comfort term per step; baseline and
  curve keep the plain target). `shadow` only shows and publishes.
- Weights in `rooms_weights.json` (default by role), page `raeume` under Diagnose.
- Room inputs X: columns fire, pv, heat, dout plus an optional 5th `am` (local morning); a
  model with `pv_am` uses it, callers with 4 columns still work (0.86.0). The forecast guard limits
  the change from the start value, never the absolute deviation.

## Web dashboard (0.63.0)
- The web layer only reads (the cycle log via `web/data.py`). Anything that changes state must go
  through a flag, the options or a background job, behind `server.require_ingress`.
- The direct port (8099, off by default since 0.101.0) never counts as ingress: `is_ingress` checks the gateway address and the
  ingress port.
- Every URL in the front end is relative (`./api/...`, `./static/...`), so the page works under the
  Home Assistant ingress path.
- 0.120.0: views show the values of now: take the row from `web/live.py` (`row()`, `current_live()`), not `data.last_cycle()`;
  only what depends on the control's decision reads the log. What only a cycle works out keeps the cycle's time.
- Readers: `web/data.py` (overview, plan, loop) and `web/hp.py` (Verlauf, Wärmepumpe, 0.64.0). Each
  returns `available: false` (or `configured` / `enabled: false`) instead of raising.
- Readers also in `web/hotwater.py` and `web/circuits.py` (0.65.0).
- Write actions (0.65.0): `POST /api/action/<name>` behind `require_ingress`, JSON only, and the
  action only drops a flag file the control loop picks up. New buttons follow this pattern.
- `web/model.py` (0.66.0): fit, window comparison, evaluation. pandas tables go out as
  `{columns, rows}`; heavy readers (the whole-log evaluation) are cached per argument for 5 min.
  Anything that hands out the options (the export ZIP) is a GET behind `require_ingress`.
- Forms (0.67.0): actions carry a JSON body (validated server-side, `{ok, message}` on bad input);
  uploads are raw octet-stream bodies behind `require_ingress`; page texts and table logic live
  in plain modules (`balance_csv.py`, `import_texts.py`).
- Heavy calculations (0.68.0): a request-sized one (the plan simulation) is an ingress-only POST;
  a long one (the replay) runs in a daemon thread of the web process with a polled state, one at a
  time. Plan series go out column-wise so the page can overlay a simulation.
- Status texts (0.69.0) live in `status_texts.py`, storage texts in `storage_texts.py`, the
  frequency-limit paragraphs (0.71.0) in `freqlimit_texts.py`; `md()` in the front end renders their `**bold**` and `` `code` ``.
- Background jobs (0.70.0): on-demand history reads run through `web/jobs.py` (one daemon thread per
  job name, `(ok, message[, payload])`, polled via `/api/jobs`); a button with `data-job` starts
  polling and shows the state in `[data-jobout]`.
- 0.71.0: the web dashboard is the only dashboard; there is no `/legacy` proxy and no Streamlit.
- 0.94.0: the setup check (`web/setup.py`) is the one place that calls Home Assistant from the web
  process for states (Supervisor token, 30 s cache, falls back to `health.json`). Lists that show
  every entity of the house (the sensor picker) are ingress only; the option write goes through
  `supervisor.save_options` like the expert settings.
- 0.102.0: `web/sensors.py` is the one catalogue of input entities. A new `*_entity` option needs an entry
  there (or in `OUTPUTS`) and a place in `settings.EXPERT_GROUPS`; tests fail otherwise.

## Sensor health (0.89.0)
`health.update` runs in every successful cycle on the states already read; `health.ha_unreachable`
in the network branch. Inputs come from the options and the circuit setup, own outputs are
excluded. Events reach the notification sensor (MQTT or REST like every own sensor) and the
optional notify service. `FloorTwin.needs_rerun` lets the main loop re-run a cycle when a written
entity is gone or 60 s after a network failure.

## Statistics variants (0.90.0)
Actual, controller C without storage and the strict heating curve share one price rule
(`hour_price`, PV at feed-in) and one electricity model (`stats.ElModel` × `day_factors`). The
curve heat is `storage.curve_heat` in the plan and in the statistics, with the heat of open return valves (0.132.1). Each saving compares with the
actual cost of the same hours.
The saving against C is split per day into timing and quantity (`stats.split_day`); they add up
exactly. Since 0.91.0 the replayed C sees the outdoor forecast error of its hour, so it knows the
weather no better than the live controller.

## Chart legends (0.95.4)
- Every chart is created with `chart(el)`; its `setOption` passes through `legendIcons`, which
  fills `legend.data` with an icon per series pattern unless the chart sets `legend.data` itself.

## Switching to active (0.103.0)
`guide.requirements` is the one gate the dashboard has to `mode: active`; a new precondition belongs there. The
example automations stand in three places (`DOCS.md`, `DOCS.de.md`, `web/guide_yaml.py` with its English
text in `locale/en.json`); the tests compare them.

## Heating window (0.115.0, under trial)
`heatwindow` owns the account from defrost to defrost and what is learned from it. While it is in charge, trim, icing and hold of
the limit are off: only one part may correct the heat. New influences on the frequency go into `heatwindow.plan`, not beside it.
What goes on to the next window is decided in `_carry` and `_parked` only (0.143.0: whole with `carry_all`).
The trend of the length (0.144.0) is applied in `plan` only; `expect` stays the plain learned value, or the trend would learn from itself.

## Profile correction (0.118.0)
`freqlimit.learn_offset` is the only place that learns the correction of the compressor profile, `offset_kw` / `offsets_kw` the only
place that reads it. A learned value that is relative to another learned thing keeps the absolute measurement, so it can be converted.
Charts: green and orange only for good and not good; a signed value gets a neutral colour.
