# Decision log

| Date | Decision | Why | Alternatives considered |
|---|---|---|---|
| 2026-11-30 | Two-node grey-box model (P3b) instead of the legacy trajectory model | The legacy model reacted about 7× too fast (+2 K supply → +0.2 K room after 1.2 h vs about 8 h in reality). On the validation set, MAE after 4 h was 0.10 K vs 0.44 K | further tuning of the legacy bias learner (it oscillated ±1.5 K) |
| 2026-11-30 | Fireplace on = BT53 ≥ 55 °C | best fit; gfp about 5 kW with no after-glow term | 30 °C threshold (gfp 1.2 kW, worse fit) |
| 2026-11-30 | Nightly fit at 03:15 from HA history, 60-day window, 4 validation days, ≤ 15 % change per night, persistent 10-min store | the parameters follow the house without manual exports; checks prevent bad sets | weekly fit; online adaptation |
| 2026-11-30 | Controller C (screed cascade) chosen over B (constant-outlet horizon search) | closer to the physics and to the heat pump; works with the NIBE GM logic | B (kept as an idea for the storage planner) |
| 2026-11-30 | Separate add-on instead of a switch in the legacy add-on | a safe way back; the legacy add-on stays frozen | a mode switch inside the legacy add-on |
| 2026-11-30 | Name **FloorTwin**, slug `floortwin` | "digital twin" of room and screed; fits heating and cooling | Slab Pilot, Estrich-Pilot, ML Heating Underfloor C |
| 2026-11-30 | "No heat needed" = outlet below the screed, no own hysteresis | the NIBE pauses on its own via degree minutes | own on/off hysteresis |
| 2026-11-30 | Cooling with C deferred to a later release, planner prepared | needs summer data and the cooling characteristics | cooling in 0.4.0 |
| 2026-12-01 | Own repository `jhilkert90-wq/FloorTwin` | no shared code with the legacy add-on; own versions, CI and history | second add-on folder in the legacy repository |
| 2026-12-01 | Outside `active_hours` send the model heating curve | with the legacy add-on stopped, nobody else writes the outlet | stop writing (the last value would stay all night) |
| 2026-12-01 | Shared `sensor.ml_heating_state` only carries legacy codes | user automations rely on the legacy meaning | new codes 5/8/9 on the shared sensor |
| 2026-12-01 | SemVer + Keep a Changelog; versions never overwritten; CI tags releases | traceable updates in Home Assistant | auto-bump on every push (legacy style) |
| 2026-12-01 | Memory bank + Stop hook + CI check for knowledge, docs and changelog | knowledge must survive sessions; docs must not drift | rules in CLAUDE.md only |
| 2026-12-01 | All repository documentation in English; the dashboard UI stays German for now | the user asked for English docs | — |
| 2026-12-01 | s0 estimated by observer replay (mean disturbance 0), not by least squares; exempt from step limit | s0 is not identifiable from the predictions but sets the observer's screed; consistency removes the −1.7 kW bias | add RLT + s0 residuals to the least squares; larger return σ (hides the bias only) |
| 2026-12-01 | Accept a new set only with ≥ 0.5 % better validation MAE (first set from options: ≤ 2 % worse allowed) | stop the nightly parameter random walk | keep the 2 % tolerance |
| 2026-12-01 | Load forecast for EOS Connect in FloorTwin with the legacy output format; heat from a closed-loop simulation with controller C; legacy COP bins imported at half weight | EOS Connect needs the forecast; reusing the controller makes forecast and control consistent | port the legacy counter-based engine (≈4000 lines, InfluxDB, counters) |
| 2026-12-01 | Load forecast always as `sensor.floortwin_wp_load_forecast`, option `heat_forecast_sensor_entity` removed (0.6.0) | the owner wants one fixed name in every mode; EOS Connect points at it | write the shared legacy sensor in active mode |
| 2026-12-01 | Three target offsets (`price_cheap_offset_k`, `price_expensive_offset_k`, `pv_offset_k`) replace the legacy percentile and cost modes; PV works without prices; `price.py` trimmed to the Tibber cache and the HP power tracker (0.7.0) | the owner found the two overlapping legacy modes confusing ("doubled") | keep both legacy modes |
| 2026-12-01 | Expected power and offset as own sensors (`sensor.floortwin_hp_expected_power`, `sensor.floortwin_target_offset`) in every mode; legacy-named price sensors only in active mode | shadow mode must not overwrite legacy sensors, but the owner needs to see the values | write legacy names in shadow too |
| 2026-12-01 | Screed storage: comfort band = existing offsets (−expensive / +cheap for grid / +PV for PV); PV surplus = forecast − household; battery ignored; grid export not used | owner: EOS also charges the battery from the grid, a small morning surplus would mislead; EOS plans the heat pump load from our forecast | separate band options; measured export as the surplus signal |
| 2026-12-01 | Roadmap phases no longer carry version numbers | SemVer decides versions (a feature = minor), not the plan | keep "0.5 = storage" |
| 2026-12-01 | FloorTwin learns on its own; the legacy nightly fit can be switched off; fixes only in FloorTwin | the owner decided; legacy stays frozen | fix both add-ons |
| 2026-12-01 | Storage LP: smoothing cost per kW change of the hourly heat (`storage_smoothing_eur_per_kw` 0.01) instead of a minimum-modulation constraint | removes the zig-zag from ~1 ct price differences and stays an LP; on the owner's case the plan becomes as smooth as the baseline for ≈ 0.2 ct | "off or ≥ P_min" binaries (MILP, slower, more fragile); hourly price rounding; hysteresis between cycles (plans were already stable) |
