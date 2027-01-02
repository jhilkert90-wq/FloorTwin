# Progress

## Added (0.145.0)
- Under trial: `cascade_after_gains` (`aftergains.py`, card `development.after_gains_results`). Tests: `tests/test_aftergains.py`, `tests/test_both_modes.py`.

## Added (0.144.0)
- Under trial: `hp_freq_limit_window_adapt` (`heatwindow.length_factor`, card `development.adapt_results`). Tests: `tests/test_heatwindow.py`, `tests/test_both_modes.py`.

## Added (0.143.0)
- Under trial: `hp_freq_limit_window_carry_all` (`heatwindow.carry_all`, `_carry`, `_parked`; card `development.carry_results`). Tests: `tests/test_heatwindow.py`
  (both ways of `by_plan`), `tests/test_both_modes.py`.

## Released (0.142.0)
- `two_node_disturbance_keep` and `import_areas` on by default, out of `development.FEATURES`; their result tables are gone. Run switched off in all three
  storage modes too (`tests/test_both_modes.py`).

## Added / fixed (0.141.0)
- Under trial: `forecast_course` (`foresight.py`; plan: `fire_lift_k`), `pv_snow` (`snowpv.py`). Tests: `test_foresight.py`, `test_snowpv.py`, each in all modes.
- Fixed: `dhw.cheapest(runs=…)`: no cold-start cost for a charge when controller C's forecast has the heat pump running right before.

## Fixed (0.140.1)
- Hot water in the storage plan stays at the cheapest start in the stages for fewer starts and longer runs (`storage.plan`). Charts with controller C in charge
  show the decided charge (`web/data.decided_charge`). Tests: `tests/test_dhw.py`, `tests/test_cforecast.py` (`shadow`, `off`, `active`).

## Added / fixed (0.140.0)
- Cooling: `cooling_min_outdoor_c` in the planner and for the start; firmer start without degree minutes. Tests: `tests/test_cooling.py`, all three storage modes.

## Added (0.139.0)
- Under trial: `cooling_plan_enabled` (`coolplan.py`), `cooling_control_enabled` (`cooldrive.py`), tab "Kühlung" on "Entwicklung" (`development.COOLING_TAB`).
  Tests: `tests/test_cooling.py`, `tests/cool_house.py` (NIBE with degree minutes, minute by minute), in all three storage modes.

## Added (0.138.0)
- Under trial: `hvac_demand_enabled` (`hvacdemand.py`): heating limit, cooling start, demand (`heat` / `neutral` / `cool`); optional `heating_limit_control_entity`,
  `cooling_start_control_entity`. Tests: `tests/test_hvacdemand.py`, in all three storage modes and in heating, cooling and off.

## Added (0.137.0)
- Under trial: `backup_enabled` (`backup.py`, `web/backups.py`): daily backup, before updates and imports, by hand, download, upload, restore of everything or a
  part; `state.UPGRADES`, `config.RENAMED`. Tests: `tests/test_backup.py` (restore into a new installation in all three storage modes).

## Added (0.136.0)
- Under trial: `fireplace_savings`, `fireplace_water_jacket` (`firesave.py`, sensor `fireplace_water_temp_entity`): heat, electricity and money the fireplace saves, per day,
  month and year, with a sum in euros. Tests: `tests/test_firesave.py`, in all three storage modes.

## Added (0.135.0)
- "Energiefluss jetzt": arrow from PV to the room with the sun's heat (`web/data.sun_heat`, live PV and sun protection). Tests: `tests/test_live.py`,
  `tests/test_both_modes.py` (the sun lowers the demand of plan and controller C, the same heat is shown).

## Added / fixed (0.134.0)
- Under trial: `room_sensor_standstill` (`standstill.py`, `cycle._standing_still`): a room sensor without a new value for hours is reported and counts as
  missing (heating curve, out of the room mean, not learned from). Tests: `tests/test_standstill.py`, every control test in all three storage modes.
- Documentation: an own automation that passes the frequency limit on needs two more steps in "FloorTwin silent" for the time FloorTwin is back.
- Pages: no old plan as what comes (`web/data.newest_plan`, `nothing_planned`, `no_forecast_text`), "Warum?" names the heating curve, the chart without a
  plan keeps one time axis (`barW`). Tests: `tests/test_web.py`.

## Fixed (0.133.2, code review, second part)
- A hot-water or defrost status that hangs on "on" (`blocking.hanging`, `cycle._ignore_hanging`): off after 6 / 2 h, reported, not learned from.
- Entities typed with a space or capitals (`config.typed`); unreadable bytes in the log; memory of the export (`export._write_cycles`); a nightly run
  that hangs (`fit.MAX_RUN_H`).
- Tests: `tests/test_status_hangs.py`, `test_log_rotation.py`, `test_export.py`, `test_review_parts.py`.

## Fixed (0.133.1, code review)
- Control: one broken value (state, option) no longer ends every cycle; status 7 with the time of the last good cycle; frequency cap released when
  FloorTwin controls nothing; impossible sensor values, target / mode / outdoor sensor away for long; clock set back; weather time-outs.
- Hot-water window over midnight, half-hour prices, push messages, °F forecasts, import of Excel files and after a restart, balancing in the
  background and with a night over midnight, pages with nan and with the reason when nothing is sent.
- Tests: `tests/test_review_cycle.py` (all three storage modes), `tests/test_review_parts.py`. Left out: question 28 in `activeContext.md`.

## Added / fixed (0.133.0)
- Under trial: `hp_freq_limit_floor_line` (`floorline.py`), `cascade_cop` (`ctune.electricity`, `_pick`), `two_node_airing_not_above_model`
  (`observer._above_model`). `cascade_calm`: a begun start is kept (`controller.keep_start`).

## Fixed (0.132.1)
- The heating curve's cost lacked the heat of open return valves (`storage.curve_heat(valve_kw)`, `valves.save_hours`, `stats` `vo`).
- `tests/test_cost_order.py`: the owner's order heating curve > controller C > storage plan.

## Added / fixed (0.132.0)
- Under trial: `cascade_after_dhw` (`controller.demand_ahead`, `go_on`): controller C goes on heating right after hot water, by its demand then.
- Fixed (display): `c_forecast` during a charge, too; "Warum" says that the heat pump goes on when the degree minutes are led.

## Added / fixed (0.131.0)
- Fixed: a hot-water go without a charge was booked as done with a cold tank; now `st["retry"]`, another charge 2 h later (`dhw.retry`).
- Fixed (display): `c_forecast` with warm-up and a smallest heat from the own heating windows; run-on in the heating-window tooltip.
- Under trial: `hp_delay_in_plan` (`hpdelay.py`: start delay, run-on, decided pauses in the plan) and `cascade_calm` (`controller.calm_pause`).

## Added / fixed (0.130.0)
- Under trial: `dhw_precharge_steady` (`dhw.precharge_kw`): controller C's raise before hot water by the steady demand, both logged and compared.
- Fixed: `c_forecast` lacked the raise, took the charge at the hour's start and did not know it with `storage_mode: off`.

## Added (0.129.0)
- `hp_freq_limit_window_budget_kwh` (under trial with `hp_freq_limit_window`): the fixed 0.5 kWh as an option; `development.Value` for
  numbers that belong to a feature under trial, edited on its card.

## Fixed (0.128.1)
- "Modell & Fit" did not render since 0.128.0, in every mode: a second `compareHTML` in `app.js` replaced the first one.

## Added (0.128.0)
- Under trial: `balance_compare` (`balance_compare.py`): test change, frozen expectation, before/after comparison on *Heizkreise*; nights carry
  the controller that heated (`run`). Fixed: a refresh in flight overwrote an edit.

## Released (0.127.0)
- `storage_defrost_due`, `storage_min_pause_hours`, `hp_gm_no_step_limit`: on by default, expert settings instead of "Entwicklung".

## Fixed (0.126.0)
- `heatwindow`: length also from windows without a defrost, loss by the share that had one, account of controller C limited.
- `lowering`, `violations`, `planeval`: only cycles and plans the storage plan really controlled.
- `cascade_autotune`: from 7 days on, at once when switched on. New: `tests/test_both_modes.py`.

## Added (0.125.0)
- `hpdrive.gm_limits`: start, stop, additional heat from the sensor, then `hp_gm_start`, `hp_gm_stop`, `hp_gm_aux_start_difference`.
- `cforecast.py`: 24-h forecast of controller C on the emulator, shown on the pages while it heats; guided setup step "heatpump".
- Fixed: pages showed the storage plan as the coming heat while controller C heats; comfort share used one band for all days.

## Added (0.124.0)
- Under trial: `cascade_autotune` (`ctune.py`, `hpsim.py`): weekly replay of 28 days with 48 combinations, held-out comparison.
- Card "Wer steuert die Heizung?" (`settings.control_view`, action `control_mode`): storage plan, controller C, controller C alone.

## Added (0.123.0)
- Under trial: `two_node_airing_own_trend` (`observer.own_fall_k_per_h`): the room's trend of the 2 h before comes off the fall; every fast
  fall is logged (`observer.airing_fall`) and listed on the page.

## Landed (0.122.0)
- `heatwindow` keeps the parts of a window (`parts`: frequency, minutes) and the chart stacks them.

## Fixed (0.121.1)
- `two_node_missing_heat`: single minutes without a value (restart) reset the time a valve has not moved.

## Added (0.121.0)
- Under trial: `two_node_missing_heat` (`missingheat.in_plan`): the plan counts the missing heat of 7 days and holds steady valves.
- Fixed: a restart during a defrost taught almost no loss; a window ended as a pause while the compressor ran on.

## Changed (0.120.0)
- All pages show measured values live (`web/live.py`), limit and running heating window from the minute loop (`livefile.py`).

## Changed (0.119.0)
- `hp_freq_limit_window` (still under trial): countdown for the length, `loose` minutes teach nothing, net start of the plan's soft
  start (before: gross, the first hour too high in frost), texts with reasons. `loosefix.py`: one-time correction of old comparisons and windows.

## Added (0.118.0)
- Under trial: `hp_freq_limit_correction_by_hz` (`heatcorr.py`): correction per 2 K × 5 Hz, converted at a relearned profile,
  comparison on the card. Chart "Korrektur je 2-K-Bereich": error left, green = fits. "Wärme je Heizfenster": first card, always.

## Added (0.117.0)
- `lowering_log` (still under trial): overshoot after a heating stop (`overshoot.py`), third table on the card.

## Added (0.116.0)
- `lowering_log` (still under trial): raises (`high_point`) and times outside the comfort band (`violations.py`) with verdict,
  reason, latest reaction and avoidable hours; second table on the card (`results["more"]`).

## Added (0.115.0)
- Under trial: `hp_freq_limit_window` (`heatwindow.py`): one frequency per heating window, account and carry-over, learning of
  length, heat factor and defrost loss per situation, steady setpoint, capped rate before hot water; texts, chart
  "Wärme je Heizfenster", comparison on the card.

## Added (0.114.0)
- Under trial: `presence_entities` (`presence.py`): record of `zone.home` from switching on, missing heat learned nightly, used
  only when the forecast from an empty house gets better on left-out days; observer, forecast, card, export.

## Changed (0.113.1)
- Page "Einstellungen": expert settings first, 17 groups in five areas (`EXPERT_AREAS`), setup, start values and import
  folded below; edits of expert options count as unsaved changes (before, the automatic refresh could drop them).

## Added (0.113.0)
- Under trial: `comfort_start_after_fall` (`comfortguard.expected_low`, `observe`, `note`): further trigger of the comfort start
  from the measured room, its fall and the learned after-fall; learned, logged and shown also while off.

## Added (0.112.0)
- Under trial: `lowering_log` (`lowering.py`), observation only: plan at the start of a lowering against what followed, split
  into the causes, `lowering_log.jsonl`, table on the card, `storage.valve_share` in the cycle row.

## Fixed (0.111.3)
- `target_shift_k` was never copied into the cycle row, so both room charts drew the coming band around the plain target;
  the tests used rows with the key. Legend entry for the band.

## Fixed (0.111.2)
- Defrost profile: events and countdown starts limited per class (200 per 10 Hz × 2 °C) instead of 400 in all; older ones
  added once from the history (`add_old_events`), bins untouched.

## Fixed (0.111.1)
- Smallest frequency: nothing learned from `hp_freq_limit_low_zone_above_c` up, the set minimum holds (`learned_floors`,
  `floor_is_set`); chart draws `floor_line` with the step; the defrost card names the limit of 400 stored defrosts.

## Added (0.111.0)
- Under trial: `two_node_weather_loss` (`weatherloss.py`): `lag_h` in the parameter set, blocked cross-validation chooses delay
  and wind and decides whether they are used, `params_weather.json`, card with the result.

## Added (0.110.0)
- Under trial: `storage_defrost_due` (heat of the next defrost off the plan's start screed, logged always),
  `storage_min_pause_hours`, `hp_gm_no_step_limit` (step limit and "off" setpoint held in a defrost).

## Fixed (0.109.1)
- `band_violated` is judged against the band's edge, not the planning line; `below_band_k`, `reserve_used_kh` and `band` in
  the cycle row; the sentence names the amount; the evaluation skips rows without the new key.

## Added / fixed (0.109.0)
- `two_node_profile_observer` (under trial): the daily pattern is known heat for the observer, `state.profile_kw` in the log,
  range of the planned unexplained heat on the card.
- Replay after a parameter change over 14 days, from 7 days on with at least 0.1 kW uncertainty; `kv` of the set in charge per
  row; one-time recomputation (`dist_replay_01090`).

## Fixed (0.108.2)
- Outages: outdoor value and its bias, PV and heat-pump values (disturbance frozen), status entities held 30 min, store rows
  unknown instead of 0, PV correction, household profile, options file.
- Exchanges: room and return (`Observer.new_sensor`), rooms, fireplace, outdoor/weather, household, prices start again.
- Parameters: `kv`, `dpv`, `uw`, t0 trigger the replay; `params_log`; no phantom fire when t0 falls.
- Known and left: a new room sensor is right only after about a day (lasting part follows with 12 h).

## Fixed (0.108.1)
- `two_node_disturbance_keep`: `Observer.replay` over the cycle log instead of converting the moment; `transfer` (only the
  lasting difference) as the way out without log; one-time repair; `sd_dist` and `storage.unexplained_kwh` logged.

## Added / fixed (0.108.0)
- `import_areas` (under trial): checklist at the import, per area kept or separated; only changed areas relearn, retry
  every hour, fits and import job no longer overlap.
- Fires of the import are forgotten with it; the statistics start at the import instead of 1970.

## Added / fixed (0.107.0)
- `fire_forecast_ramp` (under trial): calm start of the fire forecast, both forecasts logged, comparison on the card.
- Nightly search of the import's hand-over until it is known, store rebuild once; reduced manifest and job status in the export.
- Room models learn from the fire's strength instead of on/off.

## Fixed (0.106.2)
- Plan costs and savings cover the first 24 h; the stored heat difference at that point is part of the saving
  (`stored_diff_kwh`, `stored_diff_eur`). The savings chart converts older 48-h rows.

## Changed (0.106.1)
- History import: Home Assistant first (`import_ha.py`), hand-over date and comparison on the page, hourly means of an
  export in their hour. Checked with the owner's raw history: the rebuilt store equals the Home Assistant one.

## Added (0.106.0)
- `sun_without_pv` (under trial): `sunestimate.py`, `irradiance_entity`, own field `sun_est_kw`, nightly collection of the
  clearness, comparison with a PV sensor on the card.
- Not tested: a real installation without PV; spring and summer.

## Added / fixed (0.105.0)
- `sun_season` (under trial): `sun_ref` in the parameter set, `sunseason.py` with the monthly comparison.
- The nightly fit and the dashboard are own processes and now load `location.json` (before: default longitude).
- Days with a PV reading of 0 from morning to evening are left out of the fits (15 such days in the owner's store).

## Added / changed (0.104.0)
- `solar.py`, PV size south and north in the assistant (options `pv_south_kwp`, `pv_north_kwp`), latitude.
- README: requirements (measured and estimated kept apart), savings over 20 days instead of one day.

## Added (0.103.0, under trial, off by default)
- Guided setup (`web/guide.py`): six steps, automation with the own entities, `mode` switch the server checks.
- PV forecast formats (`pvforecast.py`): Solcast, lists, several sensors; corrections restart with the source.
- Documentation: Forecast.Solar through its Home Assistant action and a template sensor.

## Added / changed (0.102.0)
- Sensor catalogue `web/sensors.py`, optional sensors by topic, search in the picker, clearing.
- Expert options regrouped with search and filter; 22 German option texts were still English.
- German guide `floortwin/DOCS.de.md` with a comparison test.

## Fixed / changed (0.101.0)
- Example automation passes the supply on only with `mode: active`; before, it repeated a frozen value
  after a change from active to shadow.
- Port 8099 off by default; `all_addon_configs` mapping, `legacy_import.py` and its option removed.

## Added (0.100.0)
- `sensor.floortwin_heating_curve` (outlives the add-on); example automation falls back to it.

## Added (0.99.0, under trial, off by default)
- `two_node_disturbance_keep`: `Observer.transfer` instead of a reset at a new parameter set.
- `two_node_fit_heat_balance`: second set in `params_balance.json`, fitted and compared every night.
- Live results on the page "Entwicklung"; own fire heat and daily pattern per set.

## Added / fixed (0.98.0)
- Page "Entwicklung" for features under trial (`development.py`), empty so far.
- Fit: no deadlock any more (`limit_curve`), first fit without limits, works without a heat meter.
- `two_node_params_source: auto` by default; setup check for reference house, flow, hot-water status.
- `heartbeat.py`, `/api/health` 503, Supervisor watchdog; example automation with a fallback.

## Changed (0.97.1)
- `disturbance_forecast` is in the model group of the expert settings.

## Added / changed (0.97.0)
- Option `disturbance_forecast` (default `fade`; `off` = plan and heat forecast without the disturbance).
- Missing heat of the model learned and checked once a day, logged only (`missingheat.py`).

## Fixed (0.96.2)
- Storage plan prices floor heat in hours shared with hot water at the power it really needs.

## Removed (0.96.1)
- DHW comfort check before the go (`_dhw_comfort_check`), without effect since 0.55.2.

## Added (0.96.0)
- Learned PV forecast factor per clock hour (`pvprofile.py`, option `pv_forecast_profile`).

## Added (0.95.6)
- PV band in the plan chart and the storage room chart, following the target per hour.

## Fixed (0.95.5)
- Baseline and savings use the room-control shift; plan chart band follows the target per hour.

## Fixed (0.95.4)
- Chart legends show solid, dashed and dotted lines apart.

## Changed (0.95.3)
- Balancing recommendation names the bottleneck room (`bottleneck`) and explains the throttling.

## Changed (0.95.2)
- Room tile: set target next to the shifted reference target; phone notification example in DOCS.

## Fixed (0.95.1)
- `nan` / `inf` sensor states are no value and an outage.
- Defrost profile learning no longer stops at a cycle without outdoor temperature.
- DHW window on the daylight-saving day, charge ending during a gap, PV during the preheat.
- Import times without a zone read as local time; valve course follows the daylight-saving change.

## Added (0.95.0)
- Learned sun-protection course per hour of day in every forecast (state of now for the first hour).
- Household profile per hour of day and home battery in the PV surplus of the storage plan.
- Both courses on Modell & Fit → Gelernte Einflüsse.

## Added (0.94.0)
- Setup check with sensor picker on Einstellungen; overview card for red points.
- Output follow check (heat pump setpoint against FloorTwin's value, ±1 K); `hp_setpoint` in the row.
- One upload for history and fit grids; documentation "First setup" with an automation example.

## Added (0.93.0)
- Standard / Experte toggle per browser; Diagnose menu, detail charts and expert settings only in Experte.
- Overview figure: time in the comfort band over 7 days with hours below and above.

## Fixed (0.92.3)
- Valve heat taken from the screed in plan, controller C, load forecast, leads, comfort start.
- Room sensor away: heating curve after `fallback_room_missing_min` (30 min).
- Outdoor away without forecast: last value for 6 h.
- Learned maximum of 0 kW caps the demand; band comparison row without storage without hours.
- ruff error classes clean in `app/` and `scripts/`, checked in CI.

## Changed (0.92.2)
- Band variant comparison counts hours outside each variant's own band.

## Fixed (0.92.1)
- Expert settings show the MQTT link as the control loop reports it (`mqtt_status.json`).
- Wrapping table columns wrap again on narrow screens.

## Added (0.92.0)
- Storage page: band variant comparison with comfort figures and apply; comfort in every replay.
- Statistics cost chart as two pairs with savings in the tooltip.

## Added (0.91.0)
- Statistics: saving against C split into timing gain and charging loss, loss-free bound, planned
  saving; C replay sees the forecast it would have had (`REPLAY_VERSION` 3).
- Storage: optional uncertainty reserve `storage_reserve_k_per_k` with the measured forecast spread.

## Fixed (0.90.0)
- Statistics: C replay with the measured heat, comparisons over the same hours, curve strictly by
  the outdoor temperature, one electricity model with defrosts, cooling apart, coverage shown.
- Added: `fixed_price_eur_kwh`.

## Added (0.89.0)
- Sensor health with `sensor.floortwin_notification`, `notify_service`, Diagnose → Sensoren.
- Fast re-publish after an HA restart; retry 60 s after a network failure.
- Fixed: unavailable heating control shown as missing sensors.

## Fixed (0.88.1)
- Expert settings load in the add-on again (pyyaml was missing from the image).

## Added (0.88.0)
- Own sensors via MQTT discovery with unique IDs; REST fallback; password masked.

## Changed (0.87.5)
- Room live filter snaps only after a steady hour; the room page shows the smoothed values.

## Changed (0.87.4)
- The fit-page card "Estrich minus Rücklauf je Außentemperatur" is removed.

## Fixed (0.87.3)
- A defrost's ramp-up no longer becomes the smallest frequency (it paused the night run).

## Works (0.87.2)
- *Heizkreise* names the room temperature source of the balancing; a switch re-evaluates.

## Fixed (0.87.1)
- The balancing card on *Diagnose → Räume* shows before its first data, with the reason.

## Works (0.87.0)
- The balancing can take the room models' corrected daily room temperatures (option, default
  nights); comparison on *Diagnose → Räume*.

## Works (0.86.0)
- Room models with a PV split morning/afternoon where it helps (K2, K3), recency weighting, and a
  model for rooms far from the reference (Ankleide/WF).

## Fixed (0.85.2)
- Room live state restarts after a new fit or a lasting gap to the measurement; accepted room
  models use all data.

## Fixed (0.85.1)
- Room models learn heat in kW; inputs are kept in the learned range; room files in the export.

## Works (0.85.0)
- Own target offset per room (±2 K) for the room control on *Diagnose → Räume*.

## Works (0.84.0)
- Room models per room of the circuit setup, the weighted room mean on *Diagnose → Räume*
  (shadow by default) and, when switched to active, control on it.

## Works (0.83.1)
- Einstellungen loads section by section; a failing section names its error.

## Works (0.83.0)
- Comfort start before the room leaves the band; an announced start is held once under way.

## Works (0.82.2)
- Frequency card separates limit, plan and measurement and explains a heat pump above the limit.

## Works (0.82.1)
- Auto-tune over its own range (default 14 days) with coverage, savings column, remaining time and
  an honest text when no step saves a start.

## Works (0.82.0)
- Storage plan by goals (cost, then starts, then run hours) with `storage_cost_tolerance_pct`;
  soft start (`storage_ramp_kw_per_h`) in the plan and in each cycle; *Automatisch abstimmen*
  with a recommendation; replay priced on the measured efficiency curve; simulation form with the
  profiles Sparsam / Ausgewogen / Ruhig / Eigene.

## Works (0.81.0)
- Basic/expert options (HA tab shows 26), expert editor and cleanup on the dashboard; five pages
  plus a Diagnose menu, hidden pages and cards without their feature; one savings number against
  controller C; prices from any HA price sensor (`price_entity`); short add-on docs with the full
  reference in docs/REFERENCE.md. The full review (A and B items) is done.

## Works (0.80.0)
- PV forecast shift learned daily from the log (owner: +45 min); airing detection paused 2 h after
  a fire; heat carrier and spread options. Review items A8 and A10 closed without code.

## Works (0.79.0)
- Correctness release from the full review: observer restart keeps the slow disturbance; clean
  train/validation split with a noise test for new sets; cluster-robust standard errors; sensor
  units (kW, °F, l/h …) converted; time zone, longitude and currency from HA; statistics price PV
  surplus at the feed-in tariff and replay the heating curve; fit warm-up from the last heating
  row; wind loss at the simulated room and in the filter's Jacobian.
- Still open from the review: physics release 0.80.0 (A8, A10, A11, A14, A15) and end-user release
  0.81.0 (B1–B6), each needs the owner's go.

## Works (0.78.2)
- A new fit set keeps the expected disturbance; the lenient fresh mode ends after any written run.

## Works (0.78.1)
- Fit keeps s0 when a new value would worsen the validation days; fit page shows s0 by outdoor
  temperature.

## Works (0.78.0)
- Dashboard, messages, charts, sensor names and status texts in English or German (HA language);
  English README with schematic and screenshots; CSV import reads English headers.

## Works (0.77.2)
- Plan views and plan evaluation correct for any storage horizon (first 24 h compared with a day).

## Works (0.77.1)
- Dashboard views and export read the rotated log part too; stats keep unreadable old hours.

## Works (0.77.0)
- Defrost during hot water: electricity to hot water, screed heat to heating; rising DHW COP line;
  plan pays the screed heat of a charge's defrosts; COP sentence per hour.

## Works (0.76.2)
- Observer takes the measured room after one hour of an airing dip that does not recover.

## Works (0.76.1)
- PV production and forecast in all plan / history charts; wind note on the fit page.

## Works (0.76.0)
- Optional wind sensor: learned wind heat loss in fit, observer, forecast and plan.

## Works (0.75.2)
- Statistik: controller C per day replayed from the log; standby apart; COP line scaled per day.

## Works (0.75.1)
- Statistik and the history card keep heating and hot water apart (no totals).

## Works (0.75.0)
- Plan cost against the bare heating curve everywhere; page Statistik with energy, TAZ/MAZ/JAZ,
  costs and savings per day, month and year.

## Works (0.74.1)
- An unavailable fireplace temperature no longer drops a burning fire from model and plan.

## Works (0.74.0)
- Hot-water hours: plan Hz and the driven heat use the rate in the minutes without hot water; the
  dashboard shows the two one after the other. The fireplace saving is shown with the plan's cost.

## Broke and fixed (0.74.0)
- 0.73.0 relearned the defrost profile only over the fit window and dropped the imported history
  (owner: 1261 → 266 cycles); v4 relearns from the import start.

## Works (0.73.0)
- Defrost shown as such on Übersicht; Kamin page; COP explanation; frequency chain on Regelkreis.

## Works (0.72.0)
- The storage plan carries the required compressor frequency per hour (sensor attribute and the
  Plan, Übersicht, Speicher and Wärmepumpe pages).

## Works (0.71.0)
- One dashboard (FastAPI + plain JS) for everything; the image no longer carries Streamlit.
- Wärmepumpe → Verdichtergrenze shows the current frequency-limit state in paragraphs.

## Works (0.70.0)
- Web dashboard has every function of the previous dashboard: Wärmepumpe learning buttons, the
  `hp_min_heat_kw` adoption and frequency reset, the balancing export (with raw data) and import.

## Works (0.69.0)
- Web dashboard shows the legacy-lock and plan-not-executed warnings, airing, the learned fireplace
  with relearn, the switched circuits, the daily profile and the glossary.

## Works (0.68.0)
- Web dashboard page Speicher: plan KPIs and charts, what-if simulation with runs table and apply,
  savings per plan, COP map with relearn, plan against reality with the background replay.

## Works (0.67.0)
- Web dashboard page Einstellungen (wizard with preview, InfluxDB import, start-data upload) and
  editing on Heizkreise (setup tables and CSV, reading, goal, night locks).

## Works (0.66.0)
- Web dashboard page Modell & Fit: nightly fit (status, parameter sets, history, start button),
  fit window comparison with its buttons, log evaluation, analysis export (ingress only).
- The fit note on the return-valve branch names the real reason.

## Works (0.65.0)
- Web dashboard pages Heizkreise and Warmwasser; buttons for the manual charge, its cancel, the
  hot-water calibration and the balancing run (ingress only).
- "Warum?" says "steht" for a stopped pump and gives the end of a pause that starts now.

## Works (0.64.0)
- Web dashboard pages Verlauf (room, supply, screed, plan; 6 h to 7 days) and Wärmepumpe
  (compressor profile, frequency heat map, frequency-limit learning, defrost profile).

## Works (0.63.2)
- Web dashboard shows the fireplace (pill, flow box, card, "Warum?", strip, timeline, table, loop).

## Works (0.63.1)
- Web dashboard shows the planned hot-water charge (strip, timeline, table, card, "Warum?") and
  all three price classes in the legend.

## Works (0.63.0)
- Web dashboard with Übersicht, Plan and Modell & Fit (control loop), on ingress and on port 8099
  (read-only). The previous dashboard is proxied under /legacy, websocket included (checked locally
  on the export of 10.12.).

## Works (0.62.0)
- Plan COP from the defrost profile without steps between temperature bins and humidity classes.

## Works (0.61.2)
- Frequency cap: the GM are pulled to the highest-stage depth in about 8 min when the compressor
  stays below the cap with heat short.

## Works (0.61.1)
- Balancing nights are read on the morning they end even after an earlier run that morning.

## Works (0.61.0)
- Manual extra hot-water charge from the dashboard (cheapest start inside today's window).

## Works (0.60.0)
- Nightly fit with its own airing filter (owner: 5.7 % instead of 30 % windows dropped) and the
  validation over all windows on the fit page.

## Works (0.59.0)
- Live prediction follows the planned heat after the first hour (8-h MAE 0.21 → 0.12 K offline).
- Nightly fit keeps parameters the data cannot tell from zero (q0, kv, dpv on the owner's grid).

## Works (0.58.0)
- Storage plan with graduated deviation cost: wide price bands no longer give on/off plans.

## Works (0.57.0)
- Shadow works on the current heating data alone (heat pump setpoint or measured supply).

## Works (0.56.0)
- Fresh install with only room / target / outdoor / supply runs in shadow and active mode (test).
- All own sensors fully described; legacy lock covers every publishing path; dead code removed.

## Works (0.55.2)
- DHW start locked 30 min ahead; low mode reaches its GM in ~20 min; no 25-Hz floors in the range.

## Works (0.55.1)
- The 20–25 Hz range follows a lowered threshold at once; no false floors after a lowered cap;
  thin humidity bins pooled for the plan's net COP.

## Works (0.55.0)
- Frost hours of the storage plan priced with the measured net COP per frequency; expected heating
  costs within a few percent on 07.–09.12. Speicher page smoothing up to 0.2.

## Works (0.54.0)
- Rolling intermediate step for plan jumps > 0.8 kW; smoothing default 0.03 €/kW.

## Known gap (0.54.0, addressed in 0.55.0)
- Planner COP 35–40 % too optimistic in frost at high Hz (expected vs measured costs, 07./08.12).

## Works (0.53.3)
- Heating-circuit settling 12 h, stored revisions shortened on load.

## Works (0.53.2)
- Compressor-cap status in paragraphs; the comparison shows its ice share and the ice-free profile.

## Works (0.53.1)
- Heizverteiler-Import offers own uploads and the data-import folder, files can be unticked.

## Works (0.53.0)
- Switched circuits learned per entity (kv, return shift), the screed measured while a circuit
  flows, kv anchored at the direct estimate (`kv_updated`). Checked on the owner's grid (kv 0.23,
  ret −0.21); not yet seen live.

## Works (0.52.0)
- Heizverteiler-Import (CSV) → imported nights under Nächte; "Ausgangsstand gilt seit". Tested with
  synthetic HA-history CSVs; not yet used by the owner.

## Works (0.51.0)
- Goal "genau angleichen" two-stage: same spread, circuits as open as possible. Tested on the
  fixture and the owner's store of 2026-12-08; not yet seen by the owner.

## Works (0.50.0)
- Pressure coupling learned from re-read untouched circuits; until learned eps = 0 (as before).

## Works (0.49.0)
- Heizkreise: goal "möglichst offen" (default), locked nights, ZIP export (+ raw nights from HA).
  Tested on the fixture and the owner's store of 2026-12-08; not yet seen by the owner.

## Works (0.48.0)
- 20–25 Hz range above an outdoor threshold (mode `low`, GM-led) and a time range selector for all
  time charts (24 h default on Wärmepumpe / Verlauf). Not yet seen live.
- 0.47.0 confirmed live (export 2026-12-08 10:02): floor 31 Hz at −5 °C within minutes, trim
  +0.23/+0.36 kW without oscillation, 38 samples in 3.5 h, ice slope 3.2 %/K.

## Works (0.47.0)
- Minute loop of the frequency limit (live floor, heat trim, 5-min samples). Replay only, not yet
  live.

## Works (0.46.0)
- Icing factor + rising cap, learned smallest Hz per °C, learning no longer blocked by the defrost
  balance (replay of the owner's export: 24 comparisons instead of 0), learning charts, airing
  window 10 min. Not yet seen live.

## Works (0.45.1)
- Storage plan follows controller C in hours without PV when the price offsets are ≤ 0.05 K;
  frequency-limit learning state in the status line. Not yet seen on the owner's installation.

## Works (0.45.0)
- Optional control entity for the frequency limit (direct `set_value`). Not yet used on the owner's
  heat pump.

## Works (0.44.0)
- Compressor frequency limit (option + switch, cap / smallest-stage mode, learned offset); DHW
  preheat ignores direct starts (prior 45 → 15 min); compressor profile 10-min steady window;
  fireplace t0 grid from 28 °C. Not yet used on the owner's heat pump.

## Works (0.43.2)
- Fit no longer blocked by kv at its bound; plan text = chart (net) plus gross; DHW and fireplace
  learn from the whole history.

## Works (0.43.1)
- Import derives the basement valve history from RT_Keller. Not yet run on the owner's data.

## Works (0.43.0)
- Airing detection, room dropout smoothing, daily gain curve (gated), afternoon PV gain, kv after
  20 open hours. On the owner's export the fit is accepted (validation MAE 4 h 0.073 → 0.066); the
  gain curve did not pass its gate on the 4 cold validation days.

## Works (0.42.0)
- Return valves: learned diverted heat, observer and plan take them into account. Not yet run on
  the owner's data.

## Works (0.41.3)
- Fit store without day-border holes; fireplace and DHW learn from the whole import; a lasting
  disturbance stays in the forecasts.

## Works (0.41.2)
- The full import (Jun 2025–Dec 2026) builds; the COP map relearn no longer crashes on adjacent
  cooling and neutral days and covers the whole import.

## Works (0.41.1)
- Import uploads up to 1 GB per file, streamed to disk.

## Works (0.41.0)
- Import reads the legacy wide exports and HA history CSVs fast, pre-assigns legacy column names,
  weights rooms, bridges DHW charges over defrosts, stores heating / cooling / neutral days.
- All data count the same (no import down-weighting, profile forgetting off by default).
- Fit window comparison (60 days vs all heating days) with owner buttons. Not yet run on the full
  history.

## Works (0.40.0)
- InfluxDB history import (dashboard page "Datenimport"): several CSV files, column mapping,
  combined room temperature, gaps/outliers, summer left out, substitute sensors; Übernehmen
  rebuilds the fit store and relearns all profiles from the import. Not yet run on real data.

## Works (0.39.1)
- Hot water during a heating run starts without preheat, also in the fallback choice.

## Works (0.39.0)
- Fit data rebuilt after a sensor change; fresh first fit.
- 15-min prices for the plan's blocks and quarter-hour DHW starts.

## Works (0.38.0)
- Planner charges the defrost-dependent marginal cost of high power and uses the frequency with
  the most net heat as its maximum (wet frost weather).

## Works (0.37.2)
- At the GM floor the setpoint stays near the supply (+2 K); defrost balance closes again.

## Works (0.37.1)
- Plan and heat pump drive stay within the learned compressor maximum; no correction wind-up at the
  GM floor.

## Known issues
- Observer disturbance around −0.9 kW in daytime (2026-12-03/04): gone in the later evaluation (see learnings.md).

## Works (0.37.0)
- DHW: GM steered during the charge when heat follows (seamless switch to heating); compressor
  preheat learned from the frequency and planned (warm / cold variants); clock-aligned starts with
  hysteresis and a confirmed go; comfort check before the go; planning reserve 0.05 K; fireplace
  t0 grid up to 56 °C.

## Known issues (fixed in 0.37.0)
- DHW planned right before heating still gave two starts (GM +100 at the end of the charge).
- Planned DHW start drifted with the clock and flipped once to an expensive "now".
- DHW duration from standstill underestimated (compressor preheat inside the learned rate).
- Plan aimed exactly at the lower band edge; band violation flagged too late (2026-12-04 morning).

## Works (0.36.0)
- Speicher chart shows the planned DHW heat and the expected fireplace heat.

## Known issues (0.33.0–0.35.0, fixed in 0.36.0)
- DHW shading in the Speicher chart missing on the live dashboard (row lacked `dhw_occ`).

## Works (0.35.0)
- Fireplace heat from the BT53 temperature (k, t0 learned nightly), course of a burning fire
  predicted and used by C, storage plan and load forecast; on/off as backup.

## Works (0.34.0)
- DHW: charge from standstill costs a start in the plan; tank cooling learned per hour; extra
  charge predicted; one-button / nightly calibration from 30 days; planned charges only in the
  window, manual charges counted at any time.

## Works (0.33.0)
- Hot water planned in a window (storage MILP or cheapest start for C), go output, learned
  duration/COP/volume, charges outside the plan detected within 15 s.

## Works (0.32.1)
- Storage chart and heat pump table show the planner's net maximum and the gross maximum.

## Works (0.32.0)
- Page "Heizkreise": whole setup from one CSV (and download); CSV-loaded circuits survive saving.

## Known issues (0.31.0, fixed in 0.32.0)
- Page "Heizkreise": circuits loaded from CSV were lost on "Einrichtung speichern".

## Works (0.31.0)
- Plan hours beyond Tibber from the Energy Price Forecast EU forecast (learned line) or yesterday's
  profile; Tibber retried every 5 min after 13:00.

## Works (0.30.0)
- Calmer storage plan: observer room, plan-change cost, young runs keep running, stability metrics.

## Works (0.29.1)
- Simulation "Zurücksetzen" without a Streamlit error.

## Known issues (0.29.1, addressed in 0.30.0 – to be confirmed on the owner's data)
- Storage plan jumped between cycles (median 1.8 kWh change in the next 6 h, withdrawn starts).

## Works (0.29.0)
- Analysis export ZIP (`export.py`, dashboard expander on Status and Log-Auswertung).
- Status tiles and charts follow the storage plan (plan room/screed instead of HA setpoint and C's
  slab target); plan charts drawn at the hour end with the measured start.

## Works (0.28.0)
- Defrost profile (net heat / net COP per frequency × outdoor × humidity), countdown thresholds,
  plan limits net of defrosts, drive gross conversion, frequency-distribution reset.

## Works (0.27.0)
- Outdoor forecast bias correction (lasting + fading part) for C, the storage plan and the load
  forecast.

## Works (0.26.5)
- Compressor profile table: P90 labelled, planner maximum per temperature shown.

## Works (0.26.4)
- A defrost counts as "running" for the storage plan: no fresh minimum run after each defrost.

## Works (0.26.3)
- No downward step limit while the heat pump delivers too much; C's start delay from the profile.

## Works (0.26.2)
- Drive feedback active 10 min after a defrost; wound-up correction reset once.

## Works (0.26.1)
- Drive: correction no longer wound up by the run floor; high stages after a defrost come down fast.

## Works (0.26.0)
- Storage plan with per-hour min/max heat from the compressor profile; AT/COP chart on the storage
  page.

## Works (0.25.1)
- Compressor profile ignores start-up and defrost programmes (owner's NIBE: 40 Hz phases).

## Works (0.25.0)
- COP map filled from the HA history on first start and rebuildable from the dashboard.

## Works (0.24.0)
- Compressor power profile from frequency, source temperature and heat, learned from the HA history
  (backfill at start-up, nightly update); page "Wärmepumpe" with curve, kind, stages, min/max heat
  and an `hp_min_heat_kw` proposal.

## Works (0.23.0)
- Plan vs reality and the multi-day replay on the storage page; interval energies in the log.

## Works (0.22.0)
- COP vs supply learned (2-D bins, fit, planner uses the learned loss); load forecast from the
  plan's electricity; COP map on the storage page.

## Works (0.21.0)
- Storage plan with on/off, minimum heat, start cost and minimum run (MILP); drive keeps a wanted
  run going.

## Works (0.20.0)
- Dashboard page "Heizkreise": hydraulic balancing (night evaluation per circuit/room, bias to the
  room mean, damped recommendation with fully open caps and pump check, revisions with settling).

## Works (0.19.3)
- Storage page: separate room chart and screed + expected supply chart.

## Works (0.19.2)
- Start deadline from the storage plan; step limit skipped where it only delays GM steering.

## Works (0.19.1)
- Setpoint during DHW/defrost mirrors FloorTwin's intent (no GM drift); grace without hold.

## Works (0.19.0)
- Installation assistant (dashboard page "Einrichtung") with plausibility checks and charts.

## Works (0.18.1)
- Defrost rest no longer booked into the outlet; band names and limits in the dashboard.

## Works (0.18.0)
- Interactive storage page (simulate, compare runs, apply to the configuration), auto refresh with
  freeze, options reload without restart.

## Works (0.17.0)
- Defrost booked as a ± energy balance (taken / returned kWh, deficit to the feedback, daily stats).

## Works (0.16.0)
- Heat pump drive via degree minutes (start push, delivered-heat feedback, soft off).

## Works (0.15.1)
- Review fixes: load forecast only from an executed plan, screed-COP cost, hour-end supply
  limit, timestamped weather forecast, Tibber throttle.

## Works (0.15.0)
- `sensor.floortwin_building_load_kw` (building heat load at the target, legacy-style curve attributes).

## Works (0.14.0)
- Flat-offset options and code removed; configuration page only shows options that act.

## Works (0.13.0)
- Price/PV offsets only as the storage band, coupled to `storage_mode`; no direct target shift.

## Works (0.12.0)
- Controller C integral zone (no windup after the fireplace).

## Works (0.11.0)
- PV offset blended with the price offset from `pv_offset_start_share` (no jumps); expensive offset
  fades with the grid share.

## Works (0.10.1)
- Status sensor and dashboard show whether the storage plan was executed, and why not.

## Works (0.10.0)
- `storage_mode: active`: outlet from the storage plan, offsets as its band, load forecast from the
  plan; fallback to C with flat offsets.

## Works (0.9.1)
- Storage tab shows the room without storage; status tab labels the screed as a model value.

## Works (0.9.0)
- Storage plan smoothing (`storage_smoothing_eur_per_kw`) and unknown prices after the published
  Tibber data.

## Works (0.5.0)
- Heat pump load forecast for EOS Connect (legacy format), learned COP, DHW and standby;
  imports the legacy learned data.

## Works (0.4.1)
- s0 is estimated consistently with the observer; the fit accepts only real improvements.

## Works (0.4.0)
- Observer, controller C, safety chain, hold after blocking, model heating curve.
- Shadow / active modes, `active_hours`, lock against running together with the legacy add-on.
- Shared sensor contract and the `sensor.floortwin_*` sensors.
- Target offsets cheap / expensive / PV (0.7.0), nightly fit, one-time legacy import.
- Dashboard: status, trend, fit, log evaluation.
- Cooling planner (log only).
- CI with tests, image build (no overwrites) and automatic releases.

## Missing / planned
- Real-world validation in the user's house (shadow → active).
- Tuning of Kp / Ti / screed time from active data.
- Screed as storage: phases 1, 2, 4, 5 done (active since 0.10.0); open: 3 (offline replay on real
  prices), 6 (COP vs supply), real-house validation of active.
- Later: cooling control.

## Backlog
- Dashboard: label the screed as a model value and show the return temperature next to it (see
  activeContext.md, next fix release).

## Known issues
- GHCR images must be public for Home Assistant: the first install failed with 401 until the owner
  changed the package visibility.
- The supervisor warns that the map types `addon_config` / `all_addon_configs` are legacy names.
  The new names still need to be checked before switching.

## Release history
| Version | Date | Notes |
|---|---|---|
| 0.4.0 | 2026-12-01 | first release as a separate add-on |
| 0.4.1 | 2026-12-01 | s0 observer consistency, calmer fit acceptance, legacy store merged as seed |
| 0.4.2 | 2026-12-01 | default parameters = 2026-12-01 fit (fireplace 4.47 kW, s0 −0.41) |
| 0.5.0 | 2026-12-01 | heat pump load forecast for EOS Connect |
| 0.6.0 | 2026-12-01 | load forecast always `sensor.floortwin_wp_load_forecast`; option `heat_forecast_sensor_entity` removed |
| 0.6.1 | 2026-12-01 | disturbance reset after import/parameter change, explanatory logs, robust observer state |
| 0.6.2 | 2026-12-01 | immediate s0 fit for imported legacy sets; legacy fit_last_run.json no longer imported |
| 0.7.0 | 2026-12-01 | three target offsets (cheap / expensive / PV), expected-power and offset sensors |
| 0.7.1 | 2026-12-01 | fireplace: remaining burn time instead of a fixed 3.5 h every cycle |
| 0.7.2 | 2026-12-01 | expected HP power persisted across restarts; clearer "no heat needed" log |
| 0.8.0 | 2026-12-01 | screed-storage planner (LP) in shadow mode: sensor, log, dashboard, savings |
| 0.8.1 | 2026-12-01 | DHW no longer "heating off" (last active mode kept); fireplace flaps continue the same fire |
| 0.8.2 | 2026-12-01 | storage planner runs in every heating-season cycle; dashboard shows the last plan |
| 0.8.3 | 2026-12-01 | storage upper limits = max(band, baseline): a warm room is no violation |
| 0.8.4 | 2026-12-01 | storage planner refreshes prices before planning (no flat-priced first plan) |
