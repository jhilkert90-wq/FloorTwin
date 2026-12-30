# Roadmap

## Summary
- **ML Heating Underfloor** (legacy, 0.3.x, repository `jhilkert90-wq/ml_heating_underfloor`)
  stays as it is: frozen, fixes only. It keeps controlling heating and cooling with its trajectory
  model.
- **FloorTwin** (from 0.4.0, this repository) is a separate add-on. It controls heating with the
  two-node model and controller C (screed cascade). Only what is needed for that was taken over;
  the trajectory search, the bias learner, the ML models and the calibration were left out.
- **Switching in both directions:** stop one add-on and start the other. The shared output
  sensors have the same entity ids and meaning in both add-ons.
- **Cooling:** prepared in 0.4.x (the planner computes and logs, no control). The legacy add-on
  cools in summer. FloorTwin cooling follows once winter operation is mature and has been checked
  against summer data.

## Decisions
| Topic | Decision |
|---|---|
| Name / slug | FloorTwin / `floortwin`; add-on folder `floortwin/`, Python package `app/floortwin/` |
| Repository | own repository since 2026-12-01; no dependency on the legacy repository. The taken-over modules started as copies |
| Controller | C: room error → screed target → outlet, with feed-forward from the model and the forecasts |
| Legacy | stays installed, frozen on 0.3.x, fixes only |
| Price / PV | three target offsets (cheap +, expensive −, PV +); the legacy percentile and cost modes are replaced (0.7.0) |
| "Heat pump off" | handled by the NIBE via degree minutes: FloorTwin sends an outlet below the current one; the lower, the faster the pause |
| Cooling | prepared (shadow log); active in a later release |
| Versioning | Semantic Versioning, Keep a Changelog, see `docs/RELEASING.md` |

## Phases
### Winter operation with controller C (0.4, released)
Released as 0.4.0. Rollout:
1. Install FloorTwin and run `mode: shadow` next to the legacy add-on for 1–2 weeks. Compare the C
   outlet with the legacy outlet, and check the prediction accuracy (dashboard).
2. `mode: active` during the day first (`active_hours: "08:00-20:00"`), with the legacy add-on
   stopped.
3. Around the clock. Success criteria:
   - room temperature ≥ 90 % of the time within target ± 0.2 K;
   - at night never more than 0.3 K below the target;
   - outlet changes ≤ 1 K/h outside setpoint steps;
   - no more heat-pump starts and no more energy per degree day than the legacy add-on.
4. Tune Kp, Ti and the screed time from the active data (replay in the simulator).

### Heat pump load forecast for EOS Connect (0.5, released)
- Same output as the legacy `sensor.ml_heating_wp_load_forecast`: `attributes.forecast` =
  48 hourly `{start, value}` rows of electrical kWh.
- Heat from the two-node model with controller C in closed loop, electricity via a learned COP
  line, plus the learned DHW and standby profiles.
- The legacy COP bins and daily energy are imported once.

### Next – the screed as a storage
Detailed plan: [`plans/SCREED_STORAGE.md`](SCREED_STORAGE.md).
- An hourly LP planner over 12–24 h (prices, PV surplus, COP, two-node model) produces a
  screed-target schedule that controller C executes.
- It charges the screed in PV and cheap hours and coasts through expensive ones, within a comfort
  band.
- The flat price/PV offsets stay as the fallback.
- The phases go from planner core to shadow (with expected savings), offline evaluation, load
  forecast from the plan, active, and finally COP vs supply temperature.
- Status: shadow since 0.8.0; `storage_mode: active` with the load forecast from the plan since
  0.10.0. Open: offline replay on real prices, COP vs supply.

### Next – room-by-room hydraulic balancing assistant
Detailed plan: [`plans/HYDRAULIC_BALANCING.md`](HYDRAULIC_BALANCING.md).
- A dashboard page "Heizkreise" with the circuit/room list, nightly analysis from the return and
  supply sensors at the distributors, and damped flow recommendations per circuit (manual valves).
- It takes the new flows over after each change and keeps analysing until the rooms are balanced;
  fully open circuits and the constant pump speed are constraints, a higher speed the last resort.
- Status: page, daily job and recommendation released in 0.20.0; open: learning the room coupling
  from the first valve change.

### Later – cooling with controller C
Prerequisites:
- summer data (export to follow);
- an offline replay against the legacy early detection;
- a fit of the cooling parameters (minimum compressor power, spread, shutdown limit).

Steps:
1. **Feasibility:** at minimum power the compressor can only run while
   screed − ΔT_min ≥ shutdown limit (17/18 °C) + margin. The observer provides the screed
   temperature and replaces the legacy RECOVERY gate.
2. **Cooling planner:** passive forecast (heat pump off) over 12–24 h. If the peak exceeds the
   target, plans of the form "on from X to Y at minimum power" are simulated. The latest or
   cheapest plan that keeps the peak ≤ target + band wins, with PV hours preferred. There is no
   fixed lead time and no PV cap.
3. **Execution:**
   - on: outlet = max(limit + margin, screed − ΔT_min);
   - off: send the return temperature;
   - minimum run and pause times;
   - optionally a dew-point-dependent lower limit.
4. Then FloorTwin runs all year; the legacy add-on remains only as a way back.

## Open items besides cooling (checked 2026-12-02)
1. ~~Storage phase 6 – COP vs supply and the load forecast from the plan's electricity~~ (done,
   0.22.0).
2. ~~Plan vs reality on the storage page~~ (done, 0.23.0).
3. ~~Storage phase 3 – multi-day evaluation (model replay with recorded prices, PV, outdoor)~~
   (done, 0.23.0; assumes the planned heat arrives – see the NIBE emulator below).
4. Tune controller C automatically like the fit – built in 0.124.0, under trial (`cascade_autotune`), see
   [`plans/CONTROLLER_AUTOTUNE.md`](CONTROLLER_AUTOTUNE.md).
6. ~~Compressor power profile from frequency × source temperature (generic, any heat pump)~~
   (done, 0.24.0; planner min/max heat per hour from it: done, 0.26.0). Deferred (owner
   2026-12-02, keep in the roadmap): the generic heat pump interface (`gm_integral` with the NIBE
   DM_add stage hysteresis, later `hysteresis`, `modulating`) and the emulator for the replay and
   the autotune (item 4). A minimal emulator exists as a test helper (`tests/test_hpdrive.py::Nibe`).
7. GM-neutral setpoint during a defrost: holding the setpoint costs ~50 GM per defrost and leaves a
   high stage behind (0.26.1/0.26.2 work it off quickly afterwards) – check the next nights first.
8. ~~Defrost losses in the plan~~ (done, 0.28.0: defrost profile, net heat limits, gross drive).
   Background: on the night of 2026-12-02/03 (−2 °C) the NIBE defrosted every
   35–40 min at stage 3; 39 % of the time was defrost/recovery, net heat 3.4 kW instead of the
   planned 6.3 kW, COP 2.3 instead of ~4. The planner books neither: the screed did not charge as
   planned and the stops moved away. Idea: learn the defrost share per frequency × outdoor
   temperature in the compressor profile and plan with the net heat and COP (high stages in frost
   weather get more expensive). Offline analysis of the history 2026-11-14…12-03 (173 defrosts):
   see `memory-bank/learnings.md`. Inputs for the add-on: frequency, BT16, time to defrost,
   defrost status, outdoor, thermal/electric power, DHW; humidity from the weather entity
   (forecast and current attribute). Open: COP per hour still from the learned COP line (already
   net of the average defrost); a per-frequency net COP in the cost could follow.
5. Hydraulic balancing phase 4 (coupling, adaptive damping) – owned by the hydraulic-balancing
   work (separate session).
9. ~~Plan stability~~ (done, 0.30.0: filtered room, plan-change cost, young runs keep running;
   owner: withdrawing a not-yet-started start is fine, so no start commitment and no 30-min hold).
   Background (owner 2026-12-03): the re-planned schedule jumps from cycle to cycle.
   Owner's export 2026-12-02 10:03 – 12-03 09:58 local: 153 executed plans, the heat of the next
   6 h changes by a median 1.8 kWh (P90 4.9 kWh) between two cycles; two announced starts were
   withdrawn (18:47, 09:33 – outlet 32 °C for 30 min, compressor never started). Causes:
   (a) the objective is nearly flat (PV-funded hours cost ~0, start cost 0.15 €, smoothing
   0.002 €/kW), so many schedules are within cents of each other; (b) the plan starts from the raw
   room sensor (0.01 K steps, jumps of up to 0.06 K); re-solving the 09:57 inputs with room ±0.03 K
   moves the first hours between 0, 1.6 and 2.9 kW; (c) nothing ties a plan to the previous one, and
   a commanded start that has not happened yet (GM building up) still counts as "off", so it can be
   postponed at no cost; (d) re-planning every 5 min doubles the chances to flip.
   Fix plan: (1) plan from the observer's filtered room (`x[0]`) instead of the raw sensor;
   (2) move suppression: cost per kW of deviation from the previous plan (shifted to the current
   time), strongest in the next hours, so a new schedule must be clearly better; (3) start
   commitment: once a start has been commanded, treat it as running (no new start cost, minimum run
   applies) until the compressor runs or ~45 min have passed; withdraw only if the room would leave
   the band; (4) on/off of the current hour changes at most every 30 min unless the band is at risk;
   (5) metrics in the log and on the storage page (plan change kWh, withdrawn starts), checked by a
   closed-loop test with noisy room and PV.

10. ~~Prices beyond Tibber~~ (done, 0.31.0). Owner 2026-12-03: at noon Tibber reaches only to
    24:00, so the night was planned at the day's mean. Now the Energy Price Forecast EU forecast
    (learned line to Tibber, like EOS Connect's adaptive fallback), else yesterday's profile;
    Tibber retried every 5 min after 13:00. Next: record the forecast error vs Tibber per hour
    (the pairs hold it for published hours; the forecast hours would need a snapshot at noon).

11. ~~Hot water in the plan~~ (done, 0.33.0). Owner 2026-12-03: the EOS Connect DHW request
    (template with a fixed COP 3.5 and deadline 18:00) sometimes left the charge unplanned because
    it was expensive, and the floor plan did not know the heat pump was busy. Now: mandatory charge
    in one window, learned duration / COP / volume, go output with a configurable format, held
    45 min, charges outside the plan re-planned within 15 s. 0.34.0: the compressor start of a
    charge from standstill is part of the plan, the tank's cooling per hour is learned and predicts
    the extra charge, one button (and nightly 03:40) calibrates everything from 30 days of history;
    planned charges only inside the window, manual ones counted at any time. Next: check the
    predicted vs the real crossing of the threshold over a few weeks.

12. ~~Fireplace from its temperature~~ (done, 0.35.0). Owner 2026-12-03: on/off is too coarse;
    learn the heat and its course from the BT53 temperature, on/off only as backup. Learned:
    k·(T − t0)/(60 − t0) with t0 and k fitted nightly, mean course of the fires for the rest of a
    burning fire. Next: watch the remaining-energy forecast on new fires; maybe a fire probability
    by weekday / hour for the plan (not done: a wrong guess would leave the room cold).
    0.37.0: t0 grid up to 56 °C (the owner's first fit hit 52), edge hits reported.

13. ~~Hot water next to heating without two starts~~ (done, 0.37.0). Owner 2026-12-04: a charge
    planned right before heating still gave two starts (GM +100 at the end of the charge → stop,
    40 min until the next start); the GM must be negative, near gm_start, already when the charge
    ends, and its end is not predictable. Export 2026-12-03/04: every charge that ended with
    negative GM went straight on heating (22 charges), the planned start drifted ("always in
    3 h"), a charge from standstill took 1.8 h instead of the planned 1.3 h (compressor preheat
    30–40 min), the room fell to 22.02 °C (band 22.1; also airing) and the planner flagged it only
    when it was too late. Done: GM steering during the charge, preheat from the compressor
    frequency (learned, in the plan as warm / cold variant), clock-aligned starts with hysteresis
    and a confirmed go, comfort check before the go, planning reserve 0.05 K. Next: check on the
    next charges that the GM end near −220 and the heat pump goes on heating; compare learned
    preheat with the owner's 30–40 min; check that a planned start keeps its clock time.

14. ~~15-min price resolution~~ (done, 0.39.0: block means from the quarters, quarter-hour DHW
    starts in the next 4 h; owner asked for it the same day after first deferring it).
    Question: would planning in 15-min steps like the Tibber quarter prices be cheaper?
    Recommendation when it is picked up: keep the hourly blocks, relative to "now" (the plan
    re-plans every 10 min anyway); price each block with the mean of the 4 quarter prices it
    covers; store the quarter prices instead of merging them to hours in `price.py`; offer DHW
    candidates on quarter boundaries, priced with the quarter prices. A full 96-step MILP is not
    worth its solve time. Estimate from the owner's data: 0.05–0.15 €/day (about 7 starts/stops
    per day, compressor on 61 % of the time, median price step between adjacent hours 4.5 ct; the
    gain comes only from placing the edges of runs). To verify it needs real quarter prices: the
    energy-charts host is blocked from the development environment; a Tibber export would do.

15. ~~Defrost-dependent marginal cost in the plan~~ (done, 0.38.0; owner 2026-12-04). In humid weather
    around 0 °C the top of the power range defrosts much more: 60 → 70 Hz adds +0.13 kW net for
    +0.16 kW electricity (marginal COP ≈ 0.8). The planner prices every kWh of an hour with one COP
    (plus the supply loss `cop_per_k`), so full power looks cheap. Plan: piecewise cost from the
    defrost profile's net factor per frequency (lower convex hull), so full power is used only when
    the price spread or the comfort band pays for it. Also found: with the real 10-Hz bins at
    −1 °C, wet, ~69 Hz gives 4.35 kW net and 77 Hz only 3.87 kW – the plan's maximum is now the
    most net heat at any frequency. Next: check live that the drive holds ~65–69 Hz (it can only
    steer the setpoint; at the GM floor the NIBE runs at its maximum), and that the bins' step at
    70 Hz is real and not an artefact of the bin edges (finer bins once more cycles are learned).

16. ~~InfluxDB history import~~ (done, 0.40.0; owner 2026-12-05). Several InfluxDB 1.x CSV files,
    column list on the dashboard with a sensor per column, combined room temperature (mean /
    median), gaps and outliers handled, summer days left out, Speichern / Übernehmen. Profiles
    learn from the whole import, the fit stays at its window.
17. ~~Import for the owner's real data~~ (done, 0.41.0; owner 2026-12-05): wide legacy exports and
    HA history CSVs, legacy column names, room weights, DHW bridge over defrosts, heating /
    cooling / neutral days (cooling stored for the cooling phase), all data at equal weight
    without forgetting, fit window comparison with the owner's decision. Next: run it on the full
    history since June 2025, let the owner choose the fit window, and use the cooling days in the
    cooling phase.
18. ~~Full history for every calibration~~ (done, 0.41.3; owner 2026-12-05): store holes after the
    rebuild fixed, fireplace and DHW learn from the whole import, a lasting disturbance stays in
    the forecasts.
19. ~~Return valves~~ (done, 0.42.0; owner 2026-12-05): the basement heating valve
    `binary_sensor.keller_ug_hkv` takes heat from the floor loop and lowers the return; a section
    of valves that affect the return, a learned diverted heat, the observer ignoring the return
    while a valve is open. Next: check the learned kv and whether the December heat deficit
    (observer −0.3…−0.9 kW) shrinks once the valve is in the fit.

20. ~~What the model still lacks~~ (done, 0.43.0; owner 2026-12-05 "Was fehlt dem modell noch zum
    perfekten modell?"): airing detection, daily gain curve (validated nightly), afternoon PV gain,
    kv after 20 open hours, room dropout smoothing. Next: check on the owner's next export whether
    the gain curve stays active, how many hours count as airing, and whether kv becomes learnable
    once the valve's Influx history is imported. Still missing: fireplace windows in the fit (too
    rare), the basement as its own node, and the RT definition in the import (owner action).
21. ~~Compressor frequency limit~~ (done, 0.44.0; owner 2026-12-06): the NIBE accepts a max.
    compressor frequency (1 Hz steps, lowest 25 Hz). FloorTwin publishes the cap for the wanted heat
    from the learned profile, learns an offset from settled operation, steers the degree minutes
    deep (cap mode) or shallow (smallest stage), and plans with the heat at the lowest reachable
    frequency. Same release: the DHW preheat ignores direct starts (owner: 45 min in winter).
    Next: owner checks `would_hz` in shadow against the real frequency, then passes it on; check
    whether the NIBE really runs below its own smallest stage at a 25-Hz cap in frost, and whether
    the 45-min prior matches the first planned cold charges. 0.45.0: optional control entity, so
    FloorTwin sets the NIBE's number entity itself (owner 2026-12-06).
    0.45.1: without PV the plan follows controller C when the price band is ≤ 0.05 K; the learning
    state is shown. 0.46.0 (export 2026-12-07): icing from BT16 (cap rises with the ice), smallest
    frequency learned per °C, learning no longer blocked by the defrost balance, learning charts,
    airing window 10 min. Next: check on the owner's next export; maybe a low cap during the
    "stopping" phase. 0.47.0: minute loop – live floor and heat trim (owner 2026-12-08). 0.48.0: 20–25 Hz range
    above an outdoor threshold (GM-led, the NIBE sets the Hz) and a time range for all charts.

## Open points
- Summer data export (cooling operation 2026) for the cooling phase.
- Dew point: is 17/18 °C the NIBE limit or a dew-point protection? Is a humidity sensor available?
