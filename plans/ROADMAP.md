# Roadmap

## Summary
- **ML Heating Underfloor** (legacy, 0.3.x, repository `jhilkert90-wq/ml_heating_underfloor`)
  stays as it is: frozen, fixes only. It keeps controlling heating and cooling with its trajectory
  model.
- **FloorTwin** (from 0.4.0, this repository) is a separate add-on. It controls heating with the
  two-node model, with the storage plan or with controller C (screed cascade) alone. Only what is needed for that was taken over;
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
| Versioning | Semantic Versioning, Keep a Changelog, 1.x heating and 2.x cooling released, see `docs/RELEASING.md` |

## Way to 1.0.0 (2027-01-01)
1.x means heating released, 2.x cooling released (owner). Target for 1.0.0: 3 April 2027.

| Until | Phase | Work |
|---|---|---|
| 13 February | Try out | controller C until 23 January, the storage plan from 24 January: `hp_delay_in_plan`, `two_node_missing_heat`, `comfort_start_after_fall` and `lowering_log` only gather data with the plan in charge |
| 27 February | Decide and clean up | every feature under trial released, removed or left there on purpose; overlapping correction variants removed; the gaps below closed |
| 27 March | Calm phase | bug fixes only; two weeks with the storage plan, from 13 March two weeks with controller C |
| 3 April | Release | when the criteria are met; a fix that changes the control starts the four weeks again |

Gaps to close (found in 0.135.0):
- (closed in 0.137.0) a new format of `floortwin_state.json` is converted (`state.UPGRADES`), a renamed option taken over (`config.RENAMED`);
- no test of an update with the data and options of an older version; no list of the public interface under test;
- Python packages without fixed versions; the image is published without having been started once;
- a fresh installation and restoring a backup (`backup.py`, 0.137.0) were never tried on a real Home Assistant;
- `breaking_versions` in `floortwin/config.yaml` for later breaks (automatic updates stop there).

Criteria for the calm phase (proposal): no breaking change, no open or new bug that changes the control, no outage caused by
FloorTwin, at most 12 avoidable hours below the comfort band in 14 days (14 to 27 December: 23), both modes 14 days each,
update test green, fresh installation and restore done once.

## Open list (checked against 0.128.0, 2026-12-30)
The list of everything that is not finished. Update it when something lands or a decision is made.

### Under trial – built, waiting for the owner's release
30 features on the page "Entwicklung". The table in `memory-bank/activeContext.md` says what each one still needs.

| When | Check with an export |
|---|---|
| 2 January | daily pattern in the observer, unexplained heat kept, import per area, wall delay (first weekly choice), lowering log, first days of controller C, heating windows without a defrost |
| 9 January | calm control, correction per frequency, slow fall is no airing, heat balance, fireplace forecast |
| 9 January | five nights with controller C? then the owner sets the test change of the valves |
| 23 January | wall delay (four weeks), tuning of controller C, presence, hydraulic balancing before and after |
| 13 February | with the storage plan in charge since 24 January: lowering log (decide on the corrections), missing heat, earlier comfort start, start and stop delay |
| 3 April, 5 June | sun heat over the year |

Without a date, because the owner's house cannot test them: guided setup, more PV forecasts, sun heat without PV.

### Waiting for data
- **Savings by the fireplace** (`fireplace_savings`, `fireplace_water_jacket`, 0.136.0, under trial): plausible after some fires? Check on 23 January.
- **Room sensors that stand still** (`room_sensor_standstill`, 0.134.0, under trial): no false alarm in two weeks? Check on 9 and 23 January.
- **Start and stop delay, calm controller C** (`hp_delay_in_plan`, `cascade_calm`, 0.131.0, under trial): check on 13 February and 9 January.
- **Electricity in the tuning of controller C, learned smallest frequency, no airing after visitors** (`cascade_cop`,
  `hp_freq_limit_floor_line`, `two_node_airing_not_above_model`, 0.133.0, under trial): check on 9 January.
- **Heating right after hot water** (`cascade_after_dhw`, 0.132.0, under trial): check on 9 January.
- **Corrections of the lowering:** relearn `kv` with the basement valve open, morning part of the daily pattern, comfort
  start from the measured room. The lowering log only collects while the storage plan is in charge.
- **Sweet spot of the compressor:** COP per frequency on mild days and a reaction to BT16 before a defrost. Analysis only until
  the owner's CSV is there; he wants nothing built before.
- **Remove the older correction variants** that overlap: after the check on 9 January.
- **README savings:** replace the 20 days by the whole December, in January.
- **Cooling with controller C:** summer data 2026 and the meaning of the 17/18 °C limit (NIBE or dew point); plan below.

### Waiting for the owner
- **Release of `import_areas`:** ask with the check on 2 January.
- **Hydraulic balancing, last part:** the test change and the before/after comparison are built (`balance_compare`, 0.128.0, under trial).
  The owner sets the 5 proposed valves once 5 nights with controller C are there, best on 9 January after the export of that day. Then use the
  learned coupling, adaptive damping and drift detection. Plan: [`HYDRAULIC_BALANCING.md`](HYDRAULIC_BALANCING.md).
- Questions 9 to 17 in `memory-bank/activeContext.md` (automation, sensors, fixed price, repository description).

### Deferred
- **Other heat pumps:** a generic interface for pumps with hysteresis or fixed output, with an emulator of their own. The emulator
  (`hpsim.py`) covers degree-minute heat pumps with variable output.
- **A physics model per room:** only after a check with measured data.

### Smaller ideas, not decided
- Record the error of the exchange price forecast against Tibber per hour (needs a snapshot at noon).
- Compare the predicted and the real time at which the hot water crosses its threshold.
- Finer frequency bins in the defrost profile around 70 Hz: is the step there real?
- Basement as a node of its own; fires in the fit (too rare so far).
- Hold a low frequency cap while the heat pump is stopping (question 24 in `activeContext.md`).
- Report a hot-water or defrost status that stays "on" for hours, and the other rare cases left out in 0.133.1 (question 28 there).

## Done
Details are in `CHANGELOG.md`, `memory-bank/decisions.md` and `learnings.md`. The long background texts of the old items 1 to 21
are in this file's git history (before 2026-12-30).

| Topic | Version |
|---|---|
| Winter operation with controller C | 0.4.0 |
| Heat pump load forecast for EOS Connect | 0.5.0 |
| The screed as a storage ([plan](SCREED_STORAGE.md)): shadow, active, COP vs supply, plan vs reality and replay | 0.8.0, 0.10.0, 0.22.0, 0.23.0 |
| Hydraulic balancing: page, nightly analysis, recommendation | 0.20.0 |
| Compressor power profile, minimum and maximum heat per hour | 0.24.0, 0.26.0 |
| Defrost losses and marginal cost in the plan | 0.28.0, 0.38.0 |
| Plan stability | 0.30.0 |
| Prices beyond Tibber, 15-minute prices | 0.31.0, 0.39.0 |
| Hot water in the plan, no second start after a charge | 0.33.0, 0.37.0 |
| Fireplace from its temperature | 0.35.0 |
| History import (InfluxDB, wide exports), full history for every calibration | 0.40.0, 0.41.0, 0.41.3 |
| Return valves | 0.42.0 |
| Airing detection, daily gain curve | 0.43.0 |
| Compressor frequency limit | 0.44.0 to 0.48.0 |
| Controller C: weekly tuning ([plan](CONTROLLER_AUTOTUNE.md), under trial), own forecast | 0.124.0 to 0.126.0 |
| Next defrost in the plan, no short pauses, degree minutes without the step limit | 0.110.0, released 0.127.0 |
| Every feature checked with the storage plan and with controller C (`tests/test_both_modes.py`) | 0.126.0 |
| Code review with edge cases: errors, sensors, options, clock, import, balancing (`tests/test_review_cycle.py`, `test_review_parts.py`) | 0.133.1 |

## Plan for cooling with controller C
When to cool at all is answered since 0.138.0 (`hvacdemand.py`, `sensor.floortwin_hvac_demand`, under trial). The rest is open.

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
