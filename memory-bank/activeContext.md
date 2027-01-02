# Active context

_Last updated: 2027-01-02 (0.144.0)_

Only what a new session needs. Keep this file below 15 KB: replace outdated text instead of adding a section per
release, and move finished blocks unchanged to the top of `activeContext-archive.md`.

## Current state
- FloorTwin (newest version 0.144.0) controls the owner's heating (`mode: active`, weighted room control since 2026-12-19). Since 30 Dec 14:23
  controller C is in charge (`storage_mode: shadow`, `cascade_autotune` on), before that the storage plan. `productContext.md` describes the installation.
- 0.144.0 (2 Jan): `hp_freq_limit_window_adapt` under trial; owner: ideally nothing is left at the end of a window. Length learns along, both modes.
- 0.143.0 (2 Jan): `hp_freq_limit_window_carry_all` under trial, ordered by the owner after the snowy night: all missing heat goes on, both modes.
- 0.142.0 (2 Jan): `two_node_disturbance_keep` and `import_areas` released by the owner, on by default.
- 0.141.0 (2 Jan): against the cold night after a fire, both modes (`forecast_course`, `foresight.py`), and snow on the PV (`pv_snow`, `snowpv.py`), both asked
  for by the owner, under trial. Hot water with controller C no longer drawn to the start of the window.
- 0.140.1 (1 Jan): hot water of the storage plan stays at its cheapest time; charts show the decided charge with controller C. Watch it from 24 January (plan in charge).
- 0.140.0 (1 Jan): the planner knows the lowest outdoor temperature for cooling (`cooling_min_outdoor_c`, owner: 15 °C).
- 0.139.0 (1 Jan): cooling planner and control (`coolplan.py`, `cooldrive.py`), ordered by the owner, under trial, tab "Kühlung" on "Entwicklung". Only simulated;
  his heat pump needs cooling allowed, target 23 °C for cooling, dew point, battery entities. First real use in May 2027.
- 0.138.0 (1 Jan): heating limit, cooling start and demand as neutral sensors for any heat pump (`hvacdemand.py`, `hvac_demand_enabled`), asked for by the owner,
  under trial. What the heat pump does with them is up to the user. He plans to switch the NIBE by its filter time. Cooling control itself: 2.x.
- Open from 0.132.1: `storage_comfort_reserve_k` 0.1 makes the plan dearer than controller C after a pause (see `learnings.md`); README savings predate the fix.
- Older versions: `activeContext-archive.md`.

## Features under trial (page "Entwicklung", all off by default)
Each one needs the owner's explicit release (rule in `CLAUDE.md`). The owner's switches are known only from his exports.
Export of 30 Dec: all on except `two_node_fit_heat_balance`, `sun_season`, `sun_without_pv` and `pv_forecast_formats`. Plan effects
(defrost, pauses, missing heat, comfort start, lowering log) only show on days with the storage plan in charge.

| Option | Since | Missing for the release |
|---|---|---|
| `hp_freq_limit_window_adapt` | 0.144.0 | off until he switches it on; rest per window on the card, length factors, peak frequency and electricity. 9 and 23 January |
| `hp_freq_limit_window_carry_all` | 0.143.0 | off until he switches it on; missing and passed heat on the card, room after snow or icing nights, no overshoot. 9 and 23 January |
| `forecast_course` | 0.141.0 | off until he switches it on; time too cold and coldest value on the card against the days before, above all after fires; starts and peak power. 9 and 23 January |
| `pv_snow` | 0.141.0 | off until he switches it on; the next snow: PV forecast, share delivered, when it ended. First snow, else 23 January |
| `cooling_plan_enabled`, `cooling_control_enabled` | 0.139.0 | off until he switches them on; planner first: plan against real room on warm days (30 April), then the control on his NIBE: degree minutes, stage, supply limit, learned error |
| `hvac_demand_enabled` | 0.138.0 | off until he switches it on; demand against what house and NIBE did in the transition (March to May), number of changes; written limits tried on a real heat pump. 23 January, 30 April |
| `backup_enabled` | 0.137.0 | off until he switches it on; two weeks of daily backups without an error; a restore tried once on a real Home Assistant. 23 January |
| `fireplace_savings`, `fireplace_water_jacket` | 0.136.0 | off until he switches them on; some fires: heat and euros plausible, next charge shorter by about the heat shown. 23 January |
| `room_sensor_standstill` | 0.134.0 | off until he switches it on; longest standstill and limit of his 13 sensors on the card, no false alarm in two weeks. 9 and 23 January |
| `cascade_cop` | 0.133.0 | off until he switches it on; real days with its values: COP and starts against the replay (−4 to −5 % electricity), room within ±0.2 K, stable from week to week. 9 January |
| `hp_freq_limit_floor_line` | 0.133.0 | off until he switches it on; smallest heat of the plan against the measured one around 0 °C and in frost. 9 January |
| `two_node_airing_not_above_model` | 0.133.0 | off until he switches it on; the falls on the card against real airing; rest of the evening of 31 Dec. 9 January |
| `cascade_after_dhw` | 0.132.0 | off until he switches it on; charges with controller C: pause until heat on the card, demand after against what came. 9 January |
| `hp_delay_in_plan` | 0.131.0 | off until he switches it on; needs days with the storage plan: measured run-on and warm-up on the card, withdrawn stops, heat of the first hour against the plan. 13 February |
| `cascade_calm` | 0.131.0 | off until he switches it on; days with controller C: jumps of the demand on the card, length of the pauses, room. 9 January |
| `dhw_precharge_steady` | 0.130.0 | off until he switches it on; needs nights with controller C and a planned charge: raise by both demands on the card, room after the charge. 9 January |
| `balance_compare` | 0.128.0 | 5 nights with controller C, then the owner turns 5 valves (about 9 January), 7 nights after; is the measured effect near the expected one? 23 January |
| `cascade_autotune` | 0.124.0 | on; first run right after the update to 0.126.0, then weekly; results of several weeks about the same, replay fits the days with controller C. 23 January |
| `two_node_airing_own_trend` | 0.123.0 | on; does the list on the card match when he really aired? Replay fits 0.07 K better than 0.08 K. 9 January |
| `two_node_missing_heat` | 0.121.0 | on since 28 Dec; `better` after 5 days, 24 h error, room not colder than planned; also after a new parameter set. 13 February |
| `hp_freq_limit_correction_by_hz` | 0.118.0 | on; error left per frequency range below that of the usual way, also after a relearned profile. 9 January |
| `hp_freq_limit_window` | 0.115.0 | on; changes a day (45 → about 10?), length and heat error, windows without a defrost (0.126.0), room after hot water; `hp_freq_limit_window_budget_kwh` other than 0.5? 2 and 9 January |
| `presence_entities` | 0.114.0 | on since 26 Dec; 14 days and 5 absences; does FloorTwin use it, and is the evening power lower? 23 January |
| `comfort_start_after_fall` | 0.113.0 | on since 26 Dec; does it come before real falls below the band, and not needlessly with the 0.10 K reserve? 13 February |
| `lowering_log` | 0.112.0 | is on since 26 Dec; about 20 lowerings and raises, times outside the band; then decide on the corrections (question 8b) |
| `two_node_weather_loss` | 0.111.0 | on since 24 Dec; found 16 h with wind, not used yet; the choice stays about the same; error after 24 h. 23 January |
| `two_node_profile_observer` | 0.109.0 | is on (export of 25 Dec); about a week of data |
| `fire_forecast_ramp` | 0.107.0 | some more fires |
| `sun_without_pv` | 0.106.0 | a real house without PV; the owner has PV, only the comparison on the card counts |
| `sun_season` | 0.105.0 | off until the comparison of the 0.99.0 features is done; release after spring at the earliest |
| `setup_guide` | 0.103.0 | a real Home Assistant |
| `pv_forecast_formats` | 0.103.0 | a real Solcast account, the Forecast.Solar action |
| `two_node_fit_heat_balance` | 0.99.0 | advised to switch on (2 Jan: 24 h 0.153 against 0.181 K); days with it on, supply in frost (+0.5 to +0.9 K at −10 °C expected) |

## Next steps
0. The full list of open work is `plans/ROADMAP.md` ("Open list"); the dates are on the owner's review page.
   The way to 1.0.0 (3 April 2027) is there too: controller C until 23 January, storage plan from 24 January; 1.x heating, 2.x cooling.
1. The owner updates to 0.142.0, switches on `forecast_course`, `pv_snow` and `two_node_fit_heat_balance`, `backup_enabled` and `hvac_demand_enabled`, switches on the new options of 0.133.0 and 0.134.0 and lets controller C heat for 1–2 days. He creates the automation
   "FloorTwin silent" with the lines for his frequency limit (`DOCS.md`; asked for and sent on 1 Jan): the limit goes through an automation of his own.
2. The owner sends an export after a few days up to a week. Check the open questions 1 to 8 with it.
3. Ask the owner for the release of each feature that is ready.
4. January: replace the 20 days of savings in the README by the whole December.

## Standing decisions (details in `decisions.md`)
- New features start switched off on the page "Entwicklung" and move only after the owner's release.
- Always merge the pull request and wait for the result of the build before reporting done.
- The fit's parameters must match the house. If the house needs more heat or a higher supply, that is right; never choose
  weights so that the cost looks good.
- The heat pump must not stop because of a low setpoint or a defrost.
- Comfort band: lowering 0.1 K, raising 0.2 K, PV 0.5 K; planning reserve 0.05 K. The heat pump may pause during a fire.
- Expected savings always cover 24 h, also with a 48-h plan. No numbers made to look good.
- Prices and offsets act only through the storage plan. Pre-heating with PV always stays on.
- Heating and hot water are shown separately, never as a sum.
- Separated import areas learn from Home Assistant alone, within the last 60 days.
- The owner wants plans and answers in German; the repository is English.

## Open questions
### To check with the next export
0. Controller C over a day or more: room within ±0.2 K, starts, `c_forecast` against what happened.
1. (answered 28 Dec, see the table: the three options of 0.110.0)
2. Daily pattern in the observer: is it worth it? It helped on sunny days (4 h: 0.115 against 0.122 K) and hurt on cloudy
   ones (8 h: 0.146 against 0.136 K). Look at it as delayed sun heat.
3. `two_node_fit_heat_balance`: follow-up check on 4 January together with `forecast_course` and `pv_snow`.
4. Where is the gain between plan (21.78 €) and measurement (4.02 €) lost: forecast, higher compressor power, execution?
5. Does the upstairs bathroom get too cold during fires? Look again after two or three more fires; the lever would be a
   higher room weight. Judge `fire_forecast_ramp` with the same fires.
6. (answered 2 Jan: `import_areas` released)
7. Missing heat (`missing_heat.json`, logged only): use the correction, all of it or a share? Offline `best_share` was 0.5 at
   12 h and 0.7 at 24 h.
8. `disturbance_forecast` = `off`? Judge it again; it looked better partly because of the error fixed in 0.109.0.

   `two_node_weather_loss`: which delay did FloorTwin choose (offline 6 to 12 h with wind), does it stay the same from
   week to week, and is the real forecast 12 and 24 h ahead better?

   State on 25 Dec (first day, too early to judge): all switches of 0.110.0 and 0.111.0 on since 24 Dec. `two_node_weather_loss`
   found 16 h with little wind, not used yet (gain 0.036 ± 0.025 K at 24 h, needs 1.6 standard errors). One defrost: 1.9 kWh
   expected, 1.3 taken. `two_node_fit_heat_balance`: three nights, 24 h better (0.16 against 0.18 K in the last), 8 h slightly
   worse. Visitors on 24 Dec: see `learnings.md`.

8b. Hidden error of the lowering (`lowering_log.jsonl`): is the room at the planned heat really colder, and is it the time of
   day (7 to 11), the basement valve (always open since 20 Dec, `kv` 0.237 in use against 0.44 measured) or the pause?
   Corrections waiting for it: `kv` relearned with the valve open, morning part of the daily pattern, comfort start from the measured room. Also `fit.py`: a `kv` kept as weak skips `kv_only`.

### For the owner
9. Has he replaced the heat pump automation (current example in `DOCS.md`) and switched on the add-on's Watchdog?
10. Will he set `household_power_entity`, the battery options and `hp_supply_setpoint_entity`?
11. Does `dhw_boost_heater_entity` point at the immersion heater, or is it empty?
12. Are WZ and Küche the same sensor (identical values on 17 Dec)? Is the Ankleide/WF sensor right (−3.6 K)?
13. (answered 25 Dec: airing stays at 0.07 K / 20 min with a freeze of 1 h, see decisions)
14. Should short sensor outages (below one cycle) be pushed or only counted?
15. Set `fixed_price_eur_kwh` for the months before 2026-12-01?
16. Does he want a second manual hot-water charge on the same day, or a light theme toggle?
17. Are the description and topics of the GitHub repository set? They must be set by hand.

### Technical
18. On 11, 12 and 20 Dec the heat pump ran shortly at 71–74 Hz with a limit of 37–47 Hz, twice right before a defrost. Cause
    unknown.
19. COP at 7 °C: the COP line says 5.6, the defrost profile 4.2. Which is right? Needs more data at 4–7 °C.
20. Is the storage's charging loss mostly COP and defrosts, or losses of the screed? Needs the plan's electricity per hour in
    the statistics. If days of catching up stay costly, try `storage_reserve_k_per_k` 0.02.
21. Hydraulic balancing: the uneven valve change is proposed by `balance_compare` and waits for the owner. After it: use the learned
    room coupling, learn the pressure coupling, adaptive damping, drift detection.
22. Room control, active since 19 Dec: compare the weighted error and the comfort in WZ and Küche over several days.
23. The statistics and the expected-power sensor use the fixed household value instead of the learned one.
24. Should a low frequency cap be held while the heat pump is stopping (07 Dec: 50 min at 40–53 Hz with the cap released)?
25. Heat transfer of tiles in the assistant (10.8 W/(m²·K)): no measurements from a house with tiles.
26. Cooling: is 17/18 °C the NIBE's limit or a dew-point protection? A summer export is missing too.
27. Not tested on real installations: guided setup, Solcast, a house without PV.
28. (answered 1 Jan: report and heating curve, built as `room_sensor_standstill`)

## Deferred on purpose
- Cooling with controller C (needs summer data), see `plans/ROADMAP.md`.
- Generic heat pump interface; a physics model per room.
- Counting the users of the add-on: needs telemetry, only on the owner's yes.

## History
`activeContext-archive.md` holds the text of this file up to 0.110.0, unchanged. `progress.md` and `CHANGELOG.md` list what
landed per version.
