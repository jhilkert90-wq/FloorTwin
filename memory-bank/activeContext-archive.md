<!-- History only. Do not read this at the start of a session; search it when the origin of something matters.
Entries are kept as they were written: "Next", "Open" and "Current focus" in here are outdated. The current state and
the open questions are in activeContext.md. New blocks go directly below this comment, newest first, unchanged. -->

## Versions 0.138.0 to 0.140.1, moved on 2027-01-02 with 0.145.0
- 0.140.1 (1 Jan): hot water of the storage plan stays at its cheapest time; charts show the decided charge with controller C. Watch it from 24 January (plan in charge).
- 0.140.0 (1 Jan): the planner knows the lowest outdoor temperature for cooling (`cooling_min_outdoor_c`, owner: 15 °C).
- 0.139.0 (1 Jan): cooling planner and control (`coolplan.py`, `cooldrive.py`), ordered by the owner, under trial, tab "Kühlung" on "Entwicklung". Only simulated;
  his heat pump needs cooling allowed, target 23 °C for cooling, dew point, battery entities. First real use in May 2027.
- 0.138.0 (1 Jan): heating limit, cooling start and demand as neutral sensors for any heat pump (`hvacdemand.py`, `hvac_demand_enabled`), asked for by the owner,
  under trial. What the heat pump does with them is up to the user. He plans to switch the NIBE by its filter time. Cooling control itself: 2.x.

- Documentation (31 Dec): which room sensor suits (hallway or mean, not the living room alone), approved by the owner; numbers in
  `learnings.md`.

## Versions 0.134.0 to 0.137.0, moved on 2027-01-02 with 0.141.0
- 0.137.0 (1 Jan): backup and restore (`backup.py`, `backup_enabled`), chosen by the owner on a decision card, under trial. Never tried on a real Home Assistant.
- 0.136.0 (1 Jan): what the fireplace saves, heating and hot water (`fireplace_savings`, `fireplace_water_jacket`), asked for by the owner, under trial.
- 0.135.0 (1 Jan): arrow with the sun's heat from PV to the room in "Energiefluss jetzt" (`data.sun_heat`), approved by the owner; display only.
- 0.134.0 (1 Jan): a room sensor that stands still (empty battery) is reported and the heating curve takes over (`room_sensor_standstill`), under
  trial; the owner chose it on a decision card. His room temperature is a mean of several sensors, so for him it finds the single rooms.

## Versions 0.133.0 to 0.133.2, moved on 2027-01-01 with 0.138.0
- 0.133.2 (31 Dec): second part of the review: a hot-water or defrost status that hangs on "on" counts as off after 6 / 2 hours; entities typed with a
  space; unreadable bytes in the log; memory of the export; a nightly run that hangs.
- 0.133.1 (31 Dec): code review asked for by the owner ("think of every edge case a user could set or that could happen"): about 40 bugs fixed,
  no new option, normal operation unchanged. Findings and how they were searched: `learnings.md`; design: `systemPatterns.md`, "Faults".
- 0.133.0 (31 Dec): from the owner's question about the 25-Hz threshold and the export of New Year's Eve: `hp_freq_limit_floor_line`, `cascade_cop`,
  `two_node_airing_not_above_model`, all under trial; `cascade_calm` keeps a begun start. All approved by the owner.

## Versions 0.130.0 to 0.132.1, moved on 2027-01-01 with 0.136.0
- 0.132.1 (31 Dec): the heating curve's cost contains the open basement valve; the owner's order of costs is a test. Open for him:
  `storage_comfort_reserve_k` 0.1 makes the plan dearer than controller C after a pause (see `learnings.md`). README savings predate the fix.
- 0.132.0 (31 Dec): controller C goes on heating right after hot water (`cascade_after_dhw`), asked for by the owner, under trial;
  forecast during a charge.
- 0.131.0 (31 Dec): a hot-water go without a charge is planned again (29 Dec: alarm at the heat pump, he handles it); start delay, run-on and
  decided pauses in the plan (`hp_delay_in_plan`), calmer controller C (`cascade_calm`), both under trial. An earlier stop of C was replayed and not built.
- 0.130.0 (31 Dec): controller C's forecast knows the pre-charge before hot water (owner's export of 31 Dec, 00:51: 2.15 shown,
  3.13 kW wanted); `dhw_precharge_steady` under trial. Both approved by the owner.

## Versions 0.127.0 to 0.129.0, moved on 2027-01-01 with 0.134.0
- 0.129.0 (30 Dec): the 0.5 kWh of the calm control are an option (`hp_freq_limit_window_budget_kwh`, 0.1 to 1.0), asked for by the
  owner; edited on the card of `hp_freq_limit_window`, released together with it.
- 0.128.1 (30 Dec): "Modell & Fit" opens again (found by the owner; a function name used twice in `app.js`, broken since 0.128.0 in every mode).
- 0.128.0 (30 Dec): hydraulic balancing: test change and before/after comparison (`balance_compare`), under trial. His valves are unchanged so far.
- 0.127.0 (30 Dec): the three options of 0.110.0 released by the owner, on by default, now in the expert settings.

## Versions 0.122.0 to 0.126.0, moved on 2026-12-31 with 0.133.1
- 0.126.0 (30 Dec): owner's rule: everything new is checked with the storage plan and with controller C (`tests/test_both_modes.py`).
  Found with it: heating windows without a defrost, account and lowering log while controller C heats. Tuning at once when switched on.
- 0.125.0 (30 Dec): degree minutes from the sensor, then from options; guided setup asks for the heat pump; the pages show controller
  C's own forecast while it heats (they showed the storage plan). His export had one cycle of controller C, computed right.
- 0.124.0 (30 Dec): controller C tunes itself weekly (`cascade_autotune`), under trial; switch plan / controller C on top of
  "Einstellungen" (owner could not find `storage_mode`). His own values stay, checked by simulation only.
- 0.123.0 (30 Dec): the room's own slow fall is no airing (`two_node_airing_own_trend`), asked for by the owner, under trial. Fewer
  false alarms, no better forecast.
- 0.122.0 (28 Dec): chart of the heating windows shows the parts per frequency; the account stays per window.

## Versions 0.118.0 to 0.121.1, moved on 2026-12-31 with 0.133.0
- 0.121.1 (28 Dec): gaps after a restart no longer count as a valve movement; export of 28 Dec 19:56 checked, account of the heating
  windows right within 0.15 kWh. `two_node_missing_heat` is on since 28 Dec 13:14. No defrost yet since 0.121.0.
- 0.121.0 (28 Dec): missing heat in the plan plus steady valves (`two_node_missing_heat`), under trial; two fixes of the calm control's
  account. From the owner's bug search in the export of 28 Dec; he chose to build both.
- 0.120.0 (28 Dec): the pages show live values, not the cycle's (owner: "always the live data"). Standing wish for new views.
- 0.119.0 (28 Dec): calm control after its first night: countdown of the heat pump, no learning while it ignores the limit, plan
  starts from net heat, reasons for the difference to the plan. All behind `hp_freq_limit_window`.
- 0.118.0 (27 Dec): profile correction per frequency (`heatcorr.py`), under trial; chart of the correction shows the error left,
  green = fits; "Wärme je Heizfenster" is the first card and always visible (owner could not find it).

## Versions 0.116.0 and 0.117.0, moved on 2026-12-31
- 0.117.0 (27 Dec): the lowering log also has the overshoot after a heating stop, inside the band too (owner asked).
- 0.116.0 (27 Dec): the lowering log also has raises and every time outside the band with "avoidable?" (owner asked).

## Versions 0.114.0 and 0.115.0, moved on 2026-12-31
- 0.115.0 (27 Dec): calm control per heating window (`heatwindow.py`), the owner's idea, under trial. One frequency from defrost
  to defrost, learning per situation, steady supply setpoint, no speeding up before hot water. Its account runs while off, too.
- 27 Dec: the CI runs the tests in parallel on four machines and a branch only once (owner asked for faster builds); no new version.
- 0.114.0 (26 Dec): presence (`zone.home`), asked for by the owner, under trial. He switches it on once both phones are in the zone.

## Versions 0.108.0 to 0.113.1, moved on 2026-12-30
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


# Active context

_Last updated: 2026-12-24 (0.110.0)_

## 0.110.0 (2026-12-24) – the heat pump must not stop for nothing
- The owner asked why the supply was cut to 22 °C at 09:31 and wants the heat pump not to stop because of a low setpoint or
  a defrost. Cause: the plan paused for one hour (surplus after the one-time jump of the unexplained heat at the update to
  0.109.0, minimum run over at 09:25); the defrost at 09:47 took the surplus away and the pause was dropped.
- He pointed out that the add-on should foresee the screed's drop in a defrost: right, the plan knew only the average.
- Approved and built, three options under trial, off: `storage_defrost_due`, `storage_min_pause_hours`,
  `hp_gm_no_step_limit`. Standing rule of the owner: always merge the pull request and wait for the build.
- Next: he switches them on; next export: compare expected and taken heat on the card, count pauses under 3 h and rows
  with `step` while the GM should fall; then ask for the release.

## 0.109.1 (2026-12-24) – band message only for the band; does the band pay, fires, features under trial
- The owner asked about the band violations reported at 23:52 and 01:07. False alarm: the plan had used 0.004 to 0.02 K·h
  of its planning reserve and stayed 0.03 to 0.04 K above the edge. Status, texts, log and evaluation corrected, plan and
  control unchanged. He had changed the lowering from 0.2 to 0.1 K on 23 Dec, which brought the planning line to 0.05 K.
- He asked whether lowering and raising make sense at all: yes, but small, and most of it is PV (tables in learnings).
  Advice: keep 0.1 / 0.2 / 0.5.
- He asked whether the features under trial are set correctly: yes. Only `two_node_profile_observer` is to be switched on
  after the update; the rest stays unchanged for about a week.
- He asked whether pausing during a fire makes sense and the restart is in time: yes, on all 7 fires of December (table in
  learnings). Weak point: the upstairs bathroom gets colder. Nothing changed; look again after two or three more fires.
- Next, with the export in about a week: where the gain between plan (21.78 €) and measurement (4.02 €) is lost (forecast,
  higher compressor power, execution); new fires (upstairs bathroom, `fire_forecast_ramp`); ask for the releases
  (`import_areas` is ready from the data's point of view).

## 0.109.0 (2026-12-24) – unexplained heat: 14 days of replay, daily pattern in the observer
- The owner sent the export of 21 to 24 Dec and asked how well the last improvements work. Working: start sensor (his new
  template), import separation, fire heat, room forecast (0.02 to 0.06 K after 8 h since 0.108.1). Two errors in the
  unexplained heat: the 72-h replay of 0.108.1 kept 55 % of its start value (my design error), and the daily pattern is
  taken out of an estimate that never contained it (since 0.43.0).
- Fixed: replay over 14 days with a freer start (straight, belongs to `two_node_disturbance_keep`). New under trial:
  `two_node_profile_observer`.
- Advised: update, switch on *Entwicklung → Tagesmuster im Beobachter*, send an export after about a week. The unexplained
  heat jumps once from about −0.06 to +0.11 kW, intended.
- Next: compare the 0.99.0 features only with days after this update, then ask for the release of each feature under trial.
  Look at the pattern as delayed sun heat (it helps on sunny days, 4 h 0.115 against 0.122 K, and hurts on cloudy ones, 8 h
  0.146 against 0.136 K). `disturbance_forecast` = `off` was better partly because of the error above; judge it again later.

## 0.108.2 (2026-12-23) – edge cases: failed sensors, exchanged sensors, new parameters
- The owner asked for a deeper review of cases like 0.108.1 ("examine all possibilities, fix all bugs"). 15 fixes approved
  as a plan, straight to their place, no new options. Control identical to 0.108.1 without such an event (40 cycles).
- `tests/test_edge_cases.py` is the standing check (closed loop, outage × moment, parameter × moment). A new sensor input
  or learned value belongs into it.
- On his export (23 Dec 15:15) the first cycle does only the one-time repair of 0.108.1 (−0.42 to −0.03 kW), nothing new.
- Next: unchanged – the owner installs 0.108.2 and sends an export after the first night (points under 0.108.1).

## 0.108.1 (2026-12-23) – unexplained heat after a parameter change
- The owner asked why the heating curve was cheaper again (3.27 € against a plan of 3.89 €). Cause: "apply choice" of 0.108.0
  relearned the fireplace (k 2.02 to 2.68 kW) while a fire burned; `Observer.transfer` put −0.58 kW into the lasting part.
  Repaired with his export: plan 2.89 €, 51 instead of 64.5 kWh.
- He then asked for the general case (any parameter, by hand or by the fit, while heating, fire or PV): replay over 72 h.
- The separation of 0.108.0 worked: `separated` = house, pv, fireplace, nothing pending, store from 13 Nov, 13 fires.
- Next: export after the first night with 0.108.1. Check the row with `observer_transfer.hours`, `dist_slow_kw`, k at
  t0 40 °C, and compare the 0.99.0 features only with days after this update.

## 0.108.0 (2026-12-23) – CSV import per area, under trial
- The owner wants to keep the import for the heat pump and separate the rest; what is separated must learn from existing
  Home Assistant data within the 60 days only. `import_areas` on the page "Entwicklung", off.
- Advised: switch it on, keep heat pump, hot water and statistics, separate house model, PV and fireplace; do not press
  "Import entfernen" (it drops the long heat-pump history).
- Next: export after the first night. Check `separated` and `pending` in `state/import_manifest.json`, the store's start
  (13/14 Nov), the number of fires (about 11) and that the heat-pump profiles kept their hours.
- The separation rebuilds the store once more: the comparison of the 0.99.0 features counts from after it.

## 0.107.0 (2026-12-23) – fireplace learned and planned right
- The owner asked whether the fireplace's heat is learned per room correctly, above all for the plan. Cause found: the
  store still used the import's room temperature up to 5 Dec, because the hand-over of 0.106.1 was never searched there.
- Next: the owner sends an export after the first night. Check `import_handover`, `state/import_manifest.json`, k (expected
  about 2.7 kW), and that room, outdoor and supply equal Home Assistant from 13 Nov on.
- `fire_forecast_ramp` waits for the owner's release after some fires; advised to switch it on.
- The new data rebuild falls into the comparison of the 0.99.0 features: compare only days after it.

## 0.106.2 (2026-12-23) – expected savings always for 24 h
- The owner asked why the expected saving had turned negative and decided: savings are always computed and shown for
  24 h, also with a 48-h plan. Display only; plan and control are unchanged.
- Told the owner: green (against C) falls before hot-water charges and may be slightly negative now.
- The owner's export of 23 Dec has `sun_season` and `two_node_disturbance_keep` both on; advised to switch `sun_season`
  off until the comparison is done, otherwise the two effects cannot be told apart.

## 0.106.1 (2026-12-23) – Home Assistant comes before the import
- The owner asked to decouple the CSV data from the model. Now each sensor uses Home Assistant from its first own
  value on (owner: 14 Nov 2026, recorder keeps 10 years), the import only before; the page warns on differences.
- The owner still has to: set the PV column to "do not import", press apply once, enter 10 and 5 kWp. Best before
  switching on `two_node_disturbance_keep` and `two_node_fit_heat_balance`, so that their comparison sees right data.
- After that the store has PV only from 14 Nov; `sun_season` months before that disappear from its table.

## 0.106.0 (2026-12-22) – sun heat without PV, under trial
- `sun_without_pv` on the page "Entwicklung", off. The owner has PV: switched on, only the comparison on the card is of
  interest, the control is identical (checked over 40 cycles).
- With this the four packages of the review are done. Five features wait for the owner's release:
  `two_node_disturbance_keep`, `two_node_fit_heat_balance`, `setup_guide`, `pv_forecast_formats`, `sun_season`; plus this one.
- Next: export about a week after the 0.99.0 features were switched on; whole December for the README in January.

## 0.105.0 (2026-12-22) – yearly course of the sun heat, under trial
- `sun_season` on the page "Entwicklung", off. Better in each of 8 months on the owner's data; no data for summer.
- The owner switches it on only after the comparison of the 0.99.0 features; release at the earliest after spring.

## 0.104.0 (2026-12-22) – PV size in the assistant, hardware, honest savings
- First of three releases for the rest of package 4 (plan approved by the owner). `solar.py` is the shared
  geometry; assistant asks for PV south/east/west and north.
- Next: 0.105.0 yearly course of the sun heat per kW PV (`sun_season`, under trial, off), 0.106.0 sun heat
  without PV (`sun_without_pv`, under trial, off). The owner switches nothing new on before the comparison of
  the 0.99.0 features is done.
- January: replace the 20 days in the README by the whole December from the owner's next export.

## 0.103.0 (2026-12-22) – guided setup and more PV forecasts, both under trial
- `setup_guide` and `pv_forecast_formats` are on the page "Entwicklung", off by default. With this the
  approved plan of three releases is done.
- Not tested: a real Home Assistant, a real Solcast account, the Forecast.Solar action.
- Next: the owner tries both and sends an export about a week after switching on the 0.99.0 features;
  then ask for the release of each feature. The rest of package 4 only with the owner's go.

## 0.102.0 (2026-12-22) – sensor picker, order of the expert options, German guide
- All 35 entity options FloorTwin reads can be picked in the setup check (`web/sensors.py`); optional ones
  by topic, with a note when FloorTwin cannot read the entity.
- Expert options: twelve groups, often used / fine tuning, search and "changed only". Rule and test: no
  option without a group.
- `floortwin/DOCS.de.md` is maintained together with `DOCS.md` (`tests/test_docs_de.py`).
- Next: 0.103.0 with the guided setup and more PV forecast formats, both on the page "Entwicklung".

## 0.101.0 (2026-12-22) – security points, automation in shadow mode
- Owner approved a plan of three releases: 0.101.0 security (port 8099 off by default, no access to
  other add-ons) and the automation fix; 0.102.0 more sensors in the picker, order of the expert
  options, German add-on documentation; 0.103.0 guided setup with the `mode` switch and more PV
  forecast formats, both first on the page "Entwicklung".
- None of it changes control, model or plan, so the owner's trial of the package 2 features stays valid.
- Owner has to replace the heat pump automation once more, and enter 8099 again under Network if they
  use the direct port.
- After that, with the owner's go: rest of package 4 (sun without PV, PV size in the assistant, minimum
  hardware, savings of a whole month in the README).

## 0.100.0 (2026-12-22) – fallback follows the learned heating curve
- Owner: the fallback of the example automation must not be a fixed value but the learned heating curve
  at the current outdoor temperature. New `sensor.floortwin_heating_curve`; example in `DOCS.md`
  rewritten, message moved to a second automation. Owner has to replace the automation in Home Assistant.

## 0.99.0 (2026-12-22) – package 2, two features under trial
- Owner approved package 2: `two_node_disturbance_keep` (convert the unexplained heat at a change of
  the parameter set) and `two_node_fit_heat_balance` (second set, `heatbalance.py`). Both are off by
  default and stand on the page "Entwicklung" with live results.
- Advice given to the owner: switch the first on right away; let the second run along for 2–3 nights,
  look at the comparison, then switch it on, not on the same day. Export after about a week.
- Next: judge both on that export, then ask the owner for the release (target: expert settings, model
  group). Check there: supply in frost (about +0.5 to +0.9 K at −10 °C expected), planned
  against delivered heat, time below the band, error after 4 h.
- Owner's rule for the fit: the parameters must match the house. If the house needs more heat or a
  higher supply, that is right; do not choose weights so that the cost looks good.
- Packages 3 and 4 still wait for the owner's go.

## 0.98.0 (2026-12-22) – fresh-eyes review, package 1
- Owner asked for a review as if the add-on were unknown (ease of use, physics, mathematics, start).
  Rating: physics and mathematics good, start for newcomers weak. Plan with 24 points approved;
  package 1 is done: fit deadlock, fit without a heat meter, `auto` by default, setup warnings,
  watchdog and a fail-safe example automation.
- Owner's rule: every new feature starts on the page "Entwicklung", off by default, and moves to its
  permanent place only after the owner's release (`development.py`, CLAUDE.md, `test_development.py`).
- Next, not started, each needs the owner's go: package 2 = daily energy balance for U in the fit and
  the uneven speed of the disturbance (both start on that page); package 3 = guided setup, more
  sensors in the picker, more PV forecast formats, `mode` switch, order of the expert options, German
  documentation; package 4 = sun without PV, PV size in the assistant, port 8099 off, no access to
  other add-ons' configuration, minimum hardware, savings of a whole month in the README.
- Floor covering in the assistant: tiles 10.8 W/(m²·K) is only the surface; left as it is until there
  are measurements of a house with tiles.
- Owner should replace the heat pump automation (old example has no age check) and switch on the
  add-on's Watchdog.

## 0.97.1 (2026-12-22) – option moved
- Owner asked to move `disturbance_forecast` from "Sonstiges" to the model group in the expert
  settings (`settings.EXPERT_GROUPS`). New option prefixes need a group there.

## 0.97.0 (2026-12-22) – plan vs actual: disturbance option, missing heat logged
- Owner asked how plan and actual compare and whether it can be improved
  (`storage_comfort_reserve_k` is 0.05 again). Room error 0.05/0.10/0.11/0.13/0.15 K at
  1/4/6/12/23 h; outdoor forecast 1.0–1.3 K from 4 h on in the second week (the weather service is
  the limit); plans ask about 9 % more heat than is delivered.
- Plan approved by the owner: leave the disturbance out of the plan, but keep the old behaviour as the
  default if the second week got noticeably worse. It did (1.3 → 2.7 h below the band, same cost,
  small but repeated with shifted starts), so `disturbance_forecast` defaults to `fade`.
- The missing heat is learned and checked daily, logged only (`missingheat.py`).
- Open question for the owner: switch `disturbance_forecast` to `off` or not.
- Next: export after 5–7 days, best with frost. Check reserve 0.05, the 0.96.2 shared hours, the PV
  factor and `missing_heat.json`. Decide then whether the correction is used, maybe only a share
  (`best_share`: 0.5 at 12 h, 0.7 at 24 h in the offline replay).

## 0.96.2 (2026-12-22) – hours shared with hot water
- Owner asked for a sweet-spot chart (net COP with defrosts per frequency and outdoor temperature)
  and then whether the storage plan avoids the bad ranges. It does since 0.55.0, except in hours
  shared with hot water: their maximum heat was cut, the pieces of the cost curve were not. Fixed in
  `storage.plan` (one row per piece) and in the reported cost (`_shared_electricity`).
- Next: with a new export, check that shared frost hours are planned below ~60 Hz.
- Open question: on 11., 12. and 20.12. the pump ran shortly at 71–74 Hz with a frequency limit of
  37–47 Hz, twice right before a defrost. Cause unknown (1–2 log rows each).

## 0.96.1 (2026-12-22) – hot water does not wait for the room
- Owner asked whether mandatory DHW can wait while the room is below the band. It can (window), but
  offline it changes the violation by only 0.01 K·h. Found: the 0.37.0 comfort check could not act
  since the 0.55.2 lock; removed, docs corrected, no change in control.

## 0.96.0 (2026-12-22) – PV forecast corrected per hour
- Owner asked why the lower band was violated on 22.12. (export 08:42). Analysis: room up to 0.05 K
  below the edge 07:56–09:39 local. Causes: comfort reserve set to 0 (plan aimed at the edge), a
  night loss jump (disturbance +0.17 → −0.52 kW, at its limit), the plan accepting the small
  violation to wait for morning PV heat, PV about half the forecast at 8–9 h, a mandatory DHW
  charge at the low point.
- New `pvprofile.py`: factor per local clock hour learned daily (21 days) from raw forecast vs
  measured PV, applied in `forecast._pv_series`. Log column `C.pv_forecast_raw_w`.
- Advised the owner to set `storage_comfort_reserve_k` back to 0.05.
- Next: check the learned factors on the fit page (older log rows count too).

## 0.95.6 (2026-12-21) – PV band in the charts
- Owner wished the PV band shown and moving like the price band. Plan chart: yellow areas per
  stretch with surplus (history `pv_sur` = the cycle's `pv_surplus_kw[0]`); storage page: band per
  hour (series `shift`), PV band yellow, target dashed. The y axis now covers the band.

## 0.95.5 (2026-12-21) – shifted target in the baseline and the band
- Owner asked whether the wandering band (room shift over the day) is a problem. Control: no. Found:
  the baseline (savings, "ohne Speicher") kept the plain target, the chart band used today's
  target only. Both follow the shift now. Owner kept the band −0.1/+0.3 K (no "mean on target").

## 0.95.4 (2026-12-20) – line patterns in the legends
- Owner: solid and dashed lines looked alike in every legend. `chart()` now wraps `setOption` and
  `legendIcons` gives each legend entry a dash, dot or bar icon from the series' `lineStyle.type`;
  the HTML legend of the plan chart uses CSS dashed/dotted marks.

## 0.95.3 (2026-12-20) – balancing bottleneck explained
- Owner asked why the balancing recommendation throttled 15 circuits. Goal `equal`, K2 coldest
  (−0.21 K rel) and fully open: only throttling the others helps. Not a bug; the page now names
  the bottleneck. Owner may switch to `open` or `balanced`.

## 0.95.2 (2026-12-20) – room tile shows the set target (released)
- Owner asked why the room tile showed "Ziel 22,5" with `input_number.soll_rt` 22.3. Cause: room
  control active, reference sensor 22.77 vs weighted room mean 22.43 (own offsets), shift +0.2 K.
  Correct behaviour; the tile now shows the set target next to the shifted one (`now.target_set`).

## After 0.95.1 (2026-12-20) – phone notification example
- The owner asked for a phone push automation; `floortwin/DOCS.md` now shows it in the current
  syntax (`triggers`/`actions`), with a restart guard and without short outages. Docs only, goes
  out with the next release.

## 0.95.1 (2026-12-20) – Review package F: module review
- 0.95.0 pushed.
- Reviewed DHW, hpdrive, freqlimit, dfprofile, stats, fit, balance, rooms, influx_import against
  empty data, NaN, the daylight-saving change, restarts and missing sensors.
- Fixed: `nan`/`inf` states, a defrost cycle without outdoor temperature (stuck learning), the DHW
  window on the change day, a DHW charge ending during a gap, PV during the DHW preheat, import
  times without a zone (now local), the valve course across the change.
- Clean: hpdrive, freqlimit inputs, stats day bounds, balance units, empty-data paths of rooms,
  fit, stats.
- Review packages A–F are done. Next: owner feedback on 0.93–0.95 (Standard view on the phone,
  setup check, household sensor); open ideas: the statistics and the expected-power sensor could
  use the learned household; the afternoon gain curve stays in UTC.

## 0.95.0 (2026-12-20) – Review package E: model inputs
- 0.94.0 published (CI green).
- P1 shipped: the forecasts take the learned sun-protection course per hour of day (28 days,
  PV-weighted, learned by the nightly fit into `sun_profile.json`); the state of now holds 1 h.
- P2 shipped: household profile per hour of day from `household_power_entity` (EWMA in the state
  file, ≈ 14 days), home battery filled first (`battery_soc_entity`, `battery_capacity_kwh`,
  `battery_charge_max_kw`). No owner data for it yet (no household sensor in the log).
- P3 dropped (≤ 0.02 kW, owner's uw = 0).
- Both profiles use Home Assistant's time zone (`location.tz()`), so the hour of day follows the
  daylight-saving change.
- Next: package F, review of DHW, freqlimit/hpdrive, dfprofile, stats, fit, balance, rooms,
  influx_import with edge-case tests; findings as patch releases.
- Open: owner sets `household_power_entity` (and the battery options if the EOS battery should
  count); the statistics and the expected-power sensor keep the fixed household value.

## 0.94.0 (2026-12-20) – Review packages C+D: first setup, one import area
- 0.93.0 published (CI green).
- Setup check `web/setup.py` on Einstellungen (first card) and as an overview card when a point
  is red. States live from Home Assistant when the dashboard has the Supervisor token, else from
  `health.json`. The sensor picker writes the basic sensor options through the Supervisor.
- Output follow check needs `hp_supply_setpoint_entity`; the cycle row now has `hp_setpoint`
  whenever that option is set (before: read only in shadow).
- One upload: fit grids are recognised by their header (`ts` first, `ok`, `RT`) and moved to
  `seed/`; the seed card is gone. The legacy takeover shows only as a check point when found.
- Owner's export: all sensors green with the cycle values; the cycle point is red only because
  the export is hours old.
- Next: 0.95.0 packages E+F (sun-protection profile, household/battery in PV surplus, wind on the
  simulated room, review of the remaining modules).
- Open: owner sets `hp_supply_setpoint_entity` to see the follow check; looks at the check after
  the update.

## 0.93.0 (2026-12-20) – Review package B: Standard / Experte
- 0.92.3 published (CI green, ruff step passed in CI).
- Toggle in the header, stored in `localStorage["ft-level"]`, Standard by default; standard pages
  have at most two charts (plan 2, statistics 2, heat pump and hot water 1).
- Overview figure "Im Komfortband · 7 Tage" from the log. Owner's export, last 7 days: 96 % in the
  band −0.2 … +0.5 K, 3.4 h below, 2.4 h above; the old ± 0.2 K view gave 56 % for the same days.
- Next: 0.94.0 packages C+D (setup checklist, sensor picker, automation example, one import area).
  Idea for C: the setup preview (parameter table, two charts) could fold away in Standard.
- Open: owner checks the pages on the phone in Standard after the update.

## 0.92.3 (2026-12-20) – Review package A: fixes
- Owner asked for a full review (control, imports, dashboard usability, first setup, bugs,
  physics) and a Standard/Expert toggle. Plan in German, approved: packages A–F, one release each.
- Owner's answers: toggle per browser; room sensor away → heating curve after 30 min; output stays
  a sensor (automation example in the docs); `target_outlet_temp_entity` keeps its default.
- A (this release): valve heat at the screed in every forecast (B1), heating curve without room
  (B2), last outdoor value for 6 h (B3), max 0 kW caps the demand (B4), ruff clean-up plus CI step
  (B5), the row without storage shows no hour counts (B6).
- Next: 0.93.0 package B (Standard/Expert toggle, at most 2–3 charts per standard page, an
  "in band" figure on the overview), then 0.94.0 C+D (setup checklist, sensor picker, one import
  area), then 0.95.0 E+F (sun-protection profile, household/battery in PV surplus, wind on the
  simulated room, review of the remaining modules).
- Open: compare the 4-h prediction on "Modell & Fit" before and after the update (valve days).

## 0.92.2 (2026-12-20) – Comfort judged against the variant's own band
- Owner: count not the hours 0.1 K below the target, but the hours below the lowering a variant
  uses. Owner also asked where the 0.1 came from: it was a fixed threshold chosen in 0.92.0
  (`COMFORT_DEV_K`), not an option or a measured value.
- `planeval.comfort(devs, lower_k, upper_k)` with 0.02 K tolerance; the run without storage keeps
  the target itself.
- Next: owner reruns the comparison on the storage page after the update.

## 0.92.1 (2026-12-20) – MQTT display and wrapping tables
- Owner's screenshots: the expert settings said REST although FloorTwin appears as an MQTT device
  in Home Assistant, and the MQTT table hid the option names on the phone.
- Cause 1: the dashboard process never holds the MQTT link. The control loop now writes
  `mqtt_status.json`, and the dashboard reads it.
- Cause 2: CSS specificity, `table.t td` set nowrap over `td.wrap`.
- Next: owner checks the green MQTT pill after the update.

## 0.92.0 (2026-12-20) – Pre-heating, lowering or both
- Owner asked whether pre-heating already acts as a reserve and whether pre-heating only or lowering
  only is cheaper than both (PV pre-heating always on). Also asked which of the two actual bars in
  the cost chart counts.
- Model replay of December (perfect forecast): both 17.24 €, lowering only 15.93 €, pre-heating only
  12.55 €, compromise 0.3/0.1 14.62 € with 5 instead of 95 hours more than 0.1 K below target.
- Recommended to the owner: `price_cheap_offset_k` 0.3, `price_expensive_offset_k` 0.1 (defaults
  stay); the storage page can now replay these variants itself.
- Next: owner tries the compromise for 2–3 weeks; compare timing gain, charging loss and hours
  below target on the statistics page.
- Open question: the model says 17 € for December, the measurement 3.27 € – how much of the gap is
  forecast error and how much execution (heat delivered against heat planned)?

## 0.91.0 (2026-12-20) – Why the storage saves little against C
- Owner asked why the storage saving against C is so small (3.07 € in 18 days of December).
- Analysis on the export: timing +6.95 €, charging loss −3.67 €; a loss-free bound of 29.37 €; the
  plans expected 16.99 €. Causes: small price spreads after 8.12. (3–8 ct), little headroom in
  frost (≈ 4.2 kW against 2.5–3.5 kW for C), catching up in dear hours after a forecast 1–3 K too
  warm (4.12.). Hindsight of the replay was a minor part (3.07 → 3.27 €).
- Landed: fair C replay with the forecast, saving split + bound + planned saving on the statistics
  page, expert option `storage_reserve_k_per_k` (off).
- Next: owner looks at the new card for a few weeks; if catch-up days stay costly, try
  `storage_reserve_k_per_k` 0.02 and compare timing gain and charging loss before and after.
- Open question: is the charging loss mostly COP and defrost, or screed losses? A per-hour split
  would need the plan's own electricity per hour in the statistics.

## 0.90.0 (2026-12-20) – Statistics: three variants, one electricity model
- Owner: the December savings (0.70 € against C) looked wrong; expected about 2 € a day against
  the heating curve. Found: 2.12. replay without log energy (−5.28 €), C and actual over different
  hours, a curve that met the real gains, C and curve electricity from FloorTwin's day COP.
- Owner's definitions (productContext) now drive the statistics and the plan's curve cost.
- Export check after the fix: December 3.07 € against C over 18 days, 49.88 € against the curve
  (about 2.6 € a day); 2.12. C 45.9 kWh.
- Next: owner checks the page; consider `fixed_price_eur_kwh` for the months before 1.12.2026.
- Open question: savings against C stay small (≈ 0.17 € a day); the plan forecast said 0.3–2 € a
  day. Worth a look at forecast against realised storage gains.

## 0.89.0 (2026-12-20) – Outages: sensor health, notification, fast re-publish
- Owner simulated a power cut (WLAN and heating control off for a short time) and asked whether
  FloorTwin handled it. Nothing wrong was sent; see learnings for the timeline.
- New `health.py`: every input (options, return valves, circuit sensors) is checked each cycle;
  events failed / recovered / short / ha_unreachable go to `sensor.floortwin_notification`, to
  `notify_service` when set, and to Diagnose → Sensoren (with 7-day history counts).
- Fast re-publish after an HA restart (`needs_rerun`), retry 60 s after a network failure.
- An unavailable heating control now gives status 4 (missing sensors) instead of 6.
- Next: owner sets up the phone push (automation or `notify_service`) and enters the MQTT broker;
  watch whether the events are useful or too noisy (CONFIRM_MIN = 5 min).
- Open question: should short outages (below one cycle) be pushed at all, or only counted?

## 0.88.1 (2026-12-19) – Expert settings load again
- Owner: the expert card showed "No module named 'yaml'" (also the reason the settings failed a few
  days ago), so the MQTT broker could not be entered. pyyaml added to requirements.txt; a test
  checks every third-party import against the requirements.
- Next: owner enters the NibePi broker under expert settings → MQTT.

## 0.88.0 (2026-12-19) – Own sensors via MQTT discovery
- Owner: HA said `sensor.floortwin_dhw_go` has no unique ID; every output sensor should run
  properly in HA. REST states (`POST /api/states`) never enter the entity registry.
- Own `sensor.*` outputs now go over MQTT discovery (device FloorTwin, same ids, retained, last
  will). Shared `sensor.ml_heating_*` stay on REST (owner's choice).
- Owner's broker is external (see productContext): enter host, user and password under expert
  settings → MQTT after the update; the Supervisor service is only the fallback.
- Next: confirm on the owner's HA that the ids stay without `_2` and the settings dialog opens.

## 0.87.5 (2026-12-19) – Room live filter: steady snap; smoothed values on the page
- Owner reported Bad OG at 23.3 °C after a hot shower and asked how to filter fast rises and drops
  (like airing, reversed). The control already used the filtered deviation (shift 0.07 → 0.06 K);
  the page showed the raw weighted error (+0.21 K). The weak spot was the snap after 6 cycles.
- Snap now needs the last 6 measurements steady (std < 0.05 K). Offline 47 → 8 snaps, same MAE.
- *Diagnose → Räume* shows the smoothed values first, measured beside them (owner's choice).
- Owner: the reference rose that day from occupancy after a day away; the main control stays.
- Next: watch Bad OG and SZ after showers and airing; no further filter planned.

## 0.87.4 (2026-12-19) – Room control active; screed − return card removed
- Owner switched `room_control_mode` to active on 19.12. 14:40 local. Since then `target_eff`
  22.36–22.39 (shift +0.06…+0.09 K, not limited); WZ −0.16 K and Küche −0.12 K (weight 2) pull.
  Visible on Status (target 22.4), Räume (target for the reference sensor) and Verlauf.
- Owner asked whether screed − return depends on the outdoor temperature with PV and price
  removed (numbers in learnings): weak, about 0.015 K/K, ramp of the return stronger. The owner
  asked to remove the fit-page card; done, s0 stays one value.
- Return over the outdoor temperature checked: measured −0.13 K/K, the model's steady state
  −0.12 K/K; no change (numbers in learnings).
- Next: compare the room control over 2–3 days (weighted error, comfort in WZ/Küche).

## 0.87.3 (2026-12-19) – False smallest frequency after a defrost
- Owner asked why the heat pump stopped at 00:02 although the plan ran through the night
  (export 18.12. 23:34Z). Cause: defrost 23:30, the minute loop ended its recovery when the NIBE
  passed the 25-Hz cap while ramping, then the post-defrost 48 Hz (settled 5 min) became
  floor[0 °C]. The plan's smallest heat rose 1.6 → 3.1 kW above the 2-kW demand; the MILP paused
  00:30–03:30.
- Done: no floor within 20 min of a defrost in `freqctl.tick`; plausibility (≤ 6 Hz above a colder
  step within 5 K) in both learners; stored implausible steps skipped and removed.
- Owner asked for a general rule against such gaps in the limit: `at_cap` keeps the lowest
  frequency run settled at a low cap per 1-°C step for 6 h; ≥ 2.5 Hz above it at ±1 °C is a gap,
  never a floor (both learners).
- Next: watch the next nights for `floor_rejected` entries.

## 0.87.2 (2026-12-18) – Heizkreise page names the balancing source
- Owner asked how Heizkreise and Räume relate with daily means selected and room control in
  shadow. Answer: independent; the source changes only the flow recommendation, shadow still
  learns the room models, only mode off stops them.
- Done: source line on *Heizkreise* (`room_source` option/used/note pending or too_few_days),
  daily-mean column header plus night column, switch requests a balancing run.
- Next: owner checks the line after the next evaluation.

## 0.87.1 (2026-12-18) – Balancing card visible before its data
- Owner saw no new table on *Räume* after the update: `balance_input` comes only with the next
  room fit, and the card was hidden until then. Now the card always shows, with a reason line
  (`status` pending / mode_off / no_days / ok).
- Next: owner presses *Fit jetzt* (or waits for the night), then compares the sources.

## 0.87.0 (2026-12-18) – Physical room models checked, room models as balancing input
- Owner asked for absolute physical parameters per room and sent the circuit history
  (HV CSV 01.09.–08.12.); then asked whether either model helps the circuit balancing.
- Offline result: physical two-node per room (measured circuit heat, RL as screed) gives plausible
  R and Cs, but the coupling to the house dominates and U per room is not identifiable; forecast
  worse than the relative models in 8 of 11 rooms, so no physical per-room model is built.
- The flow change of 08./09.12. was too even to test or learn the balancing coupling g.
- The relative room models give a quieter balancing input (corrected daily means). Done: nightly
  `balance_input` in `rooms_model.json`, option `balance_room_source` (nights default |
  room_model), comparison table and switch on *Diagnose → Räume*.
- Next: owner compares the table, then switches to room_model; to learn g a deliberately uneven
  flow change is needed (one room clearly throttled or opened).

## 0.86.0 (2026-12-18) – Room models: PV by time of day, recency, ±3 K guard fix
- Owner asked whether rooms react differently to PV (yes, own coefficient per room) and then asked
  for a morning/afternoon split plus an analysis of the poor room models.
- Analysis (export 18.12., room grid 19.10.–18.12.): data quality fine in all rooms.
  Ankleide/WF failed only through the 0.85.1 path clip (absolute ±3 K, room sits at −3.7 K).
  Flur EG and AZ hardly move against the reference; "stays as now" is the right model there.
- Done: path clip around the start value, recency weight (half-life 14 d), PV split per room
  where ≥ 2 % better, acceptance only ≥ 2 % below constant, `am` column in the horizon inputs.
  Offline on the export: Ankleide/WF accepted (0.183 vs 0.204), K2 and K3 split (morning
  +0.070 / +0.037 K/h per kW), Flur EG and AZ constant.
- Next: as before – shadow days, export, then `active`; look at the PV split again in spring
  (December PV ≤ 3 kW).

## 0.85.2 (2026-12-18) – Review of the 7-day export, robust room live state
- Owner's export 18.12. 15:18 (11.–18.12.): control fine (room 21.96–22.95 at target 22.3, below
  the band only 13.12. and 16.12., plan ok 921 / band_violated 153 mostly DHW or defrost). Room
  models v2: 9 of 12 accepted (left out: Ankleide/WF, AZ, Flur EG), coefficients physically
  plausible; 3-h live MAE model vs constant e.g. WZ 0.071/0.142, Bad OG 0.074/0.137.
- Found: `rooms_live` kept the states of the faulty 0.85.0 model (WZ −2.84, Bad OG +2.83,
  Ankleide up to +9 against −3.6 measured); shift pinned at +0.5 for hours (shadow only).
- Done: state reset per room on a new model epoch (`fitted_at`), snap to the measurement after 6
  cycles more than 0.5 K away, accepted models refitted on all rows. Replay of the export: all
  poisoned rooms back at the measurement after 6 cycles.
- Next: 1–2 more shadow days, an export, then `active`. Owner to check the Ankleide/WF sensor
  (−3.6 K against the reference).

## 0.85.1 (2026-12-17) – Room model units, room files in the export
- Owner's export 17:57 after a manual fit: room forecasts −18 / +14 K in 3 h, target_ref stuck at
  +0.5 K (shadow, no effect). Cause: heat P divided by 1000 twice (details in learnings).
- Done: heat in kW, model version 2 (old models ignored), input range clip, path clip ±3 K, room
  files in the export.
- Also seen: WZ and Küche show identical values (same sensor? owner to check); Ankleide/WF
  offset −3.5 K in the setup starts clipped to −2 K (weight 0). Rest of the control fine on
  17.12. (room 22.20–22.80, start hold 7 cycles, no comfort start needed); manual fit only
  updated s0 (val MAE 4 h 0.0695 K).
- Next: owner presses *Fit jetzt* or waits for the night, then an export after 1–2 days.

## 0.85.0 (2026-12-17) – Own target offset per room
- Owner: every room should have an offset to the global target. Chose an own offset for the room
  control (start value: the setup's target offset; balancing unchanged), range ±2 K.
- Done: `rooms_offsets.json`, `rooms.offsets()`, `target_shift(off=…)`, room target and deviation
  from it in the row, `weighted_error_k`, offset column on *Diagnose → Räume*.
- Next: as for 0.84.0 – an export after a few days in shadow, then `active`.

## 0.84.0 (2026-12-17) – Room models and the weighted room mean
- Owner: rooms the fireplace does not reach cool down with the heat pump off, and a north bath
  cools down with much PV; wants a model per room and control on a combination.
- Owner chose: weighted mean with weights on the dashboard (first test: all rooms except SZ and
  Ankleide/WF), staged (stage 1 relative room models now, stage 2 full physical per-room
  parameters later), everything new on its own page under Diagnose, switchable, running in the
  background first.
- Done: `rooms.py` (nightly room models, live deviations, target shift), `storage.plan`
  `target_shift`, cycle `_room_control`, option `room_control_mode` (default shadow) and
  `room_control_max_shift_k`, page *Diagnose → Räume* with the switch and the weights, sensor
  `sensor.floortwin_room_weighted`. Offline on Oct–Nov all 11 rooms accepted (numbers in learnings).
- Next: after the update, the first night learns the models; ask the owner for an export after a
  few days in shadow (fire evening, sunny day), compare target_ref with the room course, then
  `active`. Set the weights of SZ and Ankleide/WF to 0 if the setup gives them weight.
- Open: stage 2 (full per-room physics, balancing with the dynamic room models) only after an
  offline check with the circuit heat history. Still open from 0.83.1: the settings error text.

## 0.83.1 (2026-12-16) – Einstellungen per section
- Owner after 0.83.0: Einstellungen shows "Keine Verbindung – ./api/settings: 500". With defaults and
  with the owner's exported options all three sections load locally; the cause needs files only the
  live add-on has (import analysis, manifest, live states).
- Done: each section built on its own (error text in the section, traceback in the log; NaN is
  caught too).
- Next: ask the owner for the section's error text or the add-on log line, then fix the cause.

## 0.83.0 (2026-12-16) – Comfort start, no withdrawal of a start under way
- Owner (export 08:26): room fell to 22.0 °C, expected an emergency start. Analysis: the plan rode the
  edge 22.1 on purpose, the NIBE needed about an hour from GM +54 to the start, and the plan withdrew
  the start at GM −105 (numbers in learnings). No airing, model fine.
- Owner chose: trigger on the prediction within the start delay, maximum supply only until the
  start then the soft start, hold a start under way.
- Done: `comfortguard.py`, `start_hold` in the plan, `push_to` in the drive, option
  `comfort_start_enabled`, Status sentence and step *Notstart*.
- Next: check the next cold morning in an export: `comfort_start` rows, start time, room minimum.
- Open: with reserve 0 the plan still plans right at the edge; the comfort start only catches it.

## 0.82.2 (2026-12-16) – Frequency card: limit, plan and measurement apart
- Owner (00:23): limit 27 Hz, plan 30 Hz, heat pump 33 Hz – why? The plan's Hz is for the hour's
  mean heat at the forecast temperature; the limit for this cycle's heat; 33 Hz was the NIBE still
  coming down after a release (60 Hz peak shortly before). The card mixed "3 Hz difference" (limit
  vs plan) with the measured value.
- Done: `freqlimit.track` (last event, minutes above the limit), clearer texts, limit in the overview.
- Next: if the card asks to check the automation (> 30 min above the limit), look at the export.

## 0.82.1 (2026-12-15) – Auto-tune range and recommendation text
- Owner ran the tune over 3 days (it took the planeval range by mistake), got 0 % with 1 start a
  day at every step (0.67 without the store) and asked why 3 days and whether it should be longer.
- Done: own range (7 / 14 / whole log, default 14), coverage line, saving column, remaining time,
  plain text when no step saves a start, reminder after 30 days.
- Checked on the export: 14 days recommend 5 % (0.71 → 0.5 starts/day for 0.04 €/day); the knee
  rule now compares with the best step so far.
- Next: ask the owner for a 14-day tune and its table after the update.
- Open: the log holds only 2–4 weeks, so a season cannot be tuned at once.

## 0.82.0 (2026-12-15) – Storage plan by goals, soft start, auto-tune
- Owner found the six advanced simulation weights too technical and named the goals: lowest cost
  (full power is less efficient), longest runtime, fewest starts; every run must start at the
  minimum frequency and rise slowly. Asked for an auto-tune button. The 14.12. high output was a
  heat-pump fault (it refused hot water), not a planner topic.
- Simulated the goals against 0.81.0 on 01.–15.12. (numbers in learnings), plan approved.
- Done: lexicographic MILP (cost, starts, run hours) with one tolerance, soft start in plan and
  execution, replay on the measured curve, auto-tune job, form with profiles.
- Next: after the update, ask the owner to run *Automatisch abstimmen* over 7 days and report the
  table; watch the first starts in the log (`soft_start` in the cycle row) and the plan solve time
  (about 1 s instead of 0.25 s).
- Open: freqlimit and hpdrive get the capped heat only; a dedicated frequency ramp after a start
  was not needed in the simulation (the NIBE itself runs about 40 Hz for the first 10 min).

## 0.81.0 (2026-12-15) – End user: options, pages, savings, prices, docs
- Owner: "mach mit 0.81.0 weiter" and chose expert options hidden, 5 pages + Diagnose, a generic
  price sensor. Done: `config.BASIC` (26) in the HA tab, the rest optional in the schema; expert
  editor and cleanup on the settings page; nav with five pages and a Diagnose menu, `/api/meta`
  features; one savings number against controller C; `price_entity`; short DOCS.md, full text in
  docs/REFERENCE.md.
- Next: after the update, ask the owner whether the Configuration tab still lists old values
  (then the cleanup button) and whether the new nav reads well on the phone. The review (B1–B6)
  is complete with this release.
- Open: backend texts (why, status, sensor texts) still use the old German label for controller C; only the dashboard labels
  changed, so sensor texts stay stable.

## 0.80.0 (2026-12-15) – Physics items, measured first
- Owner: "mach mit 0.80.0 weiter". Measured on the exports 01.–15.12. before coding (numbers in
  learnings). Adopted: learned PV forecast shift (+45 min), no airing within 2 h after a fire,
  options `heat_carrier` and `floor_min_spread_k`. Dropped with reasons: COP curve below the
  baseline heat (A8), heat-dependent s0 (A10).
- Next: ask the owner for the go on 0.81.0 (end user: basic/expert options, fewer pages, one
  savings number, shorter docs). Watch the fit page line for the PV shift after the update.

## 0.79.0 (2026-12-15) – Correctness release from the full review
- Owner asked for a full review as mathematician, physicist and end user; plan approved with three
  releases, each approved on its own: 0.79.0 correctness (A1–A7, A9, A12, A13), 0.80.0 physics
  (A8, A10, A11, A14, A15, measure on the exports first), 0.81.0 end user (B1–B6).
- Done in 0.79.0: see progress; replay numbers in learnings.
- Next: ask the owner for the go on 0.80.0. Watch after the update: the statistics store rebuilds
  once (version 4), replayed days get the heating-curve replay once, the fit may answer
  `not_significant` more often.
- Open: the forecast's wind loss still uses the current room for the whole horizon (small while
  uw is small).

## 0.78.2 (2026-12-15) – Observer keeps the expected disturbance on a new set
- Owner asked what went wrong in the night 14./15.12. (export 06:44): after a manual fit the
  observer disturbance was reset to 0, the plan coasted 4 h and the room fell 0.06 K below target.
- Done: `dist_start_kw` in params_auto.json, `Observer.rebase(reason, dist_kw)`, fresh mode ends
  after any written run. Numbers in learnings.
- Next: check in the next export that a new set starts near the replayed value and the plan does
  not pause longer than before.

## 0.78.1 (2026-12-14) – s0 guard and s0 by outdoor temperature
- Owner saw "Estrich minus Rücklauf" jump −0.363 → −0.012 K and asked whether mild weather is the
  cause, then whether a regression line over outdoor temperature would be better (last two weeks
  covered −5…+5 °C).
- Answer: mainly the rebuilt store (lower PV from HA); the weather effect is weak and noisy
  (numbers in learnings). Done: guard `s0_worse`, diagnostic `s0_by_weather` on the fit page (removed in 0.87.4).
- Next: watch the fit page card over the coming weeks; a model slope `s0_at` only if |r| ≥ 0.6
  holds and a replay improves the validation days.
- Open: the owner's repo description and topics must be set by hand (proxy blocks the API).

## 0.78.0 (2026-12-14) – English everywhere, new README
- Owner: English in the whole add-on (dashboard to config), language detected from HA: German for
  `de*`, English otherwise; then an attractive English README with benefits, target groups, a
  schematic and that it works without a NIBE heat pump. Owner choices: dashboard = HA profile
  language, else system; sensors follow the system language; a designed SVG; all four target groups
  (underfloor + heat pump, dynamic tariff / PV, data fans, fireplace / stove). Owner also asked for
  example screenshots in the README and new repo topics and description.
- Done: `i18n.py` + `locale/en.json` (German text = key), middleware and header, `i18n.js`
  runtime, all backend texts and `app.js` wrapped, English screenshots, `how-it-works.svg`.
- Next: update the GitHub repo description and topics after the release (owner asked). Owner
  asked how many people use the add-on: GitHub traffic only (no stars yet); an exact count needs
  opt-in telemetry with a server – only on the owner's yes.
- Open: texts stored by background jobs with numbers keep the language they were computed in.

## 0.77.2 (2026-12-14) – Storage horizon 24 vs 48 h
- Owner asked whether `storage_horizon_hours` 48 helps and whether costs and statistics stay right.
  Replay: 48 h gains 0.08 € in 12 days with perfect foresight, solve time ×5 (owner's HA already
  up to 9.9 s at 24 h, MILP limit 8 s). Recommendation: keep 24 h.
- Statistics are horizon-independent; the Übersicht label, timeline title and plan evaluation
  assumed 24 h and are fixed.

## 0.77.1 (2026-12-14) – Rotated log in all views
- Owner (export 14.12. 06:00, import data for heat pump and house removed on purpose): views showed
  data only from 03:30. Cause: the log rotated at 20 MB (02:31 UTC) and web views / export read only
  the current file. Fixed; nothing lost.
- Statistics now start 14.11. (HA recorder): the 0.77.0 rebuild could no longer read the removed
  import. A future rules change keeps such hours. Old hours come back only with the import applied
  again and *Statistik neu berechnen*.
- 0.77.0 check: the rebuild works as intended (numbers in learnings).

## 0.77.0 (2026-12-13) – Defrost during hot water, DHW COP line, COP per hour
- Owner doubted the COP sentence (4.34 in the plan vs 5.0 while heating, one defrost per 6 h). The
  cycle COP is already an energy ratio over the whole cycle (12.45 kWh / 2.87 kWh) and matches the
  measured hourly COP; the sentence now adds the per-hour view (0.36 kWh el per defrost = +0.06 kW
  against 0.45 kW heating electricity at 21 Hz, +13 %).
- Owner: a defrost during hot water counts as hot water (electricity); the screed heat it takes
  counts as heating; night hot water (colder) must cost more than day. Done everywhere (stats,
  observer, interval energies, fit grid, charges, plan cost); DHW COP is a rising line.
- Next: after the update, check the rebuilt statistics (hot-water TAZ up, heating a little down), the
  calibrated `floor_kwh` of the charges and the learned slope (owner data now: 0.064 per K).

## Review 2026-12-13 (no code change)
- Owner asked for remaining potential, the night evaluation per room and the control. Answer: the
  balancing uses the last night hour (slope only as weight), which suits morning comfort; SZ is
  correctly ignored (role "ignorieren"); the 11 throttled circuits come from the goal "equal"
  (spread 0.35 → 0.20 K, supply +0.16 K). Control has no large lever left after 0.76.2. No open item.

## 0.76.2 (2026-12-13) – Airing: measured room after one hour
- Owner asked whether ML could lower the remaining 0.1 K. Offline (ridge, gradient boosting on the
  residual): worse on the held-out week. Live split (log 1.–13.12.): input forecasts barely matter;
  clean windows 0.065 K at 4 h, airing 0.10 K, fires lit after the forecast 0.175 K.
- Owner: fine as long as the control reacts after fires and airing so the room does not get too
  cold. Fires OK; airing was not: the observer ignored the room up to 3 h. Now at most 1 h.
- Next: after the update, check dips in the next export (room below target − 0.2 K after airing).
- Open: owner's `two_node_airing_drop_k` 0.07 K catches normal cooling; 0.15–0.25 K recommended.

## 0.76.1 (2026-12-13) – PV in the charts, wind explained
- Owner (export 13.12. 07:09): PV missing in views and legends; wind not fitted although the data
  are in HA. PV: the charts only showed the surplus (0 in winter); now production and forecast too.
  Wind: the fit ran (share 0.97, mean 2.9 m/s) and put uw at 0; the fit page now says why.
- Next: watch whether uw turns positive once the 30-day window holds cold windy days.

## 0.76.0 (2026-12-12) – Optional wind
- Owner asked to start the optional wind implementation. New options `wind_speed_entity` and
  `two_node_uw`; wind enters as a gain −uw·wind·(room − outdoor) in fit, observer, forecast, cycle
  and plan check; forecast wind from the weather entity, measured value blended in over 3 h.
- Fit check on the owner's grid (Oct 12–Nov 30, validation from Nov 20): uw ≈ 0.0026 kW/(K·m/s),
  validation MAE 4 h −2.3 %, 8 h −4.5 % against the same refit without wind.
- Next: owner sets `wind_speed_entity` and imports the `Wind` column; check after the next nightly
  fit whether uw is accepted and the 4 h error falls.

## 0.75.2 (2026-12-12) – Fair "ohne Speicher" in the statistics
- Owner saw more heat than "ohne Speicher" on 10.–12.12. Cause: the statistics stitched
  `baseline_heat_kw[0]` of successive plans; each plan starts C from the storage-charged house.
  Fix: per-day replay of C from the log (real gains backed out of the room equation, end-state
  correction), standby apart, COP line scaled to the day's measured COP.
- Wind (owner's sensor CSV, Sep–Nov): +0.08 kW per m/s, day error 0.28 → 0.27 kW. Owner chose:
  statistics first; wind as its own release later (wind term in the fit, forecast from
  `weather.home`, only if validation improves).
- Next: after the update check that the replayed C per day is close to the measured heat; then
  the wind release.

## 0.75.1 (2026-12-12) – Heating and hot water apart
- Owner: heat, electricity and TAZ / MAZ / JAZ must be shown for heating and hot water separately,
  everywhere. The stats summary dropped all combined fields; the Statistik page has a Heizen and
  a Warmwasser block; the Verlauf card counts hot-water minutes apart.
- Next: check the split with real data after the update.

## 0.75.0 (2026-12-12) – Heating-curve cost and statistics
- Owner asked for the cost of the heat pump with no controller and no storage, strictly by the
  outdoor temperature along the heating curve (defrost included, no PV, the hour's price), wherever
  the costs with and without storage appear; and day / month / year statistics with savings, heat,
  electricity, hot water and TAZ / MAZ / JAZ.
- Owner chose: the model's heating curve (U·(target − outdoor) − q0); prices stored from now on
  plus the log's plan rows for earlier hours (costs "–" below 90 % priced hours).
- Done:
  - `storage.plan` computes the curve on its own electricity curve;
  - `stats.py` with hourly stores, the log backfill and `summary`;
  - `/api/stats`, page Statistik, the displays, tests.
- Checked locally on the export of 12.12. The export has no electricity entity, so the energy
  history was synthetic (electricity = heat ÷ plan COP).
- Next:
  - after the update: the statistics fill from the import (March) in the background; check TAZ
    against the owner's own numbers;
  - check that the savings against the heating curve look plausible.
- Open: hot water has no heating-curve counterpart (its cost is the same either way); prices before
  the log's start are unknown.

## 0.74.1 (2026-12-12) – Fireplace temperature unavailable
- Owner: the fireplace temperature is unavailable right now; keep the last value and do not count
  the fireplace as off.
- Done: `fireplace.held_temp` + `cycle._hold_fire_temp` (last valid value for 24 h; a burning fire
  follows the learned course), Kamin page and "Warum?" texts, tests.
- Next: check on the owner's log that `fire_temp_held` appears while BT53 is unavailable and that
  the held fire ends by itself.

## 0.74.0 (2026-12-12) – Hot water inside a plan hour, fireplace saving, defrost relearn
- Owner's export of 12.12. 05:54 and question: hot water planned together with heating at noon?
  The plan never does both at once (`Q ≤ p_max·(1 − occ)` was binding: 4.56 × 0.429 = 1.956 kW);
  the hourly mean was drawn on top of the hot-water bar, the plan Hz used the mean (27 Hz instead of
  about 79) and execution drove the mean before the charge.
- Owner asked mid-way: the planned fireplace heat is free and should come off the plan's cost.
  The plan already heats that much less (fire is a disturbance in plan and baseline), so the saving
  is shown ("Kamin spart x €" = fire heat ÷ COP × price), not deducted a second time.
- Done:
  - `freqlimit.rate_kw`, `plan_freqs(occ=…)`, `freq_hz_rate`;
  - `_plan_outlet` drives the rate when `dhw_occ[0]` ≥ 0.1, capped at `max_heat_kw_h[0]`;
  - split strip bar, rate dash on Plan and Speicher, table "(4,56 in 26 min)";
  - `storage.fire_saving`, shown on Übersicht, Plan, Speicher and Kamin;
  - defrost store v4 relearns from `relearn_since` (import start).
- Checked locally on the export of 12.12. (synthetic fire in the newest plan row for the display).
- Next: after the update check that the defrost store is back to about 1300 cycles from March;
  watch the hour before a planned charge (rate driven, room and GM).
- Open: the planner's COP does not see the higher frequency of compressed floor heat in a
  hot-water hour; keep floor heat out of such hours if the owner wants (not asked yet).

## 0.73.0 (2026-12-11) – Defrost state, Kamin page, COP explanation, frequency chain
- Owner's phone screenshot during a defrost: the heat pump box said "aus"; wanted a Kamin tab, a
  short COP calculation in "Warum?" (plan 3.3 against 4.9 while heating) and the exact explanation
  of the icing correction of the frequency under Regelkreis.
- Done:
  - `web/data.hp_state` and `current()`: defrost / hot water in the energy flow, header and
    "Warum?"; values from before the lock instead of "–";
  - page Kamin (moved from Übersicht);
  - defrost profile v3 with heating-phase and defrost sums per cycle, `cop_breakdown`,
    "COP" sentence, column "Heiz-COP"; the store is relearned once in the background;
  - `decide` logs the chain, `freqlimit_texts.hz_chain` on Modell & Fit (③ and ④).
- Checked locally on the export of 10.12. with an appended synthetic defrost-lock row and
  synthetic heating-phase sums (the export's defrost store predates 0.73.0).
- Next: after the update check the relearned Heiz-COP on the owner's data (expected around 4.9 at
  0–2 °C); watch whether the COP sentence reads right.

## 0.72.0 (2026-12-11) – Required compressor frequency in the plan
- Owner asked to show the required compressor frequency wherever it makes sense (plan table,
  charts).
- Done:
  - `freqlimit.plan_freqs`: whole Hz per plan hour from the learned profile plus the limit's
    correction, net heat converted to gross with the defrost profile; no icing;
  - the cycle logs it as `storage.freq_hz` and the plan sensor attribute `freq_hz`; the web view
    computes it for older rows;
  - Plan (right axis + table column), Übersicht strip tooltip, Speicher heat chart (also the
    simulation), Wärmepumpe → Verdichtergrenze "Plan-Hz";
  - checked locally on the export of 10.12. (fallback path, no console errors).
- Next: watch the owner's feedback; compare the plan Hz with the real Hz once logged rows exist.

## 0.71.0 (2026-12-11) – Streamlit and `/legacy` removed
- Owner asked to remove Streamlit and `/legacy` after 0.70.0.
- Done:
  - `app/floortwin/dashboard/` deleted; `run.sh` starts only the web dashboard and the loop; the
    `/legacy` proxy (HTTP and websocket) and the "Altes Dashboard" link are gone;
  - requirements without streamlit, plotly, httpx and websockets (httpx is installed in CI for the
    tests);
  - the frequency-limit status paragraphs existed only in the old status page: moved to
    `freqlimit_texts.py` and shown on Wärmepumpe → Verdichtergrenze;
  - Streamlit page tests removed (AppTest); tests of shared helpers point to the shared modules;
  - docs: page names in DOCS.md now name the web pages (Einstellungen → Einrichtung / Datenimport,
    Modell & Fit, Übersicht, Warmwasser).
- Next: nothing open from the dashboard rebuild. Watch the owner's feedback on the web pages.

## 0.70.0 (2026-12-11) – Wärmepumpe buttons and balancing import/export
- Owner asked to continue with the Wärmepumpe buttons and the balancing import/export.
- Done:
  - `web/jobs.py`: background jobs in the web process, polled via `/api/jobs`;
  - Wärmepumpe: learn now (compressor, defrost), adopt `hp_min_heat_kw`, frequency reset;
  - Heizkreise: export ZIP and raw-data ZIP (ingress only), CSV import flow, start date of the
    first revision; `export_zip` moved to `balance_csv.py`;
  - checked locally on the export of 10.12. (screenshots, no console errors);
  - owner noticed PV missing in the plan: the log row has `pv_surplus_kw`, but the Plan page and
    the strip never drew it; now a line, a table column and a strip mark.
- Next: remove Streamlit and `/legacy` as their own release (dependencies, run.sh, proxy, tests,
  docs, the "Altes Dashboard" link).

## 0.69.0 (2026-12-11) – Status leftovers in the web dashboard
- Second half of the approved plan.
- Done:
  - "Warum?" sentences for the legacy lock and a storage plan that was not executed;
  - `web/status.py` with `/api/status_extras` (switched circuits, daily profile and airing,
    fireplace, glossary); `fire_text`, `valve_lines` and the glossary moved to `status_texts.py`;
  - airing card and fireplace details with "Kamin neu lernen" on Übersicht; "Gelernte Einflüsse"
    and the glossary on Modell & Fit;
  - checked locally with placeholder valve and fireplace entities (the export of 10.12. has no
    valve, fireplace or daily-profile files).
- Next: the Wärmepumpe buttons (learn now, adopt `hp_min_heat_kw`, reset the frequency
  distribution) and the balancing import/export as one release; then remove Streamlit and
  `/legacy`.

## 0.68.0 (2026-12-11) – Speicher page in the web dashboard
- Owner asked to continue with the storage analyses and the Status leftovers (plan approved: 0.68.0
  Speicher, 0.69.0 Status leftovers).
- Done:
  - `web/storage.py` with `/api/storage`, savings, COP map, plan against reality (cached 5 min),
    the ingress-only `POST /api/storage/simulate` and the replay as a background thread;
  - actions `storage_apply`, `cop_relearn`, `storage_replay`;
  - texts and limits shared with Streamlit moved to `storage_texts.py`;
  - page "Speicher" between Plan and Verlauf; a shown simulation freezes the page;
  - clicked through locally on the export of 10.12. (simulate twice, apply into a scratch options
    copy, replay over 3 days).
- Next: 0.69.0 Status leftovers (legacy-lock and plan-not-executed sentences in "Warum?", switched
  circuits, daily profile and airing, fireplace learned curve and relearn, glossary); then the
  Wärmepumpe buttons and the balancing import/export; then remove Streamlit and `/legacy`.

## 0.67.0 (2026-12-11) – Einstellungen and the Heizkreise edits in the web dashboard
- Second half of the approved plan.
- Done:
  - `web/settings.py`: wizard form and preview, import view, mapping validation, upload targets;
  - `web/circuits.py`: `edit_view` and the setup / goal / lock / reading actions;
  - CSV and table helpers moved to `balance_csv.py`, import texts to `import_texts.py` (the
    Streamlit pages import them);
  - uploads as raw `application/octet-stream` bodies (no new dependency);
  - actions take a JSON body; the page does not refresh while a form is dirty;
  - clicked through locally (upload, analyse, mapping save, setup save, reading form).
- Next: port the Speicher analyses (COP map, plan vs reality, savings), the Status extras and the
  balancing import/export; then remove Streamlit and `/legacy`.

## 0.66.0 (2026-12-11) – Modell & Fit in the web dashboard
- Owner asked to continue with Modell & Fit, then Einstellungen (plan approved: two releases).
- Done:
  - `web/model.py` with `/api/fit`, `/api/evaluation` (cached 5 min) and the ingress-only
    `/api/export`;
  - actions `fit_now`, `compare_run`, `fit_window_long`, `fit_window_short`;
  - cards on the Modell & Fit page; checked locally on the export of 10.12.;
  - fixed the valve note of the fit headline (it said "too few hours" when the 0.59.0
    significance rule had kept kv).
- Next: 0.67.0 Einstellungen (wizard with preview, data import with multipart uploads, seed
  upload, Heizkreise edits); then the Speicher analyses and Status leftovers; then remove
  Streamlit.

## 0.65.0 (2026-12-11) – Heizkreise and Warmwasser in the web dashboard
- Owner checked the overview with the fire burning: it fits. The header time matched the PC
  clock, so the pause hours follow local time (open question closed).
- Fixed two "Warum?" texts seen in the owner's screenshot ("läuft 0 Hz"; a pause starting now
  had no end).
- Done:
  - Heizkreise and Warmwasser pages;
  - the first write buttons as ingress-only JSON actions (`/api/action/<name>`);
  - checked locally on the export of 10.12.
- Next: Modell & Fit (fit, evaluation, export) + Einstellungen/Import, with the remaining
  Heizkreise edits (new reading, lock nights, goal, setup); then remove Streamlit.

## 0.64.0 (2026-12-11) – Verlauf and Wärmepumpe in the web dashboard
- Owner asked to continue with the Verlauf and Wärmepumpe pages.
- Done:
  - `web/hp.py` with `/api/history`, `/api/freqlimit`, `/api/hp` and `/api/defrost`;
  - both pages in `app.js` with range chips (6 h to 7 days);
  - checked locally on the export of 10.12. (phone and desktop, no console errors).
- The learn, adopt and reset buttons are still only in the old dashboard (ingress-only POSTs come
  with the Einstellungen release).
- Next: Heizkreise + Warmwasser (manual hot-water charge as an ingress-only POST).
- Open: owner to confirm the "Warum?" pause hours show local time.

## 0.63.2 (2026-12-11) – fireplace in the web dashboard
- Owner asked whether the fireplace heat is shown ("aktuell wäre er an"); it was only a thin
  outline on the Plan page.
- Done: fireplace everywhere in the web dashboard, from `row.fire` (`fireplace.summary`) and the
  plan's `fire_kw`.
- Next: owner checks it with the fire burning; then Verlauf + Wärmepumpe (0.64.0).

## 0.63.1 (2026-12-11) – hot water in the plan strip
- Owner asked what the purple in "Heute geplant" is (the middle price class, missing from the
  legend) and whether a planned hot-water charge is shown (it was not). Owner: if everything fits,
  go on with the plan.
- Done:
  - middle class is grey and in the legend;
  - planned charge in light blue on the strip, the timeline, the table, the card and "Warum?".
- Next: Verlauf + Wärmepumpe pages (0.64.0).

## 0.63.0 (2026-12-11) – new web dashboard
- Owner asked for a complete dashboard redesign on its own port and was shown three mockups
  (Leitstand, cards in the evcc style, control-loop diagram) made from the export of 10.12. The
  owner chose the proposed mix: Übersicht as cards with the "Warum?" panel, Plan with the shared
  time axis, the control loop as a diagnosis page under Modell & Fit. Technology: FastAPI + JS.
  Port: 8099, switchable off.
- Done:
  - `app/floortwin/web/` (data, why, server, static);
  - Streamlit moved behind `/legacy`;
  - 8099 read-only.
- Next, one minor release each, after the owner's feedback on 0.63.0:
  1. Verlauf + Wärmepumpe;
  2. Heizkreise + Warmwasser (with the manual charge button, ingress only);
  3. Modell & Fit (nightly fit, evaluation, export) + Einstellungen/Import;
  4. then remove Streamlit.
- Open:
  - whether the owner wants a light theme toggle (it follows the device now);
  - whether 8099 should stay on by default.

## 0.62.0 (2026-12-11) – smooth plan COP, new humidity classes
- Owner: the outdoor-temperature and COP chart was choppy and asked why; it must show the COP that
  is really used and learned. Reproduced on the export of 10.12.: the defrost-profile COP jumped
  by 0.5 at 2.0 °C (2-K bins) and by up to 0.2 at humidity class edges.
- Owner chose: 2-K bins with interpolation (not 1 K); humidity classes 90 / 96 % (the forecast was
  93–99 % all of 10.12., everything was "wet").
- Done: `dfprofile._select_smooth`, class migration (store version 2), frost-limit blend in
  `storage.plan`.
- Open: at 7 °C the COP line (5.6) and the profile (4.2) disagree by 1.3. The blend hides the step,
  not the gap; check which is right once there is more profile data at 4–7 °C.
- Earlier the same day (offline only, no code): base temperature from the 9 balancing rooms vs the
  median `sensor.rt_mittelwert` (Sep–Nov: > 0.2 K apart only 1.1 % of the time); EG/OG zone model
  not better than two nodes (EG–OG coupling about 1.0 kW/K). Waiting for December room data and an
  export from about 16.12. for the flow-per-revision test.

## 0.61.2 (2026-12-10) – compressor lags the frequency cap
- Owner: the add-on asks for about 50 Hz, the compressor delivers 43 Hz; suspects the GM are not
  deep enough for the highest stage. The NIBE aux start difference is now 100 (was 150); the option
  `hp_gm_aux_start_difference` is already 100. The owner states the NIBE reaches its highest stage
  only at gm_start − 0.75 × difference (here −275) and wants that target reached faster.
- Export 13:12: cap 49 Hz, compressor 43 Hz, GM −268 with target −280 after the ramp from 20 Hz
  following a hot water charge; the ±10 GM hold band often stopped the GM around −270 (stage 2).
- Done: `freqlimit.lagging`, lagging target past the highest stage, `gm_steer(lagging=True)`.
- Next: watch the next export (time from start to the cap; GM after defrosts – they stood at −299,
  1 GM above the aux start at difference 100). Open: whether the NIBE clamps the GM at −299.

## 0.61.1 (2026-12-10) – balancing night missing
- Owner: the night of 10.12. did not appear on Heizkreise despite the valve change (revision 3 "WT
  auf 100%"). Cause: a run at 06:10 local (night window 00:00–06:00, due 06:15) set `last_run` to
  today and the date check skipped the 06:15 run. Fixed in `balance_job.maybe_run`; told the owner
  to press "Jetzt auswerten" until the update is installed.

## 0.61.0 (2026-12-10) – manual hot-water charge
- Owner: needs a button to plan hot water again by hand when the mandatory charge is done and
  nothing more is planned that day. Owner chose: cheapest start, only inside today's window.
- Done: `dhw.request_manual` / `take_manual_request`, demand kind `manual`, dashboard button
  "Weitere Ladung heute planen" + "Anforderung zurücknehmen".
- Next: owner tries it in active mode; open whether a second manual charge on the same day is
  wanted (the button is offered again once the first is done).

## 0.60.0 (2026-12-09) – the fit's own airing filter
- Owner agreed to test a model variant for the sun heat leaving in the late afternoon ("Ja"); none
  helped (see learnings). The analysis showed the fit's airing filter dropped 30 % of the windows;
  owner chose "Filter entschärfen".
- Owner asked about HA's notice "Die Entität hat keine Zustandsklasse" for
  `sensor.floortwin_wp_load_forecast`: caused by 0.56.0 (state class removed because energy +
  measurement is invalid). Owner chose to delete the old statistics; no code change.
- Done: `two_node_fit_airing_drop_k` (0.25), all-window validation on the fit page.
- Owner's observer setting stays at 0.07 K / 20 min (`two_node_airing_drop_k` /
  `two_node_airing_window_min`); only the fit is decoupled.
- Next: watch the next nightly fits (dropped share, all-window MAE); open: the sun-heat dip is
  not a model-structure problem in the predictions (1-h error −0.01 K).

## 0.59.0 (2026-12-09) – prediction along the plan; weak fit parameters kept
- Owner: "1+2 bauen" (prediction along the planned heat; pin q0/kv/dpv). Also asked whether the
  16–17 h dip could be the sun protection and whether the model uses it, said the outdoor sensor is
  on the east/north side, airing at that time is rare except the front door, and suggested the room
  temperature drops once the heat from outside (sun) is gone.
- Done: `cycle._heat_path` / `pred_path`; `data.standard_errors` + weak-parameter rule in `fit_once`.
- Shading answer: the sun protection is used, but only as a factor on PV heat; the dip is largest
  after shaded (sunny) afternoons (see learnings). Not modelled yet.
- Next / open: test a model term for the sun heat leaving after sunset (e.g. part of the solar gain
  into the screed, or a third light node) on the grid; owner to watch `pred_path` and the 8-h MAE.

## 0.58.0 (2026-12-09) – graduated deviation cost; offline analyses
- Owner asked whether the afternoon disturbance is heat from people and asked to test all proposed
  points on the existing data; then asked for points 1 (graduated cost) and 2 (blocking times in the
  planner) and for fit alternatives.
- Done: `storage_deviation_cost_eur_per_kwh` (0.02, tiers ×1 / ×3 / ×7.5 at 0.5 / 1.5 kW).
- Point 2 not built: a closer look showed defrost is already in the planner's net limits and net
  COP; the plan is executed at 60–80 %, and since 0.55.0 the delivered heat is −0.05 kW from C on
  average. Told the owner.
- Fit alternatives tested offline (see learnings); shown to the owner, nothing changed yet.
- Next: owner sets the price offsets to about ±0.2–0.3 K and checks the plan; owner decides on the
  fit / live-prediction proposals.

## 0.57.0 (2026-12-09) – shadow independent of ml_heating_underfloor
- Owner: "Sind alle Abhängigkeiten von ml heating underfloor entfernt? Shadow-Modus soll auf Basis
  der aktuellen Heizungsdaten funktionieren."
- Found: shadow compared and tracked predictions against `sensor.ml_vorlauftemperatur`, i.e. the
  legacy add-on's outlet, even when it was stale.
- Done: `cycle._actual_outlet` and the option `hp_supply_setpoint_entity`; texts say
  "laufende Heizung".
- Next: the owner may set `hp_supply_setpoint_entity` to the NIBE's calculated supply S1 sensor
  (owner to choose the entity).
- Remaining legacy pieces are optional by design: one-off legacy import (skipped without legacy
  data), legacy lock (active only), shared `ml_heating_*` sensors (active only, contract), the
  `all_addon_configs:ro` map for the import.

## 0.56.0 (2026-12-09) – clean-up, fresh install, complete sensor metadata
- Owner asked: what is superfluous in the config and code; does a fresh install work with only the
  building data and without the NIBE features; all output sensors as fully configured HA sensors.
- Owner's choices: REST stays (as ml_heating did, `unique_id` only an attribute), only metadata
  completed; legacy sensors keep the legacy contract; dead code and unused parameters removed
  after the owner saw the list.
- Done: removals (aliases, ~20 functions, 6 parameters, `sensor.floortwin_target_offset`); empty
  entity defaults; empty heating entity = heating; outdoor from the forecast or status 4; no drive
  runaway without a heat measurement; wizard sets `auto`; legacy-lock order fixed; `OWN` metadata
  complete; `unknown` instead of `nan`.
- Next: after the update check in HA that the owner's saved options are unchanged and that the
  renamed metadata (device classes) does not create statistics warnings.
- Open: Home Assistant may report a changed unit/device class for the cooling plan and the load
  forecast statistics once; this is expected.

## 0.55.2 (2026-12-09) – hot water postponed all day; low mode GM
- Owner (export 14:52): hot water moved from 06:45 to 15:23; the 20–25 Hz mode showed but did not
  seem to reach its GM; 0 °C showed 25 Hz again.
- Causes: the hourly plan prices a start split over two hours 5–7 ct below "now" (> KEEP_EUR), so the
  start stayed 0.5 h ahead every cycle; a confirmed "now" lost its kept match 10 min later. GM rose
  0.8 GM/min at the 0.5 K push (target −220 from −289). 25 Hz was written by the minute loop's
  "follow the cap" at 15:17.
- Done: DHW lock 30 min ahead, arrived start kept, confirm within 5 min; low-mode GM rise up to
  3 K; 25-Hz entries removed in the range.
- Next: check the next DHW day (start should hold) and whether the NIBE runs 20–24 Hz at the
  shallow GM.

## 0.55.1 (2026-12-09) – 20–25 Hz range from −1 °C, false floors, thin humidity bins
- Owner moved `hp_freq_limit_low_zone_above_c` from +1 to −1 °C and asked for anomalies (export
  12:33). The threshold itself was read everywhere from the option; nothing was hard-coded.
- Found and fixed: learned 25 Hz at −1/0 °C (from the 25-Hz cap) kept `f_min_hz` 25 at 0…+3 °C;
  the minute loop learned false floors 32/36/33 Hz right after a lowered cap; the 0.55.0 net COP
  came from a 5-cycle wet bin (2.68 instead of ≈ 3.1–3.3).
- Verified on the export: `floor_hz` 20 from −1 °C up (28 at −1.6 °C), wet net COP at −1 °C 3.03.
- Next: watch whether the NIBE really runs 20–24 Hz at −1…0 °C and the low mode's floor learning
  there; expected vs actual cost over the next days.

## 0.55.0 (2026-12-09) – plan electricity from the measured net COP per frequency
- Owner chose: put the measured net COP per frequency of the defrost data directly into the cost of
  high power. Also: "die Glättung ist auf 0,02 begrenzt" – the Speicher page's simulation field
  (`SMOOTHING_MAX`) was still 0.02; now 0.2 like the schema (0.54.0). If HA still shows 0.02 in
  the add-on configuration, the add-on is older than 0.54.0.
- Done: `dfprofile.el_curve` / `el_of`, `net_limits` → `el_curve`, `storage.plan` uses it in frost
  hours (option `storage_cop_from_defrost_profile`, default on), `cop_source` on the Speicher page.
- Checked on the export of 09.12. 05:50: plan cost of the stored inputs 8.9 → 11.5 € (48 h);
  expected heating cost per day vs measured: 07.12. −29 % → −7 %, 08.12. −28 % → +2 %,
  09.12. −37 % → +3 % (03./04.12. now too high: planned heat there was far above the delivered).
- Next: watch the next days' expected vs actual cost; the planned-vs-delivered heat gap of early
  December is a separate question.

## 0.54.0 (2026-12-09) – storage plan: intermediate step, smoothing 0.03
- Owner (export 05:50): why 70+ Hz at −1…−5 °C, why so much energy, does it fit the heat load; wants
  an intermediate step between e.g. 5 and 3 kW; asked how expected and actual costs compare.
- Findings: the plan heats less in the evening (17–21 h, 1.8–2.3 kW vs load 2.9) and ~4 kW net at
  night → 6–6.5 kW gross (defrost factor 0.61–0.65) → 75–80 Hz (22 % of the running time on 08.12).
  Planned saving only 0.05–0.15 €/day. Re-run of the plan inputs: smoothing 0.003 → max 4.8 kW,
  0.03 → 2.9 kW at almost the same planned saving.
- Expected vs actual (cycle log, heating only): planner COP 3.7–4.3, measured 2.3–2.6; electricity
  and cost +37–41 % on 07./08.12. The COP curve comes from a year of cop bins without decay
  (`cop_half_life_days` 0; −2 °C bin 3.9 over 527 h) and has no frequency dependence.
- Done: `storage.step_heat` (rolling intermediate step, 0.8 kW), smoothing default 0.03 (max 0.2).
  The owner's stored 0.003 stays – told them to set 0.03.
- Next / open: offer a COP that follows recent operation (half-life, or net COP per Hz from the
  defrost bins in the planner's marginal cost).

## 0.53.3 (2026-12-09) – heating-circuit settling 12 h
- Owner: settling time for the heating circuits 12 h. `SETTLE_HOURS` 36 → 12; `load()` shortens
  stored revisions; the nights skipped so far are filled by the next run (still in the backfill).
- The owner asked whether writing the GM directly would help (answer: only for starts and the DHW →
  heating switch; the supply would then follow from heat and return) and then dropped the idea.

## 0.53.2 (2026-12-08) – compressor-cap text in paragraphs, ice of the comparison
- Owner (export 20:04): "53 Hz with 4.2 kW and 52 Hz with 3.35 kW cannot both be true"; asked if the
  heat pump should not raise the frequency when ice costs heat. Both numbers were right: the
  comparison (20:38 local, 52 Hz, −1.7 °C) was taken with ice factor 0.77 right before a defrost
  (ice-free profile 4.31 kW); the cap after the defrost had ice 0.96. The cap did rise with the ice
  (49 → 52 → 56 Hz, ice 0.98 → 0.85 → 0.78) until the defrost began.
- Done: `freqlimit_block` (paragraphs), `ice_paragraph`, `learn_paragraph`; `learn_status` gives
  `last_defrost`; the 10-min learning stores raw heat vs profile with ice like the minute loop.

## 0.53.1 (2026-12-08) – Heizverteiler-Import reads the data-import folder too
- Owner: the heating-circuit import should also use the import folder of the model data import;
  files not needed are deselected in the dashboard before reading. Done: `balance_import.list_files`
  lists both folders (key `upload/…` / `import/…`), `selection.json`, `analyse` reads the ticked
  files only; files of the data-import folder are never deleted from the Heizkreise page.

## 0.53.0 (2026-12-08) – switched circuits per entity, screed measured the whole time
- Owner (export 17:55): `binary_sensor.keller_ug_hkv` open 29 %; the return was ignored while open
  (+30 min) – "the screed measurement must go on, the cold basement return lowers the return of
  the heat pump and so the other rooms too"; why does the diverted heat stay at 0.01 kW? It must be
  universal (several room thermostats, even where they make little sense).
- Diagnosis: kv 0 … 0.3 kW fit the room temperature equally well (val 4 h 0.0893 / 0.0894), so the
  prior on the current set (kv 0) kept it at 0.02. Direct estimate from the heat-pump heat (open vs
  shut, same outdoor 1 K / supply 0.5 K bin): +0.23 kW, return −0.21 K (703 open h, 218 bins).
  The full fit with the anchor gave kv 0.23 but the set was rejected for "no real improvement" →
  new status `kv_updated` takes the measured kv alone when the forecast stays as good.
- Done: per-entity estimates, effective share, kv anchor, observer keeps the return (shift −ret,
  σ × 2 while switching), Status card per circuit, option text.
- Next: owner's next nightly fit (expect `kv_updated`, kv ≈ 0.23) and the observer's screed while
  the valve is open; the MQTT idea was dropped by the owner.

## 0.52.0 (2026-12-08) – Heizverteiler-Import (CSV)
- Owner: learn from CSV data too; the days should appear under Nächte and be used. There was no
  import for the distributor sensors yet – wanted on the Heizkreise tab, like the data import
  (several files, choose used / not used, assign each to a sensor).
- Owner's choice for older nights: a settable "Ausgangsstand gilt seit" (earlier imported nights
  listed but not used).
- Done: `balance_import.py` (read, map, apply, overlay), `evaluate_imported` in the daily job.
- Next: owner uploads his HA / InfluxDB export of the hv_rl_*, hv_vl_* and rt_* sensors and sets
  the start date; check the night count and whether the recommendation changes.

## 0.51.0 (2026-12-08) – "genau angleichen" keeps the circuits open
- Owner (exports 16:02/16:03, goal equal, 4 valid nights, 07.12. locked without note) did not
  understand why throttling everything equalises all rooms. Explained: the controller holds the
  mean via the supply, so throttled warm rooms are pulled down, the cold ones gain from the warmer
  supply; only flow ratios matter. Found that this makes `equal` scale-free – the level was left to
  chance (16 circuits throttled). Done: two-stage `equal` (min spread, then least throttling).
- Raw ZIP checked: complete (6 nights × 73 window rows, no gaps).
- Next: owner's view of the new "genau angleichen" (K1/K2 to 2.1 l/min at the half step); SZ is
  `ignore` at −1.47 K – ask whether it should be regulated; pressure coupling still unlearned.

## 0.50.0 (2026-12-08) – pressure coupling of the circuits
- Owner asked whether opening an EG circuit gives the OG less – no, the model assumed constant Δp.
  Owner agreed to learn it from the readings: new-state form has *verstellt* per circuit and "alle
  Kreise neu abgelesen"; `learn_pressure` per distributor, `apply_pressure` in the optimiser,
  recommendation shows "am Ende erwartet".
- Next: owner's next valve step – tick *verstellt* honestly and re-read all meters (0.05-l/min
  meters: a 2 % total change on ~6 l/min untouched is ~0.1 l/min, at the meter's resolution, so
  expect a few states before eps settles).

## 0.49.0 (2026-12-08) – Heizkreise: export, locked nights, "keep the circuits open"
- Owner: wants an export of the Heizkreise tab incl. the night data the analysis uses; the result
  throttled every circuit instead of opening some – goal: keep the circuits as open as possible;
  wants to lock nights that do not fit (e.g. 15 visitors in the WZ).
- Cause (export 10:02, 5 nights): K1/K2 coldest (−0.37/−0.34 K vs the mean) and fully open → the
  exact balance throttled all others (12.75 → 10.07 l/min, supply +0.94 K).
- Done: goal (open default / balanced / equal), no total cap, low-priority ≤ today, today's shares
  per room; locked nights; ZIP export with optional raw 5-min nights.
- Next: owner's view of "möglichst offen" on his data (three circuits −0.05, spread 0.68 → 0.51 K
  at the full step); K1/K2 stay cooler – a higher pump speed (100 %) or a smaller target offset for
  them would be the remaining levers.

## 0.48.0 (2026-12-08) – 20–25 Hz range above an outdoor threshold, time range for all charts
- Owner on export 10:02 (0.47.0 since ~05:30): is it controlled as wanted? → yes (floor 31 Hz at
  −5 °C at 06:12, trims +0.23/+0.36 kW without oscillation, 38 samples, slope 3.2 %/K); limit seen:
  cap 69–79 while the NIBE stayed at 63 Hz (cap is only a max). Asked for 24 h default on the
  Wärmepumpe charts and a date / range selection for all time charts – done (`timerange`).
- Owner in the plan review: an outdoor threshold – below it 25 Hz is the lower bound (top stage +
  Hz cap); above it the NIBE's set minimum (20 Hz), the GM steered to gm_start − tolerance while
  the compressor runs. Between 20 and 25 Hz FloorTwin cannot set the Hz, only the NIBE; only this
  range changes; more heat → back to the cap. Done as mode `low` + 3 options.
- Next: owner sets the threshold / minimum / tolerance (defaults +1 °C, 20 Hz, 20 GM) and checks
  on a mild day: does the NIBE go to 20–24 Hz with GM gm_start − 20, are floors < 25 learned, does
  the minute loop leave the range correctly when heat is short at 25 Hz? Open: is +1 °C right for
  the owner's NIBE (earlier statement "20 Hz from about +1 °C")?

## 0.47.0 (2026-12-08) – minute loop for the frequency limit
- Owner (export 05:11, first night of 0.46.0): learning far too slow; detect the minimum frequency
  actively (31 Hz real, 26 assumed) and move the cap when the heat does not match. Night: defrost
  every ~50 min, cap changed nearly every cycle, the frequency lagged a cycle → 1 comparison, 5 ice
  samples, no floor.
- Done: `freqctl` minute loop (live floor, heat trim, 5-min samples) from the 15-s poll.
- Next: owner's next export – trim size and how often it writes, floors per °C, whether the trim
  oscillates (4-min step vs return-ΔT lag) and whether the cap rising with ice shortens the
  defrost interval.

## 0.46.0 (2026-12-07) – icing, learned smallest Hz, learning fix, charts, airing window
- Export 23:02 (0.45.0, 3 days) + CSV (frequency, BT16, heat, operating mode): the frequency-limit
  learning never ran (defrost balance open in nearly every cycle); a 25–31 Hz cap gave 28–33 Hz
  in frost; heat falls 15–35 % within a defrost cycle with the evaporator gap; airing falsely
  detected 3 h after a sunny afternoon; "band_violated" in 127 of 181 cycles is only the ±0.01 K
  band (plan still executed).
- Owner chose: icing in the model + cap rising with it; airing window default 10 min; asked for
  charts of the learning progress and whole-Hz data – all done.
- Next: owner's next export – does the floor table fill (−6 → ~33, −3 → ~29 Hz), does the ice
  slope stay near 3 %/K, does the rising cap keep the heat to the defrost (and not shorten the
  defrost interval noticeably)? Open: the 50-min "stopping" phase at 40–53 Hz with the cap
  released (07.12. 07:16–08:06) – maybe hold a low cap while stopping.

## 0.45.1 (2026-12-07) – no-PV hours follow controller C, frequency-limit learning shown
- Owner: control entity works (78 Hz for 6.08 kW gross). Asked (1) whether powers are learned live –
  yes, gated; now shown in the status line and attribute `learn`; (2) why the plan wants 4.25 kW at
  night while C wants 4.00 with price offsets ±0.01 K – owner chose "without PV like controller C":
  baseline tracking when both price offsets ≤ 0.05 K.
- Deviation from the approved plan: tracking instead of a penalty above the grid band (see
  decisions).
- Next: owner's next night – plan heat ≈ C; is the learning line plausible (first comparisons,
  start-programme waits)?

## 0.45.0 (2026-12-06) – frequency limit control entity
- Owner: optionally an output entity to drive the compressor through HA. Option
  `hp_freq_limit_control_entity` (number / input_number); FloorTwin calls `set_value` only in active
  mode, only on change, max during DHW, one release write when switched off.
- Next: owner sets the NIBE's max-frequency number entity; check in shadow (`control_skipped`
  "would write") before active.

## 0.44.0 (2026-12-06) – compressor frequency limit, DHW preheat without direct starts
- Export 11:50 (1 day): the 38 °C raw setpoint was the drive feedback (+6 K + P) while the plan
  wanted 6.3 kW gross for PV (4.3 net, defrost factor 0.68) and the NIBE needed ~1 h of GM to
  reach 79 Hz; PV forecast matched. All 0.43.x changes verified (DHW 517 charges, fire 92, kv 0
  not a bound, net/gross text, fit "no gain" only).
- Owner task: the NIBE accepts a max. compressor frequency (1 Hz, min 25). Done as
  `freqlimit.py` + drive GM steering (cap mode −325 GM / smallest-stage mode gm_start − 20),
  output `sensor.floortwin_compressor_max_hz`, live switch, learned offset from settled operation.
  Owner asked in the plan review for the smallest stage on mild days (NIBE 20 Hz) and for a
  realistic preheat (45 min in winter, direct starts not learned) – both included.
- Next: owner enables in shadow / switch off and compares `would_hz` with the real frequency; then
  an automation passes the number to the NIBE. Check: does a 25-Hz cap really run the NIBE below
  its own 29–37 Hz smallest stage in frost? Does GM −325 keep stage 3 without aux heat? Is the
  45-min preheat prior right for the first planned cold charges?

## 0.43.2 (2026-12-06) – fit blocked by kv, plan text vs chart, learning caps
- Owner discarded the PV-only plan (set the band offsets to 0.01 K instead). Reported: status text
  3.43 kW / 31.5 °C vs chart 28.4 °C (gross vs net, explained and shown both), fit rejected "kv at
  bound" (now fixed and refitted), DHW "40 Ladungen", preheat "aus 3", fireplace capped (caps
  raised).
- Next: owner's export after the next night: valve share and kv, DHW / fire counts.

## 0.43.1 (2026-12-05) – RT_Keller as the basement valve substitute
- Owner: the valve sensor has too little history; RT_Keller in the CSVs can replace it (valve opens
  on airing = fast fall, or below 20 °C). Import offers RT_Keller as "Hilfsspalte:
  Kellertemperatur" and derives the valve; limits editable; agreement with the real valve shown.
- Not checked on real data (no RT_Keller in the scratchpad exports). Next: owner assigns RT_Keller,
  applies the import; then check the shown agreement with keller_ug_hkv and whether the next fit
  has ≥ 20 valve hours and learns kv.

## 0.43.0 (2026-12-05) – what the model still lacked (export 17:33)
- Owner: "Was fehlt dem modell noch zum perfekten modell?"; today's DHW failures came from Node-RED
  on the other Pi and were ignored.
- State on 0.42.0: fit accepted 17:16 (2641 windows, MAE 4 h 0.084), live MAE 0.07 / 0.12 / 0.16 /
  0.15 K at 1 / 2 / 4 / 8 h, observer dist −1.1…+0.3 kW within a day; kv not learnable (valve
  history since 2026-11-26 = 0.16 % of 535 days).
- Done: airing detection (fit + observer), room dropout smoothing, daily gain curve with a nightly
  validation gate, `dpv` (afternoon PV), kv after 20 open hours.
- On the export (grid to 2026-12-05 13:30, fit over the whole import): fit accepted, validation
  MAE 4 h 0.0734 → 0.0664; 2374 airing rows (≈ 3 %), 21 % of windows dropped; dpv −0.006 (no
  east/west difference); kv still fixed. Gain curve +0.9 kW evening, +0.3 kW morning, −0.5 kW night,
  stable across time cuts; in-sample MAE 4 h 0.109 → 0.103, but worse on the 4 cold validation days
  (0.064 → 0.076), so the gate leaves it off for now.
- Next: owner's next export – is the curve active, how often airing, kv after the valve's Influx
  import; RT column in the import (owner action) still open.

## 0.42.0 (2026-12-05) – return valves
- Option `return_valve_entities` (owner: `binary_sensor.keller_ug_hkv`); grid column `valve`,
  parameter `kv` (screed loss while open), observer ignores the return while open + 30 min,
  hourly open-share profile in forecasts, import target, Status section "Rücklauf-Ventile".
- Synthetic check: kv 1.2 kW recovered within ±0.25.
- Next: owner enters the valve; entering it changes the entity map, so the fit store is rebuilt
  once (from the import + HA). For the valve's history before the HA recorder window the owner can
  map its Influx column to "Rücklauf-Ventil" and apply the import again (ideally together with the
  `RT` column for the room). Then: learned kv, valve share, and whether the December deficit
  shrinks.

## 0.41.3 (2026-12-05) – store holes, full history, lasting disturbance
- Owner's export 13:42: fit rejected "train 509/200, validation 30/50". Cause: the store rebuild
  after the import lost the 10:20 row every day (534 holes); now aligned + single holes filled.
  On the export: 60-day windows 2233 (from ~300); fresh fit on 60 days accepted (u 0.117), fit over
  the whole import u 0.122 with 2842 windows (MAE 4 h 0.127 vs 0.123 on the last 4 days, no
  fireplace temperatures in that check). So the parameters barely change with last winter.
- Owner's Q1 answered: fit, compressor, defrost, COP map used import + HA; fireplace (60 days) and
  DHW (30 days at the nightly run) did not – fixed.
- Owner's Q3 (2026-12-04): off 05:44–11:12 at −2.5 °C, prices 0.83–1.03 €/kWh; plan expected
  22.34 °C at 08:44, real 22.05 at 09:51; DHW 09:00–10:26, 45 min waiting for the compressor start,
  defrost every 30–50 min; room 22.0 until 22:00. Disturbance −0.25 kW at 05:44 but −0.9 kW later;
  the slow mean (−0.36 at 05:44) explains only a part. The off-phase cooling was much faster than
  the model's: the leading suspect is the basement valve (owner: it lowers RL and the room mean).
- Owner's RT mapping in the import: weighted median of RT_WZ, RT_Flur_EG, RT_Flur_OG ×2; live is
  `sensor.rt_mittelwert`; up to 0.2 K apart. Advised to map the `RT` column instead.
- Next: 0.42.0 return valves (`binary_sensor.keller_ug_hkv`).

## 0.41.2 (2026-12-05) – COP map step failed on the full import
- Owner applied the full history: 19.06.2025–05.12.2026, 330 heating / 150 cooling / 55 neutral
  days; all steps ok except "COP-Kennfeld" (`'<' not supported between NoneType and float`).
- Cause: touching hidden-day intervals (cooling next to neutral) gave two overlay rows at one time,
  one of them unavailable; `sorted()` on (time, value) then compared None with a float. Fixed by
  merging the intervals, one row per time, and sorting by time only.
- Next: owner updates and presses "Aus dem Verlauf neu lernen" (now from the whole import) or
  Übernehmen again; then reads the fit window comparison.

## 0.41.1 (2026-12-05) – large import files
- Owner: some export files are over 200 MB. Streamlit's default upload limit is 200 MB, so the
  dashboard now runs with `--server.maxUploadSize=1024` and `save_upload` streams the upload to disk.
  Advice given: zip/gzip the CSVs first, or copy them via Samba to `import/files`.
- Next: unchanged from 0.41.0 (owner uploads the full history, applies it, decides the fit window).

## 0.41.0 (2026-12-05) – import for the owner's real data, equal weights, fit-window comparison
- Owner: the data look like the "sensordaten" CSV uploaded earlier; history since June 2025, to be
  used for cooling later too; Pth plus Pth_WW / Pth_H; all data should count the same (heat pump
  and house unchanged). Owner chose: forgetting off; fit window decided by the owner after a
  comparison ("Vergleichen, ich entscheide"). Owner asked my view on the fit window: probably more
  accurate over all heating days (−10…15 °C separates heat loss from storage and gains), risks are
  effects the model lacks (low sun in spring/autumn, basement), so decide by data.
- Done: fast wide / HA-history reading, legacy column-name suggestions, room weights, DHW bridge,
  day classes heating / cooling / neutral, `profile_half_life_days` (default 0), no import
  down-weighting, store over the whole import, `fit.compare_windows` + fit-page buttons
  (`two_node_fit_use_import`).
- Checked on the uploaded Sep–Nov files: 38 MB analysed in 5.8 s (356 MB peak); 14 columns
  pre-assigned; DHW 19 charges in 16 days (known: 21 in 19), 62 without the bridge; day classes
  Sep 8 heating / 19 neutral / 3 cooling, Oct 25 heating, Nov 28 heating (first run had Nov as
  cooling because `passiv_Pth` was taken as cooling heat – it is ≈ 1 kWh/day in winter; `Pth_PC`
  is the cooling heat). Comparison on this short sample (60 vs 91 days): 60 days slightly better
  (MAE 4 h 0.074 / 0.099 vs 0.082 / 0.107) – not representative; the real test is the full
  history since June 2025.
- Next: owner uploads the full export, runs Übernehmen, reads the window comparison and decides.
  Check the day classes per month over summer 2025 and the cold days chosen.
- Open questions for the owner: what is `passiv_Pth`? Is `Pth_PC` the passive cooling heat
  (positive = heat removed)? Should `cop_half_life_days` be set to 0 (button on the import page)?

## 0.40.0 (2026-12-05) – InfluxDB history import
- Owner wants to import all their InfluxDB data (several files: sensors, PV, …), see every column
  on the dashboard, assign a configured sensor to each, combine several room sensors (mean or
  median, as their HA template does), take over only assigned columns for all calculations, sort
  out days not suitable for heating, and have Speichern / Übernehmen buttons.
- Owner's choices: classify days and leave summer out; profiles learn from the whole import, the
  fit stays at 60 days; format InfluxDB 1.x CSV. Owner added: a missing sensor such as defrost
  on/off is derived from substitutes (BT16 or negative thermal power).
- Done: page "Datenimport", `influx_import`, `history_overlay` (wraps every HA client),
  `import_job` (build → fit rebuild → hpprofile, dfprofile, COP map, DHW calibration, fireplace
  from the import start). hpprofile now has the negative-heat defrost fallback live too.
- Next: the owner runs it with their real export. Check that their measurement / tag layout
  parses into entity ids that match the configured sensors (suggestions), the day classes per
  month, and the profiles after the relearn (compressor bins at cold temperatures, defrost cycles).
- Open questions for the owner: which measurements does their InfluxDB hold (units as measurement
  names, the HA default)? Is the history long enough to cover a full winter? Do they have a DHW
  heat column for the DHW substitute?

## 0.39.1 (2026-12-04) – hot water during a heating run
- Owner: a charge planned during a heating run (compressor on) has no preheat and starts at once –
  please check. Confirmed: the plan's "warm" candidate (no preheat, no start) is only allowed when
  the floor runs right before; a go while running is fixed without preheat; `track` marks the
  charge `cold=False` (frequency > 0), nothing is learned. Export: 15 of the last 23 charges started
  warm. Gap fixed: the fallback `cheapest` (plan not choosing) excluded warm candidates.

## 0.39.0 (2026-12-04) – sensor change, 15-min prices
- Owner plans to change the room temperature sensor and asked whether a refit takes over the new
  sensor's history of the last 60 days. Before 0.39.0: no – ingest only appends after the newest
  stored row, the old sensor stayed in the 60-day window and the step limit / minimum gain held the
  parameters back. Now a changed entity rebuilds the store from HA history (as far as the recorder
  keeps it; HA default 10 days) and the first fit is fresh.
- Owner asked to implement roadmap item 14 right after deferring it: block prices from the
  quarters, DHW starts on quarter hours in the next 4 h, quarter-priced candidates. The gain is
  still unverified (estimate 0.05–0.15 €/day).
- Next: after the sensor change, check the fit status (`sensor_change`, days in the store,
  accepted fresh set); compare DHW starts and plan cost with quarter prices over a few days.
- Open question for the owner: how many days does the HA recorder keep (`purge_keep_days`)?

## Defrost at full power vs medium power (2026-12-04, export 18:51)
- Owner: in humid/foggy weather around 0 °C, is medium power better in the long run than full
  power (more defrosts)? "At full power not much happens, see the return, always up and down."
- Answer from the defrost profile (net heat over whole defrost cycles, humid + wet, −2/0 °C): full
  power still gives the most net heat per hour (70 Hz 4.07 kW vs 60 Hz 3.94, 40 Hz 2.83), but the
  step 60 → 70 Hz has a marginal COP of ≈ 0.8; 40 → 60 Hz ≈ 3. The return's up and down is the
  defrost sawtooth (12–16 h: 73–76 Hz, a defrost every ~50 min, P down to −6.5 kW); the return
  still rose 23.8 → 26.1 °C. Numbers in `learnings.md`.
- Owner approved: the planner gets the defrost-dependent marginal cost (roadmap item 15). Done in
  0.38.0: convex piecewise cost per hour from the defrost profile, option
  `storage_defrost_marginal_cost` (default on). With the real 10-Hz bins at −1 °C, wet, ~69 Hz gives
  4.35 kW net and 77 Hz only 3.87 kW, so the plan's maximum is now the most net heat at any
  frequency. Replay of the 18:51 inputs: band violation 0.64 → 0.52 Kh, the top pieces cost up to
  1.4× the bottom.
- Next: after the update check that in wet frost hours the drive asks for ≈ 5.8 kW gross and the
  NIBE settles at ~65–69 Hz instead of 77 Hz (it only follows the setpoint; at the GM floor it
  runs at the maximum), with fewer defrosts per hour; check whether the bin step at 70 Hz holds.
- 15-min price resolution: recorded and deferred (roadmap item 14); needs real quarter prices.

## 0.37.2 (2026-12-04) – setpoint at the GM floor
- Owner: "despite the bugfix 35 is still sent" (log 14:03–15:02 local). 0.37.1 ran from 14:44: plan
  capped (4.8 kW net, 6.5 kW gross wanted ≈ 6.7–6.9 delivered), but model outlet 31.5 °C + a
  correction of ≈ +4 K wound up before the update → 35.5–35.8 °C → clamp 35. 0.37.1 only stopped the
  rise; it unwound by ≈ 0.3 K/h. Defrost balance open 153 min at 8.67 kW wanted, −12 kWh.
- Done: at the GM floor setpoint ≤ supply + 2 K (owner chose 2 K instead of the proposed 1 K),
  correction cut to it; defrost balance wanted follows the lower current demand.
- Next: after the update the outlet should sit at about supply + 2 K while GM −349, and the
  defrost balance should close.

## 0.37.1 (2026-12-04) – compressor maximum in plan and drive
- Owner (export 13:18 local) asked about the "hurry up" at expensive prices and the required
  supply of 35 °C after the morning. Analysis: still 0.36.0 until 13:26 (no GM steering, no
  reserve yet); room 22.0 °C below the band → band penalty beats the price, plan at maximum; but
  the plan's limit had been lifted to C's demand (5.9 kW net vs 4.8 kW profile maximum), so the
  drive wanted 8.6 kW gross, delivered 6.6, wound its correction to +3.7 K, setpoint 38 → 35 °C
  clamp; GM at −349 (highest stage, COP ≈ 4, no immersion heater).
- Done: plan and baseline capped at the profile maximum; drive caps the demand at the gross
  maximum now and does not raise the correction at the GM floor.
- Owner also reported the learned preheat (27 min from 8 charges) and suspected it was learned up
  to the BT6 change: checked – it is the first compressor frequency > 0; on 2026-12-04 the
  electricity rose and BT6 moved at the same moment, about 26–30 min after DHW on (the tank
  sensor only moves once the compressor runs). No change.
- Open (owner agreed to the analysis, not done yet): disturbance −0.9…−1.2 kW in the afternoons,
  rising with PV; suspected PV counted as room gain (gpv · PV with sun protection 0). Check over
  several days before changing anything.

## 0.37.0 (2026-12-04) – hot water next to heating, preheat, stable start, comfort
- Owner (export 2026-12-03/04): a DHW charge planned right before heating still gave two starts;
  for a seamless switch the GM must be negative, near gm_start or slightly below, at the end of the
  charge, whose end is not predictable – so steer during the charge. Also: include every other
  anomaly. Answers: compressor preheat ~40 min (frequency), airing made the room fall faster,
  GM floor = gm_start − aux start difference (−200 − 150); planning reserve 0.05 K, default on.
  Asked whether the planner saw the band violation in time: no (flagged at 10:04, room 22.11).
- Done: GM steering (`gm_steer`, option `hp_gm_aux_start_difference`), preheat learning and
  warm/cold candidates, clock-aligned starts + 5-ct hysteresis + confirmed go, comfort check before
  the go, `storage_comfort_reserve_k` 0.05, fireplace grid to 56 °C, docs note on
  `dhw_boost_heater_entity`.
- Next: on the next charges check the GM at the end (target −220) and that heating goes on without
  a stop; after the nightly DHW calibration check the learned preheat (owner: 30–40 min) and the
  new rate; check that a planned start keeps its clock time; watch how often `hold: comfort`
  happens and whether the reserve raises the cost noticeably.
- Open: the owner should point `dhw_boost_heater_entity` at the immersion heater or leave it empty.

## 0.36.0 (2026-12-03) – fireplace and hot water in the heat chart
- Owner: 0.35.0 works; the planned fireplace energy and the planned DHW run must appear in the
  heat ("Wärme") chart of the Speicher page.
- Done: plan outputs `fire_kw` (hourly, from `forecast.fire_steps` × gfp) and `dhw_heat_kw`; both in
  `row["storage"]`; chart: purple DHW bars, orange fireplace bars stacked on the floor heat. Found:
  `dhw_occ` / `dhw_start_h` never reached `row["storage"]`, so the 0.33.0 shading only worked in tests.
- Next: owner checks the chart during the next fire / charge.

## 0.35.0 (2026-12-03) – fireplace learned from its temperature
- Owner: make the fireplace behaviour learnable and part of the heat planning, from the fireplace
  temperature sensor `sensor.solarwarme_solarkollektor_bt53_40043`; learn the heat energy and its
  distribution over time; on/off is too coarse and only an optional backup.
- Analysis on the 2026-09-01…11-30 export (16 fires): heat ∝ (BT53 − t0) beats the 55 °C step,
  lag and age-only profiles are worse; learned t0 48 °C, k 5.7 kW at 60 °C, 15.3 kWh / 4.2 h per
  fire (details in learnings.md).
- Done: `fireplace.py` (share, nightly k/t0 fit, fire detection, mean course, forecast of a
  burning fire, start-hour statistics), option `fireplace_temp_entity` (owner's sensor as the
  add-on default), observer/forecast/cycle/fit integration, Status block "Kamin" with a
  "Kamin neu lernen" button (owner asked mid-task whether it recalibrates automatically and by
  button: nightly with the fit, and the button sets the fit flag).
- Not done (told to the owner): predicting fires before they are lit.
- Next: check the first nightly learning on the owner's installation (t0/k near 48 °C / 5.7 kW,
  fires found) and the remaining-energy forecast on the next fires.

## 0.34.0 (2026-12-03) – DHW start, learned tank cooling, calibration, window rules
- Owner: (1) a DHW charge from standstill is a compressor start; (2) plan the extra charge from the
  tank's cooling, calibratable like everything DHW with one button, afterwards nightly or by
  button; window rule: mandatory and extra charges are planned/executed only inside start–end;
  manual starts are allowed at any time and must be counted.
- Done: MILP `U` variables (start cost) and start rows relaxed by DHW, `dhw.learn_drop` /
  `predict` / `cross_h`, extra demand `extra_predicted` with candidates from the crossing,
  `dhw_calib.py` (30 days, first start, nightly 03:40, flag from the button), dashboard button and
  texts, go attributes `extra_from_h`, `from_standstill`, `calibrated_at`, `cooling_k_per_h`.
- Interpretation told to the owner: a manual charge on a calendar day (also at 04:00 before the
  window) satisfies that day's mandatory charge and counts towards the maximum.
- Next: compare predicted vs real crossing of 43 °C over a few weeks; check that the first
  calibration on the owner's history gives 20+ charges and plausible evening tapping in the profile.

## 0.33.0 (2026-12-03) – hot water in the plan
- Owner: plan DHW together with the heating; replace the EOS Connect DHW template automation.
  Answers: tank 400 l per data sheet but learn it; DHW is started by a relay driven from Node-RED,
  output must stay generic ("go" as true or 1, configurable); one window with a start and an end in
  which the charge MUST be planned (priority over heating; EOS sometimes skipped it as too
  expensive); go off in shadow; go held 45 min, off without a start = no demand but the extra charge
  stays possible, on until DHW ends otherwise, never withdrawn by a new plan; learn the duration
  (a charge today took about 2 h with tapping and a defrost); also plan DHW at the cheapest time in
  controller-C mode and let C make up the deficit before/after; charges started from outside must
  be seen at once and published for EOS Connect.
- Done: `dhw.py`, 12 `dhw_*` options (off by default), MILP candidates, C pre-charge, go output,
  15-s poll, load forecast from the planned charge, status block, chart shading.
- Owner has to set: `dhw_plan_enabled`, window, BT6/BT7 entities, `dhw_volume_l` 400,
  `dhw_go_format` (1_0 for Node-RED), `power_consumption_entity` (for the DHW COP), and point the
  Node-RED flow at `sensor.floortwin_dhw_go`; then retire the EOS template automation.
- Next: watch the first days (go → start, learned rate/COP/volume, duration of frost charges);
  the two open points were done in 0.34.0.

## 0.32.1 (2026-12-03) – net vs gross maximum in the charts
- Owner's screenshot: the "größte Leistung" line (~4.2 kW) looked like the P90 and not the planner
  maximum. Checked on the owner's export: the line is the planner's limit net of defrosts
  (77 Hz P98 → 6.2–6.9 kW gross × defrost factor 0.63–0.67 below +5 °C ≈ 4.0–4.3 kW), and it
  happens to lie near the P90 heat of the bins (4.4–4.9 kW). The plan calculation was right;
  labels were ambiguous. Now: net line labelled "(Planer)", gross line added, "Wärmepumpe" table
  shows "Planer max. brutto / netto". Caption for `profile+defrost` was missing (only `profile`).

## 0.32.0 (2026-12-03) – Heizkreise: full CSV setup, import bug fixed
- Owner had entered rooms and distributors by hand, loaded the circuits CSV, pressed "Einrichtung
  speichern" → the circuits were gone (nothing saved). Asked for a fix and for the whole setup to be
  loadable from CSV.
- Done: sectioned CSV import/export (`parse_setup_csv`, `setup_to_csv`), working copy of the
  tables in the session (`bal_work`, editor keys versioned), owner's complete setup as
  `tests/fixtures/balance_owner_setup.csv` (also sent to the owner).
- Owner next: install 0.32.0, load the CSV, check, save (since 2026-11-27 → 7 nights at once).
- Open (phase 4) unchanged: learn coupling g after the first valve change, adaptive damping,
  drift detection.

## 0.31.0 (2026-12-03) – prices beyond Tibber
- Owner: at noon Tibber reaches only to 24:00; wanted the rest of the plan from exchange prices
  until tomorrow's Tibber prices arrive, and liked asking Tibber every 5 min around 13:00. Owner
  installed the Energy Price Forecast EU integration and sent a snapshot of its sensors; said go.
- Done: `pricefill.py`, option `price_forecast_entity` (default empty), learned line forecast →
  Tibber (pairs in the state, 7 days), fallback yesterday's profile, then mean; Tibber retried
  every 5 min after 13:00; price source on the storage page, in the log and export.
- Owner has to set `price_forecast_entity` to
  `sensor.energy_price_forecast_eu_de_current_retail_price`.
- Next: owner checks tomorrow morning's storage page (estimated hours dashed, line about
  factor 1 / offset −0.064 after the first day); later the forecast error vs Tibber per hour.
  Then dashboard option A.

## 0.30.0 (2026-12-03) – plan stability
- Owner: Tibber prices are right (0.9–1.3 €/kWh mornings are real). Withdrawing an announced start
  before the compressor runs is fine; a recently started heat pump must not be stopped for a cent.
  Asked to implement and test a sensible plan-change setting.
- Done: plan from the observer room, `storage_plan_change_eur_per_kwh` (default 0.03), young runs
  keep running for the rest of `storage_min_run_hours`, metrics on the storage page, simulation
  input, `scripts/plan_stability_sim.py`. No start commitment and no 30-min hold (owner).
- Next: owner checks the storage page metrics after a day (median plan change, withdrawn starts);
  if still jumpy, try 0.05. Then dashboard option A (on hold until now).

## 0.29.1 (2026-12-03) – reset button; plan stability analysed
- Owner: dashboard redesign on hold until the next fix; they stay with option A (clean up the
  Streamlit dashboard) for later.
- Fixed "Zurücksetzen" (session state set after the widgets existed → `on_click` callback). No
  documentation change: the button behaves as documented, only the error is gone.
- Owner asked why the planner is so jumpy (start withdrawn at 09:33 after 4 kW was planned, heat
  pushed to about 11:00). Analysed the owner's export (log 2026-12-02 10:03 – 12-03 09:58 local):
  numbers and causes in `plans/ROADMAP.md` item 9 and `learnings.md`. The 09:33 withdrawal itself
  was reasonable (sun lifted the room 22.40 → 22.54 °C, the PV band 22.7 °C was reached even
  without heat), but the plan had announced the start for 30 min and then dropped it.
- Next: owner's go for the fix plan (item 9: observer room, move suppression, start commitment,
  30-min hold of the on/off decision, stability metrics).
- Tibber prices of 0.9–1.3 €/kWh in the morning (2026-12-03) confirmed by the owner as real.

## 0.29.0 (2026-12-03) – status follows the plan; analysis export
- Owner's screenshots (09:28): status "Ziel" 22.30 / screed "Soll 23,0" did not match the storage
  plan (room up to 22.7, screed 24.6…25.1). Causes: the tiles showed the HA setpoint and C's slab
  target although the plan controls, and the plan charts drew end-of-hour values one hour early
  without the measured start. Fixed; also the "Verlauf" page.
- Export ZIP built (`export.py`): state files, grid, options, log JSONL/CSV, derived tables, README.
- Dashboard design (owner chose A, on hold until after the plan-stability fix). Proposed: (a) keep Streamlit, fix layout (wide layout, fewer
  columns per row, fixed chart sizes, `staticPlot`/no zoom, shorter labels); (b) native Home
  Assistant Lovelace cards (ApexCharts card / Plotly card) fed by FloorTwin sensors; (c) own
  small web app (FastAPI + one static page with ECharts/uPlot) in the ingress. Waiting for the
  owner's choice.

## 0.28.0 (2026-12-03) – defrost profile in the plan
- Owner: "alles so umbauen/einbauen" (item 8 as proposed, humidity from weather.home, learn the
  countdown/evaporator behaviour generically, fallback without sensors, profile reset after a
  frequency-curve change).
- Done: `dfprofile.py`, options `hp_evaporator_temperature_entity`, `hp_time_to_defrost_entity`,
  `storage_defrost_net_heat`; offline on the owner's CSV: 135 cycles, net max at −2.5 °C 4.3 kW
  (gross 6.3), net min 1.8 kW (gross 2.2); countdown below −3.2 °C, early defrosts at −17.4 °C /
  72 Hz.
- Owner has to set the two new sensor options (BT16, time to defrost) – defaults are empty.
- Next: watch the first frost nights with 0.28.0 (plan vs delivered, gross drive); decide on a
  per-frequency net COP in the plan cost; owner's stage-1 curve decision (min-power AT).

## 0.27.0 (2026-12-03) – outdoor forecast bias; defrost analysis offline
- Owner asked whether the legacy AT bias calibration exists in FloorTwin: it did not (raw forecast,
  hour 0 = measurement). Legacy: full current offset on all hours. Built: lasting EWMA (48 h) +
  fading current part (τ 3 h), ±5 K.
- Owner sent the history CSV 2026-11-14…12-03 (frequency, BT16, time to defrost, defrost, BT1,
  supply/return, GM, thermal/electric power, DHW). Analysed offline (learnings.md); results and a
  design for item 8 reported. Owner: no auxiliary heater in use; humidity only from weather.home
  (forecast `humidity`, already the AT forecast entity). Next: owner's go for item 8.

## 0.26.5 (2026-12-03)
- Owner asked why −1 °C lists a 77-Hz stage but "größte Frequenz" 55 Hz: that column was the P90 of
  the bin; the planner uses the P98 over all bins (~74–78 Hz). Relabelled, planner max added.
- Next (owner): CSV export for roadmap item 8 – frequency, BT16 evaporator, time to defrost,
  defrost status, outdoor, thermal and electric power, DHW, supply/return; no humidity sensor.
  Owner's NIBE: the countdown runs only while BT16 < about −3 °C ("very high value" above);
  a safety defrost starts at BT16 −13…−15 °C without the countdown. Learn these generically;
  without the sensors fall back to defrost status (+ humidity if available).
- Owner's question on the stage-1 curve (min/max power at AT −1 / −12 °C): suggested raising the
  min-power AT to about +5 °C, decide after the COP-per-frequency analysis of item 8.

## 0.26.4 (2026-12-03) – plan never let the heat pump stop
- Owner: the plan always reckons with the 6-h minimum run, the heat pump never really goes off
  (yesterday's plan had stops 06–10 and 13–19 local). Log 2026-12-02 22:07 – 12-03 05:44 (UTC):
  in every defrost cycle the plan showed a continuous run with 2.2 kW hours (running_now False →
  fresh 6-h run); in the cycles between, the stop came back. Fixed: defrost counts as running.
- Second cause, not fixed: the planned charge did not arrive. Net 26 kWh in 7.6 h (3.4 kW, COP 2.3)
  instead of 6.3 kW; the screed stayed at ~25.5 °C (planned 26.3), so the plan had no stored heat to
  stop on. Re-solving 05:34 with `storage_min_run_hours` 2/3/6 gave the same plan – the 6 h was not
  the cause there. Roadmap item 8 (defrost losses in the plan).
- Told the owner: 6 h is their setting (default 3) and makes every restart expensive.

## 0.26.3 (2026-12-02)
- Owner 23:49: plan 29.7 °C but 30.3 °C sent – the downward step limit from the 32.3 °C held during
  the defrost. Owner: build the step-limit exemption for "delivers too much" and let C use the
  profile minimum too. Done (`stage_down` step, `min_heat_kw` from `_min_heat_now`).

## Open after 0.26.2 (checked 2026-12-02, owner asked)
- Besides cooling and the deferred emulator / generic interface / autotune of C: hydraulic
  balancing phase 4 (other session) and the GM-neutral defrost setpoint (roadmap item 7, wait for
  the next nights' logs). Surplus heat from a too-high stage is not booked in a balance: the
  observer sees it in the screed and the hourly re-plan heats less later.

## 0.26.2 (2026-12-02) – after installing 0.26.1 still 32.1 °C
- Owner's log 23:27: corr 2.455 still stored (wound up before 0.26.1), defrost balance open for
  30 min (grace 45 min) → feedback and P part frozen; stage 3 delivered 6.6 kW for 4.43 kW.
- Fix: one-time reset of the stored drive correction (`hp_corr_reset_0262`); feedback frozen only
  during the signal and 10 min after it.

## 0.26.1 (2026-12-02) – drive fix after the first active storage night
- Owner: FloorTwin sends 32 °C while the plan shows ~29 °C, planned kW do not match the heat pump.
  Log 21:01–23:11: plan dipped to 2.0 kW → run floor (supply − 0.5) bound and the anti-windup set
  the correction to floor − model (+1.0 → +3.1 K); the plan rose again → model 29.6 + 2.5 = 32 °C.
  Defrosts with the held setpoint dug the GM to −349 (stage 3, 6.5–6.9 kW for 3.8–4.5 kW wanted);
  the fixed 0.5-K floor would have needed > 2 h to leave stage 3.
- Fix: anti-windup never raises the correction; GM-aware floor (supply − (−GM−30)/60, ≤ 6 K);
  proportional feedback 0.7 K/kW. Checked with a NIBE emulator (owner's stage rule, 2.2/4.3/6.5 kW):
  from GM −349, 6 h at 3–4 kW wanted → delivered within ±4 %, no stop (before: +60 % for 2.5 h).
- Open: the held setpoint during defrost costs ~50 GM per defrost (−240 → −296, −295 → −349);
  the new floor works it off; a GM-neutral defrost setpoint could avoid it (not done).

## 0.26.0 (2026-12-02) – storage plan with the profile limits
- Owner: implement point 1; the planner in storage mode should also take the forecast outdoor
  temperature into account (higher AT → higher COP → lower cost). The latter was already the case
  (hourly COP from the learned COP line at the forecast AT, since the storage planner's start) –
  now shown on the storage page (outdoor temperature and COP chart).
- Done: `hpprofile.heat_limits`, per-hour min/max in `storage.plan`, drive start deadline per hour,
  replay, option `storage_heat_limits_from_profile` (default on).
- Owner's plan for the coming days: very expensive days → storage mode fully used, afterwards
  controller operation again.

## 0.25.1 (2026-12-02) – cleaner compressor profile
- Owner's first full-history profile (216 h steady, 41 bins): heat = 0.17 + 0.083·f + 0.036·T +
  0.0012·f·T (±0.05 kW); smallest continuous heat at −1.3 °C 2.1 kW (owner: the first estimate
  fitted the first night). The stage chart was noisy: the NIBE starts at ~40 Hz for ~5 min and runs
  40 Hz again after a defrost (after a ramp up to ~60 Hz before it). Now excluded: 20 min after a
  start, 10 min before to 20 min after a defrost; `RULES_VERSION` 2 relearns by itself.
- Owner: keep point 2 (generic interface / emulator) in the roadmap, deferred. Very expensive days
  ahead: storage mode fully used, afterwards back to controller operation.

## 0.25.0 (2026-12-02) – COP map from the history
- Owner: the COP map must be recalibratable too. Done: `copmap_job.py` – backfill once from the HA
  history (fit window), button "Aus dem Verlauf neu lernen" (rebuild, replaces the map);
  intervals booked like the online learning. Needs `power_consumption_entity` (add-on default:
  `sensor.nibe_el_leistung`).
- Next: as in 0.24.0 below.

## 0.24.0 (2026-12-02) – compressor power profile
- Owner asked what the "NIBE emulator" would be and how to describe heat pumps more generally
  (sensor "minutes to start" + run time). Agreed design: a generic interface (minutes to start,
  setpoint for a start within T, heat while running, remaining run time) with profiles
  `gm_integral` / `hysteresis` / `modulating`. Owner then gave the NIBE stage rule from
  "Startdifferenz Zusatzheizung" (DM_add = 150; see productContext).
- Owner then proposed to learn the compressor's power profile from the compressor frequency,
  outdoor/source temperature and thermal power instead (independent of the control logic, also for
  ground source), shown on the dashboard, learned right away from the old history (heating, no
  defrost) like the fit. Done: `hpprofile.py`, page "Wärmepumpe", options
  `hp_compressor_frequency_entity` and `hp_source_temperature_entity`.
- Owner's sensor: `sensor.nibe_eb101_ep14_actual_cpr_frequency_outdoor_unit`; the 15 h overlapping
  with the logs give stages 25 / 48 / 74 Hz → 2.2 / 4.3 / 6.5 kW (heat ≈ 0.19 + 0.085·f).
- Next steps:
  1. owner enters the sensor; check the backfill on the full history (temperature terms need
     4 K of outdoor range);
  2. planner `min_heat_kw` / `p_max` per hour from the profile (proposal first);
  3. generic heat pump interface with the `gm_integral` profile (incl. the DM_add stage
     hysteresis) and the emulator on the profile for the replay and the autotune of C.
- Open question: whether `hp_min_heat_kw` may later follow the profile automatically.

## 0.23.0 (2026-12-02) – plan vs reality, phase 3, autotune proposal
- Owner: do 1 (plan vs reality) and 2 (phase 3 evaluation), think about whether tuning C could run
  automatically like the fit. Done: `planeval.py` + storage-page section; replay button. Autotune:
  proposal in `plans/CONTROLLER_AUTOTUNE.md` (feasible; needs a NIBE emulator in the replay; small
  gain while the storage plan is active) – waiting for the owner.
- On the owner's log (2026-12-01/02): room predicted ±0.042 / 0.072 / 0.084 K after 1/3/6 h, bias
  ≈ 0; heat of the next hour ±1.1 kW (stages, before the on/off plan); in band 99.5–100 %; replay of
  35 h: storage ≈ without (0.007 €/day) on those prices.

## 0.22.0 (2026-12-02) – storage phase 6: COP vs supply
- Owner asked whether the planner uses the learned outdoor-dependent COP (yes: `cop_curve`, the
  same line as the load-forecast attribute) and to start phase 6 after listing what else is open.
- Open besides cooling (plans/ROADMAP.md): plan vs reality on the storage page, phase 3 offline
  evaluation, tuning C from active data, hydraulic balancing phase 4 (other session).
- Done: `cop_map` bins + `cop_supply_fit` + per-hour `cop_per_k` in the planner, load forecast from
  the plan's electricity, dashboard "COP-Kennfeld". Learns online from now (no history import);
  calibrates once the supply spans ≥ 3 K (charging days make that quick).
- Next (suggested order): plan vs reality, then phase 3 evaluation, then tuning C.

## 0.21.0 (2026-12-02) – starts and run time
- Owner unhappy with run behaviour (raised hp_min_heat_kw 1.5 → 2.0); wants the storage planner to
  minimise starts and maximise run time. Log 07:00–17:50: runs 1.4 / 2.9 / 3.9 h; 13:06 stop caused
  by the feedback (wanted 1.4 kW, min stage 2.05 kW → setpoint 24.7 at 27.5 supply → GM > 0) and a
  planned 1-h hole at 17:47.
- Done: MILP on/off plan (min heat, start cost 0.15 €, min run 3 h – owner prefers 3), run floor in
  the drive (also for C, owner agreed). 72-h receding-horizon test with the planner's electricity
  model (COP loss of a higher supply included): 10 °C 5 → 3 starts for +0.37 €; 0 °C 3 → 0 starts
  for +0.54 € (without start cost the plan pauses daily in the 17–20 h price peak); 5 °C unchanged;
  ≈ 0.18 € per avoided start; 2 h vs 3 h min run made no difference. A first evaluation with a
  constant COP showed +0.73 € at 0 °C – it ignored the COP loss of pre-charging and overstated
  the value of the pauses. Owner asked why running through at 0 °C can cost more (answer: the
  pauses skip the evening peak). Owner wants to judge 0.15 € / 3 h from the real logs.
- Merged with the parallel session's 0.20.0 (hydraulic balancing, PR #1); this work is
  released as 0.21.0 because 0.20.0 was already published.

## 0.20.0 (2026-12-02) – page "Heizkreise" (hydraulic balancing)
- Owner said "weitermachen": phases 2+3 built – `balance_job.py` (store `balance.json`, daily run
  15 min after the night window via the cycle, run-now flag, revisions with 36 h settling) and
  `dashboard/balance_page.py` (status, recommendation + reading form, rooms, trend, distributors,
  nights, revisions, setup editors with CSV import).
- Checked on the owner's export (fake HA history from the CSV): 5 nights in ~10 s, energy balance
  0.90–1.03, recommendation as in chat (EG/bath/Flur OG/K3 throttled, WF up, K2 kept).
- Owner next: install 0.20.0, fill the page (rooms incl. roles, 18 circuits from the spreadsheet as
  CSV, distributors `sensor.hv_vl_eg/og`, pump 90/100, tick K1/K2/Bad OG, "seit" = 2026-11-27) and
  optionally do the 100 % pump test for `pump_flow_gain`.
- Open (phase 4): learn the room coupling g from the first revision (predicted vs observed),
  adaptive damping, drift detection.

## Hydraulic balancing assistant – plan (2026-12-02)
- Owner: the mean is on target, but each room has a bias; wants a dashboard add-on that balances
  the 18 floor-heating circuits from the flows, lengths and room sensors, takes the new state over
  after each valve change and keeps analysing; fully open circuits (K1, K2, Bad OG?) and the
  constant pump speed are constraints, a higher speed is the last resort.
- Offline analysis of the owner's export 2026-11-28…12-01 done in chat (see learnings.md); a half
  step was recommended, the owner has **not changed any valve yet**.
- Plan written: `plans/HYDRAULIC_BALANCING.md` (config in `balance.json` edited in the dashboard,
  nightly records, optimiser with caps and damping, revision workflow, page "Heizkreise").
- Owner answers (2026-12-02): fully open = Bad OG, K1, K2 but ticked by himself on the page;
  pump 90 % → max 100 %; dashboard only; night 0–6 h with the course watched (AZ PC until
  midnight); show bias to the target and to the room mean (overheating raises all rooms).
- Phase 1 done (unreleased): `balance.py` + tests on the owner's four nights. With the caps the
  first step throttles the EG rooms, Flur OG, K3 and the bath (12.75 → 11.55 l/min), spread
  0.75 → 0.48 K predicted, supply +0.35 K; pump 100 % not worth it.
- Pump curve checked (owner asked, 2026-12-02): GP1 of the VVM 500 (IHB DE 2321-1 p. 33) runs at
  0.21 l/s on the flat part → constant-pressure distributor; throttling others does not help the
  open circuits; 90 → 100 % gives ~+11 % on the open (turbulent) circuits, up to +23 % on the laminar
  EG circuits. Code: `pump_flow_gain` (measured) + corrected note. Suggested owner test: 100 % for
  ~10 min, read K1, K2, Bad Allg., Küche 1.
- Next: phase 2 – daily data job in the loop + `balance.json` store; then the page "Heizkreise".

## Current focus
FloorTwin 0.4.0 is released (image built, CI green). Rollout to the user's Home Assistant is
starting.

## Next steps (owner)
1. Make the repository and the GHCR packages `floortwin-amd64` / `floortwin-aarch64` public.
2. In Home Assistant, add the repository `https://github.com/jhilkert90-wq/FloorTwin`, install
   FloorTwin and run `mode: shadow` next to the legacy add-on. Copy the options and leave
   `flow_rate_entity` empty.
3. After 1–2 weeks: "Log-Auswertung" in the dashboard, then `mode: active` with
   `active_hours: "08:00-20:00"` (legacy stopped).

## Findings from the first legacy shadow night (2026-11-30/12-01, see learnings.md)
- Config set (old 30 °C fit): 4-h prediction MAE 0.08–0.09 K, 3.9× better than the legacy model.
- Auto set (55 °C fit, s0 +1.25): disturbance ran to −2.6 kW, MAE 0.18 K. The cause was s0
  being inconsistent between fit and observer; **fixed in 0.4.1** (s0 −0.41 on the owner's data).
- The fit accepted sets that were not better (2 % tolerance); fixed in 0.4.1 (≥ 0.5 % gain).

## 0.9.0 (2026-12-01)
- The owner asked why the heat plan had gaps (screenshot 0 / 1.8 / 0 kW). Two causes:
  - zig-zag from ~1 ct price differences → new smoothing cost `storage_smoothing_eur_per_kw`;
  - hours after the published prices had the last price (flat 0.3917 from 23:11) → now unknown.
- Owner data (NIBE history, FloorTwin log) analysed; see learnings.md. The owner may tune the
  smoothing: higher = calmer plans, lower = chases smaller price differences.
- Open: check the next shadow plans after the update (expected: smooth heat, `prices_known_hours`
  < 24 before 13:00).

## 0.19.3 (2026-12-02)
- Owner: split the storage chart – room alone, new chart with screed and expected supply, each
  with and without storage. Done; supply = hourly mean screed + heat/kw, None when heat < 0.05 kW.
  Room axis range now includes all band lines (the PV line was cut off when the room stayed low).

## 0.19.2 (2026-12-02) – restart with the storage plan
- Owner asked whether the restart was set right (log until 09:23). Stopping 07:30–08:20 worked
  (GM −273 → +57) but took 20 min longer due to the 2-K down step limit; soft off was throttled by
  the 1-K up step limit → GM +100 in 20 min. Start at 08:43 planned with 402/144 min allowed (hour-0
  demand 0.17–0.56 kW) although the plan wanted 2.1–2.5 kW from the next hour → start ~10:45.
- Fixed: plan-based start deadline (first plan hour ≥ hp_min_heat_kw), `step_limit_free` for
  start push / stopping / soft off. Replay 08:43: 30.5 °C → start in ~60 min.

## 0.19.1 (2026-12-02) – setpoint during DHW / defrost
- Owner set storage_mode active at ~07:16 on 2026-12-02 (plan executed, load forecast from plan,
  plan 0 kW for 1–2 h then 3.6–5.8 kW; ~1.4 €/day).
- Found: DHW 05:17–06:37 (80 min, with a defrost inside) with the setpoint held at 26.8 °C while
  the heating supply cooled to 21–25 °C → GM −157 → −300 → after DHW 3–4.5 kW for ~50 min although
  plan/C wanted 0 (room 22.36 → 22.41).
- Owner: FloorTwin may send during DHW/defrost to mirror its current intent incl. shutting down;
  the supply sensor shows the heating circuit during DHW; during defrost the supply can fall
  towards clamp_min → defrost keeps the previous setpoint instead of following the supply.
- Done: `_blocking_setpoint` (off / gm_neutral / hold_defrost), grace without hold, deduplicated
  blocking reasons. Replay of the morning: GM +57 (stop) instead of −321.

## 0.19.0 (2026-12-02) – installation assistant
- `wizard.py` + dashboard page "Einrichtung" (first-start default). Factors: U × 0.8 on the design
  heat load (owner confirmed: heat load at 20 °C design, 5 kW at NAT −12 °C), Cs 0.556·A·d,
  R 1/(h·A) with h tiles 10.8 / vinyl 8 / parquet 7 / carpet 5, Cr 0.17 / 0.20 / 0.24 kWh/(m²·K),
  gfp 0.7 × output, gpv 0.3 / 0.6 / 1.0. Owner's house: Cr +1 %, Cs +1 %, R +7 %, U −2 % vs fit.
- Found while checking in the browser: a click on the already selected page deselected the
  segmented control and jumped to "Status" – fixed (page restored).

## 0.18.1 (2026-12-02)
- Owner agreed: the defrost rest is no longer booked into the outlet (statistics only).
- Owner asked: upper limits for comfort weight (0.5) and smoothing (0.02) with the default in
  brackets; band names "Absenken bis Ziel − K (teurer Strom)", "Vorheizen bis Ziel + K (günstiger
  Strom)", "Vorheizen bis Ziel + K (PV-Überschuss)" (owner proposed "Abkühlung zulässig / Überhitzen
  / PV-Überschuss nutzen"; "Absenken/Vorheizen" chosen as heating terms – owner may still prefer
  his wording); price legend "Preis (×10 ct/kWh)".

## 0.18.0 (2026-12-02) – interactive storage page
- Owner's log 2026-12-01 19:09 – 12-02 05:37 (0.17.0): room − target +0.01 ± 0.01 K (0.00…+0.04);
  owner happy. Night with 8 defrosts (~every 70 min).
- Found: HP-drive correction climbed to +2.3 K (supply 29–30 °C vs model 27.8; GM −250…−350,
  4–7 kW delivered vs 2.5–3.4 wanted). Cause: defrost events close with a "deficit" that is booked
  into the outlet, while the observer already sees the defrost loss in the screed (C asks more) –
  double counting; plus surplus at close was dropped and the feedback was frozen most of the night.
  Replay: symmetric booking still +2.5 K; no booking max +0.2 K. Owner agreed: rest is statistics
  only (0.18.1).
- Owner's house: 170 m², mostly parquet, timber frame, well insulated, heat load 5 kW at NAT −12 °C
  (design 20 °C). Formula check vs fit: Cs 0.556·A·d → 6.1 (fit 6.06, d ≈ 6.4 cm), R 1/(7·170) → 0.84
  (fit 0.79), U 5/32 = 0.156 vs fit 0.128 (real ≈ 0.8 × design), Cr timber frame with screed
  ≈ 0.17 kWh/(m²·K) (fit 28.7) – the "light 0.06" class was wrong.
- Done in 0.18.0: simulation (3 band values + comfort weight + smoothing), apply via Supervisor,
  options reload without restart, screed with/without storage, auto refresh with freeze.
- Next: 0.19.0 installation assistant (agreed: stay an add-on, wizard in the dashboard).

## 0.17.0 (2026-12-01) – defrost ± energy balance
- Owner: wants a clean ± balance (negative power as kWh, positive power at start/end of the
  defrost counted), 45 min waiting is too long (next defrost may start in humid weather). DHW is
  not balanced (C sees the cooled screed via the observer – would double count).
- Done: `hpdrive.defrost_update`; cap `defrost_recovery_grace_minutes` 30 (was 45, had no effect).
  Replay of 16:54–17:36: taken 0.26 kWh, balance −1.43 kWh at the end of the defrost (wanted 5 kW
  after airing), recovery 6.5–6.9 kW repaid 0.8 kWh in 30 min, 0.64 kWh deficit to the feedback.

## 0.16.0 (2026-12-01) – heat pump drive via degree minutes
- Owner's log 12:11–16:15: FloorTwin (active) wanted ~1.7 kW but sent only ~1 K above the water;
  NIBE starts at GM −200 (owner: 4 stages – off until gm_start, standard, medium, maximum
  frequency with deeper GM; off at GM > 0; GM capped at +100) → no heat for 4 h, then 7 kW.
  Airing at 16:20 only coincided (the start estimate reached 0 at ~16:15 anyway).
- Owner's sensor `sensor.wp_minuten_bis_start_heizen` (state = minutes to start; attributes
  status, gm_now, gm_start −200, gm_stop 0, supply_actual_c, required_supply_c = FloorTwin's sent
  value, expected_runtime_min). Owner: do not steer towards GM 0 – raise the requested supply
  when more heat is needed than delivered.
- Added `hpdrive.py`: start push, running feedback, soft off; options hp_start_estimate_entity,
  hp_off_below_supply_k 0.5, hp_start_max_delay_min 45, hp_min_heat_kw 1.5,
  hp_heat_feedback_k_per_kwh 1.0. Replay of 12:11: start after ~50 min instead of ~4 h.
- Owner should set `hp_start_estimate_entity: sensor.wp_minuten_bis_start_heizen`.
- Open: storage plan / load forecast still assume the planned heat arrives (the drive makes it
  arrive); watch the first real starts and the running feedback (correction range −4…+6 K).

## 0.15.1 (2026-12-01) – full code review
- Owner asked for a full review (all modes incl. storage), plan first, then "alles umsetzen".
- Fixed: load forecast used the plan when it did not control; screed-COP cost of charging; supply
  limit at the end of each hour; PV/grid heat split reporting; outdoor forecast aligned by
  timestamps; grace status "held (grace)"; Tibber throttled (30 min / 5 min when empty).
- Checked and fine: heat transfer formula (owner logs: P/(supply − screed) median 0.96 vs model
  0.92 kW/K), controller C chain, observer, LP constraint signs, convex segments, terminal energy.
- Kept on purpose: unknown price hours before 13:00 filled with the mean of today's known hours.

## 0.15.0 (2026-12-01)
- Owner asked for a building heat load sensor like `sensor.ml_heating_building_curve_kw`. Added
  `sensor.floortwin_building_load_kw` = U·(target − outdoor) (no gains, legacy definition
  HLC·ΔT); with the owner's fit (U 0.1278) and 2.2 °C outside ≈ 2.57 kW. Own sensor only; the
  legacy name is not written (it is not in the shared contract).

## 0.14.0 (2026-12-01)
- Owner: remove the options that are no longer needed from the UI. Removed
  `pv_offset_start_share`, `price_lookahead_hours`, `pv_lookahead_hours`,
  `price_min_spread_eur_kwh` and the flat-offset code (`pricing.compute` / `target_offset`);
  `pricing.current_info` keeps the expected power and the price sensors. Saved values are ignored
  by `config.apply`.

## 0.13.0 (2026-12-01)
- Owner had `electricity_price_enabled: false` (explains the flat 0.30 € plan prices). Decision:
  prices and offsets only together with the storage – "either on or off". Offsets never shift the
  target; storage off → no effect, shadow → shadow plan only, active → plan controls. Fallback
  without a plan: C on the plain target.
- The flat-offset options of 0.7/0.11 were without effect here and were removed in 0.14.0.
- Owner should set `electricity_price_enabled: true` for the plan to use prices.

## 0.12.0 (2026-12-01)
- Owner (14:44, storage shadow, FloorTwin `mode: active` since 12:01): "room without storage"
  sinks to ≈ 22.2 °C at 09:00 instead of 22.3. Cause: C's integral wound up after the fireplace
  (room 0.3–0.4 K above target for hours, C still heating a little → not frozen): −0.04 → −0.42 K·h
  from 11:00 to 12:11. Simulation: I −1.2/−2.0 K·h → minimum 22.24/22.20 °C.
- Fix: integral zone `cascade_i_zone_k` 0.15 K; one-time reset of the stored integral
  (`state.i_zone_reset`).
- Watch: tomorrow morning room vs 22.3 °C; the storage tab's "without storage" line should stay
  near 22.3.
- Verified on the owner's log up to 13:54 (still 0.11.0): FloorTwin sends since 12:11; I ran to
  −0.96 K·h (errors −0.20…−0.38 K, all outside the zone). Replay with the zone: I stays −0.044.
  Simulation from the 13:54 state (room 22.66, screed 23.46, outdoor 2.4 °C): old I → 22.26 °C at
  ≈ 09:00, new I → 22.30 °C. Still to see: a log from 0.12.0 ("integral … reset once").

## 0.11.0 (2026-12-01)
- Owner: the PV offset should not jump around the threshold; ramp from 50 % of the threshold to
  the threshold, and take cheap/expensive into account. Clarified with the owner: threshold =
  100 % coverage; blend the price offset into the PV offset; option with default 0.5.
- Done: `pv_offset_start_share` (0.5), offset = (1 − s)·price + s·PV. Found and fixed a second jump:
  the expensive offset (effective price) stayed at −0.1 and dropped to 0 at ≈ 620 W when the
  current hour was the most expensive one; now expensive = grid ratio · (1 − PV coverage now).
- Only matters with `storage_mode` off/shadow or cycles without a valid plan; the storage plan
  handles PV continuously.
- Known, not changed: the price look-ahead offsets have a dead band (min spread) and can step by
  a few hundredths of a kelvin; unrelated to PV.

## 0.10.1 (2026-12-01)
- Owner asked when the plan becomes invalid, what the flat offsets are, and how to see it.
  Answer: practically only on solver/planner errors; observer not ready → model curve with the
  flat offset; band_violated / missing prices do not invalidate. Made visible: status text,
  `storage_plan` attribute, dashboard warning, log warning with the reason.

## 0.10.0 (2026-12-01)
- Owner: "couple the screed storage with the target offsets – otherwise the offsets make no sense
  to me – and make it switchable to active". Done: `storage_mode: active`; the offsets are only the
  plan's band; outlet from the planned heat; load forecast from the plan.
- Simulated closed loop: active 5.84 € vs flat offsets 5.88 € vs plain C 6.03 € per day (see
  plans/SCREED_STORAGE.md); the margin over the flat offsets is small.
- Smoothing default 0.01 → 0.002; the owner probably has 0.01 saved and should set 0.002.
- Suggested rollout: FloorTwin stays `mode: shadow`, set `storage_mode: active` and watch the
  executed plan (status tab, log `Storage plan executed`), then FloorTwin `mode: active`.
- Open: does the real house follow the plan (planned vs measured room)? Offline replay (phase 3).

## 0.9.1 (2026-12-01)
- The owner's first smooth plan after 0.9.0 (13:32: +0.03 €/day, heat 1.6–3 kW, no gaps).
- Owner's request: show the room temperature without storage in the "Speicher" tab → plan
  attribute `baseline_room_end_of_hour`, dotted line in the room chart.
- Backlog item done: status tab "Estrich (Modell)" with the measured return next to it and an
  explanation (mean of the whole storage mass, ≈ return + s0 while heating).

## 0.8.4 (2026-12-01)
- The first storage plan after a restart was flat-priced, because the plan ran before the price
  refresh in the same cycle. Fixed.
- The load forecast shows DHW 0.0 kWh on purpose: the owner set `heat_forecast_include_dhw: false`,
  because DHW is passed to EOS Connect separately (owner, 2026-12-01). Not a bug.
- Noted, not changed: in shadow mode, grace holds FloorTwin's own last calculation (21.5 °C from
  before the DHW) while C would ask for 25.5 °C. In active mode the held value is the real
  setpoint.

## 0.8.3 (2026-12-01)
- The owner's first shadow plan (11:50, fire burning, room 22.7 °C) showed "band violated 6.6 K·h,
  −0.13 €/day". The upper limits are now max(band, baseline); the same case gives +0.15 €/day
  with no violation.
- `sensor.betriebsmodus_wp` = `hw` during DHW (confirmed).

## 0.8.2 (2026-12-01)
- The owner saw "Noch kein Plan" in shadow mode. The planner only ran in normal control cycles,
  and all cycles since 10:55 were "off" (the DHW issue) or blocked. It now runs in every
  heating-season cycle, and the dashboard shows the last plan.

## 0.8.1 (2026-12-01)
- The owner reported "nothing computed since 10:55". The cause: DHW (`dhw=True`) while
  `sensor.betriebsmodus_wp` was not "heat" → status 6 and a standby-only load forecast. It is now
  treated as blocking with the last active mode.
- The fireplace entity flapped (off 11:31, on 11:35), which restarted the burn time; a start
  memory with a 60-min gap was added.
- Asked the owner for the raw states of `sensor.betriebsmodus_wp` (DEBUG log now shows them).

## Screed storage phases 1+2 (0.8.0)
- `storage.py` LP planner + shadow integration: `sensor.floortwin_storage_plan`, a log line, a
  dashboard tab "Speicher" and the log evaluation.
- Expected ≈ 0.12 €/day on a 0 °C day with the 2026-12-01 prices (grid band ±0.1 K). The owner
  enables it with `storage_mode: shadow`.
- Next: the owner runs the shadow for some days; then phase 3 (offline replay with recorded
  prices/PV) and phase 4 (load forecast from the plan).

## Screed storage plan (2026-12-01)
The owner noticed that the "screed as storage" phase is still open (only the flat PV offset
exists). Plan written: `plans/SCREED_STORAGE.md`.
- Hourly LP over 12–24 h (scipy HiGHS); PV is priced at the feed-in tariff.
- C follows the planned screed/room trajectory.
- `storage_mode` off/shadow/active.
- Expected storage on the reference house: ≈ 15–20 kWh th ≈ 20–30 % of a winter day.

Owner answers (2026-12-01):
- the comfort band comes from the existing offsets (−0.1 / +0.1 / +0.5 for PV);
- household surplus, battery ignored, no grid export;
- EOS plans the heat pump load from our forecast;
- the feed-in tariff of 0.079 €/kWh is correct;
- a Tibber price entity with 15-min `data` exists.

Next: phase 1 (planner core) when the owner gives the go.

## 0.7.2
- The owner asked whether FloorTwin "knows it cannot cool in heating mode". It does: the power
  is clipped at 0, and the log now says "gains exceed losses …".
- The expected heat pump power samples are persisted (before, every restart fell back to the
  fallback and the PV offset jumped).

## Fireplace burn time (0.7.1)
The remaining burn time now counts down from the fireplace entity's `last_changed`. 2026-12-01: the
owner lit the fire at 09:31; at 09:48 C correctly asked for no heat (gains 3.7 kW > loss 2.65 kW)
while legacy still heated at 27.6 °C.

## Target offsets (0.7.0)
Three offsets:
- `price_cheap_offset_k` (+);
- `price_expensive_offset_k` (−);
- `pv_offset_k` (+, without prices).

The legacy options `price_target_offset`, `price_expensive_overshoot`, the percentiles,
`price_cost_mode_enabled`, `price_band_up_c` / `price_band_down_c` and `price_cost_*` are removed.

New/renamed options:
- `price_lookahead_hours`;
- `pv_lookahead_hours`;
- `price_window_hours`;
- `price_min_spread_eur_kwh`;
- `household_power_offset_kw`.

Expected power: `sensor.floortwin_hp_expected_power` always, and the legacy name in active mode.

## Owner's installation after the s0 fit (2026-12-01 08:49)
- The manual fit gave status `s0_updated`: s0 +1.25 → **−0.387 K**; the validation-day
  disturbance −1.68 → −0.22 kW; the dynamics are kept (no ≥ 0.5 % gain, MAE 4 h 0.112 K).
- The observer was rebased automatically ("parameter set changed").
- The next cycle was a defrost (heat −5.7 kW): blocking status 2 is handled correctly, and the
  net interval heat is 0.79 kW.
- Before the fit, C gave 25.8 °C (raw) at 08:48, the same as the legacy outlet, with the PV
  forecast at 0.55–0.75 kW.
- Next: watch the screed estimate settle with the new s0 during the next heating periods; the
  legacy nightly fit can now be switched off (`two_node_fit_enabled: false` in the legacy
  add-on).

## 0.6.2 (2026-12-01)
- The owner's log after 0.6.1 showed that the disturbance reset worked (−0.05 kW), but s0 was still
  +1.2469: FloorTwin's own fit had not run (imported legacy run date). 0.6.2 runs it right away.
  Until updated, the owner was told to press "Fit jetzt starten".
- Expect after the fit: s0 ≈ −0.4, a screed estimate about 1.6 K lower, and C asking for more heat
  than the 22.4 °C raw outlet seen at 08:38.

## 0.6.1 (2026-12-01)
- The owner's first shadow run showed an outlet of 29.4 °C vs 25.8 °C for legacy, with PV in the
  forecast. The cause was the imported legacy disturbance (−2.6 kW); it is now reset on the first
  start and on every parameter change.
- Each cycle now logs its reasoning (observer, C, outlet, load forecast) for easier remote
  diagnosis.
- Next: the owner checks the new log lines after updating; the C outlet should then be close to
  or below legacy while the house is warm and PV is coming.

## Load forecast (0.5.0 / 0.6.0)
FloorTwin publishes the EOS Connect load forecast (`attributes.forecast`, legacy format):
- always as `sensor.floortwin_wp_load_forecast` (0.6.0, owner's decision; the legacy sensor is never
  written). EOS Connect is pointed at this sensor when switching; compare it with the legacy
  sensor first.

The COP starts from the imported legacy bins at half weight and learns from Pth and electrical
power. The legacy forecast counts counter heat (defrost positive), so its COP may be a few
percent higher than FloorTwin's net-heat COP.

## Defaults (0.4.2)
The option and model defaults now hold the 2026-12-01 fit (fireplace 4.47 kW, s0 −0.41). The
owner's existing FloorTwin installation keeps its saved options (still the old set, fireplace
1.18 kW) until the `two_node_*` options are changed in the add-on configuration. With
`params_source: auto` that only matters as a fallback.

## Learning hand-over (decided 2026-12-01)
FloorTwin learns on its own from now on. After the first successful FloorTwin nightly fit, the
owner switches off the legacy fit (`two_node_fit_enabled: false` in the legacy add-on). Fixes go
into FloorTwin only.

## Open questions
- Dew point / 17–18 °C cooling limit (see productContext.md).
- Summer data export for the cooling work.
- Should the dashboard UI be translated to English as well? It is German for now.

## Recently done
- 2026-12-01: moved into its own repository; review fixes (baseline after switching modes,
  bounds after the step limit, `active_hours` curve, legacy codes on the shared state, exact
  interval power); memory bank, release tooling and English docs.
