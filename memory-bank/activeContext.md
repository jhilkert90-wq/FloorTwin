# Active context

_Last updated: 2026-12-30 (0.126.0)_

Only what a new session needs. Keep this file below 15 KB: replace outdated text instead of adding a section per
release, and move finished blocks unchanged to the top of `activeContext-archive.md`.

## Current state
- FloorTwin (newest version 0.126.0) controls the owner's heating (`mode: active`, weighted room control since 2026-12-19). Since 30 Dec 14:23
  controller C is in charge (`storage_mode: shadow`, `cascade_autotune` on), before that the storage plan. `productContext.md` describes the installation.
- 0.126.0 (30 Dec): owner's rule: everything new is checked with the storage plan and with controller C (`tests/test_both_modes.py`).
  Found with it: heating windows without a defrost, account and lowering log while controller C heats. Tuning at once when switched on.
- 0.125.0 (30 Dec): degree minutes from the sensor, then from options; guided setup asks for the heat pump; the pages show controller
  C's own forecast while it heats (they showed the storage plan). His export had one cycle of controller C, computed right.
- 0.124.0 (30 Dec): controller C tunes itself weekly (`cascade_autotune`), under trial; switch plan / controller C on top of
  "Einstellungen" (owner could not find `storage_mode`). His own values stay, checked by simulation only.
- 0.123.0 (30 Dec): the room's own slow fall is no airing (`two_node_airing_own_trend`), asked for by the owner, under trial. Fewer
  false alarms, no better forecast.
- 0.122.0 (28 Dec): chart of the heating windows shows the parts per frequency; the account stays per window.
- 0.121.1 (28 Dec): gaps after a restart no longer count as a valve movement; export of 28 Dec 19:56 checked, account of the heating
  windows right within 0.15 kWh. `two_node_missing_heat` is on since 28 Dec 13:14. No defrost yet since 0.121.0.
- 0.121.0 (28 Dec): missing heat in the plan plus steady valves (`two_node_missing_heat`), under trial; two fixes of the calm control's
  account. From the owner's bug search in the export of 28 Dec; he chose to build both.
- 0.120.0 (28 Dec): the pages show live values, not the cycle's (owner: "always the live data"). Standing wish for new views.
- 0.119.0 (28 Dec): calm control after its first night: countdown of the heat pump, no learning while it ignores the limit, plan
  starts from net heat, reasons for the difference to the plan. All behind `hp_freq_limit_window`.
- 0.118.0 (27 Dec): profile correction per frequency (`heatcorr.py`), under trial; chart of the correction shows the error left,
  green = fits; "Wärme je Heizfenster" is the first card and always visible (owner could not find it).
- 0.117.0 (27 Dec): the lowering log also has the overshoot after a heating stop, inside the band too (owner asked).
- 0.116.0 (27 Dec): the lowering log also has raises and every time outside the band with "avoidable?" (owner asked).
- 0.115.0 (27 Dec): calm control per heating window (`heatwindow.py`), the owner's idea, under trial. One frequency from defrost
  to defrost, learning per situation, steady supply setpoint, no speeding up before hot water. Its account runs while off, too.
- 27 Dec: the CI runs the tests in parallel on four machines and a branch only once (owner asked for faster builds); no new version.
- 0.114.0 (26 Dec): presence (`zone.home`), asked for by the owner, under trial. He switches it on once both phones are in the zone.
- 0.113.1 (26 Dec): page "Einstellungen" tidied up (owner: settings far apart, should come first). Layout only.
- 0.113.0 (26 Dec): earlier comfort start with the fall after the start, asked for by the owner, under trial.
- 0.112.0 (25 Dec): lowering log, first step of the owner's plan against hidden errors of the lowering. Observation only.
- 0.111.3 (25 Dec): the charts draw the coming comfort band around the shifted target (`target_shift_k` is logged now).
- 0.111.2 (25 Dec): all defrosts stored, at most 200 per 10 Hz × 2 °C. Confirmed in the export of 25 Dec 09:29:
  `events_full` true, 1726 defrosts.
- 0.111.1 (25 Dec): no smallest frequency is learned from `hp_freq_limit_low_zone_above_c` (owner: 0 °C) up; the set 20 Hz
  hold. The plan already used 20 Hz there, so the control does not change.
- 0.110.0 (24 Dec): three options against unnecessary stops of the heat pump, under trial. Reason: on 24 Dec at 09:31 the
  plan paused for one hour and dropped the pause after a defrost.
- 0.109.1 (24 Dec): using the planning reserve is no longer reported as a band violation.
- 0.109.0 (24 Dec): the unexplained heat is recomputed over 14 days of log after a parameter change; the daily pattern can
  be known heat for the observer (under trial). The unexplained heat jumps once at the update, intended.
- 0.108.2 (23 Dec): edge cases of failed and exchanged sensors. `tests/test_edge_cases.py` is the standing check; a new
  sensor input or learned value belongs into it.
- 0.108.0 (23 Dec): CSV import per area, under trial.

- 0.111.0 (24 Dec): delay of the walls and wind loss (`weatherloss.py`), under trial. On the owner's
  data the supply rises by 0.6 to 0.9 K at −10 °C, 0 to 0.4 K at 0 °C. The owner asked for a general
  solution: FloorTwin finds the delay itself and decides itself whether to use it.

## Features under trial (page "Entwicklung", all off by default)
Each one needs the owner's explicit release (rule in `CLAUDE.md`). The owner's switches are known only from his exports.

| Option | Since | Missing for the release |
|---|---|---|
| `cascade_autotune` | 0.124.0 | results of several weeks stay about the same; days with controller C in charge (`storage_mode: shadow`) to compare with the replay |
| `two_node_airing_own_trend` | 0.123.0 | owner switches it on; does the list on the card match when he really aired? Set to 0.08 K on 28 Dec; replay fits 0.07 K better. About 9 January |
| `two_node_missing_heat` | 0.121.0 | owner switches it on; `better` after 5 days, 24 h error, room not colder than planned; also after a new parameter set |
| `hp_freq_limit_correction_by_hz` | 0.118.0 | owner switches it on; error left per frequency range on the card, below that of the usual way for some weeks and after a relearned profile |
| `hp_freq_limit_window` | 0.115.0 | owner switches it on; changes a day (45 → about 10?), heat off the plan, length error, room after hot water; about 9 January |
| `presence_entities` | 0.114.0 | owner puts both phones into `zone.home` and switches it on; 14 days and 5 absences; does FloorTwin use it, and is the evening power lower? |
| `comfort_start_after_fall` | 0.113.0 | owner switches it on; does it come before real falls below the band, and not needlessly with the 0.10 K reserve? |
| `lowering_log` | 0.112.0 | is on since 26 Dec; about 20 lowerings and raises, times outside the band; then decide on the corrections (question 8b) |
| `two_node_weather_loss` | 0.111.0 | owner switches it on; the choice stays about the same over some weeks; error after 24 h |
| `storage_defrost_due` | 0.110.0 | owner switches it on; expected against taken heat in an export |
| `storage_min_pause_hours` | 0.110.0 | owner switches it on; no pauses under 3 h in an export |
| `hp_gm_no_step_limit` | 0.110.0 | owner switches it on; no rows with `step` while the degree minutes should fall |
| `two_node_profile_observer` | 0.109.0 | is on (export of 25 Dec); about a week of data |
| `import_areas` | 0.108.0 | ready from the data's point of view; ask the owner |
| `fire_forecast_ramp` | 0.107.0 | some more fires |
| `sun_without_pv` | 0.106.0 | a real house without PV; the owner has PV, only the comparison on the card counts |
| `sun_season` | 0.105.0 | off until the comparison of the 0.99.0 features is done; release after spring at the earliest |
| `setup_guide` | 0.103.0 | a real Home Assistant |
| `pv_forecast_formats` | 0.103.0 | a real Solcast account, the Forecast.Solar action |
| `two_node_disturbance_keep` | 0.99.0 | comparison on days after the update to 0.109.0 only |
| `two_node_fit_heat_balance` | 0.99.0 | the same; also supply in frost (+0.5 to +0.9 K at −10 °C expected) |

## Next steps
1. The owner updates to 0.126.0, switches `two_node_airing_own_trend` on when he likes, also `hp_freq_limit_window` on when he likes, and has `presence_entities` on since 26 Dec (`lowering_log` and `comfort_start_after_fall` are on since 26 Dec). The three options of 0.110.0 and `two_node_weather_loss` are on since 24 Dec, `two_node_profile_observer` is on too; the switches stay
   unchanged for about a week.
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
1. 0.110.0: does the expected heat of the next defrost match the heat taken? Any pauses under 3 h left?
2. Daily pattern in the observer: is it worth it? It helped on sunny days (4 h: 0.115 against 0.122 K) and hurt on cloudy
   ones (8 h: 0.146 against 0.136 K). Look at it as delayed sun heat.
3. `two_node_disturbance_keep` and `two_node_fit_heat_balance`: better on days after the update to 0.109.0?
4. Where is the gain between plan (21.78 €) and measurement (4.02 €) lost: forecast, higher compressor power, execution?
5. Does the upstairs bathroom get too cold during fires? Look again after two or three more fires; the lever would be a
   higher room weight. Judge `fire_forecast_ramp` with the same fires.
6. `import_areas`: do `separated`, `pending` and the heat pump profiles still look right? Then ask for the release.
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
   Corrections waiting for it: `kv` relearned with the valve open, morning part of the daily pattern, start delay of the
   compressor in the plan, comfort start from the measured room. Also `fit.py`: a `kv` kept as weak skips `kv_only`.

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
21. Hydraulic balancing: the room coupling and the pressure coupling are not learned yet. That takes a deliberately uneven
    valve change; adaptive damping and drift detection come after it.
22. Room control, active since 19 Dec: compare the weighted error and the comfort in WZ and Küche over several days.
23. The statistics and the expected-power sensor use the fixed household value instead of the learned one.
24. Should a low frequency cap be held while the heat pump is stopping (07 Dec: 50 min at 40–53 Hz with the cap released)?
25. Heat transfer of tiles in the assistant (10.8 W/(m²·K)): no measurements from a house with tiles.
26. Cooling: is 17/18 °C the NIBE's limit or a dew-point protection? A summer export is missing too.
27. Not tested on real installations: guided setup, Solcast, a house without PV.

## Deferred on purpose
- Cooling with controller C (needs summer data), see `plans/ROADMAP.md`.
- Generic heat pump interface.
- Counting the users of the add-on: needs telemetry, only on the owner's yes.

## History
`activeContext-archive.md` holds the text of this file up to 0.110.0, unchanged. `progress.md` and `CHANGELOG.md` list what
landed per version.
