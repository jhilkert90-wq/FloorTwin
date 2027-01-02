# Changelog

All notable changes to FloorTwin are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html). See
[docs/RELEASING.md](docs/RELEASING.md) for what counts as a major, minor or patch change.

## [Unreleased]

## [0.145.0] - 2027-01-02

### Added
- **Heat in time after fire and sun (`cascade_after_gains`, under trial, off, page *Entwicklung*).** While the fireplace or the sun heats the house and for 12 hours
  after it controller C aims 0.05 K higher, so that the screed is warm again before the room falls. A pause held by the calmer controller C ends as
  soon as the forecast asks for nearly the smallest stage. While the storage plan heats, nothing changes.

### Changed
- Page *Entwicklung*: the newest features come first.
- The description of `storage_min_pause_hours` says that it also holds for controller C (with `cascade_calm`); 0 switches it off for both.

## [0.144.0] - 2027-01-02

### Added
- **Length of the heating windows learns along (`hp_freq_limit_window_adapt`, under trial, off, page *Entwicklung*).** So that as little heat as possible is left
  open at the end of a window: the expected length follows the last windows, windows after hot water or a pause are learned apart, the rest is planned
  down to 15 minutes before the defrost, and catching up may take 2.3 instead of 1.6 kW above the demand. Works with the storage plan and with controller C.

## [0.143.0] - 2027-01-02

### Added
- **Make up for all missing heat (`hp_freq_limit_window_carry_all`, under trial, off, page *Entwicklung*).** With the calm control per heating window all planned
  heat that is missing after early or long defrosts, for example in snow, goes to the next windows until it was delivered, also through hot water, at most
  1.6 kW above the demand. So far at most 1 kWh went on, and only once. Works with the storage plan and with controller C.

## [0.142.0] - 2027-01-02

### Changed
- Two functions have left the page *Entwicklung* and are now on by default. A value you have set yourself stays.
  - Keep the unexplained heat (`two_node_disturbance_keep`): a new parameter set no longer starts it again at 0. In *Experteneinstellungen → Unerklärte Wärme
    und Lüften*.
  - CSV import per area (`import_areas`): the checklist under *Alte Messwerte importieren* is always there. Without a choice nothing changes, all areas use
    the import. In *Experteneinstellungen → Modell und Fit*.

### Removed
- The tables of both trials on the page *Entwicklung*. The values are still in the log and at the import.

## [0.141.0] - 2027-01-02

### Added
- **Heat ahead evenly (`forecast_course`, under trial, off, page *Entwicklung*).** Controller C takes the hourly course of outdoor temperature, sun, fireplace
  and other gains for the next 12 hours and asks for the evenest heat that keeps the room at the target, instead of working with one average. The storage plan
  aims 0.05 K higher during a fire and for 12 hours after it. Against nights in which the room gets too cold after a fire.
- **Snow on the PV modules (`pv_snow`, under trial, off, page *Entwicklung*).** When the weather entity reports or forecasts snow, FloorTwin counts on little PV
  electricity until it has thawed, and takes the sun's heat in the house from the radiation or the PV forecast. Nothing is learned from the PV of these hours.

### Fixed
- Hot water with controller C: later starts in the window counted as cold starts of the heat pump even when it will be heating right before. So the charge often
  came at the beginning of the window, in the coldest hours.

## [0.140.1] - 2027-01-01

### Fixed
- Storage plan: hot water was often planned at the start of its window instead of at the cheapest time. With `storage_cost_tolerance_pct` above 0 the search
  for fewer starts and longer runs could move it within the allowed extra cost. Now price and PV surplus decide.
- With controller C in charge the charts on *Übersicht* and *Plan & Speicher* showed the hot water of the storage plan, which only compares. Now they show the
  charge that will come, as "Warum macht der Regler das?" already did.

## [0.140.0] - 2027-01-01

### Added
- Cooling (under trial): `cooling_min_outdoor_c` (15 °C), the outdoor temperature from which on the heat pump can cool. Below it FloorTwin starts no cooling and
  plans around it, so a hot day after a cool night is prepared for in time.

### Fixed
- Cooling (under trial) without a sensor for the degree minutes: after a long pause the first start could take more than 90 minutes and was given up.

## [0.139.0] - 2027-01-01

### Added
- **Cooling planner (`cooling_plan_enabled`, under trial, off, page *Entwicklung*, new tab *Kühlung*).** Best start and end of cooling from the forecast of the next
  24 hours, so that the room stays below target plus band with `cooling_certainty_pct`. FloorTwin learns how far its forecast is off. It counts the screed,
  the supply limit, the dew point and, if wanted, the battery's state of charge (`cooling_battery_enabled`). It sends nothing.
- **Cooling control (`cooling_control_enabled`, under trial, off).** FloorTwin leads the heat pump after this plan, with the storage plan as with controller C. If
  `heating_control_entity` only shows what the heat pump does, FloorTwin decides itself when to cool. Only tried in a simulation so far.
- Optional sensors `cooling_dew_point_entity` and `cooling_gm_entity`.

### Changed
- *Entwicklung* has two tabs: heating and general, cooling.

## [0.138.0] - 2027-01-01

### Added
- **Heating limit and cooling start for any heat pump (`hvac_demand_enabled`, under trial, off, page *Entwicklung*).** Three sensors:
  `sensor.floortwin_heating_limit`, `sensor.floortwin_cooling_start` and `sensor.floortwin_hvac_demand` with `heat`, `neutral` or `cool`. Computed from the
  house model, with outdoor temperature and sun of the last and the next 24 hours. FloorTwin's own control does not change, with the storage plan as
  with controller C.
- `heating_limit_control_entity`, `cooling_start_control_entity` (optional): settings of the heat pump FloorTwin writes both limits to, in active mode.
- Documentation: example automation for the filter time of the heat pump's mean outdoor temperature.

## [0.137.0] - 2027-01-01

### Added
- **Backup and restore (under trial, page *Entwicklung*).** The new card *Sicherung* backs up settings, house model, everything
  learned, heating circuits and statistics, offers each backup for download and restores it: everything, settings only or learned
  data only. After a new installation the card is also on the page *Einstellungen*. With `backup_enabled` (off by default) FloorTwin makes a
  backup every day at 4:30, before the first run of a new version and before a history import, and keeps 7 days, 4 weeks and 12 months. Works the
  same with the storage plan and with controller C.
- `sensor.floortwin_backup`: time of the last backup (only with `backup_enabled`).

### Changed
- The add-on may now write to Home Assistant's folder `share`. Backups are in `share/floortwin`, where they stay when the add-on is uninstalled.

### Fixed
- A stored state of another format is converted or kept beside the new one. Before, FloorTwin would have started empty and written over it.

## [0.136.0] - 2027-01-01

### Added
- **What the fireplace saves (`fireplace_savings`, under trial, off, page *Entwicklung*).** The page *Statistik* shows per day, month and year how much
  heat, electricity and money the fireplace saves for heating. Heat that only warms the room above the target, and heat the house does not need in the 24
  hours after, is taken off. Works with the storage plan and with controller C and changes nothing in the control.
- **Fireplace with a water jacket (`fireplace_water_jacket`, under trial, off).** The heat the fire brings into the hot-water tank counts too, with a sum of both in
  euros. FloorTwin sees it by the tank temperature (NIBE: BT6) rising while the fireplace is hot and no charge runs. In other systems another sensor in the tank can be
  entered (`fireplace_water_temp_entity`). Switched on, such a rise no longer disturbs the learned cooling of the tank.
  Both cards list the last fires, also while the features are off. Amounts in euros need known prices or `fixed_price_eur_kwh`.

## [0.135.0] - 2027-01-01

### Added
- **The sun's heat in "Energiefluss jetzt".** An arrow leads from PV to the room with the heat the sun gives the room now, as the fireplace has one. The
  control has always counted on this heat, with the storage plan as with controller C, also without a PV surplus; only the picture lacked it. The number is
  estimated from the PV power with the values learned for your house and the sun protection, and follows both live. Without sun there is no arrow.

## [0.134.0] - 2027-01-01

### Added
- **Room sensors that stand still (`room_sensor_standstill`, under trial, off, page *Entwicklung*).** When the battery of a room sensor is empty, Home Assistant often
  goes on showing its last value, and FloorTwin controls a temperature that no longer exists: in a simulated house the room drifted 1 K away from the
  target within a day, with the storage plan as with controller C. Switched on, a room sensor without a new value for 6 hours (`room_sensor_standstill_hours`)
  is reported and counts as missing until its value changes. For the room temperature the learned heating curve takes over at once; a single room only
  leaves the weighted mean, and nothing is learned from these hours. The limit adapts to the sensor: it is at least twice its longest standstill of the last 7
  days. The card shows both for every room sensor, also while the feature is off.

### Fixed
- **Automation "FloorTwin is silent" in the documentation.** Where an automation of your own passes FloorTwin's frequency limit on, two more steps at the end
  are needed. Without them the heat pump could go on without a limit after FloorTwin was back, until the limit changed.
- **Pages while nothing is planned** (room sensor missing for longer, heating off). "Heute geplant", the chart on *Plan & Speicher*, the savings and the
  hot-water window went on showing the last plan, however old it was. Now the reason stands there, and the old plan is called "Letzter Plan". "Warum?" said that
  controller C holds the target although the learned heating curve did. Without a plan the chart's time axis was also stretched.

## [0.133.2] - 2026-12-31

More faults from the same code review. With working sensors the heating runs as before.

### Fixed
**Control, with the storage plan and with controller C**
- **A hot-water or defrost status that stays on** (a helper nobody switched back because Home Assistant restarted during the charge, or the wrong
  entity) kept FloorTwin from controlling for as long as it lasted; in a simulated house with controller C the room was 2 K too warm after a day.
  After 6 hours, a defrost after 2, FloorTwin now reports the status, controls without it and uses it again once it has been off. Nothing is learned
  from such hours.
- **An entity entered with a space, an invisible character or capital letters** (copied from a chat or a web page) was not found, and the sensor counted as
  missing.

**Pages and learning**
- **Unreadable characters in the control log**, as a power failure can leave them, kept the log evaluation and *Plan gegen Wirklichkeit* from opening, and the
  unexplained heat from being recomputed for new parameters, until the log had been replaced weeks later.
- **The export of the whole log** needed 400 MB of memory, too much for a small computer. Now it needs about 10 MB.
- **A nightly learning run that hangs** is ended after 20 hours. Before, no later night learned anything until the add-on was restarted.

## [0.133.1] - 2026-12-31

A code review that looked for unusual settings and faults. With working sensors and valid options the heating runs as before.

### Fixed
**Control, with the storage plan and with controller C**
- **An error no longer stops the heating for good.** One broken value in FloorTwin's stored state, or an option such as 0 for the heat capacity, ended
  every calculation, and the status still said "OK". FloorTwin now goes on with a copy of its state and uses the default for an impossible
  option. If a calculation fails, the status says *Fehler*, your automation changes to the heating curve after 45 minutes,
  and after three failures a push message is sent.
- **The frequency limit no longer stays in the heat pump** when the heating is switched off, when cooling, when FloorTwin goes back to shadow mode or
  when a sensor is missing for 30 minutes. Before, the next hot water could run at the smallest frequency.
- **Impossible sensor values** (−127 °C, 85 °C in the living room) count as "no value" and are reported; the control used them, and the house model learned from
  them. "Diagnose → Sensoren" names them.
- **Target temperature or operating mode without a value** for 30 minutes: FloorTwin goes on with the last one. Before, the heat pump kept its last setpoint,
  also a "no heat" in frost. The outdoor sensor may now be away for longer than 6 hours while the room sensor works.
- A thermostat that reports `heat_cool` or a sensor that reports `on` means heating; both were read as "off".
- **Clock set back** (a small computer that started with a wrong time): FloorTwin waited until the clock had caught up, and hot water, learning and the
  minimum run time stood still for as long.
- **Hot-water window over midnight** (e.g. 22:00 to 06:00): the hours after midnight were never used. "24:00" as the end now means midnight.
- A weather service that does not answer no longer delays every calculation, an outdated forecast no longer counts as the weather now, and homes in °F
  get their forecast in °C.
- **Half-hour prices** (Octopus Energy) were taken for hours.
- A start value of the degree minutes of 0 or more (not read yet) is ignored; a wrong value at one of FloorTwin's sensors no longer keeps the setpoint back.

**Messages and pages**
- **Push messages with `notify_service`** never arrived, because Home Assistant refused the call.
- The overview says which sensor is missing, that Home Assistant is unreachable or that a calculation failed. One value that is no number no longer
  stops a whole page.
- The expert settings refuse values the control cannot use, and a lower limit above the upper one.

**Import, learning and hydraulic balancing**
- **Old measurements:** files from Excel (semicolons, UTF-16) and in °F can be read, wrong years are left out, one broken file no longer stops all others, and an
  import cut off by a restart is finished.
- The nightly learning runs also with an impossible time such as "25:00". A heating window during which the add-on was stopped, a spike of the
  household meter and hours of a wrong clock are no longer learned.
- **Heating circuits:** a reading entered during the nightly evaluation was lost, a night window over midnight never gave a result, and the control waited for the
  evaluation. Doubled names and a setup without a regulated room are now reported.

### Changed
- The example automation for a silent add-on also lifts the frequency limit. **Please add the new lines** if your heat pump gets its limit from FloorTwin,
  through `hp_freq_limit_control_entity` or an automation of your own; they are in the documentation, step 5.

## [0.133.0] - 2026-12-31

### Added
- **Learn the smallest frequency per outdoor temperature** (`hp_freq_limit_floor_line`, page *Entwicklung*, off): FloorTwin learns from the
  compressor profile how low the heat pump goes at each outdoor temperature, and from that also the temperature from which it runs below
  the lowest limit. `hp_freq_limit_low_zone_above_c` and `hp_freq_limit_low_min_hz` are then only the start values. The chart
  *Kleinste Frequenz je Außentemperatur* shows the line.
- **Controller C minds the electricity** (`cascade_cop`, page *Entwicklung*, off): its weekly tuning also counts the electricity, by the COP
  per frequency that FloorTwin learns every night. In one house 4 to 5 % less electricity in the replay, with the room 0.12 instead of 0.09 K
  from the target on average.
- **No airing after visitors and cooking** (`two_node_airing_not_above_model`, page *Entwicklung*, off): a fast fall that ends above the
  calculated room no longer switches the room sensor off.

### Changed
- **Calmer controller C** (`cascade_calm`) no longer takes back a start once begun when the demand falls to 0 for a short time.
- The documentation and the description of `indoor_temp_entity` now say which room sensor suits: the mean of several rooms or a single
  sensor in a hallway. The living room alone works, but its forecast was half as accurate in a test house. Nothing changes in the control.

## [0.132.1] - 2026-12-31

### Fixed
- **Nur Heizkurve** was calculated too cheap when a return valve is open (`return_valve_entities`, e.g. a basement circuit): its heat was
  part of the storage plan, of controller C and of the measurement, but not of the heating curve. It now counts in the plan's details
  and on the page *Statistik*; past hours follow after the next nightly fit, as far back as the fit's data reaches. The details name the
  amount. Only the comparison changes, not the control.

## [0.132.0] - 2026-12-31

### Added
- **Go on heating right after hot water** (`cascade_after_dhw`, under trial, off by default): with controller C in charge the heat pump
  stopped after a hot water charge when the heating had been pausing before it, and needed about 50 minutes for a new start although the
  floor had cooled down. Now controller C works out during the charge how much heat it will want at its end and in the hour after it. If
  it wants some, the heat pump goes on without a pause; if not, it stops. The card on *Entwicklung* compares both for every charge, also
  while the function is off. The storage plan already did this by its plan. Needs `hp_start_estimate_entity`.

### Fixed
- The forecast of the next hours stays up to date during a hot water charge while controller C heats. Before, the pages kept the one from
  before the charge and after an hour showed the comparison line of the storage plan instead. Only the display was affected.
- *Warum macht der Regler das?* no longer says that FloorTwin sends nothing while it leads the degree minutes during hot water.

## [0.131.0] - 2026-12-31

### Added
- **Count the start and stop delay** (`hp_delay_in_plan`, under trial, off by default): the storage plan now knows that the heat comes
  later after a start (degree minutes and warm-up of the compressor) and goes on for a while after a stop. It begins earlier, stops
  earlier, and takes a decided heating pause back only when that is clearly worth it or the room would get too cold. FloorTwin
  measures both times itself; the card on *Entwicklung* shows them, also while the function is off. With controller C in charge only
  its self-tuning uses the warm-up.
- **Calmer controller C** (`cascade_calm`, under trial, off by default): it works with the filtered room temperature instead of the
  sensor's raw value, so a sensor step of 0.05 K no longer moves the demand by half a kilowatt, and keeps a heating pause for at
  least `storage_min_pause_hours`, unless the room is more than 0.05 K below the target or hot water is due.
- Chart *Wärme je Heizfenster*: the tooltip shows the heat of the run-on after a stop, which is not part of the account.

### Fixed
- **Hot water:** when the heat pump did not start a charge after the go although the tank needed heat (an alarm, for example),
  FloorTwin counted the charge as done and planned no other one. Now it plans another charge from 2 hours later on, again after every
  failure until the window ends. If a charge ran in the meantime, also one started by hand, there is no second one. The page
  *Warmwasser* says so and asks you to check the heat pump after two failures. This works with the storage plan and with controller C.
- The forecast of the next hours while controller C heats counts the compressor's warm-up and a smallest heat that fits the measured
  heating windows. It was too low where many windows end without a defrost, so pauses came unannounced. Only the display was affected.

## [0.130.0] - 2026-12-31

### Added
- **Pre-heating before hot water by the present demand** (`dhw_precharge_steady`, under trial, off by default): controller C raises
  the screed before a planned hot water charge by the demand that keeps the room at the target, no longer by the demand it had
  just before, which is too high while it catches up after a heating pause. The card on *Entwicklung* compares both for every
  charge, also while the function is off. While the storage plan heats, nothing changes.

### Fixed
- The forecast of the next hours while controller C heats now contains its pre-heating before hot water. Until now the pages showed
  too little heat in the up to 3 hours before a charge (one night: 2.1 instead of 3.1 kW). It also takes the charge at its planned time
  instead of the start of the hour, and knows it without a storage plan, too. Only the display was affected, not the control.

## [0.129.0] - 2026-12-30

### Added
- **Allowed deviation of the calm control** (`hp_freq_limit_window_budget_kwh`, default 0.5 kWh, 0.1 to 1.0): how much heat may be
  missing or too much at the end of a heating window before the frequency limit changes. Until now this was fixed. You find it on
  the card *Entwicklung → Ruhige Regelung je Heizfenster*; without a change everything stays as it was. It works with the storage
  plan and with controller C.

## [0.128.1] - 2026-12-30

### Fixed
- *Diagnose → Modell & Fit* opens again. Since 0.128.0 the page stopped while loading, with the storage plan and with controller C alike.
  Only the display was affected, not the control.

## [0.128.0] - 2026-12-30

### Added
- **Abgleich prüfen: vorher und nachher** (`balance_compare`, under trial, off by default): the page **Heizkreise** proposes a test change
  of few valves that is large enough to be measured, says when enough nights are there, and after every change of the
  valves compares the expected with the measured effect per room and per valve, at the same outdoor temperature.
- The hydraulic balancing notes for every night whether the storage plan or controller C heated, and keeps its expectation when you
  enter a new reading. The balancing export contains both.

### Fixed
- A page that was just refreshing could overwrite an edit made in that moment.

## [0.127.0] - 2026-12-30

### Changed
- Three functions have left the page *Entwicklung* and are now on by default: the plan expects the heat of the next defrost
  (`storage_defrost_due`), planned pauses last at least 3 hours (`storage_min_pause_hours`), and the supply follows at once when
  the degree minutes should fall (`hp_gm_no_step_limit`). A value you have set yourself stays. You find them under
  *Einstellungen → Experteneinstellungen → Wärmepumpe*.

### Removed
- The table of expected and taken heat per defrost, which belonged to the trial. The values are still in the log.

## [0.126.0] - 2026-12-30

### Changed
- **Regler C stimmt sich selbst ab**: 7 days of heating are enough (before 14), and switching it on computes at once with the stored
  days instead of waiting for the night.

### Fixed
- Calm control per heating window: windows without a defrost were ignored when learning the length, and the heat for a defrost was
  always added. In mild weather this gave up to about 1 kWh too much per window. It now counts as often as similar windows
  really ended with a defrost.
- Calm control while controller C heats: heat above the demand at the smallest output piled up in the account and would have held
  back a higher demand later.
- Lowering log and the comparison of plan and reality judged storage plans that were not executed because controller C was heating.

## [0.125.0] - 2026-12-30

### Added
- Degree minutes of your heat pump: FloorTwin reads start, stop and the difference for the additional heat from the start sensor and,
  where it has none, from the options `hp_gm_start`, `hp_gm_stop` and `hp_gm_aux_start_difference`. The weekly tuning of controller C
  uses them too, instead of always −200.
- Guided setup: new step **Wärmepumpe** with the heat pump's sensors, degree minutes, smallest and largest output and frequency limit.
- Controller C has its own forecast for the next 24 h: heat, room and supply, with the starts and the smallest output of the heat pump.

### Fixed
- While controller C heats, **Übersicht** and **Plan & Speicher** showed the hours, pauses and savings of the storage plan as if they
  would happen. They now show controller C's forecast, with the storage plan as a comparison, and the texts say who controls.
- The comfort share judged past days by the band of the control that is active now. Each cycle now counts with the band it had.

## [0.124.0] - 2026-12-30

### Added
- Einstellungen → **Wer steuert die Heizung?** at the top of the page, also in *Standard*: switch between the storage plan and
  controller C with one button. Before, this was only the option `storage_mode` in Home Assistant's configuration tab.
- Entwicklung → **Regler C stimmt sich selbst ab** (`cascade_autotune`, under trial, off by default): once a week FloorTwin
  replays the last 4 weeks with 48 combinations of gain, integral time and screed time, on your house model and an emulated
  heat pump, and takes another one only when it is proven to control better. The page shows the result while it is off, too.

### Fixed
- The help text of `storage_mode` still said that the price and PV offsets shift the target without the plan; they do not.

## [0.123.0] - 2026-12-30

### Added
- Entwicklung → **Langsames Abkühlen ist kein Lüften** (`two_node_airing_own_trend`, under trial, off by default): if the room was
  already falling in the 2 hours before, FloorTwin takes that pace off before it counts a fall as airing. Fewer false alarms
  while the room cools in a heating pause. The page lists every fast fall and how it was counted, also while switched off.

## [0.122.0] - 2026-12-28

### Changed
- **Wärme je Heizfenster**: the chart shows every frequency of a window on its own with its minutes, also in the window that
  is still running, instead of one mean over several. Account, learning and control still use the whole window. Older windows
  keep their mean, marked with Ø.

## [0.121.1] - 2026-12-28

### Fixed
- **Fehlende Wärme im Plan** (`two_node_missing_heat`, under trial): a restart of Home Assistant or the add-on counted as a
  movement of the return valve, so the plan did not see that a valve had been open for days. Gaps of up to half an hour
  no longer count.

## [0.121.0] - 2026-12-28

### Added
- Entwicklung → **Fehlende Wärme im Plan** (`two_node_missing_heat`, under trial, off by default): the storage plan counts the
  heat the model lacked over the last 7 days instead of the slowly learned unexplained heat, and expects a return valve
  that has not moved for two days to stay so. FloorTwin checks every day whether the forecast is better with it.

### Fixed
- Calm control: a restart of the add-on during a defrost was learned as a defrost that costs almost no heat. The next
  windows then expected too little loss. Such defrosts no longer count, those already recorded either.
- Calm control: a heating window was closed as a pause as soon as the plan wanted no heat, although the compressor kept
  running. It now ends when the compressor really stops.

## [0.120.0] - 2026-12-27

### Changed
- **The dashboard shows live values** instead of those of the last calculation: temperatures, heat, PV, frequency, degree
  minutes, hot water, defrost and its countdown, room temperatures and the list of sensors. The charts reach the present. The
  overview refreshes every 15 seconds, all pages every minute.
- The frequency limit in force and the running heating window are at most one minute old.
- The header shows *live* with the time, and in yellow when the last calculation is more than 30 minutes old. Plan, targets,
  screed and reasons still come from the calculation every 10 minutes.

## [0.119.0] - 2026-12-27

### Changed
- **Ruhige Regelung je Heizfenster** (`hp_freq_limit_window`, under trial) uses the heat pump's own countdown to the next defrost
  (`hp_time_to_defrost_entity`) for the length of the window, instead of its estimate alone.
- With it, minutes in which the heat pump runs more than 10 Hz above the limit count as heat but teach nothing: neither the
  window's frequency, heat and length nor the correction of the compressor profile. This is seen from the frequency, not the clock.
- The explanation of the frequency says why the limit differs from the plan, and how much heat is needed now.
- At the first start with the calm control on, FloorTwin corrects its old values once: profile comparisons above the limit are
  taken out again, the correction per frequency learns from the whole cycle log, and recorded heating windows get their
  frequency without these minutes. Measured values and heat accounts stay. The state before is kept in `freqlimit_before_0119.json`.

### Fixed
- With the calm control, the storage plan's soft start began with the full compressor heat although the plan is net of
  defrosts. The first hour of the plan was too high in frost, for example 68 instead of 59 Hz.

## [0.118.0] - 2026-12-27

### Added
- Entwicklung → **Profilkorrektur je Frequenz** (`hp_freq_limit_correction_by_hz`, under trial, off by default): the correction
  of the compressor profile is learned per outdoor temperature and frequency, and converted whenever the profile is relearned.
  The card compares the error left with both ways, also while the option is off.

### Changed
- Wärmepumpe & Warmwasser (view *Experte*): **Wärme je Heizfenster** is now the first card and always visible. It shows the
  running window and the ones hot water or a pause ended, with the mean frequency. Before, it stayed hidden until two windows
  had run from defrost to defrost.
- **Korrektur je 2-K-Bereich** shows the error that is left after the correction: green = fits (at most 0.15 kW), orange = more.
  The learned correction itself is a neutral diamond. Before, red and green only meant negative and positive.

## [0.117.0] - 2026-12-27

### Added
- Entwicklung → **Absenk-Protokoll** (`lowering_log`): a third table shows the overshoot after every heating stop, also inside
  the comfort band: how far and how long the room still rose, what the plan expected and what the sun added. The stored
  control cycles are evaluated, too. The control does not change.

## [0.116.0] - 2026-12-27

### Added
- Entwicklung → **Absenk-Protokoll** (`lowering_log`) also records raises with PV or cheap power: room and heat against the
  plan and the causes, like the lowerings.
- A second table there lists every time outside the comfort band, below and above: how long, how far, the reason and
  whether it could have been avoided (yes, partly, only with a better forecast, no), with the avoidable hours and the
  latest time to react. The stored control cycles are evaluated, too. The control does not change.

## [0.115.0] - 2026-12-27

### Added
- Entwicklung → **Ruhige Regelung je Heizfenster** (`hp_freq_limit_window`, under trial, off by default): one compressor
  frequency for the whole heating window between two defrosts instead of a new one every few minutes. It changes only when
  more than 0.5 kWh would be missing or too much at the end of the window. What is left goes to the next window once.
- FloorTwin learns from every heating window how long it lasted, how much heat came and what the defrost cost, per outdoor
  temperature, humidity and frequency. When a similar window comes back, it starts with the right frequency at once. Heat
  carried over from the window before does not count for the learning.
- With the same switch the supply setpoint stays while the degree minutes fit, and the heat pump no longer speeds up before a
  hot-water charge; the missing heat comes afterwards.
- Wärmepumpe & Warmwasser (view *Experte*): new chart **Wärme je Heizfenster** with the heat against the plan and the length
  of every window. The card on *Entwicklung* compares the usual and the calm control. Both record while the option is off.

## [0.114.0] - 2026-12-26

### Added
- Entwicklung → **Anwesenheit** (`presence_entities`, under trial, off by default): FloorTwin reads `zone.home`, learns how much
  heat is missing while nobody is at home, and uses it in the forecasts only when they get demonstrably better. The plan can
  then heat earlier instead of catching up in the evening. The record starts when you switch it on, so put all phones into
  `zone.home` first. The card shows the error with and without the signal.

## [0.113.1] - 2026-12-26

### Changed
- Einstellungen: the expert settings now come first (view *Experte*). Options that belong together stand together, in five
  areas: room and supply, heat pump, storage plan and electricity, house model, system. For example frequency, power, run
  time and starts of the compressor are in one group. The setup check, the start values and the import follow below, folded;
  while the setup is not finished it stays on top. Values, names and defaults of the options did not change.
- Einstellungen: groups stay open after saving, the values stand closer to their names, and *Speichern* stays in view while
  there are unsaved changes.

### Fixed
- Einstellungen: a changed expert option that was not saved yet could be lost when the page refreshed itself. The page now
  waits, as with the other forms.

## [0.113.0] - 2026-12-26

### Added
- Entwicklung → **Früherer Notstart** (`comfort_start_after_fall`, under trial, off by default): the comfort start also
  counts the measured room temperature, how fast it falls and how far it usually keeps falling after the compressor starts,
  learned from your own starts. The heat pump is then called earlier when the room would leave the comfort band. The table on
  the card shows when it would have come, also while it is off.

## [0.112.0] - 2026-12-25

### Added
- Entwicklung → **Absenk-Protokoll** (`lowering_log`, under trial, off by default): for every lowering of the storage plan
  FloorTwin records whether the room landed as planned, how much heat was added on the way, where the room would have been
  with the planned heat, and the share of sun, outdoor temperature, return valves and start. It only observes; the control
  does not change. After switching on it also evaluates the stored control cycles. The file `lowering_log.jsonl` is part of
  the export.

## [0.111.3] - 2026-12-25

### Fixed
- Plan & Speicher: with the weighted room control active, both room charts drew the comfort band of the coming hours around
  the set target instead of the shifted one, so the band jumped at the present moment. It now is the band the plan really
  keeps, hour by hour, including the PV band in hours with PV surplus. The plan itself was right all along. The legend names
  the band with its limits.

## [0.111.2] - 2026-12-25

### Fixed
- Wärmepumpe → Abtauung: all defrosts are stored now, at most the newest 200 per 10 Hz and 2 °C, instead of only the last
  400 in all. After the update FloorTwin adds the older ones once from the history, in the background. The thresholds on the
  card (countdown, early defrosts, duration) then rest on all of them. The storage plan does not change: it always used every
  defrost cycle.

## [0.111.1] - 2026-12-24

### Fixed
- Compressor limit: from the outdoor temperature `hp_freq_limit_low_zone_above_c` up, the minimum frequency set in the
  heat pump (`hp_freq_limit_low_min_hz`) always applies and nothing is learned there any more. Before, FloorTwin learned
  the 20 Hz again and again and deleted them each time.
- Wärmepumpe → Kleinste Frequenz je Außentemperatur: the chart joined the remaining points with a slope and showed about
  24 Hz at 0 °C. It now draws the frequency the plan uses, with the step at the threshold; the points are the learned values.
- Wärmepumpe → Abtauung: the card says that only the last 400 defrosts are stored, so that the number no longer seems to
  contradict the number of defrost cycles.

## [0.111.0] - 2026-12-24

### Added
- **Entwicklung → Verzögerung der Wände und Wind** (`two_node_weather_loss`, under trial, off): a change of the outdoor
  temperature arrives inside only hours later, and wind costs extra heat. FloorTwin now finds out from your own data how
  long the delay is and whether the wind matters. It uses them only when they demonstrably improve the forecast of the
  room temperature on days left out of the learning, and checks that every week. There is nothing to set. It needs at least
  21 days of heating. The card shows the result, also while switched off. Switched off, the control is unchanged.

## [0.110.0] - 2026-12-24

### Added
Three features under trial against unnecessary stops of the heat pump, all off. Switched off, the control is unchanged.

- **Entwicklung → Nächste Abtauung im Plan** (`storage_defrost_due`): the plan knew defrosts only as an average and took
  the screed for too full shortly before one. It could then plan a pause and drop it after the defrost. Switched on, it
  takes off the heat the next defrost is likely to cost. The card compares expected and taken heat, also while switched off.
- **Entwicklung → Keine kurzen Pausen** (`storage_min_pause_hours`, switched on: 3 hours): a pause the storage plan begins
  lasts at least this long, or the heat pump keeps running. A pause of one hour saves hardly anything.
- **Entwicklung → Gradminuten schneller nachführen** (`hp_gm_no_step_limit`): the supply setpoint follows at once when the
  degree minutes of the running compressor should fall, instead of by at most 3 K per step. When the plan wants heat
  again during a defrost, the low setpoint for "no heat" no longer stays. The outlet limits still apply.

## [0.109.1] - 2026-12-24

### Fixed
- **"The plan violates the comfort band" without a violation:** the plan keeps a planning reserve above the lower edge of
  the band (0.05 K by default), and FloorTwin reported a violation as soon as the plan used a little of it. With a small
  lowering of 0.1 K that happened in normal operation. Now only leaving the band itself counts, and the page says by how
  much: "in the plan the room is up to 0.07 K below the comfort band". The control is unchanged.
- **Diagnose:** the share of plans that could not keep the comfort band counts only real violations, from this version on.

### Added
- **Log and export:** each cycle holds the band limits in force, how far the plan goes below the band and how much of the
  reserve it uses.

## [0.109.0] - 2026-12-24

### Added
- **Entwicklung → Tagesmuster im Beobachter** (`two_node_profile_observer`, under trial, off): the heat FloorTwin cannot
  explain moved in the plan with the time of day, by up to 10 kWh within a night. The plan then heated too little in the
  cheapest hours and had to catch up. Switched on, the learned daily pattern is known heat and the plan stays calm. The
  table on the card compares the last day of each setting.

### Fixed
- **Keep the unexplained heat** (under trial): after a parameter change the last 14 days are recomputed instead of 72 hours.
  With 72 hours more than half of the old value stayed in the result. The first start after the update recomputes the value
  once; it may jump by some tenths of a kW.

## [0.108.2] - 2026-12-23

### Fixed
Review of what happens when a sensor fails, is exchanged, or a parameter changes in mid-operation. Without such an event
the control is unchanged.

- **Outdoor sensor missing:** FloorTwin used the forecast for one hour ahead and learned the forecast's correction from it,
  up to 5 K wrong after some hours. Now it is the forecast for now, and only real measurements teach the correction.
- **Fireplace:** when the nightly learning lowered the base temperature below that of a stove still warm, the plan expected
  a whole new fire (up to 7 kWh in the check, more in rare cases). Now a fire starts only when the temperature rises.
- **PV sensor or heat pump values missing:** the heat nobody measured became unexplained heat and stayed in the plan (2 to
  5 kWh after 8 hours). Now the unexplained heat keeps its value until the sensor is back.
- **Another room or return sensor:** its reading is converted at once instead of being learned over days.
- **Hot water, defrost and fireplace status:** a status that is unavailable keeps its last value for 30 minutes. Before, a
  charge was counted twice and the second charge of the day was dropped.
- **Keep the unexplained heat** (under trial): wind, sun protection and return valve values and the base temperature of the
  fireplace now count as a parameter change too. Two changes within three days are both taken into account.
- **Nightly fit and PV correction:** hours in which the PV sensor or the hot-water status was missing are left out.
- **Options file:** a file that cannot be read for a moment no longer puts a running control back to the defaults.
- **Another sensor or source** for a room, the fireplace, the outdoor temperature, the household or the prices: its values
  are no longer mixed with those of the old one.
- **Household profile:** without the heat pump's power reading its electricity was learned as the household's.
- **Restart shortly after a fire:** the falling room temperature could be taken for airing.

## [0.108.1] - 2026-12-23

### Added
- **Details of the heating-curve comparison:** a sentence tells when the plan holds 3 kWh or more of unexplained heat or
  loss the heating curve does not know.

### Fixed
- **Keep the unexplained heat** (under trial): a new fireplace heat learned while a fire burned, or a new sun heat while
  the sun shone, stayed in the plan as a loss or gain for the whole day. FloorTwin then heated too much, and the plan looked
  dearer than the heating curve. Now the last 72 hours are recomputed with the new values. The first start after the
  update repairs a wrong value.

## [0.108.0] - 2026-12-23

### Added
- **Entwicklung → CSV-Import je Bereich** (`import_areas`, under trial, off): a checklist at the import keeps or
  separates house model, PV, heat pump, hot water, fireplace and statistics one by one. A separated area learns from
  Home Assistant alone, at most 60 days back. Only the changed areas learn anew, and every choice can be taken back.

### Changed
- **History import:** the nightly fit and the relearning after an import no longer run at the same time.

### Fixed
- **History import:** "Import entfernen" left the fires of the import in the learned course of the fireplace.
- **Statistics and defrost profile:** learning anew with an import asked for the history since 1970 instead of the import's
  start, which took very long.

## [0.107.0] - 2026-12-23

### Added
- **Entwicklung → Ruhiger Start der Kaminprognose** (`fire_forecast_ramp`, under trial, off): in the first hour of a
  fire the storage plan relies on the learned mean course and only step by step on the measured temperature. So far
  the first reading was scaled up to the whole fire and the plan jumped. The page compares both for your fires.
- **Export:** the history import's hand-over dates, comparison and last steps are included.

### Fixed
- **History import:** an import applied before 0.106.1, or while Home Assistant did not answer, kept its priority over
  Home Assistant. The nightly run now searches where Home Assistant's own values begin and rebuilds the data once.
  Learned values such as the fireplace heat can change after that.
- **Rooms:** the room models learned the fireplace as on or off, while the control used its strength from the
  temperature. Both now use the strength.

## [0.106.2] - 2026-12-23

### Changed
- **Expected savings:** costs and savings of a plan always cover the next 24 hours, also with a 48-hour plan. Heat that
  the plan has stored more or less than without storage after these hours is included and shown next to the amount. The
  chart has a legend and an explanation.

### Fixed
- **Expected savings:** with a 48-hour plan the chart showed the saving against the heating curve twice as high per day.
- **Expected savings:** heat the floor misses during a planned hot-water charge no longer counts as saved. The
  expected saving is therefore lower before a charge and can be slightly negative. The control has not changed.

## [0.106.1] - 2026-12-23

### Changed
- **History import:** Home Assistant's own values now come before imported ones. From a sensor's first value in
  Home Assistant only Home Assistant counts, the import fills the time before. Press *Übernehmen* once on
  *Einstellungen → Alte Messwerte importieren* to use this for an import you already have.

### Added
- **History import:** the page shows from when on Home Assistant takes over, and warns when the import does not fit
  your sensor, for example because an old export lacks a second inverter or averages other rooms.

### Fixed
- **History import:** hourly means in an export from Home Assistant's history were read one hour late.

## [0.106.0] - 2026-12-22

### Added
- Under trial on the page *Entwicklung*, off by default: **sun heat without a PV system**. FloorTwin estimates the sun
  from its position and the clouds of the weather entity, or from a brightness or irradiance sensor. The estimate counts
  as heat only, never as electricity. With a PV sensor nothing changes; the page then compares the estimate with your PV.
- Optional sensor `irradiance_entity` (lx or W/m²) in the sensor picker, used by this feature only.

## [0.105.0] - 2026-12-22

### Added
- Under trial on the page *Entwicklung*, off by default: **yearly course of the sun heat**. In summer the same PV power
  means less sun in the rooms than in winter. FloorTwin computes this from the sun's position and the size of
  your PV to the south and north. The page compares both ways month by month with your own data, also while it is off.

### Changed
- Setup assistant: the start value of the sun heat also counts windows to the east and west. Enter only the PV
  modules that your PV sensor measures.

### Fixed
- Nightly fit: days on which the PV sensor stayed at 0 all day (outage, snow) no longer count as days without sun.
- Nightly fit: solar noon for the afternoon sun follows the longitude from Home Assistant; before, the fit always
  used the default of 7.5° east.

## [0.104.0] - 2026-12-22

### Added
- Setup assistant: size of the PV to the south, east and west and to the north. The start value of the sun heat
  now fits the size of the system, the roof to the north and the season; before, it could be wrong by a factor of three.
- README and guide: what FloorTwin needs (memory, disk, computing power, 64 bit).

### Changed
- README: savings over 20 winter days with their limits instead of one good day.
- The add-on log no longer shows the longitude of your home.

## [0.103.0] - 2026-12-22

### Added
- Under trial on the page *Entwicklung*, off by default: **guided setup**. Six steps from the sensors to
  switching on, with the automation for your heat pump ready to copy and a switch between shadow and
  active. FloorTwin only goes active when sensors, model and limits are in order.
- Under trial on the page *Entwicklung*, off by default: **more PV forecasts**. FloorTwin also reads Solcast
  and lists of time and power, and several sensors at once (today and tomorrow, two roof areas).
- Documentation: PV forecast from Forecast.Solar with a small template sensor.

## [0.102.0] - 2026-12-22

### Added
- Setup check: every sensor FloorTwin reads can be picked on the dashboard, not only nine. The optional
  ones stand below by topic, each with what it is good for; a note tells when FloorTwin cannot read
  the chosen entity (for example a PV forecast without hourly values). The picker has a search field, can
  show all entities, and an optional sensor can be cleared again.
- German version of the guide ([DOCS.de.md](floortwin/DOCS.de.md)), linked at the top of the
  documentation tab and on the dashboard.
- Expert settings: search field and the filter *nur geänderte* (changed only).

### Changed
- Expert settings in a new order: twelve groups without "Sonstiges" (other), the options used most on
  top and the fine tuning collapsed below. Names and values of the options are unchanged.
- 22 options that still had English texts in the German Configuration tab are translated.

## [0.101.0] - 2026-12-22

### Fixed
- Example automation: after a change from `mode: active` back to `shadow` it kept sending the last
  supply to the heat pump, whatever the weather did. It now passes FloorTwin's value on only in active
  mode and follows the learned heating curve otherwise. **Please replace your automation with the new
  one** (documentation, *First setup*, step 5); until then switch it off when you go back to shadow.

### Changed
- The dashboard's direct port 8099, which has no login, is off by default. If you use it (wall tablet,
  bookmark) and it no longer answers, enter `8099` under *Configuration → Network* of the add-on.
  The dashboard in Home Assistant is not affected.

### Removed
- Access to the configuration folders of other add-ons, and with it the automatic takeover of the
  data of ML Heating Underfloor (option `legacy_import`). Data taken over earlier stay. To move later,
  upload the old add-on's `grid.csv.gz` under *Einstellungen → Alte Messwerte importieren*.

## [0.100.0] - 2026-12-22

### Added
- `sensor.floortwin_heating_curve`: the learned heating curve at the current outdoor temperature, with
  the whole line as attributes. It keeps its value while the add-on is stopped (with MQTT also after a
  restart of Home Assistant).

### Changed
- Example automation in the documentation: when FloorTwin is silent, the heat pump follows the learned
  heating curve at the current outdoor temperature instead of a fixed 30 °C. The message on the phone
  is its own automation now, so it comes once and not with every change of the supply. **Please replace
  your automation with the new one.**

## [0.99.0] - 2026-12-22

### Added
- Two features under trial on the page **Entwicklung**, both switched off; nothing changes until you
  switch one on:
  - **Keep the unexplained heat** (`two_node_disturbance_keep`): with a new parameter set the
    unexplained heat is converted instead of reset. Before, it started again even when only the
    learned fireplace heat moved by 0.001 kW (28 times in 14 days in one house).
  - **Heat balance in the fit** (`two_node_fit_heat_balance`): a second parameter set that is also
    fitted to the measured heat, so the storage plan asks for the heat the floor really gets. It is
    learned every night, also while the feature is off, so you can compare both sets first.
- The page **Entwicklung** shows results from your own house for each feature.
- The export contains the second parameter set, the daily patterns and the missing heat.

### Changed
- Documentation: short events such as airing or guests are caught through the measured room
  temperature, not through the unexplained heat, which adapts over hours and days.

## [0.98.0] - 2026-12-22

### Added
- New page **Entwicklung** (view *Experte*): new features start here, switched off, with a switch and
  the results so far. Only after their release do they move to their permanent place. Nothing is under
  trial yet.
- Watchdog: with the add-on's *Watchdog* switch on, Home Assistant restarts FloorTwin when its control
  loop has been silent for 45 minutes.
- The setup check now warns when the model still uses the values of the reference house, when a sensor
  the nightly fit needs is missing, when the flow does not match heat output and spread, and when the
  hot-water status is missing and the supply gets as hot as for hot water.

### Changed
- `two_node_params_source` is `auto` by default: the learned values are used as soon as there are any. A
  saved setting stays.
- The example automation in the documentation notices when FloorTwin is silent, sets a fixed supply
  temperature and sends a message. **Please replace your automation if you use the old example**: it
  kept sending the last value when the add-on had stopped.

### Fixed
- The nightly fit could reject the same step every night and then never learned the house when the
  start values were far off. It now takes as much of the step as changes the heating curve by 1 K, and
  the very first fit has no step limit.
- Without a heat output sensor the nightly fit never ran. It now computes the heat from flow and spread.
- Without a heat output sensor a measured flow of 0 counted as the fixed flow; it is no heat now.
- README: the controller runs every ten minutes, not every minute.

## [0.97.1] - 2026-12-22

### Changed
- Expert settings: the option `disturbance_forecast` is now in the group "Modell und Fit", next to the
  other options for unexplained heat, instead of "Sonstiges".

## [0.97.0] - 2026-12-22

### Added
- Option `disturbance_forecast`: with `off` the storage plan and the heat forecast no longer assume
  that heat or losses FloorTwin cannot explain right now (e.g. airing) go on for hours. The default
  `fade` keeps the behaviour so far. Controller C and the comfort start always count them.
- "Modell & Fit" shows how much heat the model lacks on average and whether the forecast would be
  more accurate with it. Observation only: it changes neither the plan nor the control.

## [0.96.2] - 2026-12-22

### Fixed
- Storage plan: in an hour shared with hot water, the floor heat is priced at the power it needs in
  the rest of the hour. Before, the plan took it as cheap low-power heat and filled these hours up to
  the maximum frequency. The shown plan cost of such hours is now correct, too.

## [0.96.1] - 2026-12-22

### Removed
- Hot water: the check that looked for a later start when the room would leave the comfort band. It
  had no effect since 0.55.2, where a start less than 30 min ahead is locked, and waiting hardly
  helps the room. The storage plan still weighs the band when it picks the start.

## [0.96.0] - 2026-12-22

### Added
- The PV forecast is corrected per hour of the day: FloorTwin learns each day how much of the
  forecast PV really arrived in each clock hour (e.g. only half in the morning) and scales the
  forecast for the storage plan, controller C and the charts. "Modell & Fit" lists the corrected
  hours. New expert option `pv_forecast_profile` (`auto`/`off`).

### Changed
- Documentation: why `storage_comfort_reserve_k` should stay above 0.

## [0.95.6] - 2026-12-21

### Added
- Plan charts: the PV band (pre-heating with PV surplus up to target + PV offset) is shown in
  yellow in the hours with surplus and follows the target like the price band; the room chart of
  the storage page draws its band per hour instead of fixed lines.

## [0.95.5] - 2026-12-21

### Fixed
- Room control active: the comparison "ohne Speicher" and the savings now hold the same shifted
  target as the storage plan (before, a positive shift made the savings look too small).
- Plan chart: the comfort band follows the target of each hour instead of today's target only.

## [0.95.4] - 2026-12-20

### Fixed
- Dashboard: chart legends show each line's pattern (solid, dashed, dotted), so dashed plan or
  target lines can be told apart from the measured ones.

## [0.95.3] - 2026-12-20

### Changed
- Heizkreise: with the goal "genau angleichen" and a cold room that is already fully open, the
  recommendation says why most circuits are throttled and how much the supply rises for it.

## [0.95.2] - 2026-12-20

### Changed
- Overview: with an active room shift the room tile shows the set target next to the shifted
  target of the reference sensor (e.g. "Ziel 22,5 (Soll 22,3 +0,2 K Räume)"), with an explanation
  on hover.
- Documentation: the phone notification example uses the current automation syntax, skips short
  outages and no longer fires after a Home Assistant restart.

## [0.95.1] - 2026-12-20

### Fixed
- A sensor state `nan` or `inf` (e.g. from a template) counts as no value and as an outage.
- Defrost profile: a defrost cycle without outdoor temperature (sensor away for the whole cycle)
  stopped the learning, and it failed again at the same place on every retry; such a cycle is now
  skipped.
- Hot water: on the day of a daylight-saving change the window started an hour off until the
  change; a charge that ended while FloorTwin or Home Assistant was away no longer teaches a wrong
  duration; PV during the compressor preheat no longer counts as covering the charge.
- Import: times without a time zone (e.g. Grafana's formatted CSV export) are read as Home
  Assistant's local time instead of UTC.
- The learned course of the switched circuits follows the daylight-saving change.

## [0.95.0] - 2026-12-20

### Added
- Household profile for the PV surplus: with the new expert option `household_power_entity` (the
  house's electricity use including the heat pump) FloorTwin learns the household per hour of day
  and the storage plan heats only with the PV the house does not use at that hour. Without it the
  fixed `household_power_offset_kw` stays.
- Home battery: with `battery_soc_entity` and `battery_capacity_kwh` the battery is filled first
  from the PV surplus (at most `battery_charge_max_kw` per hour); only the rest is planned for heat.
- *Modell & Fit → Gelernte Einflüsse* shows the sun protection over the day and the household
  over the day.

### Changed
- Sun protection in the forecasts: after the first hour every forecast (controller C, storage
  plan, comfort start, plan evaluation) takes the learned share of each hour of day the blinds were
  closed while the sun shone (last 28 days), instead of the state of now for the whole day. On the
  owner's spring data the 24-h room forecast error fell from 0.43 to 0.37 K.

## [0.94.0] - 2026-12-20

### Added
- **Einrichtung prüfen** on the settings page: every required sensor (set, found in Home
  Assistant, available, unit known, value plausible), the weather entity, supply and return
  swapped, the model, the age of the last control cycle, the mode, the output to the heat pump and
  the legacy add-on – each green, blue, yellow or red with one sentence of what to do. A red point
  also shows as a card on the overview.
- Sensor picker in the check: *auswählen* / *ändern* lists the Home Assistant entities that fit by
  unit, the likely ones first, and saves the choice into the add-on configuration.
- Output check: with `hp_supply_setpoint_entity` set, the check shows whether the heat pump's
  supply setpoint follows FloorTwin's value (±1 K).
- Documentation "First setup": the setup check and a complete automation that passes
  `sensor.ml_vorlauftemperatur` on to the heat pump.

### Changed
- One upload for old measurements (*Alte Messwerte importieren*): a FloorTwin fit grid
  (`two_node_seed.csv.gz`) is recognised and stored as start data for the nightly fit; the
  separate start-data card is gone, the start data are listed in the import card.

## [0.93.0] - 2026-12-20

### Added
- **Standard | Experte** switch at the top of the dashboard, remembered per browser (Standard by
  default). Standard shows at most two charts per page: *Plan & Speicher* the time axis and the
  saving per plan, *Wärmepumpe & Warmwasser* the heat pump now, its limit, today's defrosts and the
  hot-water tank. Experte adds the hourly plan table, simulation, screed, COP, plan against
  reality, replays, the learning charts, the expert settings and the Diagnose menu.
- Overview card *Im Komfortband · 7 Tage*: the share of the last 7 days the room was inside the
  comfort band, with the hours below and above. Intended pre-heating and lowering count as comfort;
  fireplace times do not count.

### Changed
- The room card on the overview says *im Band*, *zu warm* or *zu kalt* by the comfort band instead
  of target ± 0.2 K.

### Fixed
- Hot-water chart caption: "Go stays on for at least … min" was half German in English.

## [0.92.3] - 2026-12-20

### Fixed
- Switched circuits (`return_valve_entities`): the plan, controller C, the load forecast, the
  predictions and the comfort start now take the heat of an open valve from the screed, as the
  observer and the fit always did. Before, they took it from the room, so an open valve made the
  room seem to cool within the hour instead of over the screed's hours, and the plan pre-heated
  for a drop that did not come that fast.
- Room sensor away: after 30 minutes FloorTwin sends the model heating curve from target and
  outdoor temperature (status *Heizkurve*, "Warum?" says *Raumfühler fehlt*) instead of nothing,
  so the heat pump no longer keeps the last setpoint for hours. New expert option
  `fallback_room_missing_min` (0 = never).
- Outdoor temperature away with no weather forecast either: the last measured value counts for up
  to 6 hours ("Warum?" says *Außentemperatur fehlt*).
- A learned compressor maximum of 0 kW now caps the requested heat instead of counting as "no
  maximum".
- *Vorheizen/Absenken vergleichen*: the row without storage shows no hour counts any more. It has
  no band, so hours just below the target were counted against it.

### Changed
- Code clean-up after a review: unused and shadowed names removed; CI runs ruff with the error
  classes (pyproject.toml) before the tests.

## [0.92.2] - 2026-12-20

### Changed
- *Vorheizen/Absenken vergleichen* judges each variant by its own band. An hour counts as too cold
  only below target − the lowering the variant uses, and as too warm only above target + its
  pre-heating, with 0.02 K tolerance. Before, a fixed 0.1 K below or above the target counted, so
  a variant was marked down for the lowering it was asked to use. The recommendation follows (at
  most 2 % of the hours below the variant's own band).

## [0.92.1] - 2026-12-20

### Fixed
- Expert settings said "REST – no MQTT broker reachable" although the sensors ran over MQTT. The
  dashboard is a separate process and never held the MQTT link. The control loop now reports the
  link in `mqtt_status.json`, and the dashboard shows it with its age, or "unknown" while the
  control loop has not reported yet.
- Tables with a wrapping column (expert settings, sensor diagnosis, import steps) did not wrap on
  narrow screens: option names were pushed off screen and help texts ran on one line.

## [0.92.0] - 2026-12-20

### Added
- Storage page: **Vorheizen/Absenken vergleichen** replays the chosen days with today's offsets,
  pre-heating only, lowering only and a compromise. It shows cost, saving and comfort (mean room,
  lowest value, hours below and above the target) and can write the recommended offsets.
- Replays report comfort: the mean room against the target, the lowest value and the hours more
  than 0.1 K below or above it.

### Changed
- Statistics cost chart: the bars stand as two pairs. *Nur Heizkurve* is set against *Ist (alle
  Stunden)*, *Ohne Speicher* against *Ist (nachgerechnete Tage)*, and the tooltip gives both
  savings. Before, it was unclear which of the two actual bars counted.

## [0.91.0] - 2026-12-20

### Added
- Statistics: the saving against controller C is split into **timing gain** (cheaper hours) and
  **charging loss** (more electricity for the same heat), with the most a storage could have saved
  without losses and what the plans expected – card "Speicher: Zeitgewinn" and four table columns.
- Expert option `storage_reserve_k_per_k` (default 0 = off): inside a long stretch of dear hours the
  plan keeps the room higher by the measured spread of the outdoor forecast error, so it charges
  before the stretch instead of catching up at dear prices.

### Changed
- The recomputed controller C sees the outdoor forecast the live controller had, not the real
  weather ahead; finished days are recomputed once.

## [0.90.0] - 2026-12-20

### Added
- Option `fixed_price_eur_kwh` (expert settings, *Prices*): a fixed electricity price. Without
  Tibber or a price sensor it is used for the plan and the statistics; with dynamic prices it fills
  hours without a known price, so older months get costs too.
- Statistics: the hours measured per period ("Messstunden"), cooling shown on its own, and a second
  savings figure against the heating curve alone.

### Fixed
- Statistics: the savings against "ohne Speicher" were far too low. The recomputation of a day took
  the real heat from the log, and on 2.12. the log lacked it until 21:00, so controller C got only
  9 instead of 46 kWh (−5.28 € that day). It now uses the measured heat; earlier days are
  recomputed once, and a day that still does not add up is left out.
- Statistics: "ohne Speicher" and "Ist" covered different hours (the gray bar was lower although the
  card showed a saving). Each saving now compares with the actual cost of the same days.
- "Nur Heizkurve" now follows the curve strictly by the outdoor temperature: it does not know the
  fireplace, the sun or the room temperature – in the statistics and on the storage page alike –
  and its PV electricity is priced at the feed-in tariff like the other two.
- Controller C and the curve get their electricity from the plan's model (measured net COP per
  power with defrosts in frost), matched each day to the house's measured electricity, instead of
  FloorTwin's own daily COP.
- Cooling no longer counts as negative heating; the average price only counts electricity with a
  price; the cost chart starts at the first month with prices.

## [0.89.0] - 2026-12-20

### Added
- Sensor health: every input FloorTwin reads, including the room, return and supply sensors of the
  heating circuits, is checked each cycle. Outages, recoveries (with their duration), short
  outages and times when Home Assistant was unreachable are reported in the new sensor
  `sensor.floortwin_notification` (number of failed inputs, ready message, `event_id` for an
  automation). The documentation has an automation that pushes the message to your phone.
- Option `notify_service` (expert settings, *Alerts*): enter e.g. `notify.mobile_app_my_phone` and
  FloorTwin sends each outage report there itself.
- New page *Diagnose → Sensoren*: all inputs with their value, the outages and minutes unavailable
  of the last 7 days and the reported events, to find sensors that drop out now and then.
- Fast re-publish: after a Home Assistant restart FloorTwin writes the outlet setpoint and its
  sensors again within about a minute; after a cycle without connection it retries after one minute
  instead of ten.

### Fixed
- An unavailable heating control (e.g. during a power cut) was shown as "Heizung aus"; it is now
  shown as missing sensors with the entity named. Nothing is sent in either case.

## [0.88.1] - 2026-12-19

### Fixed
- *Settings → Expert settings* did not open in the add-on ("No module named 'yaml'"): the YAML
  library was missing from the image since 0.81.0. It is installed now, so the expert options,
  including the new MQTT settings, can be edited on the dashboard again.

## [0.88.0] - 2026-12-19

### Added
- Own sensors via MQTT discovery: with an MQTT broker, `sensor.floortwin_*` (and the configured
  frequency-limit and hot-water go sensors) are created as entities of a device *FloorTwin* with a
  unique ID. Home Assistant no longer says "this entity has no unique ID", and name, area, icon and
  unit can be changed in the UI. The entity ids stay the same. The Mosquitto add-on is found
  automatically; another broker is entered under *Settings → Expert settings → MQTT* (new options
  `mqtt_discovery`, `mqtt_host`, `mqtt_port`, `mqtt_username`, `mqtt_password`,
  `mqtt_discovery_prefix`). The sensors show "unavailable" while the add-on is stopped. Without a
  broker nothing changes; the shared `sensor.ml_heating_*` stay as they are.

## [0.87.5] - 2026-12-19

### Changed
- Room control: a shower or airing that lasts an hour no longer resets a room's filtered value to
  the measurement. The reset now needs the last hour to be steady (a real level change). Over
  60 days of data this cuts the resets from 47 to 8 at the same accuracy.
- *Diagnose → Räume* shows the smoothed values the control uses (weighted mean, error, per room
  and in the chart) and the measured values beside them.

## [0.87.4] - 2026-12-19

### Removed
- *Diagnose → Modell & Fit*: the card "Estrich minus Rücklauf je Außentemperatur". An analysis of
  Sep–Dec 2026 showed only about 0.015 K per K of outdoor temperature, no PV effect, and that the
  rise of the return matters more; the model keeps one value as before.

## [0.87.3] - 2026-12-18

### Fixed
- Frequency limit: the ramp-up after a defrost could be learned as the smallest frequency (48 Hz
  at 0 °C instead of 25 Hz). The plan then thought the heat pump could not run below about 3 kW
  and paused it for hours in the night. No smallest frequency is learned within 20 minutes of a
  defrost any more, a value that rises towards warmer temperatures is rejected, and a stored
  false value is ignored and removed after the update. Generally, when the heat pump has followed
  the frequency limit at the same outdoor temperature within the last 6 hours, a phase where it
  runs higher (a gap in the limit, whatever the cause) is ignored for learning.

## [0.87.2] - 2026-12-18

### Changed
- *Diagnose → Heizkreise* says which room temperatures the balancing uses (quiet nights or the
  room models' corrected daily means, or why the nights still count), with a link to the switch on
  *Räume*. With daily means the room table shows them next to the night values. Switching the
  source starts a new evaluation with the next cycle.

## [0.87.1] - 2026-12-18

### Fixed
- *Diagnose → Räume*: the card "Raumtemperaturen für den hydraulischen Abgleich" stayed hidden
  until the first room fit after the update. It now always shows, with the switch, and says why
  the table is still missing (fit due, room mode off, or no whole day since the last flow change).

## [0.87.0] - 2026-12-18

### Added
- *Diagnose → Räume*: a comparison of the room temperatures for the hydraulic balancing – the
  quiet nights as before against each room's daily mean with the fireplace and sun effect removed
  by the room models, with how much each varies from day to day.
- Option `balance_room_source` (`nights` default, `room_model`), also switchable on that page:
  the balancing can take the corrected daily means (less scatter, fireplace evenings count). It
  needs at least 3 whole days since the last flow change, otherwise the nights stay.

## [0.86.0] - 2026-12-18

### Added
- Room models (*Diagnose → Räume*): a room can learn PV separately for the morning and the
  afternoon, e.g. a room that gets the sun mainly before noon. The split is used only where it
  predicts clearly better; the model table then shows two PV values.

### Changed
- Room models weigh recent days more (half-life 14 days), so a room whose level drifts over the
  weeks is followed sooner. A room model now has to predict at least 2 % better than "stays as now"
  to be used.

### Fixed
- A room that sits more than 3 K away from the reference sensor (e.g. a cooler dressing room) got
  no model: the forecast guard clipped the deviation itself to ±3 K. It now limits only the change
  over the forecast.

## [0.85.2] - 2026-12-18

### Fixed
- Room control (*Diagnose → Räume*): the filtered room deviation now restarts at the measured value
  after every new room fit and when it stays more than 0.5 K away from the measurement for about
  30 minutes. Before, a deviation left over from a faulty model could take hours to recover and
  kept the reference shift at its limit (seen after the 0.85.0 fit, shadow mode only).

### Changed
- An accepted room model is fitted once more on all data, so the most recent week counts too.

## [0.85.1] - 2026-12-17

### Fixed
- Room models (*Diagnose → Räume*): after a fit the room forecasts ran away (e.g. living room
  −18 K in 3 h) and the shift of the reference target stuck at its limit. The heat input was
  learned in the wrong unit. Models from 0.84.0/0.85.0 are no longer used; the next fit (night or
  *Fit jetzt*) learns them again. Inputs are now kept within the range a model was learned on, and
  a forecast deviation never exceeds ±3 K. Only shadow mode was affected by default.
- The analysis export now holds the room files (`rooms_model.json`, `rooms_weights.json`,
  `rooms_offsets.json`, `rooms_grid.csv.gz`).

## [0.85.0] - 2026-12-17

### Added
- *Diagnose → Räume*: every room gets its own **target offset** to the global target room
  temperature (±2 K, e.g. bathroom +1.0 K, bedroom −1.5 K), edited next to its weight. The room
  control counts a room as on target at target + offset. The start value is the room's target
  offset from the circuit setup; the balancing does not change. The page shows each room's target
  and its deviation from it and the mean deviation from the room targets
  (`sensor.floortwin_room_weighted` attribute `weighted_error_k`).

## [0.84.0] - 2026-12-17

### Added
- **Room models and the weighted room mean** (new page *Diagnose → Räume*): every room with a
  sensor in the circuit setup gets its own model of how it deviates from the reference sensor
  with the fireplace, sun, heating and outdoor temperature (learned at night with the fit). The
  page shows each room now and in 1 and 3 hours, the model quality and the weights. Switch on the
  page: *Aus*, *Nur anzeigen (shadow)* (default: learns and shows, controls nothing) and
  *Regelung aktiv*: the reference sensor's target is shifted (at most ±0.5 K,
  `room_control_max_shift_k`) so that the weighted mean of the rooms holds the target – e.g. the
  north bathrooms stay warm while the fireplace burns or the sun shines. New option
  `room_control_mode` (off | shadow | active), new sensor `sensor.floortwin_room_weighted`. The
  other pages are unchanged.

## [0.83.1] - 2026-12-16

### Fixed
- *Einstellungen*: one section that cannot be loaded no longer makes the whole page fail with
  "Keine Verbindung – ./api/settings: 500". The section shows its error, the others work, and the
  add-on log has the details.

## [0.83.0] - 2026-12-16

### Added
- **Notstart (comfort start):** if the room would fall below the lower band edge without heating
  before the heat pump can start, FloorTwin starts at once. The supply setpoint goes to the maximum
  until the compressor runs, then the gentle start applies. Option `comfort_start_enabled`
  (default on); the Status page and the control loop show *Notstart*.

### Changed
- A start the plan announced is no longer withdrawn while the room is below the band, or once the
  degree minutes have gone half the way to the start. Before, a new plan could move it an hour
  later and the room fell further.

## [0.82.2] - 2026-12-15

### Changed
- Frequency card ("So entsteht die Frequenz"): the plan's frequency names its basis (the hour's mean
  heat at the forecast temperature), the difference sentence names limit and plan, and a new sentence
  explains when the heat pump runs above the limit – normal shortly after a start, hot water, a
  defrost or a lowered limit; after 30 min it asks to check the automation. The overview names the
  limit next to the measured Hz.

## [0.82.1] - 2026-12-15

### Changed
- *Automatisch abstimmen* has its own range: 7 days, 14 days (default) or the whole log, instead of
  the 3 days of *Plan gegen Wirklichkeit*. The result shows what the period covered (outdoor
  temperatures, PV surplus, price spread), a saving column against control without the store, and
  warns when the period is shorter than 7 days or the tune is older than 30 days. The progress
  shows the remaining time.

### Fixed
- The recommendation compared each step only with the one before, so a step that saved nothing
  (2 %) hid a later one that did (5 %); it now compares with the best step so far.
- The recommendation text when no step saves a start: it now says so, names what longer runs would
  cost, and explains when the plan starts more often than without the store.

## [0.82.0] - 2026-12-15

### Added
- The storage plan follows the owner's goals instead of € weights: first the lowest electricity
  cost (on the measured efficiency per power), then the fewest compressor starts, then the longest
  runs. One option sets how much calm may cost: `storage_cost_tolerance_pct` (default 3 %), shown
  as the profiles *Sparsam* 0 %, *Ausgewogen* 3 %, *Ruhig* 8 % and *Eigene* in the simulation.
  The plan is never dearer than control without the store. `storage_objective: weights` keeps
  the old behaviour.
- Soft start: every run begins at the smallest power (+ 0.2 kW) and rises by at most
  `storage_ramp_kw_per_h` (default 0.8 kW) per hour, in the plan and in each cycle; the plan
  starts earlier instead of jumping from off to full power.
- **Automatisch abstimmen** on *Plan & Speicher*: replays the chosen days with 0, 2, 5 and 10 %,
  shows cost, starts, run length and the first hour of each run, recommends a step and stores it
  with *Übernehmen*.

### Changed
- The simulation form shows the band, the calm profile, the soft-start ramp and the minimum run;
  comfort weight, smoothing, start cost, plan change and deviation cost left the form (they stay
  expert options for `storage_objective: weights`).

### Fixed
- *Nachspielen* priced every kWh at a flat COP of 4.6; it now uses the measured efficiency curve
  of each hour like the plan, so full-power hours are no longer too cheap.

## [0.81.0] - 2026-12-15

### Added
- Option `price_entity`: prices from any Home Assistant price sensor instead of Tibber – Nord Pool
  (`raw_today` / `raw_tomorrow`), EPEX Spot (`data`), Octopus Energy (`rates`) and generic
  `prices` / `forecast` lists; ct/kWh and €/MWh are converted. The storage page names the source.
- Dashboard **Einstellungen → Experteneinstellungen**: every expert option in groups with help
  text, value and default; *Speichern* writes changes, *Auf Standard aufräumen* removes saved
  values that equal their defaults.

### Changed
- The add-on's Configuration tab shows only the 26 basic options (sensors, limits, prices, modes).
  The other options are optional and keep FloorTwin's defaults; Home Assistant hides them under
  "Show unused optional configuration options". Values you saved before stay.
- Dashboard: five main pages (Übersicht, Plan & Speicher, Statistik, Wärmepumpe & Warmwasser,
  Einstellungen) and a "Diagnose" menu (Verlauf, Heizkreise, Kamin, Modell & Fit). Old links
  still work. The Kamin page and the hot-water card are hidden without their sensors.
- One savings number everywhere: "Ersparnis gegenüber normaler Regelung" (against controller C
  without the screed store). The heating-curve comparison moved into a collapsed "Details"
  block; negative values say why.
- Plainer labels: "Regelung (C)" for controller C, "Gradminuten (GM)" for degree minutes.
- The add-on's Documentation tab is now a short user guide; the full text moved to
  `docs/REFERENCE.md`.

## [0.80.0] - 2026-12-15

### Added
- The PV forecast's timing is learned every day from the cycle log: on the owner's data the
  forecast was 45 min early (error 544 → 507 W with the shift). The plan and controller C use the
  shifted forecast. Option `pv_forecast_shift_min` (`auto`, or fixed minutes; 0 turns it off); the
  "Modell & Fit" page shows the shift.
- Options `heat_carrier` (water, glycol 25 % / 35 %) for the heat per litre, and
  `floor_min_spread_k` (default 1 K) for the supply–return spread from which the return counts as
  the screed temperature.

### Fixed
- No airing detection while the fireplace burns or within 2 h after it (observer and fit): the
  room falls fast when the fire's heat leaves; on the owner's logs 3 of 16 airing starts came
  after a fire.

## [0.79.0] - 2026-12-15

### Fixed
- Observer: a restart after a gap of more than 2 h (add-on or Home Assistant restart, sensor
  outage) keeps the learned slow heat loss instead of starting from 0, which made the plan too
  optimistic (same failure as the night of 15.12.).
- Nightly fit: training windows now end one horizon (8 h) before the held-out days, and the held-out
  windows start on them, so no training data leaks into the check.
- Nightly fit: a new set must beat the current one by more than the noise of the held-out days
  (paired gain larger than its standard error over 8-h blocks), otherwise the current set stays
  ("Gewinn im Rauschen").
- Nightly fit: the parameter uncertainties now account for overlapping windows (cluster-robust over
  8-h blocks). On the owner's data they are about 6× larger than before, so the weak-parameter rule
  pins badly identified values more often.
- Sensor units are read from Home Assistant: power in kW or MW, temperatures in °F or K and flow in
  l/h, m³/h or l/s are converted (live and from the history). Before, a power sensor in kW was read
  1000× too small. An unknown unit is logged once.
- Time zone, longitude and currency come from Home Assistant's configuration instead of being fixed
  to Germany: local days and hours (statistics, balancing nights, load forecast, reports), solar
  noon for the afternoon PV term (12:00 − longitude / 15 in UTC) and the currency symbol in the
  dashboard and texts.
- Statistics: heat-pump electricity covered by PV surplus (PV minus the household offset, as in the
  plan) is priced at the feed-in tariff, not the grid price. The store is rebuilt once from the
  history (new "PV-Strom" share per period).
- Statistics: the heating-curve comparison is now a replay of the real day: the supply temperature
  follows the outdoor temperature alone and meets the day's real gains (sun, fireplace, unexplained
  heat), so the floor takes less heat on sunny or fire days. Days already replayed are redone once
  while the log still covers them.
- Fit warm-up: the screed starts from the return of the last heating row, cooled towards the room
  since then, not from a standing return (pipe water near room temperature).
- Wind loss in the fit's predictions is taken at the predicted room temperature (before: the
  measured one), and the observer's filter includes the wind term in its room dynamics. No effect
  while the wind coefficient is 0.

## [0.78.2] - 2026-12-15

### Fixed
- After a new fit set the observer kept the unexplained heat loss the new set is known to need
  (from the fit's replay of the last 24 h) instead of resetting it to 0. The reset made the plan
  too optimistic: on 15.12. the heat pump paused 4 h and the room fell below target.
- The lenient fit mode after a rebuilt data store now ends after the first run that writes
  values (also "s0 nachgeführt"), so a slightly worse set is no longer taken later.

## [0.78.1] - 2026-12-14

### Fixed
- Nightly fit: a new "Estrich minus Rücklauf" (s0) is only taken when it does not increase the
  unexplained heat on the held-out days. Before, a rebuilt data store could move it a lot (e.g.
  −0.36 → −0.01 K) although the check got worse.

### Added
- Fit page: s0 per 3-day window over the outdoor temperature, with a regression line and a short
  verdict, to show whether the offset depends on the weather.

## [0.78.0] - 2026-12-14

### Added
- English everywhere: the dashboard, its charts and messages, the sensor names and status texts
  are now available in English. The dashboard follows the Home Assistant profile language (German
  for `de`, English for every other language), the sensors follow the system language; `?lang=en`
  or `?lang=de` forces one. Numbers use a decimal point in English.
- The balancing CSV import also reads English column names, roles and section names.
- A new English README with the benefits, the target groups, a "works with any heat pump" section,
  a schematic of how FloorTwin works and screenshots of the dashboard.

### Changed
- The add-on description in the store now names what FloorTwin does for you.

## [0.77.2] - 2026-12-14

### Fixed
- With a storage horizon other than 24 h the Übersicht card and the timeline showed "24 h" for the
  whole plan, and the plan evaluation compared a 48-h plan's cost and starts with one measured day.
  They now give the plan's length and compare its first 24 h.

### Changed
- Documentation: 24 h is the recommended storage horizon (48 h gains next to nothing and costs about
  five times the solve time).

## [0.77.1] - 2026-12-14

### Fixed
- Dashboard views and the analysis export started at the moment the cycle log was rotated (at
  20 MB, e.g. "data only from 03:30"); they now read the rotated part as well. Nothing was lost.
- After a statistics rules change the hours the history no longer reaches (e.g. a removed import)
  are kept instead of dropped.

## [0.77.0] - 2026-12-13

### Changed
- A defrost during a hot-water charge now counts as hot water for its electricity, while the heat it
  takes from the screed counts as heating. This applies to the statistics (TAZ/MAZ/JAZ), the
  observer, the nightly fit and the learned charges. Statistics, fit store and the hot-water
  calibration are rebuilt once after the update.
- The hot-water COP is a line over the outdoor temperature that always rises: a colder hour (the
  night) always costs more electricity per kWh of hot water than a warmer one. Before, the median of
  nearby charges could make a colder hour look cheaper. The plan also charges each hot-water start
  with the electricity to heat back the screed heat its defrosts take.
- "Warum macht der Regler das?": the COP sentence also shows one defrost per hour – its electricity
  spread over the cycle against the heating electricity.

## [0.76.2] - 2026-12-13

### Fixed
- After airing, FloorTwin goes back to the measured room temperature after one hour at most
  (before: three hours). A room that did not warm up again was planned as if it were up to 0.26 K
  warmer, and in expensive hours it could fall below the band.

## [0.76.1] - 2026-12-13

### Fixed
- PV was missing in the charts and legends whenever no PV surplus was left (winter): Plan,
  Übersicht, Speicher, the plan table and Verlauf now show the PV production and its forecast;
  Verlauf also shows the wind speed.
- Modell & Fit explains what the fit made of the wind sensor; on the owner's last 30 days the
  wind factor stays 0 because the windy days were the mild ones.

## [0.76.0] - 2026-12-12

### Added
- Optional wind: with a wind-speed sensor (`wind_speed_entity`, unit detected) the model learns
  the extra heat loss from wind (`two_node_uw`) and the forecast uses the wind of the weather
  entity. Learned only when the sensor has enough data and the forecast error falls; for the
  history map the InfluxDB column `Wind` in the import.

## [0.75.2] - 2026-12-12

### Fixed
- Statistik, "ohne Speicher": controller C is now recomputed per finished day – from the
  midnight state with the day's real weather, fireplace and disturbances, the heat stored at the
  day's end evened out. Before, the first hour of every new plan was used; each plan starts C from
  the house the storage had already charged, so the sum looked like less heat than the storage
  needed (on 10.–12.12. 57 / 28 / 39 kWh against a fair 51 / 31 / 36 kWh).
- Statistik: standby electricity (heat pump off) no longer counts as heating; it is shown on its
  own. "Nur Heizkurve" and "ohne Speicher" use the COP line scaled to the heating COP measured
  that day (humid frost days with many defrosts were priced far too cheap).
- The analysis export contains the statistics files and a day table.

## [0.75.1] - 2026-12-12

### Changed
- Heating and hot water are never added up any more: the page Statistik shows heat, electricity,
  TAZ / MAZ / JAZ, costs and the mean price separately for *Heizen* and *Warmwasser* (KPIs, table,
  two performance-factor lines in the chart). The Verlauf page's card "Wärme Heizen" no longer
  counts the hot-water minutes; their heat is shown apart.

## [0.75.0] - 2026-12-12

### Added
- Storage plan: a third comparison, **nur Heizkurve** – what the heat pump would cost with no
  controller and no storage, strictly by the outdoor temperature (heat from the model's heating
  curve, electricity on the plan's COP curve with defrost, the price of each hour, no PV). Shown on
  Übersicht, in "Warum?", the Plan table, the Speicher KPIs, heat chart and savings chart, and on
  Modell & Fit.
- Web dashboard, page **Statistik**: heat, electricity and hot water per day, month and year, TAZ /
  MAZ / JAZ (also for heating and hot water alone), the actual costs and the savings against the
  heating curve and against heating without storage. Learned from the history (including an InfluxDB
  import); prices are kept from now on and taken from the log for the days before.

## [0.74.1] - 2026-12-12

### Fixed
- Fireplace temperature unavailable: the fireplace no longer counts as off. FloorTwin carries on
  from the last valid temperature for up to 24 h – cold stays cold, a burning fire burns down along
  its learned course – and the Kamin page and "Warum?" say "Sensor nicht verfügbar".

## [0.74.0] - 2026-12-12

### Added
- Storage plan: the planned fireplace heat is free. Übersicht, Plan, Speicher and Kamin show
  "Kamin spart x €": the fireplace heat ÷ COP is the electricity the heat pump does not need,
  × the hour's price. The plan already heats that much less, so this is part of the plan's cost and
  is not taken off a second time.

### Fixed
- Hot water and floor heat in the same plan hour looked simultaneous. The heat pump does one after
  the other: the hour's floor heat is a mean given in the minutes without hot water. Übersicht now
  splits such an hour (hot water, then the floor heat at its real rate), Plan and Speicher mark the
  rate, and the table shows e.g. "1,96 (4,56 in 26 min)".
- The planned compressor frequency of an hour with hot water was computed from the hourly mean
  (too low); it now uses the heat in the minutes without hot water.
- Before a hot-water charge planned for the current hour, FloorTwin drove only the hourly mean;
  it now drives the heat the plan needs in the remaining minutes (capped at the hour's maximum).
- The defrost profile relearn of 0.73.0 read only the fit window and dropped the imported history
  (on the owner's installation 1261 → 266 cycles). It is learned once more, from the start of the
  InfluxDB import or the oldest known defrost.

## [0.73.0] - 2026-12-11

### Added
- Web dashboard, page **Kamin**: the fireplace now, the last 24 h with the heat the plan still
  expects, what was learned and "Kamin neu lernen" (moved from Übersicht).
- "Warum macht der Regler das?" explains the plan's COP against the COP while the heat pump just
  heats: defrost per cycle, heat taken back from the screed, electricity and the calculation.
- Defrost profile: the heating-phase COP per class (column "Heiz-COP" on Wärmepumpe). The profile
  is learned afresh from the history once after the update.
- Modell & Fit, Regelkreis: "So entsteht die Frequenz" – wanted heat, defrost allowance, profile,
  icing correction with its step limit, hold, measurement and plan frequency, step by step.

### Changed
- Übersicht during a defrost: the heat pump shows "Abtauung" and the arrow runs from the screed
  back to the heat pump; during hot water "Warmwasser"; the header says "Abtauung" / "Warmwasser"
  instead of "Sperre".

### Fixed
- Übersicht and Regelkreis showed "–" for screed, slab target, target, GM and the plan during a
  lock; they now show the values from before the lock.

## [0.72.0] - 2026-12-11

### Added
- The required compressor frequency of the storage plan, per hour, from the learned compressor
  profile (and defrost profile for a plan net of defrosts): attribute `freq_hz` of
  `sensor.floortwin_storage_plan`; in the web dashboard on Plan (right axis of the heat chart next
  to the measured frequency, column "Hz" in the table), Übersicht ("Heute geplant" tooltip),
  Speicher (heat chart, also for a simulation) and Wärmepumpe → Verdichtergrenze ("Plan-Hz").

## [0.71.0] - 2026-12-11

### Removed
- The previous dashboard ("Altes Dashboard", Streamlit at `/legacy`) and its link. Everything it
  did is in the web dashboard; the add-on image no longer contains Streamlit and Plotly.

### Added
- Wärmepumpe → Verdichtergrenze: the current state of the frequency limit in a few paragraphs
  (limit and reason, icing, minute controller, last comparison with the measurement, learned
  smallest frequencies), as the old status page showed it.

### Changed
- Documentation names the web dashboard's pages (Einstellungen → Einrichtung / Datenimport,
  Modell & Fit, Übersicht, Warmwasser) instead of the old pages.

## [0.70.0] - 2026-12-11

### Added
- Web dashboard, Wärmepumpe: learn the compressor and defrost profiles from the history now (in
  the background, with a status line), adopt the suggested `hp_min_heat_kw`, and reset the
  frequency distribution after a changed curve.
- Web dashboard, Heizkreise: export the balancing data as ZIP (optionally with the raw sensor
  history per night), import CSV histories of the circuit sensors (upload, select, read, assign,
  apply, withdraw) and set the day from which the first valve state applies.

### Changed
- The new dashboard now covers everything the previous dashboard did.

### Fixed
- Web dashboard: the plan shows the expected PV surplus again (a line in the heat chart of the Plan
  page, a column in the hourly table and a mark in "Heute geplant" on Übersicht).

## [0.69.0] - 2026-12-11

### Added
- Web dashboard: "Warum?" warns while the legacy add-on still writes and when the storage plan was
  not executed in this cycle.
- Übersicht: a card while airing is detected, and the fireplace details (what was learned, the
  typical course of a fire, "Kamin neu lernen").
- Modell & Fit: "Gelernte Einflüsse" (switched circuits and the daily profile, each with an hourly
  chart) and the glossary.

### Fixed
- Switched-circuit lines use decimal commas like the rest of the dashboard.
- Modell & Fit no longer says the start data are uploaded in the previous dashboard; it links to
  Einstellungen.

## [0.68.0] - 2026-12-11

### Added
- Web dashboard, new page **Speicher**: the storage plan with its key figures and four charts,
  the what-if simulation (change the band, simulate, compare the runs, apply), the expected
  savings per plan, the COP map with "Aus dem Verlauf neu lernen", and plan against reality with
  the multi-day replay ("Nachspielen", runs in the background with progress).
- Simulation, apply, relearn and replay are offered only through Home Assistant.

## [0.67.0] - 2026-12-11

### Added
- Web dashboard, page **Einstellungen**: start values from house data with a live preview, the
  InfluxDB history import (upload, analyse, column mapping, apply, remove, status) and the
  start-data upload for the nightly fit.
- Web dashboard, page **Heizkreise**: edit the setup (tables or CSV), download it as CSV, enter a
  new valve reading, choose the goal and lock nights.
- While a form has unsaved changes the page no longer refreshes by itself.

## [0.66.0] - 2026-12-11

### Added
- Web dashboard, page **Modell & Fit**: the nightly fit (last run in words, data basis, next run,
  parameter sets with the changes, previous runs), the fit window comparison, the log evaluation
  (24 h to the whole log) and the analysis export.
- Buttons (only through Home Assistant): "Fit jetzt starten", "Vergleich neu rechnen", "Ganzen
  Zeitraum verwenden" and "N Tage behalten". The export download is also offered only through
  Home Assistant, because the ZIP contains the options.

### Fixed
- Fit page: when the return-valve branch was kept because the data could not tell it from zero,
  the note said "noch zu wenig (mindestens 20 h)" even with far more open hours. It now names
  the real reason.

## [0.65.0] - 2026-12-11

### Added
- Web dashboard: the pages **Heizkreise** and **Warmwasser** are rebuilt.
  - Heizkreise: recommendation, rooms, the per-night trend, the distributors, nights and
    revisions.
  - Warmwasser: status, need, learned values, cooling per hour, and the tank over 48 h with past
    and planned charges.
- Web dashboard buttons (only through Home Assistant): "Jetzt auswerten", "Weitere Ladung heute
  planen" / "Anforderung zurücknehmen" and "Warmwasser kalibrieren".

### Fixed
- "Warum?": a stopped heat pump read "läuft 0 Hz"; it now says "steht" with the degree minutes.
- "Warum?": a plan pause that starts now gives its end time ("pausiert bis 14 Uhr") and says when
  the fireplace carries the room.

## [0.64.0] - 2026-12-11

### Added
- Web dashboard: the pages **Verlauf** and **Wärmepumpe** are rebuilt.
  - Verlauf: room, target, plan, supply and screed over 6 h, 24 h, 3 or 7 days, with summary cards.
  - Wärmepumpe: the compressor profile (formula, curves, table per temperature, frequency heat
    map), the frequency limit's learning, and the defrost profile.
  - The learn and reset buttons stay in the previous dashboard for now.

## [0.63.2] - 2026-12-11

### Added
- Web dashboard: the fireplace is shown while it burns or still gives heat:
  - header pill, a box in the energy flow and a card with the expected rest of the fire;
  - a sentence in "Warum?";
  - the expected and past fireplace heat in yellow in "Heute geplant", on the Plan page and in
    the plan table.

## [0.63.1] - 2026-12-11

### Added
- Web dashboard: a planned hot-water charge is now shown:
  - in "Heute geplant" as a light-blue bar;
  - on the Plan page as a bar with its time window, with past charges shaded;
  - in the plan table (column "WW kW");
  - in the hot-water card and in "Warum?".

### Fixed
- Web dashboard: the middle price class in "Heute geplant" is grey now and listed in the legend
  (günstig / mittel / teuer). Before it was purple and missing from the legend.

## [0.63.0] - 2026-12-11

### Added
- New web dashboard in the Home Assistant sidebar, built for the phone. Its pages:
  - **Übersicht**: energy flow, today's plan as a price strip, and "Warum macht der Regler
    das?", the controller's current decision in words;
  - **Plan**: the last and the next 24 h on one time axis, plus the plan per hour;
  - **Modell & Fit**: the control loop as a diagram with live values and details per block.
- The dashboard also runs on port 8099 without a Home Assistant login. That port is read-only;
  switch it off or move it in the add-on's Network settings.

### Changed
- The previous dashboard stays available under "Altes Dashboard" (Home Assistant only) until all
  pages are rebuilt.

## [0.62.0] - 2026-12-10

### Changed
- Defrost profile: the COP the plan uses (and the chart "Außentemperatur und COP" shows) no longer
  jumps at the 2-K temperature bin edges or humidity class edges. It is blended between
  neighbouring bins, and between 6 and 7 °C it fades into the COP line used above.
- Humidity classes of the defrost profile moved to dry < 90 %, humid 90–96 %, wet ≥ 96 % (winter
  forecasts are mostly 93–99 %). The data learned in the old classes is kept without a humidity
  class; the new classes are learned afresh.

## [0.61.2] - 2026-12-10

### Changed
- Compressor frequency limit: when the compressor stays clearly below the published cap while
  heat is short (for example ramping up after a hot water charge), the degree minutes are now
  pulled to the target in about 8 minutes instead of stopping 10 GM before it. The target then
  goes past the GM of the heat pump's highest stage (3/4 of the aux start difference below the
  start), still at least 20 GM above the aux start.

## [0.61.1] - 2026-12-10

### Fixed
- Heizkreise: a run shortly before the morning evaluation (e.g. at 06:10 with the night window
  ending at 06:00) blocked the regular run, so the last night only appeared a day later. The
  evaluation now runs once the night is over, and a missing night is tried again hourly.

## [0.61.0] - 2026-12-10

### Added
- Hot water: button **"Weitere Ladung heute planen"** on the Status page. After the mandatory
  charge it plans one more charge today at the cheapest start inside the hot-water window (even when
  the top sensor is still warm); it can be taken back while it is pending.

## [0.60.0] - 2026-12-09

### Added
- Option `two_node_fit_airing_drop_k` (default 0.25 K): the nightly fit's own airing filter (fall
  within one hour). The observer's airing detection keeps its own, possibly much more sensitive,
  setting.
- The fit page also shows the forecast error over all time windows (airing included) and warns
  when the airing filter drops more than 20 % of the training windows.

### Changed
- The nightly fit no longer uses the observer's airing setting. On the owner's data the fit now
  learns from 1999 instead of 1359 windows (5.7 % instead of 30 % dropped).

## [0.59.0] - 2026-12-09

### Changed
- Room prediction: after the first hour it follows the heat the plan expects instead of today's
  outlet for 8 hours (while FloorTwin sends). Owner's logs: 8-h error 0.21 → 0.12 K.
- Nightly fit: parameters the data cannot tell from zero (here q0, kv, dpv) keep their value unless
  the change is significant (two standard errors); the rest is fitted around them.

## [0.58.0] - 2026-12-09

### Added
- Storage plan: a graduated deviation cost (`storage_deviation_cost_eur_per_kwh`, default 0.02 €).
  Small shifts against controller C stay cheap; full power or off becomes expensive. The plan no
  longer swings between both with a wider price band. The cost is also adjustable in the Speicher
  page's simulation ("Abweichungskosten").
  - Tested on 11 saved plans at ±0.3 K: about 60 % fewer full-power and off hours; 83 % of the
    saving is kept.
  - Recommendation: set the price offsets back to about ±0.2–0.3 K.

## [0.57.0] - 2026-12-09

### Added
- Option `hp_supply_setpoint_entity`: the supply setpoint the heat pump really uses (for example
  its calculated supply temperature). Shadow mode compares FloorTwin's outlet with it and checks
  its predictions against it.

### Changed
- Shadow mode no longer depends on the legacy add-on. The comparison ("actual" outlet) is taken
  from three sources, in this order:
  - the heat pump's supply setpoint;
  - otherwise the legacy outlet, but only while the legacy add-on really runs (a stale
    `sensor.ml_vorlauftemperatur` is ignored);
  - otherwise the measured supply while the floor loop heats.
- `sensor.floortwin_outlet` shows `actual_outlet` / `actual_outlet_source` instead of
  `legacy_outlet`.
- Dashboard and summary texts say "laufende Heizung" instead of "Legacy".
- Fixed the description of `target_outlet_temp_entity`: there is no `_shadow` suffix, and in
  shadow mode nothing is written. The German description is now German.

## [0.56.0] - 2026-12-09

### Added
- A "Fresh install" section in the documentation: the minimal entities, the first steps, and
  which features are optional.

### Changed
- The entity options start empty on a new installation (no owner-specific NIBE or house
  entities). Saved options are kept. An empty `heating_control_entity` now means "always heating".
- The installation assistant's *Übernehmen* also sets `two_node_params_source: auto`, so the
  nightly fit takes over from the start values.
- All own sensors are fully described: name, icon, unique id, unit, device class and a valid
  state class. This covers the storage plan (power), the compressor limit (frequency), the cooling
  plan (duration, `unknown` instead of −1), the load forecast (energy without "measurement") and
  the hot-water release (new metadata). Renamed output entities keep their metadata.
- A missing value is written as `unknown` instead of `nan`.

### Fixed
- Legacy lock: on the off, cooling, blocking and missing-sensor paths, FloorTwin in active mode
  could still write `sensor.ml_heating_state` and the blocking setpoint while the legacy add-on
  was running.
- A missing outdoor temperature now uses the weather forecast's current value. Without one, the
  status is "Fühler fehlen" (it was a silent 5 °C).
- Without a heat measurement (no thermal power, no return) the setpoint no longer climbs to
  `clamp_max_abs` while waiting for the compressor start.
- `storage_mode: off` in the add-on defaults is quoted (YAML read it as `false`). An empty
  `data_dir` falls back to the default instead of a restart loop.

### Removed
- `sensor.floortwin_target_offset`, which has always been 0 since 0.13.0. The legacy
  `sensor.ml_heating_cost_offset` stays.
- Dead code: unused config aliases, about 20 functions nobody called (old CSV import, old reports,
  ml_heating price features, helper functions), and unused parameters.

## [0.55.2] - 2026-12-09

### Fixed
- Hot water: the start no longer moves with the clock all day. A start less than 30 min ahead is
  locked, and a start that has arrived goes in the same cycle (owner 2026-12-09: planned 06:45,
  charged at 15:23 at the end of the window).
- Compressor limit, 20–25 Hz range: the degree minutes now reach the shallow target in about 20 min
  (up to 3 K below the supply) instead of 1.5 h; learned 25-Hz entries in the range are removed.

## [0.55.1] - 2026-12-09

### Fixed
- Compressor limit: after moving `hp_freq_limit_low_zone_above_c` down (owner: +1 → −1 °C) the
  smallest frequency learned at the 25-Hz cap (25 Hz at −1 and 0 °C) no longer blocks the
  20–25 Hz range; the plan's smallest heat at 0…+3 °C is the heat at 20 Hz again instead of 25 Hz.
- Compressor limit: no false smallest frequency (32–36 Hz) right after the minute loop lowered the
  cap; a frequency above the cap counts only once the cap has held for 10 min.
- Storage plan cost: a thin humidity bin of the defrost profile (5 wet cycles, net COP 2.68) no
  longer sets the price alone; it is topped up with all humidity classes to 12 cycles (≈ 3.0).

## [0.55.0] - 2026-12-09

### Changed
- Storage plan: in frost the electricity of the heat comes from the measured net COP per compressor
  frequency of the defrost profile (defrosts and supply included) instead of the COP line; high
  power costs what it really costs. New option `storage_cop_from_defrost_profile` (default on).

### Fixed
- The expected costs of the storage plan were 28–37 % too low in frost (COP line 4.2 at −1 °C,
  measured 2.3–2.6); with the net COP they are within a few percent on the owner's days.
- Speicher page: the smoothing field was still limited to 0.02 and cut the new default 0.03; it now
  goes up to 0.2 like the option.

## [0.54.0] - 2026-12-09

### Changed
- Storage plan: intermediate step – a jump of the planned heat by more than 0.8 kW is applied in
  steps (e.g. 4 → 3 → 2.5 → 2 kW over 20–30 min); starts and stops stay direct.
- Storage plan: smoothing default 0.03 €/kW (was 0.002, maximum now 0.2). Fewer jumps between ~2 and
  ~4 kW in frost and so fewer 75–80-Hz phases with heavy defrosting. Existing installations keep
  their value – set 0.03 in the configuration.

## [0.53.3] - 2026-12-09

### Changed
- Heizkreise: the settling time after a new valve state is 12 h instead of 36 h; a state that is
  settling now is shortened too, and the nights that become free are evaluated on the next run.

## [0.53.2] - 2026-12-08

### Changed
- Status card: the compressor cap is shown in paragraphs (cap, icing, minute loop, comparison with
  the measurement, smallest frequency). The icing paragraph says by how many Hz the cap was raised
  for the ice; the comparison shows the ice share and the ice-free profile and whether it was taken
  before the last defrost.

### Fixed
- The 10-minute comparison of the frequency cap stored the heat ice-corrected and the profile
  ice-free, the minute loop the other way round; both now store the heat as measured against the
  profile with the ice (the chart axis is labelled accordingly).

## [0.53.1] - 2026-12-08

### Added
- Heizverteiler-Import: the files of the data-import folder (`import/files`, e.g. large files copied
  with Samba) are offered too, and every file can be unticked before reading.

## [0.53.0] - 2026-12-08

### Changed
- Switched circuits (`return_valve_entities`): valves and room thermostats are now learned each on
  its own, with the heat it diverts and the shift of the return. A circuit without a measurable
  effect is left out. The Status card shows one line per circuit.
- The screed measurement goes on while a circuit flows. The learned shift of the return is taken
  off, and the reading counts somewhat less while a circuit switches. Before, the return was
  ignored the whole time the basement valve was open (about a third of the time).

### Fixed
- The diverted heat of a return valve stayed at about 0 kW. The room temperature alone cannot
  tell it from the base heat, so the fit kept the old value 0. It is now estimated directly from
  the heat-pump heat (open against shut, at the same outdoor and supply temperature), and the fit
  starts from and leans on that value. Valve rows that the data import derived from the basement
  temperature no longer count.

## [0.52.0] - 2026-12-08

### Added
- Page Heizkreise, *Heizverteiler-Import (CSV)*: upload several CSV files with the history of the
  room, return and supply sensors, choose which series are used and which sensor each one stands
  for. The nights of that period appear under *Nächte* (source "Import") and count for the analysis.
- *Ausgangsstand gilt seit*: the day from which the first valve state held; imported nights before
  it are listed but not used (valve state unknown).

## [0.51.0] - 2026-12-08

### Changed
- Page Heizkreise, goal "genau angleichen": the circuits now stay as open as possible at the same
  equalisation. Before, the exact balance could throttle almost every circuit and raise the supply,
  because only the ratios of the flows decide the room temperatures (the controller makes up the
  level with the supply); the level was left to chance. On the owner's data: the same spread with
  K1/K2 opened instead of 16 circuits throttled, supply −0.4 K instead of +1.2 K.

## [0.50.0] - 2026-12-08

### Added
- Page Heizkreise: the coupling of the circuits is learned – how much flow the other circuits of a
  distributor lose when the total rises (opening a circuit in the EG gives the OG less). When taking
  over a new state, tick the valves you turned and confirm that all meters were read again. The
  model then works with the flows at the end, and the recommendation shows the expected reading
  of every circuit when all valves are set.

## [0.49.0] - 2026-12-08

### Added
- Page Heizkreise: export of everything on the page and the night data the analysis uses (ZIP with
  CSV tables, `balance.json` and a README), optionally with the raw 5-min history of every night
  from Home Assistant.
- Page Heizkreise: nights that do not fit the normal case (e.g. visitors) can be locked with a
  note; they stay in the list and the export but do not count for the analysis.
- Page Heizkreise: goal of the balancing – "möglichst offen" (default), "ausgewogen" or "genau
  angleichen".

### Changed
- The balancing recommendation keeps the circuits as open as possible by default: only clearly
  warm rooms are throttled and cold circuits that are not fully open are opened, instead of
  throttling every circuit when the coldest rooms are already fully open. The total flow is no
  longer capped at today's, and a low-priority room is no longer opened beyond today's flow.

### Fixed
- Page Heizkreise: a recommendation is withdrawn when fewer than 3 valid nights are left.

## [0.48.0] - 2026-12-08

### Added
- Compressor frequency limit: from an outdoor temperature (`hp_freq_limit_low_zone_above_c`,
  default +1 °C) the heat pump may run between its own minimum frequency
  (`hp_freq_limit_low_min_hz`, default 20 Hz) and 25 Hz. There it sets the frequency itself;
  FloorTwin only keeps the degree minutes at gm_start − `hp_freq_limit_low_gm_tolerance`. When more
  heat is wanted than at 25 Hz, the frequency cap applies again. Below the threshold 25 Hz stays
  the lower bound.
- Dashboard: every time chart has a time range selection – 24 h, 3, 7 or 14 days, or a date /
  date range from a calendar.

### Changed
- Page Wärmepumpe: the frequency-limit charts show the last 24 h by default (was 48 h); page
  Verlauf also starts at 24 h.
- The storage plan's smallest heat with the frequency limit on follows the outdoor threshold
  (20 Hz above, 25 Hz or the learned smallest frequency below) instead of the profile's P10.

## [0.47.0] - 2026-12-08

### Added
- Compressor frequency limit: a minute loop between the cycles detects the smallest frequency
  live (within about 5 settled minutes instead of hours) and trims the cap up or down when the
  measured heat does not match the wanted heat (at most 4 Hz per 4 min, only in active mode).
  Learning uses every 5 settled minutes; the status line and a chart show the trim.

### Changed
- The smallest frequency is taken at once (whole Hz) instead of step by step.

## [0.46.0] - 2026-12-07

### Added
- Compressor frequency limit: icing from the evaporator temperature – with more ice than on
  average the cap rises to keep the wanted heat (at most 2 Hz per cycle), right after a defrost it
  is lower. The relative heat loss per K of icing is learned.
- Compressor frequency limit: the smallest frequency the heat pump really runs at is learned per
  1 °C (whole Hz) and used for the smallest stage and the plan's smallest heat.
- Page Wärmepumpe: charts of the learning – cap vs real frequency, heat, icing, the icing
  relation, profile vs measurement, the corrections and the smallest frequency per °C.
- Option `two_node_airing_window_min` (default 10 min): the room fall for airing must happen
  within this window.

### Fixed
- Compressor frequency limit: the learning never ran in frost – the open defrost balance blocked
  every cycle. Now only the defrost and 20 min after it are skipped; shorter settling and average.
- Airing: the slow cooling after a sunny afternoon was taken as airing (one-hour window).

## [0.45.1] - 2026-12-07

### Added
- Compressor frequency limit: the status line and the sensor attribute `learn` show the live
  comparison of the profile with the measured heat – the last result (in the deadband or taken
  over), how long the frequency has been steady and when the next comparison comes, or why the
  learning waits (start programme, hot water, defrost, frequency changed).

### Changed
- Storage plan: with both price offsets at most 0.05 K, hours without PV surplus follow controller
  C's heat instead of riding on C's overshoot to shift heat to cheaper hours. PV charging is
  unchanged. The status line says when this applies and that the plan shows the hour mean while C
  shows the value now.

## [0.45.0] - 2026-12-06

### Added
- Optional `hp_freq_limit_control_entity`: FloorTwin sets the heat pump's max. compressor frequency
  (a `number` / `input_number` entity) directly to the frequency limit – only in active mode, only
  when the value changes, the max. value during hot water and once when the limit is switched off.

## [0.44.0] - 2026-12-06

### Added
- Compressor frequency limit (`hp_freq_limit_enabled`, optional live switch
  `hp_freq_limit_switch_entity`): FloorTwin publishes the max. compressor frequency in Hz that gives
  the wanted heat (`sensor.floortwin_compressor_max_hz`) for your automation to pass to the heat
  pump. It is interpolated from the learned compressor profile and corrected by a learned offset
  that only uses settled operation (15 min at a constant frequency, heat averaged over 30 min,
  deadband for the 0.1-K sensor steps). While limiting, the degree minutes are steered deep (the
  heat pump wants a high stage, the cap sets the power) or, when the smallest stage is enough,
  kept shallow so the heat pump stays in its first stage; the storage plan may then plan with the
  heat at the lowest reachable frequency. Released (120 Hz) when off, without heat demand, during
  hot water and in shadow mode.

### Changed
- Hot water: the compressor preheat from standstill no longer learns from charges whose compressor
  started within 10 min (direct starts by hand). Until enough valid charges at a similar outdoor
  temperature exist, it assumes 45 min at 0 °C and below, falling to 15 min at 20 °C.
- Compressor profile: a frequency must stay constant for 10 min (before 5) before its heat counts.
- Fireplace threshold search reaches down to 28 °C (the best value was at the lower edge, 36 °C).

## [0.43.2] - 2026-12-06

### Fixed
- The nightly fit was rejected when the return valve's heat (`kv`) ended at the edge of its range.
  kv is now kept and the other parameters are judged as usual; a valve open most of the time
  (e.g. derived from a cold basement) keeps kv fixed, and kv = 0 counts as "no measurable effect".
  The fit page explains it.
- Status text and Speicher chart showed different heat: the text showed the gross heat with the
  defrost allowance. It now shows the planned net heat (as in the chart) and the gross value, and
  the chart draws the supply that is really sent.
- Hot water learning kept only the newest 40 charges and the fireplace 60 fires, although the
  import holds far more; now up to 2000 charges and 1000 fires, with medians over the newest 60
  similar charges.

## [0.43.1] - 2026-12-05

### Added
- History import: a basement temperature column (`RT_Keller`) is offered as "Hilfsspalte:
  Kellertemperatur" when return valves are set, and the basement valve's history is derived from
  it (open below 20 °C and after a fast fall from airing). Where the real valve column has data it
  wins; the result shows how often both agree. The limits can be changed on the import page.

## [0.43.0] - 2026-12-05

### Added
- Airing detection (option `two_node_airing_drop_k`, 0.25 K): when the room falls this much within
  an hour, the observer ignores the dip and keeps its estimate of the unexplained heat, the plan
  expects the room to come back instead of heating against it, and the nightly fit leaves those
  periods out.
- Daily profile of the unexplained heat (option `two_node_gain_profile`): a smooth daily curve
  (people, cooking, evenings) is learned from the fit data every night and added to the forecasts,
  but only when it makes the forecasts on the validation days better. The page Status shows it.
- Model parameter `dpv`: extra solar heat per kW PV in the afternoon (windows facing east and west),
  learned when there was enough sun both before and after noon.

### Changed
- The heat a return valve takes (`kv`) is learned once the valves were open for 20 hours in the
  training data, instead of 2 % of the time, so a long fit window with a short valve history can
  learn it.
- Short jumps of the room mean (one sensor of the template dropping out for a moment) are smoothed
  in the fit data and skipped once by the observer.

## [0.42.0] - 2026-12-05

### Added
- Return valves (option `return_valve_entities`, e.g. a basement heating valve): FloorTwin learns
  the heat a valve takes from the floor loop (`kv`), includes it in the fit and the plan, and does
  not use the return temperature while a valve is open and for 30 minutes after. The page Status
  shows the valves, the learned heat and the open share per hour; the history import can fill the
  valve's history.

## [0.41.3] - 2026-12-05

### Added
- Option `two_node_disturbance_slow_hours` (12 h): the part of the unexplained heat that has
  lasted for hours stays in the forecasts instead of fading within 3 h, so the plan heats earlier
  when heat goes missing all day.

### Fixed
- The nightly fit found far too few windows after a history import ("Zu wenige vollständige
  Zeitfenster"): the rebuilt data store missed one 10-minute row per day. New rebuilds have no gaps,
  and existing single-row gaps are filled.
- The fireplace learns from the whole imported history, and the hot water calibration keeps the
  whole import (with summer days) instead of falling back to 30 days at its next nightly run.

## [0.41.2] - 2026-12-05

### Fixed
- History import: the step "COP-Kennfeld" no longer fails with "'<' not supported between
  instances of 'NoneType' and 'float'" when a cooling day directly follows a neutral day.
- "Aus dem Verlauf neu lernen" on the COP map page relearns from the whole applied import, not only
  from the fit window.

## [0.41.1] - 2026-12-05

### Fixed
- Datenimport: files up to 1 GB can be uploaded (Streamlit's limit was 200 MB). An upload is
  written to disk in blocks instead of being held in memory twice. The page suggests zipping large
  CSV files first (about 10× smaller).

## [0.41.0] - 2026-12-05

### Added
- History import: wide tables like the legacy add-on's `sensordaten` / `RT` exports are read
  fast enough for years of data, and Home Assistant history CSVs (`entity_id,state,last_changed`)
  are read too. The legacy column names (`AT`, `VLT`, `RLT`, `Pth`, `Pth_WW`, `Pth_H`, `Pth_PC`,
  `Hz`, `BT16`, `BT53`, `RT`, …) are pre-assigned.
- Room columns get a weight (column **Gewicht**) for the weighted mean or median, as in the HA
  template.
- Day classes heating / cooling / neutral: all days stay stored (cooling days for later), the
  heating calculations see heating days, the hot water calibration all days.
- Fit window comparison on the page "Nächtlicher Fit": a fit over `two_node_fit_window_days`
  against a fit over all heating days, checked on the newest and the coldest days; buttons switch
  the new option `two_node_fit_use_import`.
- Option `profile_half_life_days` for the compressor and defrost profiles; `cop_half_life_days`
  accepts 0. The import page can switch the COP map's forgetting off.

### Changed
- All data count the same: the imported history is no longer weighted down, and the compressor and
  defrost profiles no longer forget old data by default (`profile_half_life_days` 0).
- With an applied import the fit's data store holds the whole import.

### Fixed
- The hot water substitute no longer splits a charge in two at a defrost (dips up to 15 min).
- Heat pump temperatures (BT16, BT53, supply) are no longer cut as outliers when they jump for
  real; only room temperatures get the Hampel filter.
- An empty column in an import file no longer stops the analysis.

## [0.40.0] - 2026-12-05

### Added
- Dashboard page **Datenimport**: import your InfluxDB history from several CSV files (InfluxDB
  1.x, also 2.x and wide tables, `.gz` / `.zip`). The add-on lines the files up in time, lists
  every column with its gaps and outliers, and you assign each column a sensor of your
  configuration; several room sensors are combined as mean or median. Gaps stay gaps, outliers
  are removed, summer days are left out. **Speichern** keeps the assignment, **Übernehmen**
  rebuilds the fit data and relearns compressor profile, defrost profile, COP map, hot water and
  fireplace from the whole import (older data at a quarter weight); **Import entfernen** goes back
  to Home Assistant alone.
- Substitute sensors in the import: defrost from negative thermal power or the evaporator BT16,
  fireplace from its temperature, hot water from a hot water heat column.

### Changed
- Without a defrost sensor the compressor profile now skips defrosts detected from negative thermal
  power, as the defrost profile already did.

## [0.39.1] - 2026-12-04

### Fixed
- When the storage plan did not choose the hot water start, a charge while the compressor was
  already running was still priced and shown with the compressor preheat; it now starts at once
  without preheat, as in the plan.

## [0.39.0] - 2026-12-04

### Added
- 15-minute prices: each planning block gets the mean of the quarters it really covers, and the
  hot water start can lie on a quarter hour in the next 4 hours, priced with the quarters the
  charge really uses.

### Fixed
- After changing a sensor (e.g. the room temperature) the nightly fit kept up to 60 days of the old
  sensor and mixed them with the new one. The data are now rebuilt from the new sensor's history
  (as far as the Home Assistant recorder keeps it), and the first fit after the change is not held
  back by the per-night step limit.

## [0.38.0] - 2026-12-04

### Added
- The storage plan knows what the top of the power range really costs in frost weather: from the
  learned defrost profile every extra kW gets the electricity it needs over whole defrost cycles
  (option `storage_defrost_marginal_cost`, default on). In wet weather around 0 °C high
  frequencies defrost much more often, so full power is planned only when the price or the
  comfort band pays for it; otherwise the plan runs longer at medium power.
- The planner's largest net heat per hour is the most heat that really arrives over defrost
  cycles, which can lie below the highest frequency (owner's heat pump at −1 °C, wet: about
  69 Hz gave 4.35 kW net, full power 77 Hz only 3.87 kW).

## [0.37.2] - 2026-12-04

### Fixed
- The setpoint stayed at the upper clamp (35 °C) for hours after 0.37.1: a correction wound up
  before the update was only stopped from rising. While the heat pump runs at its highest stage
  (degree minutes at the floor) the setpoint is now at most the actual supply + 2 K, and the
  correction unwinds to it at once.
- The defrost balance never closed when it had started with a demand the compressor could not
  reach; it now follows the lower current demand.

## [0.37.1] - 2026-12-04

### Fixed
- The storage plan asked for more heat than the compressor can give when the house was below the
  comfort band (the limit followed controller C's demand); the heat pump drive then wound its
  correction up and held the setpoint at the upper clamp. Now the plan and the drive stay within
  the learned compressor maximum, and the correction does not grow while the heat pump already
  runs at its highest stage.

## [0.37.0] - 2026-12-04

### Added
- **Hot water next to heating without a second start:** while the heat pump makes hot water and
  heat is planned right after it, FloorTwin steers the degree minutes to just below the start
  value (e.g. −220), so at the end of the charge the heat pump goes straight on heating instead of
  stopping and starting again about 40 minutes later. New option `hp_gm_aux_start_difference`
  (default 150): the heat pump's lower degree-minute limit is the start value minus this.
- **Compressor preheat in the hot water planning:** with the compressor frequency FloorTwin learns
  how long the compressor preheats before a charge from standstill (the owner's NIBE: 30–40 min)
  and plans that time; the heat rate is learned from the real charging time only. A charge next to
  a running heating is planned without the preheat.
- **Planning reserve** `storage_comfort_reserve_k` (default 0.05 K): the storage plan keeps the
  room this much above the lower edge of the comfort band.
- Hot water: before the go FloorTwin checks whether the room would fall below the comfort band with
  the charge now and takes a later start when that keeps it inside; the log shows the three
  cheapest starts.

### Changed
- Hot water: possible starts lie on full clock hours, the start chosen before is kept unless
  another is at least 5 ct cheaper, and the go needs "start now" in two cycles in a row (or the
  planned time) – the planned start no longer drifts ("always in 3 hours") and flips at once.
- Fireplace: the learned threshold may now lie up to 56 °C; a best value on the edge of the search
  range is shown on the Status page.
- Documentation: `dhw_boost_heater_entity` pointing at the hot water status adds nothing
  (harmless; point it at the immersion heater or leave it empty).

## [0.36.0] - 2026-12-03

### Added
- Storage chart ("Speicher"): the planned hot water charge (heat in kW) and the expected fireplace
  heat of a burning fire are drawn in the heat chart.

### Fixed
- The hot water shading in the storage chart did not appear on the live dashboard (the plan row
  lacked the charge).

## [0.35.0] - 2026-12-03

### Added
- **Fireplace learned from its temperature** (`fireplace_temp_entity`, e.g. the NIBE BT53 at the
  fireplace): the heat into the room follows the temperature instead of a fixed value while the
  fire is on. Every night FloorTwin learns how much heat the fire gives and from which temperature
  on, and the course of a fire (energy, duration, peak, usual start times). While a fire burns,
  controller C, the storage plan and the load forecast use the predicted rest of the fire.
  Status page: block "Kamin" with the fire now, the typical course and a button *Kamin neu
  lernen*; otherwise relearned every night with the fit.

### Changed
- `fireplace_status_entity` (on/off) is only the backup while the fireplace temperature is
  unavailable.

## [0.34.0] - 2026-12-03

### Added
- **Hot water calibration:** button *Warmwasser kalibrieren* on the Status page learns everything
  the hot water planning uses (charges: duration, heat, electricity, COP, volume; tank cooling per
  hour of the day) from the last 30 days of history. Runs once at the first start and every night
  at 03:40.
- **Extra charge from the learned cooling:** FloorTwin predicts when the top sensor falls below
  `dhw_extra_charge_below_c` and plans the extra charge from then on, sized for the colder tank.

### Changed
- A hot water charge that starts the heat pump from standstill now counts as a compressor start
  in the storage plan; a floor run continuing after the charge does not.
- Charges are planned and started only inside the window `dhw_window_start` – `dhw_window_end`;
  charges by hand or by the heat pump are counted at any time (one on a day counts as its
  mandatory charge).

## [0.33.0] - 2026-12-03

### Added
- **Hot water in the plan** (`dhw_plan_enabled`, off by default): FloorTwin plans the daily hot
  water charge inside a window (`dhw_window_start` / `dhw_window_end`) at the cheapest time – it is
  always planned, however expensive – and announces it on a **go output** (`dhw_go_entity`, format
  `on_off`, `true_false` or `1_0`) for your own automation. Go stays on at least
  `dhw_go_minutes` (45) and until the charge ends; without a start it ends and counts as "not
  needed", an extra charge (top sensor below `dhw_extra_charge_below_c`) may still follow.
- Charge heat from the tank sensors (`dhw_load_temp_entity`, `dhw_top_temp_entity`,
  `dhw_target_c`); duration, DHW COP and tank volume (`dhw_volume_l` as start value) are learned
  from the charges.
- The storage plan moves the floor heat around the charge; with controller C alone the screed is
  pre-charged before it. A charge started by hand or by the heat pump is seen within 15 s, re-planned
  and published in the load forecast for EOS Connect at once.
- Status page: block "Warmwasser"; storage chart: the planned charge is shaded.

### Changed
- Blocking entities are polled every 15 s (was 60 s), one entity at a time instead of all states.

## [0.32.1] - 2026-12-03

### Fixed
- Storage page: the "größte Leistung" line is the planner's limit **net of defrosts**; it is now
  labelled so, and the compressor's gross maximum (highest held frequency) is drawn next to it.
  The page "Wärmepumpe" shows both ("Planer max. brutto / netto"). The plan itself is unchanged.

## [0.32.0] - 2026-12-03

### Added
- Page "Heizkreise": the **whole setup** (rooms, distributors, circuits, pump and night window,
  "gilt seit") can be loaded from one CSV with sections `[Räume]`, `[Verteiler]`, `[Heizkreise]`,
  `[Einstellungen]`, and downloaded in the same format ("Einrichtung als CSV herunterladen"). A
  plain circuit list still works. See the add-on documentation for the format.

### Fixed
- Page "Heizkreise": circuits loaded from a CSV disappeared again when "Einrichtung speichern" was
  pressed; entries in the setup tables now stay until they are saved.

## [0.31.0] - 2026-12-03

### Added
- **Prices beyond Tibber:** new option `price_forecast_entity` for the Energy Price Forecast EU
  integration. Until Tibber publishes tomorrow's prices, the storage plan uses the exchange price
  forecast for the missing hours, converted to the Tibber price by a line FloorTwin learns from the
  overlapping hours. Without the option it uses yesterday's price profile instead of the mean of
  the known prices, so the cheap night is no longer planned as expensive as the day.
- Storage page: estimated price hours are drawn dashed, with a note where the prices come from;
  `price_source` and the learned line in the log and the export.

### Changed
- After 13:00 Tibber is asked every 5 minutes (was 30) until tomorrow's prices are there.

## [0.30.0] - 2026-12-03

### Added
- **Calmer storage plan:** new option `storage_plan_change_eur_per_kwh` (default 0.03 €): every kWh
  the new plan deviates from the previous one in the next hours costs this much, so the plan no
  longer reshuffles the schedule for cents. A compressor run that started less than
  `storage_min_run_hours` ago keeps running for the rest of it; an announced start that has not
  happened yet may still be withdrawn. Also in the simulation ("Erweitert").
- Storage page: plan change of the current cycle, its median over 24 h and the withdrawn starts.

### Changed
- The storage plan starts from the observer's filtered room temperature instead of the raw room
  sensor (its 0.01-K steps moved the next hours by kilowatts).

## [0.29.1] - 2026-12-03

### Fixed
- Storage page: "Zurücksetzen" in the simulation raised a Streamlit error
  (`StreamlitWidgetAlreadyInstantiatedError`); it now resets the values through a button callback.

## [0.29.0] - 2026-12-03

### Added
- **Export for analysis** (expander on the pages "Status" and "Log-Auswertung"): one ZIP with
  everything FloorTwin learned and shows: compressor profile, defrost profile, COP line and COP
  map, model parameters and fit history, outdoor forecast bias, the measured 10-min grid, the
  current storage plan per hour, the effective options and the cycle log (1–14 days or all) as
  JSON and CSV. A README in the ZIP says what each file is and where FloorTwin uses it.

### Fixed
- Status page while the storage plan runs: "Ziel" now shows the plan's room at the end of the
  hour (with the HA setpoint below it) and the screed target is the plan's screed. Before, the
  tiles showed the HA setpoint and controller C's slab target, which the plan does not use.
- Storage page charts: room and screed values belong to the end of their hour but were drawn one
  hour early; they now start at the measured value and are drawn at the hour end (heat, price
  and supply at the middle of the hour).
- Charts no longer zoom or pan on touch (hover stays), legends sit below the plot, the time axis
  shows "HH:MM / dd.mm." without the clipped second date line, and a plan without PV forecast no
  longer draws the heat chart as horizontal bars.
- "Verlauf" page: the planned room and screed (one hour ahead) are drawn while the plan runs;
  controller C's slab target only when it is used. The return temperature moved from the cut-off
  line under "Estrich (Modell)" into its help text.

## [0.28.0] - 2026-12-03

### Added
- **Defrost profile** (page "Wärmepumpe", section "Abtauung"): learns from the HA history how much
  heat really arrives over whole defrost cycles per compressor frequency, outdoor temperature and
  humidity (from the weather entity), with the net COP; with the optional sensors
  `hp_evaporator_temperature_entity` and `hp_time_to_defrost_entity` also the countdown threshold,
  early defrosts and the minutes to the next defrost. Without a defrost sensor, defrosts are found by
  negative heat.
- **Storage plan with net heat** (`storage_defrost_net_heat`, default on): the per-hour heat limits
  include the defrost losses at the forecast outdoor temperature and humidity, and the executed
  hour is sent as the heat the compressor must give while running – in frost the plan no longer
  expects 6.3 kW from stage 3 when 4.0–4.5 kW arrive.
- Button "Frequenzverteilung ab jetzt neu lernen" after changing the heat pump's frequency curve
  (keeps the heat-per-frequency curve).

## [0.27.0] - 2026-12-03

### Added
- **Outdoor forecast adjusted to the measured outdoor temperature** (options
  `outdoor_forecast_bias_correction`, default on, and `outdoor_forecast_bias_decay_hours`, 3 h): a
  lasting offset of the sensor is learned over about two days and applied to all hours; the
  current difference fades over the next hours. Before, the forecast was used unchanged (the
  owner's forecast was 0.45 K too warm at +1…+3 h).

## [0.26.5] - 2026-12-03

### Changed
- Page "Wärmepumpe": the per-temperature table labels the 90th percentile as such ("übliche
  Frequenz/Wärme (P90)") and adds the largest heat the storage plan allows ("Planer max. kW") –
  before, "größte Frequenz" looked smaller than a stage listed in the same row.

## [0.26.4] - 2026-12-03

### Fixed
- **The storage plan kept the heat pump running all night:** during a defrost the heat is negative,
  so the planner took the heat pump for "off" and planned a fresh start with the full
  `storage_min_run_hours` (6 h on the owner's installation). With a defrost every 35–40 min the
  planned stop disappeared again and again. A defrost now counts as running (the run goes on
  without a start); the storage sensor log shows `running_now`.

## [0.26.3] - 2026-12-02

### Changed
- While the heat pump delivers clearly more than wanted, a lower setpoint is sent at once (no
  downward step limit) – after a defrost the setpoint dropped only 2 K per cycle from the held value.
- Controller C without the storage plan also takes the smallest continuous heat from the
  compressor profile (at the current outdoor temperature) for the start delay;
  `hp_min_heat_kw` is only the fallback while the profile is not calibrated.

## [0.26.2] - 2026-12-02

### Fixed
- **Supply still at 32 °C after the update:** the correction wound up before 0.26.1 was kept, and
  the delivered-heat feedback stayed frozen as long as the defrost balance was open (up to
  `defrost_recovery_grace_minutes` after the defrost), while the heat pump ran in stage 3. The
  wound-up correction is reset once, and the feedback now works again 10 minutes after the defrost
  signal.

## [0.26.1] - 2026-12-02

### Fixed
- **Supply setpoint too high while the storage plan runs:** when the plan briefly wanted little
  heat, the run floor raised the heat pump correction (to +3 K) and kept it, so the setpoint went
  up to 32 °C instead of the planned 29.6 °C. The floor now only freezes the correction.
- **High compressor stage after a defrost:** with deep degree minutes (e.g. −349 = stage 3) the
  setpoint may now go further below the supply, and a proportional part of the delivered-heat
  feedback reacts at once – the stage comes down within about half an hour instead of 2–3 hours, and
  the delivered heat matches the plan (simulated: ±4 % instead of +60 %).

### Added
- The storage page marks the setpoint sent now in the screed/supply chart.

## [0.26.0] - 2026-12-02

### Added
- **The storage plan uses the compressor profile:** every hour gets its own smallest and largest
  heat output from the learned profile at the forecast outdoor temperature (when it is colder the
  smallest stage delivers more, the largest less) instead of the fixed `hp_min_heat_kw` and maximum.
  New option `storage_heat_limits_from_profile` (default on); the storage page shows both limits.
- The storage page shows the forecast outdoor temperature and the COP the plan uses for every hour
  (warmer hours have a higher COP and are cheaper – the plan already shifts heat into them).

## [0.25.1] - 2026-12-02

### Fixed
- **Compressor profile:** the start-up (about 5 min at 40 Hz, then a ramp) and the defrost
  programme (ramp up before it, 40 Hz after it) no longer count as stages – the first 20 minutes
  after a start and 10 minutes before to 20 minutes after a defrost are left out. The profile is
  relearned from the history automatically after the update.

## [0.25.0] - 2026-12-02

### Added
- **The COP map learns from the history:** on the first start the COP map (outdoor × supply) is
  filled right away from the Home Assistant history of the fit window instead of starting empty,
  and the storage page has a button *Aus dem Verlauf neu lernen* to rebuild it at any time.

## [0.24.0] - 2026-12-02

### Added
- **Compressor power profile** (new dashboard page *Wärmepumpe*): with the new option
  `hp_compressor_frequency_entity` FloorTwin learns from the Home Assistant history which heat the
  compressor delivers at which frequency and outdoor temperature – right away from the old data,
  then every night with the fit. Only steady heating minutes count (no start, DHW or defrost). The
  page shows the measured points and the learned curve, recognises the kind of compressor
  (on/off, stages, modulating), shows the stage frequencies per temperature and the smallest and
  largest continuous heat, and can take the smallest one over as `hp_min_heat_kw`.
- Option `hp_source_temperature_entity` for ground source heat pumps (brine in instead of the
  outdoor temperature).

## [0.23.0] - 2026-12-02

### Added
- **Plan vs reality** on the storage page: for the last 1–14 days how well the plans predicted the
  room after 1, 3 and 6 hours (on the owner's data ±0.04 / ±0.07 / ±0.08 K, no bias), the heat of
  the next hour planned vs delivered, time in the band, and per day the real compressor starts,
  mean and longest run, the planned starts and the measured heating cost vs the plan's cost.
- **Multi-day evaluation (storage phase 3):** *Nachspielen* replays the chosen period on the model
  with the recorded prices, PV and outdoor temperatures – storage plan with the current settings
  against controller C without storage (cost per day, starts, mean run, time in band).
- The cycle log records the measured energy of every interval (`energy`).

## [0.22.0] - 2026-12-02

### Added
- **The COP's dependence on the supply temperature is learned** (storage plan phase 6). Every
  running heating interval is booked into bins of outdoor × supply temperature; once the data
  spread over at least 3 K of supply, the storage plan uses the learned COP loss per kelvin for
  each hour instead of the fixed `storage_cop_per_k` (still the fallback). Charging with a high
  supply is then priced as your heat pump really behaves. Shown on the storage page
  ("COP-Kennfeld") and as attribute `cop_supply` of the load forecast.
- **Load forecast from the plan's electricity:** with the storage plan executed, the planned hours
  in `sensor.floortwin_wp_load_forecast` use the electricity of the plan (including the COP loss of
  charging) instead of heat divided by the COP line (`electricity_source: storage_plan`).

## [0.21.0] - 2026-12-02

### Added
- **Fewer compressor starts, longer runs.** The storage plan decides every hour "off" or "on with at
  least `hp_min_heat_kw`" – nothing in between, because the smallest stage delivers that much
  anyway. Each start costs `storage_start_cost_eur` (new, default 0.15 €) in the plan and a run it
  starts lasts at least `storage_min_run_hours` (new, default 3 h); a running heat pump continues
  without a start. Test over 72 h (re-planned every hour, costs incl. the COP loss of a higher
  supply): at 10 °C outside 3 instead of 5 starts (shortest run 14 h instead of 3 h) for +0.37 €;
  at 0 °C the heat pump runs through instead of pausing in the evening price peak every day
  (0 instead of 3 starts) for +0.54 €; at 5 °C no difference. Each avoided start cost about
  0.18 € – the start cost is the price you set for one start less. The storage page shows the
  planned starts and the longest run; both new options can be simulated under "Erweitert".

### Fixed
- **Heat pump stopped although heat was wanted** (owner, 2026-12-02 13:06): the smallest stage
  delivered 2.05 kW for a wanted 1.4 kW, the feedback lowered the setpoint until the degree minutes
  passed 0, and the compressor restarted 50 min later. While heat is wanted the setpoint now stays
  at least 0.5 K below the supply (at the supply close to the stop) – with and without the storage
  plan.

## [0.20.0] - 2026-12-02

### Added
- **New dashboard page "Heizkreise": hydraulic balancing room by room.** Enter your rooms, floor-
  heating circuits (return sensor, length, flow, "voll offen") and distributors (supply sensor) once
  – or load the circuits from a CSV. Every morning FloorTwin evaluates the night (default 00:00–
  06:00): the heat per circuit from flow × (supply − return), checked against the heat pump's
  thermal power; per room the night value, its course (falls / rises / flat, relative to the other
  rooms – a room that is still cooling down counts less) and the deviation from the target **and**
  from the mean of the rooms. After three valid nights it recommends a flow per circuit (half step,
  0.05 l/min, throttle first), shows the expected room temperatures and supply change, never raises
  a circuit you ticked as fully open, and suggests a higher pump speed only as the last resort. After
  you set the valves, *Übernommen – neuer Stand* stores the readings; 36 h settling, then it observes
  again until the rooms are balanced. Nothing is actuated. Data: `balance.json` in the data folder.
- The pump check knows the NIBE VVM 500 circulation pump curve: throttling other circuits does not
  give the fully open ones more flow; their real gain at a higher speed can be entered after a short
  test.

## [0.19.3] - 2026-12-02

### Changed
- **Storage page: room and screed in separate charts.** The room chart keeps the band lines (the
  axis now always shows all three). A new chart "Estrich und erwarteter Vorlauf" shows the screed
  and the **expected supply** with and without storage (hourly mean; gaps where no heat is
  planned). New plan attributes `supply_expected` and `baseline_supply_expected`.

## [0.19.2] - 2026-12-02

### Fixed
- **Restart too late with the storage plan.** The allowed start delay only looked at the current
  hour (owner, 2026-12-02 08:43: 0.17 kW now → up to 402 min), although the plan wanted 2.1 kW in
  the next hour and 3.9 kW after it; the heat pump would have started around 10:45. The start is now
  due at the first planned hour with at least `hp_min_heat_kw` – on that morning in 60 min
  (requested supply 30.5 °C instead of 26.2 °C).
- **Step limit slowed stopping and the soft off.** Stopping took 20 min (24.8 → 21.5 °C in 2-K
  steps) while the heat pump kept running, and the soft off rose only 1 K per cycle, so the degree
  minutes ran to +100. These moves now go directly (`gm_direct`); the step limit still protects
  while the heat pump is running normally.

## [0.19.1] - 2026-12-02

### Fixed
- **Heat pump heated hard after hot water although no heat was wanted.** During DHW nothing was sent,
  the NIBE kept counting degree minutes against the old setpoint while the heating water cooled
  (owner, 2026-12-02: −157 → −300 in 80 min) and then delivered 3–4.5 kW that neither the storage
  plan nor controller C wanted. FloorTwin now keeps sending during DHW and defrost what it wants:
  no heat → screed − `off_margin_k` (the degree minutes rise above 0; on that morning +57 instead of
  −321); heat wanted → GM-neutral (DHW: actual supply; defrost: the setpoint from before, because
  the supply falls towards `clamp_min_abs` while defrosting).
- The grace period after a block no longer holds the old setpoint; the heat pump drive decides.
- Blocking reasons are listed once even when the same entity is configured more than once.

## [0.19.0] - 2026-12-02

### Added
- **Installation assistant** (dashboard page "Einrichtung"): computes the first model parameters
  from house data – heat load at NAT, areas, screed thickness, floor covering, construction, heat
  pump output, flow, fireplace and glazing – with plausibility checks, heating curve, heat load
  and step response compared with the current values. *Übernehmen* writes them into the
  configuration. Opens by itself on the first start (no fit yet, model values at their defaults).
  On the owner's house the formulas land within 1–7 % of the nightly fit.

### Fixed
- Dashboard: clicking the page that is already open no longer jumps back to "Status".

## [0.18.1] - 2026-12-02

### Fixed
- **Supply too high in humid nights with many defrosts** (up to +2.3 K, 29–30 °C instead of about
  27.8 °C). A defrost deficit not repaid within the recovery time was booked into the requested
  supply, although FloorTwin already sees the heat taken from the screed and controller C asks for
  more on its own – it was counted twice. The deficit is now only shown in the statistics
  (`hp.defrost_today.rest_kwh`). On the owner's night the correction would have stayed below
  +0.2 K.
- Price legend in the storage chart: "Preis (×10 ct/kWh)".

### Changed
- Clearer names for the band: "Absenken bis Ziel − K (teurer Strom)", "Vorheizen bis Ziel + K
  (günstiger Strom)", "Vorheizen bis Ziel + K (PV-Überschuss)" (dashboard, chart lines and
  configuration page).
- Comfort weight and smoothing: sensible upper limits (0.5 €/(K·h) and 0.02 €/kW) and the default in
  brackets (0.05 and 0.002) on the configuration page and in the simulation.

## [0.18.0] - 2026-12-02

### Added
- **Interactive storage page.** Change the three band values (and comfort weight / smoothing
  under "Erweitert"), click *Simulieren* and see heat, room and screed of the simulated plan against
  the current one – as often as you like, with a table of the runs. *Übernehmen* writes the values
  into the add-on configuration; FloorTwin uses them from the next cycle **without a restart**.
- **Screed temperature with and without storage** in the lower storage chart (right axis); new plan
  attribute `baseline_screed_end_of_hour`.
- **The dashboard refreshes itself** after every control cycle. A storage page with a running
  simulation stays frozen until you leave it, apply or reset.
- Options changed on the configuration page or by the dashboard are reloaded at the next cycle.

### Changed
- The dashboard uses a page selector instead of tabs (needed to know which page is open).
- Requires Streamlit ≥ 1.40 (installed with the image).

## [0.17.0] - 2026-12-01

### Added
- **Defrost as a ± energy balance.** Each defrost is booked from the measured heat with its sign:
  the heat the heat pump takes from the floor (negative power) and the positive heat before and
  after it, against the heat wanted when the defrost began. The event closes as soon as the
  recovery has repaid it, at the latest `defrost_recovery_grace_minutes` after the defrost signal;
  a remaining deficit goes once into the delivered-heat feedback, so no energy is lost. Defrosts
  in quick succession share one balance. New attributes `hp.defrost` and `hp.defrost_today`
  (count, kWh taken and returned, deficit) and the log line `Defrost balance: …`.

### Changed
- `defrost_recovery_grace_minutes` is now the **maximum** recovery time after a defrost (default
  30 instead of 45 min); before it did nothing (the time since the defrost was never passed).
- The delivered-heat feedback no longer changes while a defrost event is open: before, the
  defrost itself was not counted (blocked) but the extra heat of the recovery was, which would
  have lowered the requested supply a little after every defrost.
- The expected heat pump power skips samples until the defrost is repaid instead of a fixed time.

## [0.16.0] - 2026-12-01

### Added
- **Heat pump drive via degree minutes.** FloorTwin now makes sure the wanted heat really arrives.
  On 2026-12-01 it asked for about 1.7 kW from 12:11 but sent a supply only about 1 K above the
  standing water; with the NIBE starting at GM −200 the compressor ran only at 16:15 (about 7 kWh
  missing), then made up for it with up to 7 kW.
  - Heat wanted and compressor off: the start is planned within `hp_start_max_delay_min`
    (45 min; smaller demands than `hp_min_heat_kw` wait in proportion and then run a block). With
    the new optional `hp_start_estimate_entity` (e.g. `sensor.wp_minuten_bis_start_heizen`) the
    requested supply is set from the degree minutes; without it, it rises with the heat not
    delivered. In the owner's case the start would have come at about 13:00.
  - Compressor running: the delivered heat is compared with the wanted heat and the requested
    supply is raised (higher stage) or lowered (`hp_heat_feedback_k_per_kwh`).
  - No heat wanted: once the compressor stands, the requested supply is just below the actual
    supply (`hp_off_below_supply_k`), so the degree minutes rise slowly and the next start is
    near.
  - The 1/2/4-h predictions assume no heat until the predicted start.
  - `sensor.floortwin_controller` has a new attribute `hp`; log line `Heat pump: …`.

### Changed
- `off_margin_k` is used only while the compressor still runs (to stop it soon) or when no supply
  temperature is measured.

## [0.15.1] - 2026-12-01

### Fixed
- **Load forecast for EOS Connect used the storage plan even when it did not control** (FloorTwin
  in `mode: shadow`, outside `active_hours`, legacy add-on still running). It now contains the
  planned heat only when the plan is really executed and sent; otherwise controller C's heat.
- **Storage planner: a charged screed makes the following hours' heat dearer.** The COP penalty
  only counted the extra heat of the same hour; a warmer screed also raises the supply of the
  ordinary heat afterwards (and a cooler one lowers it). This is now part of the plan's cost and
  of the reported electricity, so the plan charges a little less and the expected saving is no
  longer overestimated.
- **Storage planner: supply limit checked at the end of each hour too.** The screed rises within
  the hour, so the planned supply could exceed `clamp_max_abs` at its end.
- **Storage plan: PV share per hour** (`heat_pv_kw`, `heat_grid_kw`) is now derived from the PV
  electricity actually used; the hourly split could show grid heat in PV hours.
- **Outdoor forecast aligned by its timestamps.** The hourly weather forecast was taken by
  position, which could shift it by up to an hour (current-hour first entry, 30-min cache).
- **Status in the grace period after DHW** shows `storage_plan: held (grace)` instead of
  `executed`.
- **Tibber was asked in every cycle** (twice) while tomorrow's prices were missing; now at most
  every 30 minutes (every 5 minutes with an empty cache).

## [0.15.0] - 2026-12-01

### Added
- **`sensor.floortwin_building_load_kw`:** the building heat load at the target room temperature
  in kW, U · (target − outdoor) from the fitted two-node model, without gains – FloorTwin's
  counterpart of the legacy `sensor.ml_heating_building_curve_kw`. Attributes: the net load with
  the current gains (`net_load_now_kw`), the load with the base gain, U, balance outdoor
  temperatures and the curve over the outdoor temperature (legacy attribute names).

## [0.14.0] - 2026-12-01

### Removed
- **Options of the old flat offsets** (no effect since 0.13.0): `pv_offset_start_share`,
  `price_lookahead_hours`, `pv_lookahead_hours` and `price_min_spread_eur_kwh`. They are gone from
  the configuration page; values saved earlier are ignored. The code of the flat offsets is
  removed as well.

### Changed
- `sensor.floortwin_target_offset` / `sensor.ml_heating_cost_offset` (always 0): the attributes now
  show the storage band (`band_low_k`, `band_grid_high_k`, `band_pv_high_k`), the price level and
  the `storage_mode` instead of the old offset parts. `sensor.ml_heating_price_level` judges the
  price against the window range (±10 %).

## [0.13.0] - 2026-12-01

### Changed
- **Price and PV offsets work only through the screed storage.** They no longer shift the room
  target directly in any mode; they are only the comfort band of the storage plan:
  - `storage_mode: off`: offsets and electricity prices have no effect (no Tibber prices are
    fetched); controller C holds the target;
  - `shadow`: the plan uses them and the prices, control holds the target;
  - `active`: the plan controls inside the band.
  Without a valid plan, controller C holds the plain target (no flat offsets any more).
  `sensor.floortwin_target_offset` and the shared `sensor.ml_heating_cost_offset` now always
  show 0. The option texts call the three offsets "[Band] …".
- `pv_offset_start_share`, `price_lookahead_hours`, `pv_lookahead_hours` and
  `price_min_spread_eur_kwh` have no effect any more (kept so saved options stay valid).

## [0.12.0] - 2026-12-01

### Added
- **Integral zone for controller C** (new option `cascade_i_zone_k`, default 0.15 K): the slow
  correction (I part) only adds up room errors within ±0.15 K.

### Fixed
- **Room planned to sink to about 22.2 °C the next morning after the fireplace.** While the room
  stayed 0.3–0.4 K above the target after the fire, the I part added this up as if the house
  needed less heat (−0.4 K·h within an hour, more later). With a 12-h reset time it kept the
  screed target too low until the next day; the "without storage" line and the load forecast
  showed this, and in `mode: active` the real control did the same. Large errors are now left to
  the P part, and an integral wound up before this release is reset once at start.

## [0.11.0] - 2026-12-01

### Added
- **PV offset blends with the price offset** (new option `pv_offset_start_share`, default 0.5).
  From 50 % PV coverage up to full coverage the target moves linearly from the price offset
  (cheap, normal or expensive) to the PV offset: offset = (1 − s) · price offset + s · PV offset.
  Before, any positive PV part replaced the price offset at once, so with expensive power the
  target jumped by 0.1 K when the PV coverage crossed 30 %. `sensor.floortwin_target_offset`
  shows `price_offset`, `pv_blend` and sources such as `pv+expensive`.

### Changed
- **The PV ramp starts at 50 % coverage** instead of 30 % (`pv_offset_start_share`).

### Fixed
- **Expensive offset jumped to 0 with a little PV** when the current hour was the most expensive
  one: the effective-price rule held the full −K until the PV pushed it below the minimum spread.
  It now fades with the share still bought from the grid (1 − PV coverage now).

## [0.10.1] - 2026-12-01

### Added
- **See whether the storage plan runs** (`storage_mode: active`): `sensor.floortwin_status` says
  "OK – Speicherplan aktiv" instead of "Regler C aktiv", and "… – Speicherplan ungültig, pauschale
  Offsets" when a cycle has no valid plan. The new attribute `storage_plan` is `executed` or
  `not executed: <reason>` (solver, planner error, observer not ready, target missing, outside
  `active_hours`). The dashboard status tab shows a warning, and the log line is now a warning
  with the reason.

## [0.10.0] - 2026-12-01

### Added
- **Screed storage can control: `storage_mode: active`.** The price and PV offsets now work through
  the storage plan: they set its comfort band (target − expensive offset … target + cheap offset,
  or + PV offset with PV), and the plan decides when to charge and when to coast.
  - The outlet follows the planned heat of the current hour, re-planned every 10 minutes.
  - The flat target offset is no longer applied on top; `sensor.floortwin_target_offset` shows 0
    with `source: storage_plan` and the offset that is not applied.
  - The load forecast for EOS Connect contains the planned heat (`heat_source: storage_plan`).
  - Without a valid plan, controller C runs with the flat offsets as before.
  - Sent to the heat pump only with `mode: active`; with `mode: shadow` you can watch it first.
  - Dashboard: the status tab explains the executed plan and what controller C alone would do.

### Changed
- **Storage smoothing default lowered from 0.01 to 0.002 €/kW.** 0.01 also suppressed useful
  afternoon shifts (cheap → expensive hours worth a few cents) when only today's prices were
  known; 0.002 still removes the zig-zag completely. If you saved 0.01 in your options, set it
  to 0.002.

## [0.9.1] - 2026-12-01

### Added
- **Room temperature without storage** in the storage plan (`baseline_room_end_of_hour`) and as a
  dotted line in the dashboard tab "Speicher", next to the planned room temperature.

### Changed
- **Dashboard status tab:** the screed is labelled "Estrich (Modell)" and shows the measured
  return temperature next to it, with an explanation of why the model value (mean of the whole
  storage mass) differs from the return sensor.

## [0.9.0] - 2026-12-01

### Added
- **Storage plan smoothing:** new option `storage_smoothing_eur_per_kw` (default 0.01 €). Each kW
  change of the planned heat from one hour to the next costs this much in the plan. Small price
  differences (about 1 ct) no longer give zig-zag plans such as 0 / 1.8 / 0 kW, which would mean
  extra compressor starts for a fraction of a cent. Real shifts before expensive hours stay.
  The plan attributes show `heat_changes_kw` and `baseline_heat_changes_kw`.

### Fixed
- **Storage plan before tomorrow's prices are published:** the hours after the last Tibber price
  got that last price, so the night looked known and flat, and `prices_known_hours` showed 24.
  These hours now count as unknown and are planned at the mean of the known prices.

## [0.8.4] - 2026-12-01

### Fixed
- **The first storage plan after a (re)start used the flat price.** The Tibber cache was only filled
  later in the cycle. The planner now loads the prices itself before planning.

## [0.8.3] - 2026-12-01

### Fixed
- **Storage plan with a warm room (fireplace, sun):** a room above the band counted as a "band
  violation". The planner then postponed all heat and paid more later, e.g. −0.13 €/day and
  6.6 K·h "violated" while the fireplace burned.
  - The upper limits are now "band or what controller C would do, whichever is higher".
  - A room that is warm anyway is no violation, pre-charging the screed before the fire goes out
    stays allowed, and the plan is never worse than heating without storage.
  - Violations below 0.01 K·h are treated as numerical noise.

## [0.8.2] - 2026-12-01

### Fixed
- **The storage planner only ran in normal control cycles.** During DHW, defrost or grace (and,
  before 0.8.1, whenever DHW was taken for "heating off") no plan was made.
  - It now plans in every heating-season cycle once the observer is ready.
  - The dashboard tab "Speicher" shows the latest available plan with its time, and says why
    there is none yet.

## [0.8.1] - 2026-12-01

### Fixed
- **Hot water was treated as "heating off".** If `heating_control_entity` (e.g. an
  operating-mode sensor) shows something other than heat during DHW, FloorTwin reported status 6
  and the load forecast for EOS Connect dropped to standby only (1.3 kWh/24 h).
  - During blocking (DHW, defrost) and the following grace period, the last active mode is kept.
  - The cycle is reported as blocking (status 2), and the load forecast keeps the heating.
  - The raw state is shown in the DEBUG log.
- **Fireplace flapping no longer restarts the burn time.** When the flue temperature hovers
  around the threshold, the fireplace entity switches off and on.
  - An "on" after less than 60 minutes "off" continues the same fire.
  - The start is kept in the state (survives restarts).

## [0.8.0] - 2026-12-01

### Added
- **Screed as storage – planner in shadow mode** (`storage_mode: shadow`). An hourly optimisation
  over the next 24 h decides when to heat:
  - **Inputs:** Tibber prices, PV forecast minus household consumption, learned COP and the
    two-node model.
  - **Comfort band** from your offsets: down to target − expensive offset; charging from the grid
    up to + cheap offset, from PV up to + PV offset.
  - **Output:** `sensor.floortwin_storage_plan`, a dashboard tab "Speicher" (plan, room band,
    prices, PV, expected savings), a log line and the log evaluation.
  - **No effect on control yet.**
  - **New options:** `storage_mode`, `storage_horizon_hours`, `storage_max_screed_c`,
    `storage_comfort_weight`, `storage_cop_per_k`.

### Fixed
- Numbers are no longer shown as "−0,00" in the dashboard texts.

## [0.7.2] - 2026-12-01

### Fixed
- **Expected heat pump power survives restarts.** The measured samples are now saved in the
  state, so after a restart the PV coverage, and with it the PV offset, no longer jumps to the
  fallback value (`hp_expected_power_fallback_kw`).

### Changed
- When the gains exceed the losses, the controller log now says so explicitly ("gains exceed
  losses – the heat pump can only heat, so no heat needed"). The steady screed below room
  temperature is only a calculated value; FloorTwin never cools in heating mode.

## [0.7.1] - 2026-12-01

### Fixed
- **Fireplace burn time counted down.** While the fireplace burned, every cycle assumed another
  full `fireplace_duration_hours`. After a long fire, controller C therefore waited too long
  before charging the screed again.
  - Feed-forward and load forecast now use the remaining time: the burn time minus the time since
    the fireplace entity turned on (`last_changed`, survives restarts), at least 30 minutes while
    it is still on.
  - `sensor.floortwin_controller` shows `fireplace_elapsed_h` / `fireplace_remaining_h`, and a log
    line explains it.

## [0.7.0] - 2026-12-01

### Changed
- **Target offsets simplified to three independent offsets:**
  - `price_cheap_offset_k` (+K): cheap power now, or a price rise ahead;
  - `price_expensive_offset_k` (−K): expensive power now (net of own PV), or a price drop ahead;
  - `pv_offset_k` (+K): PV covers the heat pump + household.

  The PV offset now works without electricity prices, and the offsets never add up. A new log
  line `Target offset …` explains each cycle.
- Options renamed:
  - `price_cost_price_lookahead_hours` → `price_lookahead_hours`;
  - `price_cost_pv_lookahead_hours` → `pv_lookahead_hours`;
  - `price_cost_lookahead_hours` → `price_window_hours`;
  - `price_cost_min_spread_eur_kwh` → `price_min_spread_eur_kwh`;
  - `price_cost_household_power_offset_kw` → `household_power_offset_kw`.

### Added
- `sensor.floortwin_hp_expected_power`: expected heat pump + household power, with the
  attributes of the legacy sensor. In active mode it is also written as
  `sensor.ml_heating_hp_expected_power`.
- `sensor.floortwin_target_offset`: the offset with its parts (cheap, expensive, PV, look-ahead,
  PV coverage, source).

### Removed
- The two overlapping legacy price modes and their options: `price_cheap_percentile`,
  `price_expensive_percentile`, `price_target_offset`, `price_expensive_overshoot`,
  `price_cost_mode_enabled`, `price_band_up_c`, `price_band_down_c` and
  `price_cost_pv_target_offset_k`. Set the new options instead.

## [0.6.2] - 2026-12-01

### Fixed
- **The imported legacy parameter set (s0 = +1.25 K) stayed active until the next night.**
  - FloorTwin now runs its fit right away, at most once a day, while the active auto set was not
    produced by a FloorTwin fit with the s0 correction. Before that correction the observer
    believes the screed is about 1.6 K too warm, and controller C asks for too little heat.
  - The legacy `fit_last_run.json` is no longer imported: the legacy add-on's run date blocked
    FloorTwin's own first fit on the same day.

## [0.6.1] - 2026-12-01

### Fixed
- **Outlet too high after the legacy import.** FloorTwin imported the legacy observer together
  with its unexplained-heat estimate. That estimate was about −2.6 kW, caused by the wrong legacy
  s0, and controller C then asked for several kelvin more supply despite PV in the forecast
  (e.g. 29.4 °C instead of about 23 °C).
  - The unexplained heat is now reset to 0 on the first start and whenever the parameter set
    changes (accepted fit, corrected s0). It then re-adapts quickly.
  - Room and screed estimates are kept.
- An imported or old observer state without its measurement lists no longer crashes the cycle.
- The PV forecast is evaluated at the cycle time instead of the wall clock (replays, tests).

### Added
- **Explanatory log lines in every cycle:**
  - observer (room, screed, unexplained heat, heat input);
  - controller C (target, error, feed-forward outdoor temperature and gains, PV now and the next
    5 forecast hours, steady and target screed, heat, outlet);
  - safety chain and whether the outlet was sent;
  - load forecast (this hour, next 24 h, COP line).
- A warning when the PV forecast entity has no usable `watts` attribute.
- With `log_level: DEBUG`, all inputs and the parameter set are logged, and the HTTP request
  lines are no longer.
- `sensor.floortwin_controller` additionally shows the unexplained heat, the PV now and the PV
  forecast of the next 6 hours, and the outdoor temperature.

## [0.6.0] - 2026-12-01

### Changed
- The heat pump load forecast is always published as **`sensor.floortwin_wp_load_forecast`**, in
  shadow and in active mode. FloorTwin no longer writes the legacy
  `sensor.ml_heating_wp_load_forecast`; point EOS Connect at the FloorTwin sensor. The format is
  unchanged.

### Removed
- Option `heat_forecast_sensor_entity`: the sensor name is fixed. Remove the option from your
  configuration if you set it.

## [0.5.0] - 2026-12-01

### Added
- **Heat pump load forecast for EOS Connect.** The format is the same as the legacy
  `sensor.ml_heating_wp_load_forecast`: the state is the kWh of the current hour, and
  `attributes.forecast` holds 48 hourly `{start, value}` rows of electrical kWh.
  - **Heat:** the two-node model with controller C in closed loop.
  - **Electricity:** a COP line learned from thermal and electrical power.
  - **DHW and standby:** learned profiles are added.
  - **Learning from legacy:** the legacy learned COP data and DHW/standby days are imported once.
  - **Where it is written:** in shadow mode it goes to `sensor.floortwin_wp_load_forecast`, in
    active mode to the shared sensor (`heat_forecast_sensor_entity`).
  - **New options** (legacy names): `heat_forecast_enabled`, `heat_forecast_sensor_entity`,
    `heat_forecast_horizon_hours`, `heat_forecast_include_dhw`, `cop_*`, `standby_default_kw`,
    plus the new `dhw_default_daily_kwh`.

## [0.4.2] - 2026-12-01

### Fixed
- **Default model parameters updated.** The defaults were still the old fit with the 30 °C
  fireplace threshold (fireplace 1.18 kW, s0 0.47 K). They are now the nightly fit of 2026-12-01
  on the reference installation (fireplace = BT53 ≥ 55 °C), with s0 from observer consistency:

  | Parameter | Value |
  |---|---|
  | cr | 28.75 kWh/K |
  | cs | 6.06 kWh/K |
  | r | 0.786 K/kW |
  | u | 0.128 kW/K |
  | gpv | 1.026 |
  | bl | 0.377 |
  | fireplace | 4.47 kW |
  | q0 | −0.13 kW |
  | s0 | −0.41 K |
  | η | 1.0 |

  - With `two_node_params_source: auto` these are only the fallback and the start of the first
    nightly fit.
  - Existing installations keep their saved options: change `two_node_*` in the add-on
    configuration to use the new values.

## [0.4.1] - 2026-12-01

### Fixed
- **Screed estimate pulled too warm with fitted parameters.** The nightly fit could not identify
  s0 (screed vs return temperature), but the observer uses it for every screed measurement. With
  the imported legacy value s0 = +1.25 K, the observer needed about −1.7 kW of "unexplained heat"
  on the validation days.
  - s0 is now estimated so that the observer needs no unexplained heat on average (the user's
    data gives s0 ≈ −0.4 K and −0.2 kW).
  - It is corrected in the first nightly run, without the per-night step limit.

### Changed
- **Nightly fit learns more calmly.** A new parameter set must predict the held-out days at least
  0.5 % better; otherwise the current set stays (only s0 is updated, status "s0 nachgeführt").
  Before, sets up to 2 % worse were accepted, so parameters such as the fireplace heat wandered
  every night without any gain.
- **New fit check:** the mean unexplained heat on the held-out days must stay within ±0.5 kW.
  The dashboard shows it per run.
- **Learning from legacy:** the legacy data store is also merged when FloorTwin already has its
  own data (as a seed; FloorTwin's rows and files are never overwritten). FloorTwin then learns
  on its own, and the legacy nightly fit can be switched off.

### Added
- Memory bank (`memory-bank/`) with project knowledge, decisions and progress. A Claude Code
  Stop hook and a CI check enforce that code changes also update the memory bank, the
  documentation and this changelog.
- Release tooling: `scripts/release.py` (bump, set, notes). CI tags `vX.Y.Z` and creates the
  GitHub release from this changelog.
- Add-on documentation tab (`floortwin/DOCS.md`).

### Changed
- All documentation is in English, including the add-on README, the documentation tab and the
  roadmap.
- The version is kept in sync in `floortwin/config.yaml`, `app/floortwin/__init__.py` and
  `pyproject.toml` (checked by tests).

## [0.4.0] - 2026-12-01

First release as a separate add-on next to ML Heating Underfloor (legacy), in its own
repository.

### Added
- Heating control with the two-node room + screed model and controller C (screed cascade):
  - feed-forward from the outdoor temperature and PV forecasts, the fireplace and the observer's
    disturbance estimate;
  - PI control with anti-windup: the integral is frozen at the outlet limits, at maximum
    heat-pump power, while the fireplace burns, during blocking and during grace;
  - "no heat needed" sends an outlet below the screed temperature, so the NIBE pauses via its
    degree minutes.
- Kalman observer for room, screed and unexplained heat. It is driven by the exact
  time-weighted thermal power since the last update, with DHW time counted as zero.
- Safety chain:
  - outlet bounds (always applied last);
  - separate step limits up and down;
  - dead band and rounding.
- Hold after blocking: after DHW or defrost, the outlet that really reached the heat pump is
  held during the grace period.
- Model heating curve when the observer is not ready, and outside `active_hours`.
- Operating modes:
  - `mode: shadow | active`;
  - `active_hours` for a daytime trial;
  - a lock against running together with the legacy add-on.
- Step limit and grace start from the outlet currently in Home Assistant, so switching from
  shadow to active causes no jump.
- Shared sensor contract with the legacy add-on, plus `sensor.floortwin_*`:
  - outlet setpoint;
  - `sensor.ml_heating_state`, with legacy codes only;
  - `sensor.ml_heating_two_node_*`;
  - price sensors.
- Price/PV target offset (percentile and cost mode), unchanged from the legacy add-on.
- Nightly parameter fit from the Home Assistant history.
- One-time import of the legacy data store, fitted parameters and observer state. It is
  retried until the legacy data exists.
- Dashboard (ingress): status with an explanation of the controller, trend, nightly fit, and
  log evaluation with an assessment.
- Cooling planner, prepared only: it computes and logs in cooling mode but does not control
  yet.
- CI: tests for every push and pull request. Images are pushed only from `main`, and only for a
  version that is not published yet.

[Unreleased]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.145.0...HEAD
[0.145.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.144.0...v0.145.0
[0.144.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.143.0...v0.144.0
[0.143.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.142.0...v0.143.0
[0.142.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.141.0...v0.142.0
[0.141.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.140.1...v0.141.0
[0.140.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.140.0...v0.140.1
[0.140.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.139.0...v0.140.0
[0.139.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.138.0...v0.139.0
[0.138.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.137.0...v0.138.0
[0.137.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.136.0...v0.137.0
[0.136.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.135.0...v0.136.0
[0.135.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.134.0...v0.135.0
[0.134.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.133.2...v0.134.0
[0.133.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.133.1...v0.133.2
[0.133.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.133.0...v0.133.1
[0.133.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.132.1...v0.133.0
[0.132.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.132.0...v0.132.1
[0.132.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.131.0...v0.132.0
[0.131.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.130.0...v0.131.0
[0.130.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.129.0...v0.130.0
[0.129.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.128.1...v0.129.0
[0.128.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.128.0...v0.128.1
[0.128.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.127.0...v0.128.0
[0.127.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.126.0...v0.127.0
[0.126.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.125.0...v0.126.0
[0.125.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.124.0...v0.125.0
[0.124.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.123.0...v0.124.0
[0.123.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.122.0...v0.123.0
[0.122.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.121.1...v0.122.0
[0.121.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.121.0...v0.121.1
[0.121.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.120.0...v0.121.0
[0.120.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.119.0...v0.120.0
[0.119.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.118.0...v0.119.0
[0.118.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.117.0...v0.118.0
[0.117.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.116.0...v0.117.0
[0.116.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.115.0...v0.116.0
[0.115.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.114.0...v0.115.0
[0.114.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.113.1...v0.114.0
[0.113.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.113.0...v0.113.1
[0.113.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.112.0...v0.113.0
[0.112.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.111.3...v0.112.0
[0.111.3]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.111.2...v0.111.3
[0.111.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.111.1...v0.111.2
[0.111.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.111.0...v0.111.1
[0.111.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.110.0...v0.111.0
[0.110.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.109.1...v0.110.0
[0.109.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.109.0...v0.109.1
[0.109.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.108.2...v0.109.0
[0.108.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.108.1...v0.108.2
[0.108.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.108.0...v0.108.1
[0.108.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.107.0...v0.108.0
[0.107.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.106.2...v0.107.0
[0.106.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.106.1...v0.106.2
[0.106.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.106.0...v0.106.1
[0.106.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.105.0...v0.106.0
[0.105.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.104.0...v0.105.0
[0.104.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.103.0...v0.104.0
[0.103.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.102.0...v0.103.0
[0.102.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.101.0...v0.102.0
[0.101.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.100.0...v0.101.0
[0.100.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.99.0...v0.100.0
[0.99.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.98.0...v0.99.0
[0.98.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.97.1...v0.98.0
[0.97.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.97.0...v0.97.1
[0.97.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.96.2...v0.97.0
[0.96.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.96.1...v0.96.2
[0.96.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.96.0...v0.96.1
[0.96.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.95.6...v0.96.0
[0.95.6]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.95.5...v0.95.6
[0.95.5]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.95.4...v0.95.5
[0.95.4]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.95.3...v0.95.4
[0.95.3]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.95.2...v0.95.3
[0.95.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.95.1...v0.95.2
[0.95.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.95.0...v0.95.1
[0.95.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.94.0...v0.95.0
[0.94.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.93.0...v0.94.0
[0.93.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.92.3...v0.93.0
[0.92.3]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.92.2...v0.92.3
[0.92.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.92.1...v0.92.2
[0.92.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.92.0...v0.92.1
[0.92.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.91.0...v0.92.0
[0.91.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.90.0...v0.91.0
[0.90.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.89.0...v0.90.0
[0.89.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.88.1...v0.89.0
[0.88.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.88.0...v0.88.1
[0.88.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.87.5...v0.88.0
[0.87.5]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.87.4...v0.87.5
[0.87.4]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.87.3...v0.87.4
[0.87.3]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.87.2...v0.87.3
[0.87.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.87.1...v0.87.2
[0.87.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.87.0...v0.87.1
[0.87.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.86.0...v0.87.0
[0.86.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.85.2...v0.86.0
[0.85.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.85.1...v0.85.2
[0.85.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.85.0...v0.85.1
[0.85.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.84.0...v0.85.0
[0.84.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.83.1...v0.84.0
[0.83.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.83.0...v0.83.1
[0.83.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.82.2...v0.83.0
[0.82.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.82.1...v0.82.2
[0.82.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.82.0...v0.82.1
[0.82.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.81.0...v0.82.0
[0.81.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.80.0...v0.81.0
[0.80.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.79.0...v0.80.0
[0.79.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.78.2...v0.79.0
[0.78.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.78.1...v0.78.2
[0.78.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.78.0...v0.78.1
[0.78.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.77.2...v0.78.0
[0.77.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.77.1...v0.77.2
[0.77.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.77.0...v0.77.1
[0.77.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.76.2...v0.77.0
[0.76.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.76.1...v0.76.2
[0.76.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.76.0...v0.76.1
[0.76.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.75.2...v0.76.0
[0.75.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.75.1...v0.75.2
[0.75.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.75.0...v0.75.1
[0.75.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.74.1...v0.75.0
[0.74.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.74.0...v0.74.1
[0.74.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.73.0...v0.74.0
[0.73.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.72.0...v0.73.0
[0.72.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.71.0...v0.72.0
[0.71.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.70.0...v0.71.0
[0.70.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.69.0...v0.70.0
[0.69.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.68.0...v0.69.0
[0.68.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.67.0...v0.68.0
[0.67.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.66.0...v0.67.0
[0.66.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.65.0...v0.66.0
[0.65.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.64.0...v0.65.0
[0.64.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.63.2...v0.64.0
[0.63.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.63.1...v0.63.2
[0.63.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.63.0...v0.63.1
[0.63.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.62.0...v0.63.0
[0.62.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.61.2...v0.62.0
[0.61.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.61.1...v0.61.2
[0.61.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.61.0...v0.61.1
[0.61.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.60.0...v0.61.0
[0.60.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.59.0...v0.60.0
[0.59.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.58.0...v0.59.0
[0.58.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.57.0...v0.58.0
[0.57.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.56.0...v0.57.0
[0.56.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.55.2...v0.56.0
[0.55.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.55.1...v0.55.2
[0.55.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.55.0...v0.55.1
[0.55.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.54.0...v0.55.0
[0.54.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.53.3...v0.54.0
[0.53.3]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.53.2...v0.53.3
[0.53.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.53.1...v0.53.2
[0.53.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.53.0...v0.53.1
[0.53.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.52.0...v0.53.0
[0.52.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.51.0...v0.52.0
[0.51.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.50.0...v0.51.0
[0.50.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.49.0...v0.50.0
[0.49.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.48.0...v0.49.0
[0.48.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.47.0...v0.48.0
[0.47.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.46.0...v0.47.0
[0.46.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.45.1...v0.46.0
[0.45.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.45.0...v0.45.1
[0.45.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.44.0...v0.45.0
[0.44.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.43.2...v0.44.0
[0.43.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.43.1...v0.43.2
[0.43.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.43.0...v0.43.1
[0.43.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.42.0...v0.43.0
[0.42.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.41.3...v0.42.0
[0.41.3]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.41.2...v0.41.3
[0.41.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.41.1...v0.41.2
[0.41.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.41.0...v0.41.1
[0.41.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.40.0...v0.41.0
[0.40.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.39.1...v0.40.0
[0.39.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.39.0...v0.39.1
[0.39.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.38.0...v0.39.0
[0.38.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.37.2...v0.38.0
[0.37.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.37.1...v0.37.2
[0.37.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.37.0...v0.37.1
[0.37.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.36.0...v0.37.0
[0.36.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.35.0...v0.36.0
[0.35.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.34.0...v0.35.0
[0.34.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.33.0...v0.34.0
[0.33.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.32.1...v0.33.0
[0.32.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.32.0...v0.32.1
[0.32.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.31.0...v0.32.0
[0.31.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.30.0...v0.31.0
[0.30.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.29.1...v0.30.0
[0.29.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.29.0...v0.29.1
[0.29.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.28.0...v0.29.0
[0.28.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.27.0...v0.28.0
[0.27.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.26.5...v0.27.0
[0.26.5]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.26.4...v0.26.5
[0.26.4]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.26.3...v0.26.4
[0.26.3]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.26.2...v0.26.3
[0.26.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.26.1...v0.26.2
[0.26.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.26.0...v0.26.1
[0.26.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.25.1...v0.26.0
[0.25.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.25.0...v0.25.1
[0.25.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.24.0...v0.25.0
[0.24.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.22.0...v0.23.0
[0.22.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.19.3...v0.20.0
[0.19.3]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.19.2...v0.19.3
[0.19.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.19.1...v0.19.2
[0.19.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.19.0...v0.19.1
[0.19.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.18.1...v0.19.0
[0.18.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.18.0...v0.18.1
[0.18.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.15.1...v0.16.0
[0.15.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.15.0...v0.15.1
[0.15.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.10.1...v0.11.0
[0.10.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.9.1...v0.10.0
[0.9.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.8.4...v0.9.0
[0.8.4]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.8.3...v0.8.4
[0.8.3]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.8.2...v0.8.3
[0.8.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.8.1...v0.8.2
[0.8.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.7.2...v0.8.0
[0.7.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.7.1...v0.7.2
[0.7.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.6.2...v0.7.0
[0.6.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.4.2...v0.5.0
[0.4.2]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/jhilkert90-wq/FloorTwin/releases/tag/v0.4.0
