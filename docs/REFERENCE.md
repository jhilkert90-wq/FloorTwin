# FloorTwin – full reference

The complete technical description of every function and option. The add-on's documentation tab
(`floortwin/DOCS.md`) is the short user guide; this file holds the details behind it.


Control for underfloor heating with a heat pump, built on a **two-node model** (room + screed)
and **controller C** (screed cascade). FloorTwin is a separate add-on next to
**ML Heating Underfloor** (legacy); you can switch between the two at any time.

## How it works
- **Observer:** every cycle it estimates the screed temperature and the "unexplained heat":
  what the model does not know and what lasts for hours or days. It adapts slowly on purpose
  (`two_node_disturbance_sigma_kw`); short events such as airing or guests are caught through the
  measured room temperature, not through this value. Inputs are the room temperature, the return temperature and the thermal
  power. In forecasts the unexplained heat fades within `two_node_disturbance_decay_hours`
  (3 h), except for the part that has lasted for hours: its mean over
  `two_node_disturbance_slow_hours` (12 h, 0.41.3; 0 = off) stays over the whole horizon. So a
  heat deficit that lasts all day (2026-12-04: −0.9 kW) is planned for, not expected to vanish.
- **Controller C:** works out how warm the screed has to be for the room to hold its target,
  and the outlet that brings the screed there in about 2.5 h. It uses the outdoor-temperature
  and PV forecasts, the fireplace and the sun protection.
- **Outdoor forecast adjusted to the measurement (0.27.0, `outdoor_forecast_bias_correction`,
  default on):** every cycle FloorTwin compares the measured outdoor temperature with the forecast
  for now. A lasting difference (where the sensor sits, learned over about two days) shifts all
  forecast hours; the rest of the current difference fades with
  `outdoor_forecast_bias_decay_hours` (default 3 h). The shift is limited to ±5 K and used by
  controller C, the storage plan and the load forecast. The log row shows it as `outdoor_bias`.
  The legacy add-on shifted all hours by the full current difference.
- **Fireplace from its temperature (0.35.0):** with `fireplace_temp_entity` (a temperature at the
  fireplace / flue, NIBE: BT53) the heat into the room follows the temperature:
  heat = k × (T − t0) / (60 °C − t0). Every night (with the fit, also by the fit button) FloorTwin
  fits k and t0 (28–56 °C since 0.44.0, before 36–56 °C; a best value on the edge is reported) on the fire periods of the history, with the room model as it is, and
  learns every fire's course from its start (energy, duration, peak, usual start hours). While a
  fire burns, the rest is predicted from the mean course of the learned fires, scaled to the
  temperature now; controller C, the storage plan and the load forecast use it. Until three fires
  are learned a built-in course is used (from the reference installation: t0 48 °C, k 5.7 kW,
  about 15 kWh in 4 h per fire). A fire that has not started is not predicted. (0.108.2) A new fire starts only when
  the temperature crosses t0 or rises clearly again; a warm stove above a newly learned lower t0 is the old fire's
  rest. (0.74.1) While the
  temperature is unavailable, FloorTwin carries on from the last valid value for up to 24 h: a cold
  value stays cold (no fire), a burning fire follows the learned course from the last measurement
  and ends by itself (log `fire_temp_held`; the Kamin page and "Warum?" say "Sensor nicht
  verfügbar"). If the on/off entity below says on while the held value says off, it wins; after
  24 h without the sensor the on/off entity is the backup again (without one: off). Übersicht: card "Kamin"
  with the button *Kamin neu lernen* (starts the nightly fit now, which relearns the fireplace
  first); otherwise it relearns every night at `two_node_fit_time`.
  **Calm start (`fire_forecast_ramp`, 0.107.0, under trial, off):** the first reading of a young fire says little
  about its size. Switched on, the factor on the mean course starts at 1 and moves to measured ÷ mean within
  the first hour. Over 23 fires of the reference house (each left out of the learned course) the error of the
  expected remaining heat was 1.5 instead of 6.1 kWh at the start, 1.8 / 5.1 after 10, 1.9 / 3.7 after
  20 and 1.6 / 1.7 after 50 minutes, the same later. The log holds both forecasts in the first hour
  (`fire.remaining_plain_kwh`, `fire.remaining_ramp_kwh`); the page *Entwicklung* compares them with the heat that came.
  On the reference data the temperature model predicted the room better than BT53 ≥ 55 °C
  (0.086 vs 0.094 K mean error over 0–8 h) and the rest of a fire to about ±3 kWh after one hour.
- **Fireplace on/off (backup):** while it burns, the expected fireplace heat counts for the remaining burn time:
  `fireplace_duration_hours` minus the time since the fireplace entity turned on, but at least
  30 minutes while it is on. If the entity switches off for less than 60 minutes (the flue
  temperature hovering around the threshold), the fire counts as continued. The log shows
  `Fireplace: burning for … h, assumed … h more`.
- **During hot water and defrost** FloorTwin keeps sending what it wants, because the NIBE goes on
  counting degree minutes against the requested supply (on 2026-12-02 a held setpoint drove them
  from −157 to −300 during 80 min of DHW, and the heat pump then heated hard although nobody
  wanted heat):
  - no heat wanted (storage plan or controller C): screed − `off_margin_k`, so the degree minutes
    rise above 0 and the heat pump does not go on heating the floor afterwards;
  - heat wanted, hot water: the measured heating supply (degree minutes stay where they are);
  - heat wanted, defrost only: the setpoint from before the defrost (the supply falls towards
    `clamp_min_abs` and recovers right after – it is not followed).
  After the block the heat pump drive decides at once (no fixed hold any more).
- **Hot water:** if `heating_control_entity` shows another state during DHW, FloorTwin still
  treats the time as heating with a DHW block (status 2), and the load forecast keeps the
  heating.
- **Slow correction (I part):** it only adds up room errors within ±`cascade_i_zone_k` (0.15 K).
  Larger deviations (the room still warm after the fireplace, sun, airing) are left to the
  P part; otherwise the I part would wind up while the heat pump cannot cool, and keep the
  screed target too low for many hours afterwards.
- **Settings:** `cascade_kp` (gain, 2 K screed per K room), `cascade_ti_hours` (integral time, 12 h) and `cascade_slab_hours`
  (time in which the screed should reach its target, 2.5 h; the feed-forward looks twice as far ahead).
- **Before a planned hot water charge** the screed target is raised for up to 3 h by demand × length of the charge ÷ screed
  capacity (at most 1 K), because the floor gets no heat meanwhile. The demand is the one right before the raise began; with
  `dhw_precharge_steady` (0.130.0, under trial, off) it is the steady demand at the outdoor temperature and gains of the next
  hours. The forecast on the pages contains the raise since 0.130.0. With the storage plan in charge there is no raise.
- **Calmer (`cascade_calm`, 0.131.0, under trial, off):** the room temperature comes from the observer instead of the raw sensor, and
  a pause (demand 0) lasts `storage_min_pause_hours`. The demand returns earlier when the room is more than 0.05 K below the target
  or the screed is raised for hot water; a charge ends the pause. The log has both demands (`C.calm`) and `C.pause_held_min`.
  Since 0.133.0 a begun start is kept: while the compressor stands and heat was wanted, a demand of 0 is replaced by the smallest heat
  (`C.start_kept`) until there was no demand for 30 min. Before, one such cycle sent the degree minutes back up and began a new pause.
- **After hot water (`cascade_after_dhw`, 0.132.0, under trial, off):** during a charge the demand that decides about the degree minutes
  (see *Hot water and degree minutes*) is no longer the one from before the charge but the largest one controller C will have between the
  expected end of the charge and 1 h later. For it the room and the screed are carried on without heat until then. With 0.05 kW or more the
  degree minutes are led to just below `gm_start` and the heat pump goes straight on; below it they rise and it stops. If controller C wants
  no heat yet right after the charge but still within that hour, it holds the smallest heat (`C.after_dhw`). Needs the degree minutes
  (`hp_start_estimate_entity`). Log: `blocking_setpoint.last_kw` and `ahead_kw`, also while off. The forecast and the replay of
  `cascade_autotune` do the same with the option on. An executed storage plan decides by its own planned heat, as before.
- **Course of the forecast (`forecast_course`, 0.141.0, under trial, off):** the demand no longer comes from the average of the next
  2 × `cascade_slab_hours`. The model carries the room on for 12 h without heat, hour by hour, and a least-squares problem finds the heat
  per hour (≥ 0) that closes the gap to the target: `min Σ w·(room − target)² + 0.02·Σ (q − steady demand)² + 0.001·Σ (change of q)²`,
  `w` = 10 below the target, else 1. The integral enters as before, as a shift of the gains. The first hour is the demand. Below the smallest
  stage it becomes that stage when the next 4 h want at least 25 % of it on average, otherwise a pause. While the screed is raised before hot
  water the average decides. The tuning (`cascade_autotune`) keeps to the average. Log: `C.course` with both demands. With the storage plan in
  charge the plan aims 0.05 K higher while the fireplace gives heat and for 12 h after it (`storage.band.fire_lift_k`).
- **In time after fire and sun (`cascade_after_gains`, 0.145.0, under trial, off):** controller C aims 0.05 K above the (shifted) target while the
  fireplace gives heat or the sun's heat (`gpv · PV`, measured) exceeds `u · 3 K` on average of 6 h, and for 12 h after either. Everything controller C
  works out uses that aim: demand, course, raise before hot water, demand after hot water, its forecast (which carries the rule on with the forecast sun
  and fire). `C.error` and the charts stay against the target itself. A pause held by `cascade_calm` ends when `C.course.heat_kw` averages
  at least 80 % of the smallest stage over the next 4 h (`C.pause_cut`), also with `forecast_course` off. Log: `C.after_gains` (`used`, `why` = `fire`,
  `sun` or null, `aim_k`), also while off and with the storage plan, which ignores the rule. The tuning (`cascade_autotune`) does not use it.
- **Snow (`pv_snow`, 0.141.0, under trial, off):** modules are covered from the state `snowy`/`snowy-rainy` at ≤ 1 °C on, until 12 K·h above 0 °C
  (full sun counts as 4 K more) or until they deliver half of what is possible twice in a row; by bright daylight with less than 15 % they stay
  covered, for at most 10 days. The hourly forecast of the weather entity is carried on by the same rule for 48 h. PV electricity of
  covered hours × the measured share (10 % until it is measured). Log: `snow_pv`, periods in `snow_hours.json`.
- **Tuning itself (`cascade_autotune`, 0.124.0, under trial, off):** once a week the nightly run replays the last 28 days
  (at least 7 with floor heating, 14 before 0.126.0) with gain 1 to 4, integral time 0, 12, 24 h and screed time 1.5 to 6 h. The house is the
  learned model with a screed 25 % lighter and 30 % heavier than learned, the heat it could not explain included; the heat pump
  is an emulator with degree minutes, start, stop and the learned smallest and largest heat (start and stop from the sensor, else from `hp_gm_start` and
  `hp_gm_stop`, else −200 and 0; not meant for heat pumps with a hysteresis or one fixed output). Cost per day in K: mean distance
  to the target + 2 × mean distance beyond 0.1 K too cold + 0.02 per start + 0.0005 per K the supply moves; hours with a fire do
  not count. Another combination is taken when it is at least 5 % and 1.6 standard errors better on days it was not chosen
  on. The weather in the replay is the measured one, so a forecast error is not in it. The result (`controller_c.json`) is
  computed while off, too; changing one of the three options starts it afresh the next night, with the
  option on at the next control cycle, as does switching on without a result (0.126.0: `floortwin.fit --controller-c`, a
  low-priority process, once per setting). With the option on, the tuned
  values also count wherever controller C is only computed: savings comparison, statistics, load forecast without a plan.
- **With the electricity (`cascade_cop`, 0.133.0, under trial, off):** the same replays are judged a second time with their electricity.
  It comes from the learned net COP per frequency and outdoor temperature (the curves of the storage plan, relearned every night, defrosts
  included; above the last learned temperature that one's curve). Heat that the house stored or gave back in a day is taken off at the
  mean price of the heat. 1 % of the electricity counts like 0.02 K of distance to the target, and the mean distance may be at most 0.05 K
  larger than with the best combination without the COP. The same tests on held-out days apply. The result is in `controller_c.json` under `cop`, also while off; switched
  on its values come before those of `cascade_autotune`, and without them those or the options count. It is computed once a week, at once when
  switched on without a result. Prices do not count. With the storage plan in charge only the comparisons with controller C change.
- **Pausing:** when the screed needs no heat, FloorTwin sends an outlet below the current one.
  The NIBE then reduces its degree minutes and pauses.
- **Price and PV:** three offsets set the comfort band of the storage planner; they do not shift
  the target directly (see "Price and PV offsets").
- **Nightly fit (FloorTwin learns on its own):** every night the model parameters are refitted
  from the Home Assistant history. A new set is accepted only if it predicts the held-out days at
  least 0.5 % better, so the parameters do not wander without a reason.
  - s0 (screed vs return) is re-estimated every night so that the observer needs no unexplained
    heat on average. Since 0.78.1 a new s0 is only taken when the unexplained heat on the held-out
    days does not grow (reason "der bisherige Wert bleibt" otherwise). A rebuilt data store with a
    different PV scale, for example, can move s0 a lot without the model getting better.
  - **New set, same expected loss (0.78.2):** when a new set is taken, the observer's unexplained
    heat no longer starts at 0 but at the value the fit replayed for the new set on the newest
    24 h (clipped to ±1 kW). Before, a reset to 0 could make the plan too optimistic and let the
    heat pump pause for hours.
  - The model keeps one s0. (The 0.78.1 card "Estrich minus Rücklauf je Außentemperatur" was
    removed in 0.87.4: over Sep–Dec 2026 the dependence was about 0.015 K per K and the rise of the
    return mattered more.)
  - As a check, the mean unexplained heat on the held-out days must stay within ±0.5 kW.
  - **Changing a sensor (0.39.0):** the data store remembers which entities it was built from.
    When one of them changes (e.g. a new room temperature sensor in `indoor_temp_entity`), the
    next run (nightly, or at once with *Fit jetzt starten*) throws the old data away and reads the
    history of the new sensors for the whole `two_node_fit_window_days` again – but only as far
    back as the Home Assistant recorder keeps it (default 10 days, `purge_keep_days`). Old seed
    files are not imported again. The first fit after the change starts fresh: no per-night step
    limit, no minimum gain and no heating-curve limit (the old set was learned with the other
    sensor); it must still predict the held-out days at least as well as the current set. Until
    the new sensor has enough days, the current parameters stay in use. The fit status shows
    `sensor_change`.

All own sensors (`sensor.floortwin_*`, and the configurable `hp_freq_limit_entity` /
`dhw_go_entity`) carry `friendly_name`, `icon`, `unique_id`, and where Home Assistant has one a
unit, `device_class` and a matching `state_class` (0.56.0). A missing value is written as
`unknown`, never as `nan`.

**MQTT discovery (0.88.0, `mqtt.py`).** A state written through the REST API (`POST /api/states`)
never enters Home Assistant's entity registry: HA says it has no unique ID, and it cannot be
renamed or edited in the UI. With a broker FloorTwin therefore creates its own `sensor.*` outputs
over MQTT discovery as entities of one device *FloorTwin*:
- broker: `mqtt_host` / `mqtt_port` / `mqtt_username` / `mqtt_password` when `mqtt_host` is set
  (an external broker), else the Supervisor's MQTT service (Mosquitto add-on,
  `services: mqtt:want`); `mqtt_discovery: false` or no broker → REST as before;
- topics: discovery `<mqtt_discovery_prefix>/sensor/floortwin/<object id>/config` (retained;
  `unique_id` as before, `default_entity_id` = the entity id, `object_id` for HA before 2025.10),
  state `floortwin/<object id>/state` (`None` = unknown), attributes
  `floortwin/<object id>/attributes` (JSON, without name/icon/unit), availability
  `floortwin/status` (`online`, last will `offline`: the sensors become unavailable when the
  add-on stops);
- migration: before the first discovery of an entity, a state written over REST under the same id
  (it has the `unique_id` attribute) is deleted (`DELETE /api/states/<id>`), so the entity keeps
  its id and does not become `…_2`;
- the shared `sensor.ml_heating_*` and the outlet setpoint stay on REST (legacy contract), as do
  configured ids outside the `sensor` domain; when the broker is not connected a write falls back
  to REST, and a failed connection is retried after 10 minutes;
- switching `mqtt_discovery` off publishes empty configs for every entity sent before
  (`mqtt_entities.json` in the data folder; the link status for the dashboard is in `mqtt_status.json`): Home Assistant removes them;
- `mqtt_password` is never shown on the dashboard, written to the log or exported (`***`).
  *Settings → Expert settings* shows whether the sensors go over MQTT or REST.

## Fresh install (0.56.0)
FloorTwin runs without the owner's NIBE set-up. All entity options start empty; set at least:

| Option | What |
|---|---|
| `indoor_temp_entity` | room temperature (mean of several rooms or a hallway; see "Which room sensor?" in the add-on documentation) |
| `target_indoor_temp_entity` | room target (e.g. an `input_number`) |
| `outdoor_temp_entity` | outdoor temperature, needed to learn the house; during an outage the weather forecast's value now (`openweathermap_temp_entity`), without both the status is "Fühler fehlen" |
| `outlet_temp_entity` | supply temperature of the floor loop |
| `inlet_temp_entity` | return temperature, needed to learn the house |
| `thermal_power_entity` | heat output of the heat pump (heat meter); without it the control loop and, since 0.98.0, the nightly fit compute heat = flow × spread with `flow_rate_entity`, else `two_node_flow_lpm` |

Then:
1. Open the dashboard page **Einstellungen → Einrichtung** and enter the house data; *Übernehmen* writes the first
   model values. The nightly fit takes over once it has learned (`two_node_params_source: auto`, the
   default since 0.98.0; a saved `config` stays).
2. Run in `mode: shadow` for a few days and compare `sensor.floortwin_outlet` with your heating
   curve. Shadow needs nothing from the legacy add-on: FloorTwin compares itself with the outlet
   the heating really runs with – `hp_supply_setpoint_entity` (the heat pump's own supply
   setpoint, recommended), else the legacy add-on's outlet only while it really runs, else the
   measured supply while the floor loop heats (attribute `actual_outlet_source`).
3. `mode: active` writes `target_outlet_temp_entity` (default `sensor.ml_vorlauftemperatur`); an
   automation of yours passes it to the heat pump's supply setpoint.

`heating_control_entity` empty means "always heating". Everything NIBE-specific is optional and
off while its entity is empty: degree minutes and start estimate, compressor frequency and its
limit, defrost, hot water (`dhw_*`), operating-mode sensor. An empty `data_dir` falls back to
`/config/floortwin`. `storage_mode` and `cooling_mode` accept an unquoted YAML `off`.

## Installation assistant (dashboard page "Einstellungen", section "Einrichtung")
On the first start (no fitted parameters yet, model values still at their defaults) open
**Einstellungen → Einrichtung** (the Übersicht links there while there is no data yet). From a few house data it computes the first model parameters; the
nightly fit refines them from the measurements:

| Input | Parameter |
|---|---|
| heat load at NAT, NAT, indoor temperature of the heat load calculation (usually 20 °C) | U = heat load / (design temperature − NAT) × 0.8 (real houses lose about 20 % less than the design heat load) |
| floor area with underfloor heating, screed thickness | Cs = 0.556 kWh/(m³·K) × area × thickness |
| floor covering (tiles 10.8, vinyl/laminate 8, parquet 7, carpet 5 W/(m²·K)) | R = 1 / (h × area) |
| heated area, construction (timber frame with screed 0.17, mixed 0.20, solid 0.24 kWh/(m²·K)) | Cr = area × factor |
| fireplace output | gfp = 0.7 × output |
| glazing towards the sun (g = 0.3 / 0.6 / 1.0), PV to the south, east and west and PV to the north in kWp (0.104.0) | gpv = g × 10.5 m² × sun on 1 m² window ÷ yield of the PV on a typical day of the season, limited to 0.1 … 5; without a PV size gpv = g |
| heat pump nominal output, flow | p_max, flow |

**PV size and season (0.104.0, windows to the side since 0.105.0).** gpv is the room heat that comes with 1 kW of PV power. Twice the PV on
the roof means half the heat per kW. It also depends on the season: in winter the sun stands low and
shines into the windows, in summer it stands high and favours the roof. Then even a roof to the north
yields much (at 50° north and 35° tilt: 23 % of a south roof in December, 89 % in June), so it is asked
separately. `app/floortwin/solar.py` computes both from Home Assistant's latitude, with half of the light
diffuse and half of the windows to the east and west. Enter only the modules that `pv_power_entity`
measures. The sizes are saved as `pv_south_kwp` and `pv_north_kwp`; the assistant uses them and, if
switched on, the yearly course of the sun heat (page *Entwicklung*).

The page shows the new values next to the current and the fitted ones, plausibility checks
(time constants, W/m², supply at NAT, heat pump vs heat load), the heating curve and heat load at
the current room target, and the step response (+2 K supply → room). *Übernehmen* writes the
values into the configuration and sets `two_node_params_source: auto` (0.56.0); FloorTwin uses
them from the next cycle. Once the nightly fit has run (or when a fit exists already), the fit is
in charge.

The page has four sections: *Einrichtung prüfen* (0.94.0, below), *Einrichtung*, *Alte Messwerte
importieren* and the expert options. Since 0.83.1,
a section that fails to load shows "Dieser Bereich konnte nicht geladen werden: …" with the error,
and the other sections still work. The full traceback is in the add-on log ("Einstellungen:
section … failed").

**Expert options (0.81.0, new order in 0.113.1).** Seventeen groups in five areas: *Raum und Vorlauf* (Räume und
Komfort, Regler C, Vorlauf), *Wärmepumpe* (Verdichter, Gradminuten und Abtauung, Warmwasser, Kühlung),
*Speicherplan und Strom* (Speicherplan, Strompreis und Haushalt, PV- und Wetterprognose, Stromprognose und COP),
*Hausmodell* (Modell und Fit, Unerklärte Wärme und Lüften, Modellwerte) and *System* (Betrieb, Zusätzliche
Sensoren, MQTT). An option stands where it acts, whatever its name starts with: `storage_min_run_hours` is under
Verdichter. The options used most stand on top of a group, the others
collapsed below (*Feinabstimmung*). The search field looks in name, option key and help text; *nur
geänderte* shows the options whose value differs from the default. Order and groups are
`web/settings.EXPERT_AREAS`; names and values of the options did not change.

## Page "Entwicklung" (0.98.0)
Every new feature appears first on the page **Entwicklung** (view *Experte*) and is switched off.
Switched off, FloorTwin computes exactly as without it. The page shows what the feature does, since
which version, what was measured so far and where it will move, and it has a switch (only through
Home Assistant; it saves an expert option and acts from the next control cycle). Once released the
feature moves to its permanent place and leaves the page; the option keeps its name, so a saved
setting stays. Features that are not released are removed. Bug fixes and safety go straight to
their place. `GET /api/development`, action `dev_switch`; the list is `app/floortwin/development.py`.
A feature can show live results of your own house in a table (0.99.0).

**Sun heat without a PV system** (`sun_without_pv`, 0.106.0, off). The model reads the sun from the PV power;
without PV it knew none. Switched on and without `pv_power_entity`, FloorTwin estimates it:

`sun = 10 m² × irradiance on the windows (sun's position, clearness)`

The clearness is the share of the clear-sky light, 0 to 1. Under a grey sky the direct sun falls faster than the
light as a whole (clearness^1.5). The unit gives numbers like a PV system of about 10 kWp, so model, fit and
start values stay as they are. Sources in this order:

1. `irradiance_entity`: lx, klx or W/m². FloorTwin learns what it reads under a clear sky (90 % quantile of its own
   history, 0.4 to 2.5 times the usual reading), so a sensor on a wall works too.
2. `openweathermap_temp_entity`: `cloud_coverage` (clearness 1 − 0.75 · c^3.4), else the condition: sunny 1, partly
   cloudy 0.75, cloudy 0.35, rain, snow and fog 0.22.
3. Nothing known: medium clouds, 0.6.

The forecast uses the hourly weather forecast; the clearness now fades into it over 3 h. The estimate has its own field
`meas.sun_est_kw`; PV surplus, prices, plan cost and statistics never see it. Every night FloorTwin
collects the clearness from Home Assistant's history, also while the option is off. The fit leaves out hours with an
unknown sky. A set learned with the other sun starts with the sun heat from the assistant.

Room temperature 8 h ahead, owner's house, October and November 2026, 4-day blocks not used for learning:

| Sun from | all hours | sunny hours |
|---|---|---|
| nothing | 0.22 K | 0.34 K |
| weather | 0.14 K | 0.22 K |
| brightness sensor | 0.12 K | 0.16 K |
| PV | 0.13 K | 0.17 K |

In a simulated house without PV (12 days, a quarter of the forecast hours wrong) the time more than 0.3 K above the target
fell from 4.7 to 0.4 h a day in November and from 6.1 to 1.8 h in March. The heat used stayed nearly the same (−1 %): the
gain is comfort. Limits: one house, autumn data only, no real installation without PV yet.

**Yearly course of the sun heat** (`sun_season`, 0.105.0, off). gpv, the room heat per kW of PV power, is learned
on the last 60 days and used as if it were the same all year. It is not: from winter to summer it falls to
about half (geometry for equal roofs to the south and north). Switched on, FloorTwin uses
`gpv(t) = gpv · F(t) / F_ref`. F is the sun on the windows ÷ yield of the PV on a typical day of the year (see
the assistant above), F_ref its mean over the days the set was learned on. The learned number therefore keeps
its size, and nothing jumps when you switch. The factor counts everywhere: observer, control, forecast,
storage plan, nightly fit, heat balance and rooms. It needs `pv_south_kwp` or `pv_north_kwp`.

Every night FloorTwin checks both ways, also while the option is off: a quick fit on the 60 days before a
calendar month predicts that month 8 h ahead. The table shows the error in sunny hours (mean PV above 1 kW) and
the offset. Up to four earlier months are added per night. Owner's house, 850 sunny windows:

| Month | without | with |
|---|---|---|
| Dec 2025 | 0.130 K | 0.109 K |
| Jan 2026 | 0.178 K | 0.177 K |
| Feb 2026 | 0.136 K | 0.129 K |
| Mar 2026 | 0.269 K | 0.208 K |
| Apr 2026 | 0.231 K | 0.164 K |
| May 2026 | 0.175 K | 0.097 K |
| Nov 2026 | 0.250 K | 0.181 K |
| Dec 2026 | 0.117 K | 0.114 K |
| all | 0.208 K | 0.160 K |

The north roof is part of it: counted as south only the error is 0.175 K. Limits: one house, roofs at 35°, no usable data
from June to October, so summer and cooling are not checked. The share of side windows was chosen on the same data.

**Keep the unexplained heat** (`two_node_disturbance_keep`, 0.99.0, default on since 0.142.0). Whenever the parameter set
changes, the observer starts the unexplained heat again (at 0 or at the value the fit replayed), also
when only the learned fireplace heat moved by 0.001 kW, if the option is off. Switched on, FloorTwin recomputes it (0.108.1):
the logged cycles of the last 14 days (0.109.0; before 72 hours) run once more through the observer with the new set,
so the value is the one the new set would have had all along. It does not matter who changed a parameter (nightly fit,
learning after an import, wizard, by hand) or whether the floor heats, the fire burns or the sun shines.
The fire's share is read again from the logged fireplace temperature, because heat and base temperature are
learned together. With less than 12 hours of log only the lasting difference of the two sets (loss, screed to
room, s0, base load, wind) is carried over, never that of fire or sun. Until 0.108.0 the difference of the
moment was carried over: new fireplace heat learned during a fire stayed in the plan as a loss for the whole
day. Since 0.108.2 `kv`, `dpv` and `uw` and the fireplace's base temperature count as a change too, and
`params_log` in the state tells which set was in charge when, so two changes within the 14 days are both taken into
account. The first start with 0.108.1 and with 0.109.0 recomputes the value once. The first start of all is as before. Log rows carry `observer_transfer`
(`from`, `to`, `hours` recomputed) instead of `observer_rebased`. Not covered: a new parameter that fits
worse leaves real unexplained heat, which the observer learns as always.

*Why 14 days (0.109.0).* The observer adapts slowly by design, so what the recomputation starts from lasts. A
start value 0.4 kW off, 40 days of one house, what is left of it at the end:

| Log | start as sure as logged (±0.035 kW) | start with ±0.1 kW |
|---|---|---|
| 3 days | 0.22 kW | 0.06 kW, up to 0.29 kW |
| 7 days | 0.11 kW | 0.03 kW, up to 0.10 kW |
| 14 days | 0.04 kW | **0.01 kW, up to 0.02 kW** |

With at least 7 days of log the filter therefore starts with ±0.1 kW, with less as sure as it was then. A log younger
than 14 days is used as far as it reaches. The log keeps 20 MB and one older part, about 10 to 19 days.

**Daily pattern in the observer** (`two_node_profile_observer`, 0.109.0, off). The daily profile (see *Daily profile*
under `two_node_gain_profile`) tells at which hours the house is regularly warmer or cooler than expected. Without
this option the forecast takes the profile's value of the current hour out of the unexplained heat, as if the observer
had taken it up. It has not: it adapts over days. So the heat in the plan moved through the day with the mirror image
of the profile; on 24 December 2026 it went from −1.7 kWh at 17:00 to +8.4 kWh at 03:00 with nearly the same
unexplained heat, and the plan heated too little in the cheapest hours. Switched on, the observer counts the profile
as known heat, the unexplained heat is only the deviation from it, and nothing is taken out. 40 days of one house, the
profile learned on other days, measured heat, mean error of the room temperature:

| | 4 h | 8 h | 12 h | 24 h | change of the planned unexplained heat per hour |
|---|---|---|---|---|---|
| off | 0.103 K | 0.134 K | 0.150 K | 0.188 K | 0.87 kWh |
| on | 0.100 K | 0.128 K | 0.143 K | 0.182 K | 0.08 kWh |

The forecast is only a little better; the gain is a plan that stays. Log rows carry the profile's value as
`state.profile_kw`, and the table on the card compares the range of the planned unexplained heat within a day. Without
an active daily profile the option changes nothing. The fit and the learning of the profile are unchanged.

**Lowering log** (`lowering_log`, 0.112.0, off, observation only). A lowering starts when the plan lets the room fall by
at least 0.08 K to a low point 3 to 12 h ahead, without rising before, and the last 4 hours before it are dearer than the
plan's mean. FloorTwin keeps that plan and compares it, once a day, with the measured room and heat:
- **Room against plan** and **heat against plan** are measured. **Room at planned heat** takes out what the added heat did,
  computed with the house model. **Unexplained** is what remains after sun, outdoor temperature, return valves and the room
  at the start. The share of the return valves is known only for plans from 0.112.0 on; before, it is in the unexplained part.
- One plan every two hours is judged the same way 6 h ahead, whether it lowers or not. The text above the table compares
  the hours between 7 and 11 with the rest of the day, to tell an error of the time of day from one of the pause.
- Lowerings with a fire (or one up to 6 h before) are listed but left out of the means. Means are over days, with the
  standard error. Visitors are not recognised. A gap of more than one hour in the data: not judged.
- **Raises** (0.116.0): the plan lets the room rise by at least 0.08 K to a high point 3 to 12 h ahead without falling
  before. With more than 1 kWh of planned PV heat it is one for PV, otherwise one for cheap power if the heat costs less
  than the plan's mean price. Other raises, for example back into the band, are not listed.
- **Outside the comfort band** (0.116.0, only with `storage_mode: active` and while heating): the measured room at least
  30 min more than 0.02 K outside; a return shorter than 2 h does not end it. The band is the one of the storage plan,
  shifted by the room control. The PV edge applies from a planned PV surplus until the room is back below the edge for
  grid heat. Whether it was **avoidable** is computed with the house model in two steps. First the latest time (up to 12 h
  before) from which full heat, or no heat at all, would have held the edge; none: *no*. Then the plan of that time: it
  already showed the room outside, or the heat given afterwards was not the planned one: *yes*. Otherwise *only with a
  better forecast*, with the largest cause. The **avoidable hours** are all for *yes*, otherwise those that the full
  reaction from the moment the room left the band would have saved; from 1 h on the table says *partly*. A gap in the
  data: *open*. Costs are not weighed, and neither is whether the heat pump could really have followed at once.
- **Overshoot** (0.117.0): a heating stop is a pause of at least one hour after a mean of at least 1 kW over 2 h. The rise goes
  from the stop to the highest room of the pause, at most 8 h later; what the room does after the next start does not count.
  Pauses made mostly of hot water are left out. *Planned* is the highest room of the plan at the stop within the same time,
  *added by the sun* comes from the house model. Rises below 0.03 K are counted in the mean but not listed. A room that goes
  on rising while the heat pump only slows down is not an entry here.
- One line each in `lowering_log.jsonl`, kept for 400 days and part of the export. The first run reads the whole cycle log.
- Cycles in which controller C heated are left out (0.126.0, `C.source` of each cycle), whatever `storage_mode` is today. *Plan &
  Wirklichkeit* likewise compares only executed plans once there are any.

**Presence** (`presence_entities`, 0.114.0, empty = off; the switch enters `zone.home`). While nobody is at home the heat of
people, cooking and devices is missing, but the daily pattern counts on it.
- **State:** a zone counts persons (0 = nobody); persons, phones and switches count as there with `home` or `on`. Several
  entities, separated with commas: nobody is there when all say so. `unavailable` counts as a usual day.
- **Heat:** −kW × (away now − usual share of being away at this local hour). Only the deviation counts, because the usual
  share is already in the daily pattern. The observer takes it as known heat.
- **Forecast:** nobody knows when you come back. The deviation fades as it did in your data; after that the usual day counts.
- **Learning:** every night with the fit. The record starts when the option is set, never earlier. It needs 14 days and 5
  absences of 2 h or longer.
- **Used only if** the forecast 8 h ahead, started while nobody was there, is better by 2 % and by 1.6 standard errors on days
  it was not learned from (at least 5 two-day blocks), and all forecasts after 8 h and 24 h are at most 2 % worse.
- Files `presence.json` and `presence_history.json`, both in the export. Log: `meas.away`, `meas.presence_kw` (once used).

**Delay of the walls and wind** (`two_node_weather_loss`, 0.111.0, off). The model loses heat to the outdoor
temperature of the moment. Real walls pass a change on hours later, and wind takes heat on top. How much of either
matters depends on the house, so there is nothing to set:
- **Delay:** the loss follows a smoothed outdoor temperature. Its time constant (0 to 24 h) is searched in your data.
- **Wind:** only with `wind_speed_entity`, and only if it improves the forecast by at least 2 % more.
- **Whether it is used:** the last weeks (`two_node_fit_window_days`, at least 21 days) are cut into 5 periods, each
  predicted by a model learned from the other four. The best choice is used only when the room temperature 24 h ahead is
  at least 5 % better, by more than the scatter between two-day blocks (1.6 standard errors), and not worse 8 h ahead.
- The choice is made again every 7 days. Once in use it stays while it is not worse, and changes only for something at
  least 2 % better. In between only the parameters follow, night by night, with the usual limits.
- The result is a parameter set of its own (`params_weather.json`, with its own daily pattern). It builds on the set in
  charge without it, the ordinary one or that of the heat balance. After switching `two_node_fit_heat_balance` it pauses
  until the next night. It is learned while the option is off, too; the control then does not use it.
- A learned set whose heating curve differs by more than 2 K from that of the set underneath is not used.
- COP, defrosts and all limits keep using the real outdoor temperature.
- 40 days of one house, mean error of the room temperature 24 h ahead: 0.14 instead of 0.19 K (0.14 instead of 0.175 K
  with the heat balance), 8 h ahead hardly different. A single month cannot tell delays of 6 to 16 h apart well.
  Simulated houses: with a delay of 8 h and wind loss, 8 of 8 were recognised; without both, 0 of 14 used it.

**Heat balance in the fit** (`two_node_fit_heat_balance`, 0.99.0, off). The ordinary fit sees supply
and room only. If the model puts too much heat into the floor, it learns a heat loss that is too high
and the two errors cancel at the supply – not in the storage plan, which counts kWh. A second set is
fitted every night, also while the feature is off, with two more criteria: 24-h windows computed with
the *measured* heat (room after 8, 16 and 24 h) and the mean heat into the floor over 8 h.
- It has its own file (`params_balance.json`) and the same limits per night as the ordinary fit. It is
  accepted when it is at most 2 % worse after 4 h than its predecessor and better over 24 h or in the
  heat, on the held-out days (the very first set: at most 10 % worse than the ordinary set).
- The table compares both sets over the last nights: heat loss, room error after 4 and 24 h, error of
  the heat, supply at −10, 0 and +10 °C.
- Switched on, the control uses the second set from the next cycle; off, the ordinary one again. If
  the second set is missing or broken, or `two_node_params_source` is `config`, nothing changes.
- What is learned *for* a set stays with it: fireplace heat, daily pattern and start value of the
  unexplained heat exist per set; the missing heat (observation only) is learned from the cycles of
  the set in charge. PV correction, household, sun protection, outdoor bias, compressor, defrost and
  COP profiles, hot water, rooms and balancing do not depend on the set.

**Guided setup** (`setup_guide`, 0.103.0, off). A card on top of *Einstellungen* with seven steps, each done
or to do; the first open one is unfolded (`web/guide.py`):

| Step | Done when |
|---|---|
| 1 sensors | no required sensor is red in the setup check (same picker) |
| 2 house data | the model is learned or differs from the reference house |
| 3 supply limits | confirmed once (lowest 10 … 35 °C, highest 20 … 55 °C, at least 5 K apart); saves `clamp_min_abs`, `clamp_max_abs`. A hint names the supply the model needs at −15 °C |
| 4 heat pump (0.125.0) | saved once. Entities: start sensor, compressor frequency, time to defrost, evaporator, frequency limit. Fields: `hp_gm_start`, `hp_gm_stop`, `hp_gm_aux_start_difference`, `hp_min_heat_kw`, `two_node_p_max_kw`, `hp_freq_limit_min_hz`, `hp_freq_limit_max_hz`; a value the sensor delivers is shown and wins. Switch for `hp_freq_limit_enabled` |
| 5 extras | optional: weather, power, price, PV, hot water, defrost; switch for `electricity_price_enabled` |
| 6 automation | the chosen setpoint (`number` or `input_number`) is within ±1 K of the heating curve, in active mode of `target_outlet_temp_entity` |
| 7 switch on | `mode` is `active` |

The two automations are those of the add-on documentation with the installation's entities, the heating
curve's own numbers in `float(...)` and `notify_service`, if set.

The switch to `active` is refused by the server (`mode_switch`), with the reasons, unless with fresh states
from Home Assistant: every required sensor is available and in its range (a missing unit does not block),
supply and return are not swapped, the model knows the house, the last cycle is not too old, the legacy
add-on is not running, output and limits are set. Fewer than 3 days in shadow and an open step 6 only warn.
Back to `shadow` always works; the message says what happens to the supply then. Actions `guide_limits`,
`guide_price`, `mode_switch`, only through Home Assistant; confirmations are in `setup_guide.json`.

**More PV forecasts** (`pv_forecast_formats`, 0.103.0, off). Switched off, `pv_forecast_entity` is one sensor
with the attribute `watts`. Switched on it may hold several, separated by commas (`pvforecast.py`):

| Format | Attribute | Read as |
|---|---|---|
| `watts` | times → W | power at that time |
| Solcast | `detailedForecast` (30 min), else `detailedHourly`; `period_start`, `pv_estimate` in kW | mean of the period, placed in its middle |
| list | `forecast`, `forecasts`, `data` or any other list of entries: `period_start`, `start`, `start_time`, `from` (period) or `datetime`, `time`, `timestamp` (moment); power in `pv_estimate`, `kw`, `power_kw`, `watts`, `watt`, `power_w`, or `power`, `pv_power`, `value` with the sensor's unit W or kW | as above |

A time without an offset is local time. Forecasts that overlap add up, each within its own time range; the
same forecast entered twice counts once. Gaps of 3 h and more are nights (0 W). When the sensors change,
the time shift and the factors per hour are learned again from rows after the change
(`pv_forecast_source.json`). The table on the page shows format and kWh for today and tomorrow per sensor.

## Watchdog and silent add-on (0.98.0)
The control loop writes `heartbeat` in the data folder before and after every cycle, also when a
cycle failed or Home Assistant was unreachable. `GET /api/health` answers 503 once the file has not
changed for 45 minutes (or 4 × `cycle_interval_minutes`, if longer), counted on the monotonic clock
from the last change the web process saw. With the add-on's *Watchdog* switch on, the Supervisor
restarts the add-on after two such answers. The example automation in the add-on documentation
checks `last_updated` and `mode` of `sensor.floortwin_status`; silent or not in active mode it uses the
learned heating curve (`sensor.floortwin_heating_curve`, 0.100.0; the mode check since 0.101.0).

## Setup check (dashboard page "Einstellungen", section "Einrichtung prüfen", 0.94.0)
`web/setup.py` checks the installation and gives each point a level (`ok`, `info`, `warn`, `bad`)
and one sentence of what to do. The states come straight from Home Assistant when the dashboard
can reach it (the Supervisor token, cached 30 s); otherwise from `health.json`, which the control
loop writes every cycle (then a sensor that was never seen reads "noch nicht geprüft").

| Point | ok | warn / bad |
|---|---|---|
| room, target, outdoor, supply (required) | set, found, available, unit known, value in range | bad: not set, not in Home Assistant, unavailable, no number; warn: no unit, unknown unit, out of range |
| thermal power and return | as above | bad when neither is set; one of the two missing is only a grey line (0.102.0) |
| flow in the model (0.98.0) | `two_node_flow_lpm` within 15 % of heat output / spread (median of the heating cycles of 24 h with at least 2 K spread and 1 kW, at least 12) | warn: further apart, or the default while the heat is computed from the flow; info: default not checked yet |
| hot-water status (0.98.0, only when `dhw_status_entity` is empty; can be picked right there since 0.102.0) | – | warn: the supply went more than 5 K above `clamp_max_abs`; info otherwise |
| further sensors by topic (0.102.0, optional) | set, found, available and readable; not set = grey line with what the sensor is good for | warn: not found, unavailable, or FloorTwin cannot read it (below) |
| weather entity | set and available | warn: none, not found, unavailable |
| supply and return | supply above the return | bad: supply colder by more than 0.5 K in over half of the heating cycles (power above 0.5 kW, no hot water) of 24 h, at least 12 of them |
| model | learned parameters (fit date) | warn (0.98.0): still the values of the reference house, or a sensor the fit needs is missing; info: start values, or fixed parameters (`two_node_params_source: config`) |
| control cycle | last cycle at most 3 × `cycle_interval_minutes` old | bad: older, or no cycle |
| mode | `active` | info: `shadow` |
| output to the heat pump | the heat pump's setpoint within ±1 K of `target_outlet_temp_entity` in at least 80 % of the last 12 sending cycles (at least 6) | warn: below 80 %, or the last cycle sent nothing; info: shadow, or `hp_supply_setpoint_entity` not set |
| legacy add-on (only while the lock holds) | – | bad: it still runs (`legacy_lock`) |

Ranges (in °C, kW, l/min after the unit conversion): room and target 10 … 30, outdoor −40 … 45,
supply and return 5 … 70, thermal power −20 … 50, electricity 0 … 30, PV 0 … 100, flow 0 … 200.

The cycle row carries `hp_setpoint` (the state of `hp_supply_setpoint_entity`) when that option is
set, for the follow check.

**Further sensors (0.102.0).** Every entity option FloorTwin reads (`web/sensors.py`) stands in the
check, the optional ones collapsed by topic: heat pump, hot water, electricity/PV/battery, wind and sun
protection, fireplace, cooling. Not in it: the outputs (`target_outlet_temp_entity`,
`hp_freq_limit_entity`, `dhw_go_entity`) and `return_valve_entities` (a list; expert group "Zusätzliche
Sensoren"). What counts as readable:

| Kind | Entities offered | Note in the check |
|---|---|---|
| temperature, power, flow, frequency, %, minutes, wind speed | `sensor`, `input_number`, `number` with a fitting unit; for the frequency limit's setting only `number` and `input_number`, the unit may be missing | no number, unknown unit, out of range |
| on/off (hot water, defrost, disinfection, electric heater, fireplace, sun protection, limit switch) | `binary_sensor`, `input_boolean`, `switch` and sensors that read on or off | another state: FloorTwin reads it as off |
| mode of the heating | `climate`, and sensors or selects whose state FloorTwin knows | another state: read as off |
| weather | `weather` | not a weather entity |
| PV forecast | attribute `watts`; with `pv_forecast_formats` also Solcast and lists of time and power | no readable forecast; the other formats while the option is off |
| price, exchange price forecast | hourly prices in the attributes (see "Prices") | none found |
| start estimate | attributes `gm_now`, `gm_start`; optional `gm_stop`, `gm_aux_start_difference` | attributes missing; the state `unknown` is fine while the compressor runs |

Attributes are only checked with live states; from `health.json` the entry reads as a blue note.

**Sensor picker.** Every sensor point has *auswählen* / *ändern* (only through Home Assistant):
`GET /api/setup/entities?key=<option>` lists the entities that fit the kind (table above): the current
one first, then those whose id or name contains a hint (e.g. *aussen*, *outdoor*, *bt1* for the outdoor
temperature), then by name, at most 300. A search field narrows the list; *Nicht dabei? Alle Entitäten
zeigen* (`&everything=1`) lists every entity. FloorTwin's own `sensor.floortwin_*` are never offered.
*Speichern* (action `setup_save`) writes the option through the Supervisor like the Configuration tab;
the value must look like an entity id. *Nicht mehr nutzen* clears an optional sensor. Required sensors
cannot be cleared, nor the last one of return and thermal power. The control loop picks the change up in
its next cycle.

**Overview.** `/api/status_extras` carries `setup` (`bad`, `warn`, the titles of the red points),
from the control loop's last check (no Home Assistant call, cached like the other figures); with a
red point the Übersicht shows a card *Einrichtung · n offen* with a link to the check.

## Hydraulic balancing (dashboard page "Heizkreise")
FloorTwin controls the **mean** of your room sensors. The page *Heizkreise* helps to bring the
single rooms to the same level by setting the flow meters on the distributors. It only
**recommends**; you set the valves yourself.

**Needed:** a return temperature sensor per circuit, a supply sensor per distributor, a temperature
sensor per room, the circuit lengths and the current flows. The thermal power
(`thermal_power_entity`), the DHW and fireplace entities and the room target from the options are
used as well. (0.87.0: with the option `balance_room_source: room_model` the room temperatures can
come from the room models' corrected daily means instead of the nights – see "Room models".
0.87.2: the head of the page says which source is in effect – nights, daily means, daily means
selected but too few whole days yet, or selected and used from the next evaluation; switching on
*Räume* asks for that evaluation. With daily means the room table shows them next to the night
values. The source changes only the flow recommendation, whatever the room control mode.)

**Setup** (expander at the bottom of the page; saved in `balance.json`, not in the add-on options):
- *Räume*: sensor, role and area. Roles: **regeln** (balanced to the target), **niedrige
  Priorität** (only "a bit warmer if flow is left", e.g. a dressing room next to the garage),
  **ignorieren** (flow stays, e.g. a bedroom warmed by its occupants), **passiv** (no circuit of its
  own, only watched, e.g. a hall heated by the feed lines).
- *Heizkreise*: room, distributor, return sensor, length, current flow, **voll offen** (tick the
  circuits whose valve is fully open – they are never raised), min/max flow.
- *Verteiler*: supply sensor. *Pumpe*: current and max speed in %, optionally the measured flow
  gain of the fully open circuits at max speed. *Nacht*: window (default 00:00–06:00). For the
  first save: since when the current flows are set (earlier nights are evaluated at once).
- *CSV*: the whole setup can be loaded from one file (*Einrichtung aus CSV laden* → *CSV
  übernehmen*, check the tables, then *Einrichtung speichern*) and downloaded in the same format
  (*Einrichtung als CSV herunterladen*). Separator `;` (or `,`), decimal comma allowed, empty cells
  a spreadsheet adds are ignored; sections that are missing leave their table as it is; a file
  without sections is read as a plain circuit list:

  ```
  [Räume]
  Raum;Fühler;Rolle;Fläche m²;Ziel-Offset K;Gewicht
  WZ;sensor.rt_wz;regeln;33,8;0;1
  Flur EG;sensor.rt_flur_eg;passiv;14,3;0;1
  [Verteiler]
  Verteiler;Vorlauffühler
  EG;sensor.hv_vl_eg
  [Heizkreise]
  Kreis;Raum;Verteiler;Rücklauffühler;Länge m;Durchfluss l/min;voll offen;min l/min;max l/min
  wohnen_1;WZ;EG;sensor.hv_rl_wohnen_1;82;0,6;;0,3;3
  [Einstellungen]
  Pumpe jetzt %;90
  Pumpe max. %;100
  Pumpenzuwachs;
  Nacht von;00:00
  Nacht bis;06:00
  Gilt seit;2026-11-27
  ```

  Roles may also be written in English (`regulate`, `low_priority`, `ignore`, `passive`), "voll
  offen" as `ja`/`x`/`1`; *Ziel-Offset K* = how much warmer (+) or cooler (−) than the target the
  room should be, *Gewicht* = how much the room counts (1 normal, 0.1 hardly).

**Each morning** (15 min after the night window, or at once with *Jetzt auswerten*; since 0.61.1 a
run earlier that morning no longer prevents it, and a night whose history is not there yet is tried
again hourly; since 0.133.1 in the background, so the control does not wait for it, and a reading
entered on the page meanwhile is kept). The night window may begin the evening before, e.g. 22:00 to
06:00 (0.133.1; before, such a window never gave a valid night). At least one room needs the role
*regeln*, and the names of circuits and distributors must differ:
- Per circuit the heat = flow × (supply − return); the sum is compared with the heat pump's thermal
  power (*Energiebilanz*, about 100 % = flows and sensors fit).
- Per room the value of the **last hour** of the window and the **course** (*fällt / steigt /
  waagrecht*) of the last two hours, relative to the other rooms. A room that still cools down
  (e.g. a study after the PC was switched off at midnight) counts less. Nights with DHW for more
  than 40 % of the window, a fireplace in the night or the 3 h before, or missing return/supply
  data are not used.
- Two deviations per room: to the target and to the **mean of the rooms**. Only the latter is
  balanced – when all rooms are too warm, that is the controller's job, not the valves'.

**Recommendation** after 3 valid nights: a table *Kreis – jetzt – neu*, rounded to 0.05 l/min, a
**half step** towards the computed optimum, with the expected room temperatures, the supply change
and the order of work (throttle first, then open, then read all meters). The model behind it: per
circuit the water side (flow) and the floor side (measured from the return) in series, a coupling
between the rooms, and the controller keeping the mean. The heating circuit pump of a NIBE VVM 500
runs on the flat part of its curve: throttling other circuits does **not** give the fully open
ones more flow, so the colder rooms get warmer through a slightly higher supply. A higher pump speed
is only suggested as the last resort.

**Ziel des Abgleichs (0.49.0):** when the coldest rooms are already fully open, an exact balance can
only throttle all the other circuits (owner's data: 12.75 → 10.1 l/min, supply +0.9 K). Choose:
- **möglichst offen** (default): throttling a circuit below today's flow costs; only clearly warm
  rooms get less, cold circuits that are not fully open get more, a remaining spread is accepted
  (owner's data: three circuits −0.05 l/min, supply +0.16 K, spread 0.68 → 0.51 K at the full step);
- **ausgewogen**: in between (spread 0.33 K, supply +0.44 K);
- **genau angleichen**: the exact balance. Since 0.51.0 in two steps: first the smallest possible
  spread, then, at that spread, the flows that throttle least. Why: FloorTwin holds the mean of the
  regulated rooms with the supply, so only the *ratios* of the flows decide which room is warmer;
  "every circuit 20 % less and a warmer supply" and "today's flows" give almost the same spread.
  Before 0.51.0 the level was left to chance and ended throttled (owner's data 2026-12-08: 16
  circuits less, 12.75 → 10.1 l/min, supply +1.2 K). Now the same spread (0.03 K) is reached with
  K1/K2 opened and the others about where they are (16.9 l/min, supply −0.4 K). Only when the
  coldest rooms are fully open must the others be throttled – then the supply rises.
There is no cap on the total flow (throttling gives the others nothing); a room of *niedrige
Priorität* is never opened beyond today's flow; except for *genau angleichen* the circuits of one
room keep their shares (no circuit of a room throttled for another). The caption under the
recommendation says how many circuits get less and more and what the full step would give.

Since 0.95.3 the recommendation names the bottleneck (`bottleneck`): the coldest regulated room
whose circuits are all fully open. With *genau angleichen* and more than half of the circuits
throttled the Heizkreise page says so in one sentence (owner's data 2026-12-20: K2 fully open, 15
circuits less, 15.0 → 13.6 l/min, supply +0.45 K at the full step; *ausgewogen* 5 circuits, +0.11 K;
*möglichst offen* 1 circuit, +0.04 K).

**Coupling of the circuits (0.50.0):** opening a circuit raises the total flow, the pressure at the
distributors falls a little and the other circuits – mostly those on the other distributor – get
less water (and throttling gives them more). Until learned, the model assumes independent circuits
(constant pressure, true on the flat part of the pump curve). When you take over a new state, tick
*verstellt* for the valves you turned (prefilled from the recommendation) and *Alle Kreise nach dem
Einstellen neu abgelesen* after reading every meter again. From the untouched circuits FloorTwin
learns per distributor how many % flow they lose per % more total (states with a total change ≥ 2 %
and ≥ 0.5 l/min untouched on that distributor; pulled towards 0 with few data). With it the model
works with the flows at the end, and the recommendation shows *am Ende erwartet* – the reading when
all valves are set – also for circuits marked *nicht verstellen*. The caption under the table shows
the learned values; the samples are in the export (`pressure_samples.csv`).

**Before and after (`balance_compare`, 0.128.0, under trial, off):** two more cards on the page.
- *Vorschlag: Testverstellung*: at most 4 rooms, each moved by 0.15 to 0.30 K against the mean in the direction that also helps; rooms
  far from the mean with little scatter and few circuits come first. Fully open circuits are never raised and at least 3 circuits stay
  untouched. "Noch nicht verstellen" stays until 5 nights with the controller that heats now are there. The button copies the values
  into the reading form; nothing is saved by it. The card disappears while the last change still gathers nights and once
  a change was clear enough to rate the model.
- *Vorher und nachher*: every valve state against the last one that had nights (at most its last 28). Per room: deviation before,
  expected change (kept from the moment of the reading) and measured change ± standard error at the same outdoor temperature. Per valve:
  the flow that fits the return temperature, compared with the untouched circuits. Below 5 nights on a side it only collects.
- Every night record now says who heated (`run.mode`: `storage`, `C`, `mixed`), read from the cycle log, so nights older than about 14 days
  have no entry. Nights are compared per controller; if that is not possible, the page says so and gives no verdict.
- "Von der erwarteten Wirkung kamen … % an" and the coupling of the rooms are information; the recommendation still uses 3 W/m²K.
- The export has `compare.json`, `compare_rooms.csv`, `compare_circuits.csv` and the columns `run_*` in `nights.csv`.

**Lock nights (0.49.0):** in *Nächte (sperren)* tick *sperren* (and optionally a note, e.g. "15
Personen im WZ") for nights that do not fit the normal case and press *Sperren übernehmen*. Locked
nights stay in the list and in the export but do not count for the means and the recommendation; a
re-evaluation keeps the lock. When fewer than 3 valid nights are left, the recommendation is
withdrawn until new nights come.

**Export (0.49.0):** *Export für externe Analyse* → *Heizkreis-Daten exportieren (ZIP)*: the whole
`balance.json`, the setup (rooms, circuits, distributors), the revisions, every night (also the
locked ones with their note) per room and per circuit – the values the analysis averages –, the
summary, the recommendation and a README with all columns. *Mit Rohdaten aus Home Assistant laden*
adds `raw/<night>.csv`: the 5-min history of every sensor for each evaluated night, as the analysis
reads it (a few seconds per night).

**Heizverteiler-Import (0.52.0):** older nights can come from CSV files, for example a Home
Assistant history export or an InfluxDB export of the room, return and supply sensors. In
*Heizverteiler-Import (CSV)*:
1. Upload one or more files (`entity_id,state,last_changed`, InfluxDB CSV, wide tables; also .gz / .zip).
   Files in the data-import folder `addon_configs/<slug>/floortwin/import/files` (copied with
   Samba) are listed too (since 0.53.1, marked *Datenimport-Ordner*). Untick the files that are not
   needed; only ticked files are read. Files of that folder are never deleted from here.
2. Press *Dateien einlesen*. Every series is listed with its period, number of points and min / max.
3. Tick *verwenden* and pick the *Sensor* for each series: a room, the return of a circuit or the
   supply of a distributor. A series whose name matches a sensor is pre-assigned. Several series
   for one sensor are joined.
4. Press *Übernehmen und Nächte auswerten*. With the next control cycle the nights of the imported
   period appear under *Nächte* (column *Quelle* = Import, up to 60 per run, the rest with the
   following cycles) and count like any other night.

The import is used only inside the time it covers. Outdoor temperature, fireplace, DHW and thermal
power still come from Home Assistant or from the data import (Einstellungen → *Alte Messwerte importieren*).

**Ausgangsstand gilt seit:** a night needs a known valve state. Set the day from which the valves
were as in the first state (*Ausgangsstand*). Imported nights before that day are listed as
„vor dem Ausgangsstand – Ventilstand unbekannt“ and do not count. Moving the day earlier evaluates
them with the next cycle. *Import zurücknehmen* switches the import off; the files stay.

**After setting the valves** enter the readings in *Neue Ablesung übernehmen* (prefilled with the
recommendation) and press *Übernommen – neuer Stand*. The next 12 h are settling time (36 h before 0.53.3); then the
page observes again. When the spread is ≤ 0.15 K the page shows *Abgeglichen* and keeps watching.

## Introduction, step by step
1. **Install and start in shadow** (`mode: shadow`, the default). FloorTwin only computes and
   writes `sensor.floortwin_*`, so it can run **next to the legacy add-on**. To keep the
   legacy add-on's measurements, upload its `two_node_data/grid.csv.gz` (in its folder under
   `addon_configs`) in **Einstellungen → Alte Messwerte importieren**. Until 0.100.0 FloorTwin copied
   them itself; since 0.101.0 it has no access to the folders of other add-ons.
2. **Options:** entity options have the same names as in the legacy add-on and can be copied.
   - Leave `flow_rate_entity` empty: FloorTwin then uses the heating-circuit flow
     `two_node_flow_lpm`, not the heat-pump flow.
   - Leave `two_node_params_source: auto`. The next nightly fit takes the uploaded data over.
   - **Legacy learner:** once the FloorTwin dashboard shows a successful nightly fit ("accepted" or
     "s0 nachgeführt"), switch off the legacy fit with `two_node_fit_enabled: false` in the legacy
     add-on. FloorTwin then learns alone from the Home Assistant history. Its own rows win over
     uploaded ones.
3. **Watch for 1–2 weeks:** the log evaluation on the dashboard page **Modell & Fit** shows the prediction accuracy and how
   the FloorTwin outlet differs from the legacy outlet, and ends with an assessment.
4. **Active during the day:** stop the legacy add-on, then set `mode: active` and
   `active_hours: "08:00-20:00"`. Outside this window FloorTwin sends the model's heating curve
   without controller C, so the outlet is never left at the last daytime value.
5. **Around the clock:** clear `active_hours`.

FloorTwin never sends while the legacy add-on is still writing `sensor.ml_heating_state` (lock
against running together, `legacy_lock_minutes`).

## Price and PV offsets = the storage comfort band
Since 0.13.0 the three offsets **never shift the room target directly**. They only define the
comfort band in which the storage planner may move the room:

| Option | Band |
|---|---|
| `price_expensive_offset_k` | "Absenken bis Ziel − K (teurer Strom)": lower limit, target − this value (enter it positive) |
| `price_cheap_offset_k` | "Vorheizen bis Ziel + K (günstiger Strom)": pre-heating with grid power up to target + this value |
| `pv_offset_k` | "Vorheizen bis Ziel + K (PV-Überschuss)": pre-heating with PV surplus up to target + this value; only PV-funded heat may use it |

**Planning reserve (0.37.0):** `storage_comfort_reserve_k` (default 0.05 K) keeps the planned room
this much above the lower edge, so a disturbance the plan cannot foresee (airing, a longer hot
water charge) does not take the room below the band at once. It applies to the planning only and
is never larger than `price_expensive_offset_k`; 0 plans right to the edge as before.
Using the reserve is not a violation of the band (0.109.1): `status` is `band_violated` only when the planned room
leaves the band itself by more than 0.01 K · h in total. `below_band_k` says how far the plan goes below the lower edge at
most, `band_violation_kh` how much in total (upper limits included), `reserve_used_kh` how much of the reserve it uses.
Until 0.109.0 the use of the reserve was reported as a violation too. Each cycle row holds the limits in force
(`storage.band`).

**Uncertainty reserve (0.91.0):** `storage_reserve_k_per_k` (expert, default 0 = off) raises the
reserve inside a stretch of hours above the mean price: reserve = `storage_comfort_reserve_k` +
this value × σ × the hours passed in the stretch, at most `price_expensive_offset_k`. σ is the
spread of the outdoor forecast error FloorTwin measures (`outdoor_bias.json`, `var_k2`). The plan
then enters a long dear stretch with a fuller screed instead of catching up in dear hours after a
forecast that was too warm (4.12.2026: 1–3 K too warm, 12 h below the target, catching up at
0.83–1.03 €/kWh). It costs heat in cheap hours, so it is off by default; 0.02 is a starting value.
`band.reserve_max_k` and `band.forecast_sigma_k` show what it did.

**Comfort start (0.83.0, `comfort_start_enabled`, default on, storage active only):** the plan may
plan the room right at the lower edge, but the NIBE needs its degree minutes to reach the start
value first (owner's night 15./16.12.: GM +54 → −200 took about an hour) and a model error of
0.05–0.1 K then takes the room below the band. Every cycle, `comfortguard` simulates the room
without heat from the observer state. The edge is target − max(`price_expensive_offset_k`, 0.1 K).
The start delay is the minutes to the start at the maximum setpoint + 10 min, limited to 30–90 min;
it is 60 min without the start-estimate sensor. The comfort start begins when the compressor is
off, there is no hot water or defrost, and the room is below the edge or would fall below it within
the start delay. Then:
- the plan's first hour is held on (`start_hold`, at least the minimum heat, gentle start);
- the drive sets the supply to `clamp_max_abs` until the compressor runs (step *Notstart*).

It ends when the compressor runs (the plan's minimum run keeps it going), when the room is 0.1 K
above the edge again with no fall predicted, or after 180 min. In shadow mode the row only notes
`would_start`. Log: `comfort_start` in each cycle row.

**Earlier comfort start** (`comfort_start_after_fall`, 0.113.0, off, needs `comfort_start_enabled`). In addition to the rules
above the comfort start begins when this expected lowest room is below the edge: measured room (mean of the last two readings)
− its fall per hour over the last 60 min × the start delay − the after-fall.
- The fall counts at most 0.15 K/h; below 0.02 K/h the room holds and nothing is triggered.
- After-fall: room at the start − lowest room in the 3 h after it, from the last 40 starts out of a falling room, without fire,
  airing or hot water. The value covers three of four starts, limited to 0.05–0.20 K; 0.10 K until 8 starts are known.
- Not during a fire, an airing, hot water or a defrost; there the rules above apply alone.
- It ends like the other, but on recovery only above the edge + 0.1 K + the after-fall. The reason in the log is `after_fall`.
- Learning, the log (`comfort_start.after_fall` while the compressor is off) and the table run while it is off, too. The table
  leaves out cases in which the compressor started within 10 min anyway.

**No withdrawal of a start under way (0.83.0):** a start the plan announced (heat in hour 0 with
the compressor off) stays held while the room is below the edge, or once the degree minutes have
gone half the way from their value at the announcement to the start value (owner's night: withdrawn
at GM −105 of +54 → −200; the setpoint fell and the start came 50 min later). After 120 min the
hold is released. `storage.start_hold` in the row names the reason (`comfort_start`, `below_band`,
`gm_halfway`).

**Tiny price band = controller C without PV (0.45.1):** when both price offsets are at most
0.05 K, prices are not meant to move the room. The planner then makes the heat of every hour
without PV surplus and without a fixed hot-water charge follow controller C's heat (each kWh off
costs 0.05 € in the plan). Before, the plan could still ride on C's own overshoot above the target
and shift a little heat to cheaper hours (e.g. 4.25 instead of 4.00 kW at night with ±0.01 K).
PV charging up to `pv_offset_k` is unchanged. The status line says when this applies; a small
remaining gap between the plan (hour mean) and C (value now) is normal.

**Graduated deviation cost (0.58.0, `storage_deviation_cost_eur_per_kwh`, default 0.02 €):** the plan
is linear in the heat, so with a wider price band it went to its corners – full power in cheap hours,
off in expensive ones. Now each kWh the plan differs from controller C's heat in an hour without PV
surplus costs this value up to 0.5 kW, three times it from 0.5 to 1.5 kW and 7.5 times above.
Small shifts stay cheap, full power or off becomes expensive. On the owner's 11 saved plans
(02.–09.12.) at ±0.3 K: full-power hours 1.4 → 0.55 and off hours 1.6 → 0.6 per 48 h, the
deviation from C 23.6 → 12.3 kWh, the expected saving 1.13 → 0.94 € (at ±0.01 K: 0.43 €). With
±0.2–0.3 K the plan is about as calm as with ±0.01 K and saves about twice as much. PV hours are
not affected. The Speicher page's simulation has the field "Abweichungskosten" to try it; 0 = off.

**Plan vs reality (0.23.0):** the storage page has a section "Plan gegen Wirklichkeit" for the last
1–14 days: room predicted vs measured after 1/3/6 h (mean error and bias), heat of the next hour
planned vs delivered, time in the band, and per day the real compressor starts, mean and longest
run, the planned starts and the heating cost measured (heating electricity × the hour's price) vs
the plan's cost. *Nachspielen* replays the period on the model with the recorded prices, PV and
outdoor temperatures: the storage plan with the current settings against controller C without
storage (cost per day, starts, mean run, time in band). The replay knows the future of the recorded
data and assumes the planned heat arrives. Since 0.82.0 both runs are priced on the measured
net-COP curve of each hour, as the plan is (before, every kWh at a flat COP of 4.6, so full-power
hours looked too cheap). Since 0.92.0 each run also reports comfort (`planeval.comfort`):
`room_mean_dev_k`, `room_min_dev_k`, `room_max_dev_k`, `hours_below` / `hours_above` and
`below_share`. 0.92.2: the storage run counts below target − its `expensive_k` and above target +
max(`cheap_k`, `pv_k`), with `COMFORT_TOL_K` 0.02 K (`band_lower_k` / `band_upper_k`); the run
without storage counts against the target itself (0.92.0: a fixed 0.1 K for both). *Vorheizen/Absenken vergleichen* (0.92.0)
replays the tune range with today's `price_cheap_offset_k` / `price_expensive_offset_k`,
pre-heating only (lowering 0), lowering only (pre-heating 0) and a compromise (pre-heating + 0.1 K,
lowering 0.1 K); `pv_offset_k` stays. It recommends the cheapest variant with `below_share` ≤ 2 %
(else the one with the fewest such hours); *Übernehmen* writes both offsets.
*Automatisch abstimmen* replays the period once without the store and
with `storage_cost_tolerance_pct` 0, 2, 5 and 10 %, shows cost per day, starts per day, mean run,
the largest first hour of a run, the room minimum and the saving against controller C, and
recommends the largest step that still saves at least one start per 0.50 € a day; *Übernehmen*
writes it (and `storage_objective: goals`). Since 0.82.1 it has its own range: 7 or 14 days (the
default) or the whole log (`31`; two files of 20 MB, about 2–4 weeks), independent of the chips of
*Plan gegen Wirklichkeit*. The result names what the period covered (days, outdoor min / mean /
max, PV surplus, mean daily price spread) and warns below 7 days; the progress shows the
remaining time. When no step saves a start, the recommendation is 0 % and says so: in the owner's
first tune (3 days) every step kept one start a day, from a daily pause in the expensive evening
hours that saved about 0.35 €/day against controller C – more than the steps allow. Each step is
compared with the best step so far, so a step that saves nothing does not hide a later one. On the
owner's 14 days (01.–15.12., outdoor −6 … 6 °C, PV surplus 40 kWh, price spread 27 ct a day):
0 % 7.47 €/day, 0.71 starts a day, mean run 30 h; 2 % 7.49 €, 0.71, 31 h; 5 % 7.51 €, 0.50, 45 h;
10 % 7.55 €, 0.50, 45 h; controller C 8.44 €, 0.50, 43 h. Recommended: 5 % (as calm as C, 0.93 €/day
cheaper). One step took about 5.5 min for 14 days here, controller C 45 s.

**COP vs outdoor temperature:** every plan hour uses the COP of the learned COP line at the
forecast outdoor temperature of that hour, so warmer hours are cheaper and the plan shifts heat
into them when the price allows; the storage page shows "Außentemperatur und COP" per hour.

**COP vs supply (0.22.0):** FloorTwin learns how much the COP drops per kelvin of supply. Every
running heating interval books heat (net, with defrost), electricity, outdoor and the measured
supply into bins of 2 K outdoor × 1 K supply; an energy-weighted fit COP = a + b·outdoor +
c·supply gives the loss per K. Once at least 4 bins spread over at least 3 K of supply, the
storage plan uses the learned loss for each hour (attribute `cop_loss_per_k`,
`cop_loss_source: learned`) instead of the fixed `storage_cop_per_k`, which stays the fallback.
The fit is shown on the storage page ("COP-Kennfeld") and as the attribute `cop_supply` of
`sensor.floortwin_wp_load_forecast`. **From the history (0.25.0):** on the first start the map is
filled from the Home Assistant history of the last `two_node_fit_window_days` (thermal and
electrical power, outdoor, supply, DHW; 10-min intervals booked like the online learning, only
heating: heat > 0 and outdoor < 18 °C); the button *Aus dem Verlauf neu lernen* rebuilds it at any
time (it replaces the map, nothing is counted twice). This needs `power_consumption_entity`.
With the plan executed, the load forecast uses the plan's own
electricity for the planned hours (`electricity_source: storage_plan`), so EOS Connect sees the
extra electricity of charging with a higher supply.

**Starts and run time (0.20.0):** every hour the plan heats either not at all or with at least
`hp_min_heat_kw` (the smallest stage really delivers that much). Each compressor start costs
`storage_start_cost_eur` (default 0.15 €) in the plan, and a run it starts lasts at least
`storage_min_run_hours` (default 3 h); continuing a running heat pump costs no start (also during a defrost, when the measured heat is negative). The plan
therefore prefers long runs at a low stage and long pauses, the screed buffers the difference.
The storage page shows the planned starts and the longest run.

**Plan stability (0.30.0):** the plan is re-solved every cycle, but it no longer jumps for cents:
- it starts from the observer's filtered room temperature, not from the raw sensor;
- every kWh the new plan deviates from the previous one costs `storage_plan_change_eur_per_kwh`
  (default 0.03 €, max. 0.2; full in the next 3 h, fading to 0 at 12 h, so far hours still follow
  new forecasts). A new schedule must be clearly cheaper to replace the old one;
- a compressor run that started less than `storage_min_run_hours` ago keeps running for the rest of
  it (the run start is the first cycle that saw the compressor running). A start that was announced
  but has not happened yet (degree minutes still building up) may still be withdrawn.

The storage page shows the plan change of the current cycle, the median over 24 h and the
withdrawn starts. Closed-loop tests on the owner's data (5-min cycles, noisy room, PV and gain
forecasts): 0.02–0.03 € cut the plan change in the next 6 h by 60–75 % at the same or lower cost;
0.05 € and more is calmer still but costs more (0.12 € skipped useful heat). If the on/off plan cannot be
solved within a few seconds, the plan of before (without on/off) is used (`solver: lp_fallback`).
While heat is wanted, the heat pump drive does not steer the degree minutes to the stop any more
(setpoint at least supply − 0.5 K, at the supply close to GM 0), also without the storage plan.

**No short pauses (`storage_min_pause_hours`, 0.110.0, default 3 since 0.127.0, 0 = off):** a pause that begins
in the plan lasts at least this many hours. After "no heat" the degree minutes need about 40 minutes to reach the stop
and up to an hour back to the start, so a planned hour without heat is hardly one. The rule covers a pause beginning now while
the compressor runs; a compressor that already stands may start at any time, hot water may interrupt a pause, and the last
hours of the horizon may hold the beginning of one.

**Start delay, run-on and decided pauses (`hp_delay_in_plan`, 0.131.0, under trial, default off):** the plan's hours began and ended
at once. In reality a start needs the time of the degree minutes (`hp_start_max_delay_min` at most, less while a start is under way)
plus the compressor's warm-up, and after "no heat" the compressor runs on at its smallest heat until the degree minutes reach the
stop: (stop − now) ÷ (supply − setpoint), corrected by the ratio of the measured stops. Warm-up (degree minutes at the start value
until the first frequency) and run-on are learned from `hp_compressor_frequency_entity` and `hp_start_estimate_entity`, medians of
the newest 15, 10 and 45 min before three samples. In the plan the start delay takes its share of the first hours, like hot water
does, but the start stays a start. The run-on adds its heat and electricity to the first hour of every pause, now or later. A pause that
was decided lasts `storage_min_pause_hours` unless ending it is worth 0.10 €; the band's edge always is, and a comfort start or a
hot-water charge ends it at once. Log: `hp_delay`, `storage.runon_kw` (per hour), `start_delay_h`, `pause_ended_early`. The replay of
`cascade_autotune` counts the warm-up with the option on; the forecast of controller C always does, it is display only.

**The next defrost (`storage_defrost_due`, 0.110.0, default on since 0.127.0):** the plan counts defrosts as an average, every
planned kWh times the net factor of the defrost profile. The screed of the observer follows the measured heat: between
two defrosts it is fuller than that average path. FloorTwin books the difference, (1 − net factor) × delivered heat, at
most 1.5 typical cycle losses and 2.5 kWh. The defrost pays it back, its end and a standing compressor clear it. Switched
on, the plan and its baseline start from the screed minus this heat / Cs. It is booked and logged (`defrost_due.kwh`,
`at_start_kwh` during a defrost) also while switched off. Export of 23/24 December 2026, defrosts while heating:

| Defrost | expected | taken from the floor |
|---|---|---|
| 23 Dec 16:50 | 0.50 kWh | 0.49 kWh |
| 23 Dec 20:32 | 1.10 kWh | 2.17 kWh |
| 23 Dec 23:55 | 1.33 kWh | 0.70 kWh |
| 24 Dec 01:19 | 1.14 kWh | 0.81 kWh |
| 24 Dec 04:15 | 1.05 kWh | 1.02 kWh |
| 24 Dec 09:47 | 1.28 kWh | 1.27 kWh |

At 09:31 that day the plan wanted a pause of one hour. Recomputed with the 1.23 kWh still due it runs through.

**Goals instead of weights (0.82.0, `storage_objective: goals`, the default):** the plan no longer
adds artificial € weights. It solves three short MILPs in a row:
1. the cheapest plan C* – electricity only, on the measured net-COP curve per power and outdoor
   temperature (full power costs more per kWh than medium power: on the owner's log at < 0 °C a
   COP of 3.96 below 2.5 kW, 4.13 at 2.5–3.5 kW, 3.82 at 4.5 kW and more);
2. the fewest starts (compressor starts + hot-water starts) whose cost stays within
   C* + `storage_cost_tolerance_pct` (default 3 %, 0–20), and never above controller C without the
   store;
3. the most run hours with that cost and at most those starts.

Hot water keeps the start of the first step (0.140.1): price and PV decide about it, the extra cost for calm is for the heating only.

Smoothing, plan change and deviation cost stay only as tiny internal tie-breaks (0.002 €/kW,
0.003 €/kWh) against numerical zig-zag; the start cost is 0. The result carries `objective`,
`cost_optimum_eur`, `tolerance_pct` and `stages` (3 = all solved; a stage that does not finish
within 4 s keeps the one before). `storage_objective: weights` brings back the weights of before
0.82.0 (`storage_comfort_weight`, `storage_smoothing_eur_per_kw`, `storage_start_cost_eur`,
`storage_plan_change_eur_per_kwh`, `storage_deviation_cost_eur_per_kwh`); with `goals` only the
comfort weight is still used.

**Soft start (0.82.0, every objective):** a run's first hour delivers at most the minimum heat
+ 0.2 kW, then the heat rises by at most `storage_ramp_kw_per_h` (default 0.8 kW, 0 = off) per hour;
hours touched by hot water are exempt. For hour 0 of a running heat pump the ramp starts from the
heat delivered now. A big demand therefore starts earlier and lower instead of jumping from 0 to
full power. If the soft start makes the plan infeasible, it is dropped for that plan
(`soft_start_relaxed`). The execution keeps it too: the heat sent in a cycle is capped at the
minimum + 0.2 kW after a start and then rises by the ramp per cycle (`soft_start`,
`soft_start_from_kw`, `soft_start_kw` in the cycle log); the frequency limit and the
degree-minute drive get the capped heat.

Replay of 01.–15.12. on the owner's data (re-planned every hour, perfect foresight, costs on the
measured curve): weights of 0.81.0 7.46 €/day, 8 starts, mean run 38 h, first hour up to 4.1 kW;
goals at 0 % 7.27 €/day, 13 starts, 23 h; at 3 % 7.39 €/day, 6 starts, 52 h, first hour ≤ 1.9 kW,
rises ≤ 0.8 kW/h; at 8 % 7.45 €/day, 5 starts, 64 h. The soft start itself costs about 0.01 €/day.

`storage_comfort_weight` (default 0.05 €/(K·h), max. 0.5) and `storage_smoothing_eur_per_kw`
(default 0.03 €/kW since 0.54.0, before 0.002; max. 0.2) fine-tune the plan: a higher comfort weight keeps the room closer
to the target (less saving); a higher smoothing gives calmer plans with fewer compressor starts but
skips small price advantages.

They are coupled to `storage_mode`:
- `off`: the offsets and the electricity prices have no effect (no prices are fetched);
  controller C holds the target.
- `shadow`: the plan uses them (and the Tibber prices with `electricity_price_enabled`) and
  shows what it would do; controller C holds the target.
- `active`: the plan uses them and controls the outlet.

`electricity_price_enabled` switches the Tibber prices for the plan; without it the plan only
shifts heat into PV hours. `price_window_hours` sets the window of the price sensors.
The options of the old flat offsets (`pv_offset_start_share`, `price_lookahead_hours`,
`pv_lookahead_hours`, `price_min_spread_eur_kwh`) were removed in 0.14.0; saved values are ignored.

## Heat pump drive (degree minutes)
The NIBE does not deliver heat in proportion to the requested supply. It counts degree minutes
(GM += actual supply − requested supply, per minute, capped at +100): the compressor starts at
`gm_start` (e.g. −200), runs faster the deeper the GM go (standard, medium, maximum frequency) and
stops at GM > 0. A requested supply only 1 K above the standing water therefore starts the heat
pump only after hours (owner, 2026-12-01: 12:11 → 16:15).

**Where the limits come from (0.125.0):** each value is read from the attributes of `hp_start_estimate_entity` first, then from the
option: `gm_start` → `hp_gm_start` (0 = unknown), `gm_stop` → `hp_gm_stop` (default 0), `gm_aux_start_difference` →
`hp_gm_aux_start_difference` (default 150). A stop at or below the start counts as 0. An unknown start is never guessed for the
running control; only the replay and the forecast of controller C then assume −200.

**Forecast while controller C heats (0.125.0):** once per cycle FloorTwin runs controller C with the emulated heat pump over the
next 24 h (log field `c_forecast`: heat, room, screed, supply, starts per hour). *Übersicht*, the chart and the hours on *Plan &
Speicher* and the 8-h room prediction use it; the storage plan is the comparison line. With no forecast younger than one hour the
charts show the storage plan's comparison case (controller C without degree minutes). Comfort is judged cycle by cycle by the band of
whoever was in charge: ±0.2 K for controller C, the plan's band otherwise.

FloorTwin adapts the outlet of controller C (or of the storage plan) to this (0.16.0):
- **Heat wanted, compressor off:** the start is planned within `hp_start_max_delay_min`
  (default 45 min; demands below `hp_min_heat_kw` may wait in proportion, e.g. 0.75 kW → 90 min,
  and then run a block). With `hp_start_estimate_entity` (e.g.
  `sensor.wp_minuten_bis_start_heizen` with `gm_now`, `gm_start`, `supply_actual_c`) the outlet
  is actual supply + (GM now − GM start) / minutes left; without it, actual supply + 1 K + 1 K per
  kWh not yet delivered. With the storage plan active the start is due at the latest at the first
  planned hour with at least `hp_min_heat_kw` (0.19.2), so the heat pump runs when the plan needs
  real heat – not only after the delay the small heat of the current hour would allow. The upward
  step limit does not apply to this start push (`start_push` in the safety chain);
  `clamp_max_abs` does.
- **Compressor running:** the delivered heat (interval mean) is compared with the wanted heat; the
  difference is integrated into an outlet correction (`hp_heat_feedback_k_per_kwh`, K per kWh),
  plus a proportional part of 0.7 K per kW of difference (0.26.1) so a stage that delivers far too
  much or too little is corrected at once. While heat is wanted the setpoint stays above a run
  floor so the compressor does not stop: at the supply once the GM are within 60 of the stop,
  otherwise supply − 0.5 K – or more when the GM are deep (supply − (−GM − 30)/60, at most 6 K), so
  a high stage after a defrost or DHW comes down within minutes instead of hours (owner,
  2026-12-02: GM −349 = stage 3, 6.5 kW for a wanted 4 kW). The floor never raises the stored
  correction (0.26.1; before, it left +3 K behind and the setpoint rose to 32 °C when the planned
  heat rose again). On the storage page the diamond marks the setpoint sent now next to the
  plan's expected supply. While the compressor delivers more than 0.3 kW above the wanted heat,
  a lower setpoint is sent without the downward step limit (0.26.3, `stage_down` in the safety
  chain) – it only brings the stage down, the run floor keeps it from stopping.
  Too little heat raises the requested supply (deeper GM, higher stage), too much lowers it. The
  heat pump is not steered towards GM 0 – it gets the energy the house needs.
- **No heat wanted:** while the compressor runs, screed − `off_margin_k` so it stops soon; once it
  stands, actual supply − `hp_off_below_supply_k` (0.5 K), so the GM rise slowly and the next
  start is near. The step limit does not slow these two moves (`gm_direct` in the safety chain):
  a lower setpoint while stopping and a higher one up to the supply while standing only steer the
  degree minutes the wanted way.
- **Degree minutes without the step limit (`hp_gm_no_step_limit`, 0.110.0, default on since 0.127.0):** with the frequency limit
  the setpoint steers the degree minutes to a target. A target below the present value needs a setpoint above the supply,
  but the upward step limit (`max_step_up_k`) could keep it below: on 24 December 2026 at 06:35 27.1 instead of 32.9 °C
  at 29.1 °C supply, and the GM rose from −204 to −179. Switched on, the limit does not apply in this case
  (`gm_direct`); at most 6 K above the supply and `clamp_max_abs` stay. It also covers a defrost that begins while "no
  heat" is sent: when the plan wants heat again before the defrost ends, the supply the plan expects is sent
  (`blocking_setpoint: defrost_resume`) instead of holding screed − `off_margin_k`.
- **Calm control per heating window (`hp_freq_limit_window`, 0.115.0, under trial, off):** the limit is chosen for the mean
  heat of the window between two defrosts: planned net heat + (missing heat so far + loss of the next defrost) / remaining time,
  divided by the learned heat factor. It is held while the expected miss at the window's end stays below
  `hp_freq_limit_window_budget_kwh` (0.129.0, under trial with it, default 0.5, 0.1 to 1.0; edited on its card); trim, icing and the 30-min hold do not act. Remaining time: learned length minus elapsed, 30 to 180 min; above 7 °C a rolling hour.
  The rest (at most 1 kWh) goes to the next window once. Learned per finished window (300 kept, half-life 45 days, weighted
  by the distance in outdoor temperature, humidity and frequency): length, heat against the profile, defrost time and heat.
  The supply setpoint is kept while the degree minutes stay +20/−15 around the target (±10 in the shallow modes). Before a
  hot-water charge the power rises only to the planned level of the following hours. Needs
  `hp_compressor_frequency_entity` and `thermal_power_entity`; without them the usual limit runs.
  0.119.0: the remaining time is the heat pump's countdown (`hp_time_to_defrost_entity`) while it runs; before that at least
  its usual start value, at most 45 min. Minutes more than 10 Hz above a limit in force for 10 min (`loose_min`) count in the
  account only; a window with 10 or more of them teaches no length. The plan's soft start begins with the net heat in force.
  `loosefix.py` corrects the old values once (`loose_fixed` in the state): comparisons and windows, from the 10-minute cycle log;
  logged plans and the heat accounts stay as they were.
  0.121.0: a restart of the add-on during a defrost leaves its loss unknown; neither it nor a defrost with less than 5 booked
  minutes teaches a loss. When the plan wants no heat, the window stays open until the compressor really stops; that time is not booked.
  0.133.1: with more than 15 minutes unseen (the add-on was stopped, or the clock was changed by more) a window counts with its booked
  minutes only, not as a full one.
  0.126.0: windows ended by a pause or hot water, and those that began with old ice, count for the length as "at least this
  long" (survival median). The loss of the next defrost counts with the share of similar windows that ended with a defrost
  (`defrost_share`), in full once the countdown runs. While controller C asks for the heat, the account only levels out the defrost:
  its demand comes from the measured room and screed every cycle, so earlier surplus is in it already.
  Chart "Wärme je Heizfenster" (0.118.0: first card of the expert page, always shown): every window of at least 10 measured
  minutes, also those ended by hot water or a pause, and the running one with a dashed outline.
  0.122.0: `parts` of a window lists `[frequency, minutes]`; a new limit starts a new part (at most 12), its frequency is the
  measured mean without the first 5 minutes after the change. For the chart only: account, learning and control use the whole
  window, because the defrost at its end belongs to all of it. Older windows have only their mean (`Ø`).
- **Defrost as a ± energy balance:** the defrost signal opens an event. FloorTwin books the
  signed heat into the floor (positive before and after, negative while the heat pump takes heat
  from the floor) against the heat wanted when the defrost began. The event closes as soon as the
  recovery has repaid the defrost (balance ≥ 0), at the latest `defrost_recovery_grace_minutes`
  (30 min) after the signal. A remaining deficit is only reported (`hp.defrost_today.rest_kwh`):
  the observer already sees the heat taken from the screed and controller C asks for more on its
  own, so it is not booked into the outlet a second time. A new
  defrost before the balance is closed continues it. While the event is open the running feedback
  does not change during the signal and the first 10 minutes after it (0.26.2; before, it stayed
  frozen for the whole balance, up to `defrost_recovery_grace_minutes`, while the recovery ran in
  stage 3) (so defrost and recovery do not shift it one-sidedly), and the expected heat
  pump power takes no samples. Attribute `hp.defrost` (open event) and `hp.defrost_today`
  (count, kWh taken / returned, deficit) of `sensor.floortwin_controller`, log line
  `Defrost balance: …`.
- **Compressor maximum (0.37.1):** the storage plan never plans more heat per hour than the learned
  compressor maximum (before, the limit was raised to controller C's demand when the house was
  below the band), and the drive cuts a wanted heat above the compressor's largest continuous heat
  now to that value. While the GM stand at the heat pump's floor (gm_start −
  `hp_gm_aux_start_difference`, the highest stage) the running correction is not raised – more heat
  is not possible (owner, 2026-12-04: the drive wanted 8.6 kW gross for 6.6 kW deliverable, the
  correction wound up to +3.7 K and the setpoint stood at the 35 °C clamp). 0.37.2: at the GM floor
  the setpoint is at most the actual supply + 2 K (the highest stage stays, and the heat pump
  reacts quickly when less heat is wanted); a correction above that unwinds at once. The defrost
  balance books against the lower of the demand at its start and the demand now, so it closes.
- **Hot water and degree minutes (0.37.0):** the heat pump keeps counting GM against the requested
  supply while it makes hot water. If the GM are still ≥ 0 when the charge ends, the heat pump
  stops and starts heating only after a new GM count (owner, 2026-12-04: about 40 min, two
  starts); with negative GM it goes straight on heating. So, when heat is planned right after the
  charge (storage plan: from the hour the charge is expected to end up to 30 min later; controller
  C: its demand before the charge), FloorTwin steers the GM during the whole charge – also while
  the compressor preheats – to just below `gm_start` (gm_start − 20, e.g. −220), but at least 50 GM
  above the heat pump's lower limit gm_start − `hp_gm_aux_start_difference` (default 150: NIBE
  start difference additional heat, −200 − 150 = −350). Setpoint = actual supply + (GM − target) / 15
  min, at most ±10 K, without the step limit; held during a defrost inside the charge. Without
  `hp_start_estimate_entity` the supply is held (GM-neutral) as before; with no heat wanted after
  the charge the GM rise above 0 and the heat pump stops (as before). Phase `gm_steer` in the
  log row `blocking_setpoint` (GM, target, floor, supply, push) and a line in the Warmwasser block.
- The 1/2/4-h predictions assume no heat until the predicted start.
- **Prediction along the planned heat (0.59.0):** while FloorTwin sends and a storage plan exists,
  the 1-h prediction still uses today's outlet, but after that the room follows the hourly heat
  the plan expects (controller C's heat; an executed storage plan counts half of its difference
  to C, as the heat pump followed it 58–78 % in the owner's logs). Before, the outlet of now was
  assumed for 8 h. Owner's logs 01.–09.12. (plan executed): MAE 2 h 0.075 K unchanged, 4 h 0.114 → 0.108 K,
  8 h 0.210 → 0.119 K, bias at 8 h +0.074 → −0.003 K. In shadow mode (FloorTwin does not send)
  the prediction keeps the constant outlet. Log field `pred_path`.
- Where to see it: attribute `hp` of `sensor.floortwin_controller` (phase, wanted/delivered kW,
  GM, minutes to start, correction) and the log line `Heat pump: …`.

## Compressor power profile (dashboard page "Wärmepumpe", 0.24.0)
With `hp_compressor_frequency_entity` (compressor frequency in Hz, e.g.
`sensor.nibe_eb101_ep14_actual_cpr_frequency_outdoor_unit`) FloorTwin learns which heat the
compressor delivers at which frequency and source temperature – independent of how the heat pump
decides (degree minutes, hysteresis, modulating) and of its source. For a ground source heat pump
set `hp_source_temperature_entity` (brine in); otherwise the outdoor temperature is used.
- **Learning from the history**, like the nightly fit: as soon as the sensor is configured the
  add-on reads the Home Assistant history of the last `two_node_fit_window_days` (as far as the
  recorder keeps it) in the background, then every night only what is new. The button
  *Jetzt aus dem Verlauf lernen* does the same on demand.
- **Only steady heating minutes** count – minutes in which the compressor holds the frequency it
  chose for the house, not a start-up or defrost programme: running for at least 20 min (a NIBE
  starts at about 40 Hz for ~5 min and then ramps), frequency within 2 Hz over 10 min (0.44.0,
  before 5 min: the return ΔT and so the measured heat lag a frequency change), thermal
  power > 0.3 kW, no DHW, and not from 10 min before a defrost (ramp up to ~60 Hz) to 20 min after
  it (~7 min at 40 Hz, then the ramp back). Changing these rules relearns the profile from the
  history by itself.
- Bins of 5 Hz × 2 K; fit `heat = a + b·f + c·T + d·f·T` (the temperature terms once the data
  span 4 K). Calibrated with at least 3 bins over at least 15 Hz. Old data fade with the half-life
  `profile_half_life_days` (default 0 = never, since 0.41.0).
- **Kind of compressor** from the histogram of steady frequencies: fixed speed (on/off), stepped
  (≤ 4 frequencies hold ≥ 70 % of the time; the stage frequencies per temperature are shown – on a
  NIBE they rise when it gets colder) or modulating.
- **Smallest and usual largest continuous heat** per temperature bin (10th / 90th percentile of
  the steady frequency; rare high stages show only under *Stufen Hz*). The column *Planer max.
  brutto kW* is the heat at the highest frequency ever held at that temperature; *Planer max.
  netto kW* is what of it arrives on average over the defrost cycles (defrost profile) – the limit
  the storage plan uses (see below). The page shows the smallest continuous heat at the current outdoor
  temperature next to `hp_min_heat_kw` and can write it (*übernehmen*). Nothing is changed
  automatically yet.
- **Used by the storage plan (0.26.0, `storage_heat_limits_from_profile`, default on):** once
  the profile is calibrated, every plan hour gets its own smallest continuous heat (the lowest
  steady frequency at that temperature, interpolated between the temperature bins) and largest
  heat (the highest frequency ever held, at that temperature) at the forecast outdoor temperature
  – instead of `hp_min_heat_kw` and the fixed maximum. The storage page draws both as dotted
  lines (with the defrost profile: "größte Leistung netto (Planer)", the limit the plan uses, and
  a light "brutto" line, the compressor's maximum before defrost losses – below about +5 °C the
  net value is often only 60–70 % of it); the start deadline of the heat pump drive uses the same per-hour minimum.
  Controller C without a plan uses the profile's smallest heat at the current outdoor
  temperature for its start delay as well (0.26.3); `hp_min_heat_kw` is only the fallback. Ground source: the
  current brine temperature for all hours (there is no brine forecast).
- Owner's NIBE (15 h of overlap, 2026-12-01, about 0 °C): stages at 25 / 48 / 74 Hz with
  2.2 / 4.3 / 6.5 kW, heat ≈ 0.19 + 0.085·f kW (±0.04 kW).
- File: `two_node_data/hp_profile.json`.

## Compressor frequency limit (0.44.0, `hp_freq_limit_enabled`)
A NIBE accepts a maximum compressor frequency (1-Hz steps, lowest 25 Hz). Through the degree
minutes alone it reaches a stage only slowly: on 2026-12-06 the plan wanted 6.3 kW gross for PV
surplus, the NIBE stayed at 33–40 Hz (≈ 2.8 kW) until the GM had fallen to −324 (79 Hz) about an
hour later, and the delivered-heat feedback wound the setpoint up to 38 °C meanwhile (+6 K, the
maximum). With the frequency limit FloorTwin publishes the cap for the wanted heat instead:
- **Output:** `hp_freq_limit_entity` (default `sensor.floortwin_compressor_max_hz`), whole Hz.
  Your automation passes it to the heat pump's max. frequency setting, e.g. a trigger on the
  sensor and `number.set_value` on the NIBE entity. Attributes: `status` (`limiting`, `shadow`,
  `released`, `held`, `switched_off`), `mode`, `wanted_kw` (gross), `predicted_kw`, `would_hz`,
  `floor_hz` / `floor_kw`, `offset_kw`, `source` (bins / fit).
- **Direct control (0.45.0, optional):** with `hp_freq_limit_control_entity` (a `number.*` or
  `input_number.*` entity, e.g. the NIBE's max. compressor frequency) FloorTwin sets it itself via
  `set_value` – no automation needed. Only in active mode without legacy lock (in shadow the
  attribute `control_skipped` says what it would write), only when the entity differs from the
  target (so the setting is not rewritten every cycle; the 2-Hz / 30-min hold limits changes),
  clamped to the entity's `min` / `max` / `step`. During hot water and without demand it gets the
  max. value; when the limit is switched off it gets the max. value once and is then left alone
  (a manual setting stays). Attributes: `control_entity`, `control_state`, `control_written` /
  `control_skipped`.
- **Release when FloorTwin controls nothing (0.133.1):** heating off or cooling, `mode` back from active to
  shadow, or for 30 minutes no calculation (room, outdoor or operating mode away, or cycles that end with an
  error): the limit goes to its max. value once and is then left alone. Before, the last limit stayed in the
  heat pump for as long as that lasted, and the next hot-water charge ran at the smallest frequency. While the
  add-on itself is stopped only your automation can do it, see the add-on documentation.
- **On/off:** the option, plus optionally `hp_freq_limit_switch_entity` (an `input_boolean`) to
  switch it live. Off, no heat wanted, hot water, shadow mode or the legacy add-on active →
  `hp_freq_limit_max_hz` (120 = no limit). During a defrost the last cap is held.
- **Which Hz:** the steady bin means of the compressor profile within ±3 K of the outdoor
  (source) temperature, shifted to it with the fit's temperature slope, made monotone and
  inverted; the linear fit when no bin is near; below the lowest bin (25 Hz in frost) the fit's
  slope extends the curve. A new value is published only when it differs by ≥ 2 Hz from the one
  held, or after 30 min.
- **Cap mode** (more heat than the smallest stage gives): the heat pump drive switches off the
  delivered-heat feedback and steers the degree minutes to `hp_freq_limit_gm_target` (default
  −325: on the owner's NIBE stage 3 begins below gm_start − 3/4 · 150 = −312 and holds on the way
  up until −275; never closer than 20 GM to the aux start gm_start − `hp_gm_aux_start_difference`): up to
  6 K above the supply while the GM are above it (the target in about 20 min), at the supply
  within ±10 GM, 0.5 K below it when deeper. The heat pump wants a high stage, the cap sets the power.
  When the compressor stays at least 3 Hz below the published cap while the heat is short
  (e.g. ramping up after a hot water charge), the GM are pulled faster: the target is at least
  5 GM past gm_start − 3/4 · `hp_gm_aux_start_difference` (highest stage; still never closer than
  20 GM to the aux start), the setpoint goes (GM − target)/8 K, at least 1.5 K, above the supply,
  and there is no ±10 GM hold band until the target is reached.
- **Smallest-stage mode** (below `hp_freq_limit_low_zone_above_c`): the lowest reachable
  frequency is the 25-Hz cap or the smallest frequency learned at this °C (in frost the NIBE's own
  smallest stage is 28–37 Hz). When the wanted heat is not above the heat there, the cap is 25 Hz
  and the GM are kept just past `gm_start` (−20 GM), so the heat pump stays in its first stage;
  less heat runs in blocks (storage plan start / minimum-run logic). While the limit is on, the
  storage plan's smallest continuous heat is the heat at that frequency (`heat_limits_source` …
  `+freqlimit`).
- **20–25 Hz range (0.48.0, low mode):** from the outdoor temperature
  `hp_freq_limit_low_zone_above_c` (default +1 °C; it ends 0.5 K below) the lower bound is the
  heat pump's own minimum frequency `hp_freq_limit_low_min_hz` (default 20 Hz). Between it and the
  lowest cap (25 Hz) **no cap can act – the heat pump sets the frequency itself**: when less heat
  is wanted than at 25 Hz (entered 0.2 kW below that heat), FloorTwin publishes 25 Hz and steers
  the degree minutes of the running compressor to gm_start − `hp_freq_limit_low_gm_tolerance`
  (default 20; at least 20 GM above the aux start), so the heat pump runs between 20 and 25 Hz.
  This concerns only 20–25 Hz: as soon as more heat is wanted than at 25 Hz, the mode goes back to
  the cap (deep GM, cap sets the power). The minute loop also leaves the range when the heat pump
  already runs at 25 Hz and the measured heat stays more than 0.2 kW short: it writes a cap above
  25 Hz and the next cycles stay in cap mode for 30 min. 0.111.1: in this range nothing is learned.
  The set minimum always holds, for the mode and for the plan's smallest heat; steps learned there
  earlier are ignored and removed. When the degree minutes are deeper than the range's shallow target, the setpoint goes up to
3 K below the supply (the target in about 20 min; at 0.5 K the GM rose only 0.8 GM/min, 70 GM took
1.5 h); the cap modes keep the slow 0.5 K rise. Attributes: `mode` `low`,
  `low_zone`, `low_min_hz`, `low_cap_kw` (heat at 25 Hz).
- **Learning:** an offset [kW] per 2-K temperature bin. Only settled operation counts: not within
  20 min of a compressor start, not during hot water or a defrost balance, frequency within ±1 Hz
  for 15 min (the return ΔT lags a frequency change), then the heat averaged over 30 min – one
  0.1-K step of the flow/return sensors is about 0.09 kW at 12.7 l/min, so single cycles would only
  learn the sensor steps. Deviations below 0.15 kW change nothing; larger ones move the offset by a
  fifth. The nightly profile learning adds the capped minutes to the bins as usual.
- **All missing heat goes on (`hp_freq_limit_window_carry_all`, 0.143.0, under trial, off):** with the calm control per heating window, missing
  heat (planned minus delivered) goes to the next window whole until it was delivered, instead of once and at most 1 kWh; 10 kWh are only a
  guard against a failed sensor. A rest at the start of hot water waits up to 3 h. The correction per window is limited only by 1.6 kW above
  the planned heat, with the storage plan and with controller C. Too much heat is carried as before; a planned pause ends the account.
- **Adaptive window length (`hp_freq_limit_window_adapt`, 0.144.0, under trial, off):** expected length = learned length × `trend` × `start`. `trend`:
  mean log(real / learned) of the windows between two defrosts in the last 12 h (half-life 4 h, prior weight 2, at most e^±0.5). `start`: the same
  for windows that began after hot water or a pause, each on its own (half-life 45 days, prior weight 1, never longer than learned). A window that hot water or a pause ended
  counts only if it lasted longer than learned. With the countdown running the remaining time goes down to 15 instead of 30 min, and the raise may
  reach 2.3 instead of 1.6 kW above the planned heat. Above 7 °C nothing changes. Both modes alike.
- **Correction per frequency (`hp_freq_limit_correction_by_hz`, 0.118.0, under trial, off):** every comparison goes to a cell
  of 2 K × 5 Hz that keeps the measured ice-free heat (mean of about the last 10). The correction at a frequency and
  temperature is the mean deviation of the cells around it, weighted by comparisons and distance (1 K, 3 Hz), pulled to 0 where
  nothing was learned. When the profile is relearned, the deviations are computed again from the measured heat; the correction
  per 2 K keeps its old value. The cells learn while the option is off, too, and start from the kept comparisons (200).
- **Error left (0.118.0):** measured − expected heat before the comparison is learned, averaged over about 30 comparisons per
  2 K and per frequency range (below 25, 25–44, from 45 Hz), for both corrections.
- **Minute loop (0.47.0):** between the 10-min cycles FloorTwin reads the compressor frequency,
  the thermal power (`thermal_power_entity`) and the evaporator once a minute. The 10-min cycle
  was too slow: on the night of 2026-12-08 (a defrost every ~50 min, the cap changing almost every
  cycle) it learned once. Phases: off, start programme (20 min), defrost (heat < 0 or blocking),
  after the defrost until the frequency is back at the cap for 2 min, settled (frequency within
  ±1 Hz for 5 min). When settled:
  - **smallest frequency live:** at least 2.5 Hz above a cap of at most 40 Hz → that frequency is
    the floor at this °C at once (whole Hz), once that cap has held for 10 min (0.55.1: right
    after the trim lowered the cap the heat pump still ran the old frequency – false floors of
    32–36 Hz); following a cap below it lowers it. 0.87.3: no floor within 20 min of a defrost
    (the NIBE passes the cap while ramping up, then runs its post-defrost programme), and no floor
    more than 6 Hz above the floor of a colder learned step within 5 K (the smallest frequency
    does not rise towards warmer temperatures); such a stored step is ignored and removed (log
    `floor_rejected`). General rule: the lowest frequency it ran settled at a low cap is kept per
    1-°C step for 6 h (`at_cap`); a frequency at least 2.5 Hz above that value at the same °C ±1
    is a gap in the limit, whatever the cause, and never a floor. In smallest-stage
    mode the cap stays at the lowest value, so the floor is read every minute;
  - **heat trim:** at the cap, the gap between the wanted and the measured heat (4-min mean,
    deadband 0.2 kW) moves a trim [kW, ±2.5]; the cap for wanted + trim is written – at most 4 Hz
    per step, one step per 4 min, only while FloorTwin sends. The trim is dropped after a defrost
    and on a new start; the next cycle keeps it (`trim_kw`);
  - **learning:** one sample per 5 settled minutes for the icing slope and the correction per 2-K
    bin (a replay of the owner's 2-day CSV: 132 samples, slope 3.3 %/K, floors −6 °C 32 Hz,
    −3 °C 29 Hz).
- **Icing (0.46.0, needs `hp_evaporator_temperature_entity`):** the more ice on the evaporator,
  the colder it gets against outside and the less heat every frequency gives – on the owner's data
  3.2 % less heat per K of gap (outdoor − evaporator) above its mean, at every frequency (at 78 Hz
  6.6 → 5.6 kW, at 29 Hz 2.7 → 1.8 kW within one defrost cycle). FloorTwin learns the mean gap per
  2-K bin and the slope (pulled to the 3.2 % start value) from settled cycles. The profile is the
  mean over all icing states, so the storage plan keeps using it (the mean over a defrost cycle);
  live, the cap rises with the icing to keep the wanted heat – at most 2 Hz per cycle – and is
  lower right after a defrost (clean evaporator). Attributes: `gap_k`, `gap_ref_k`, `ice_factor`,
  `ice_extra_hz`.
- **Smallest frequency per °C (0.46.0):** in frost the heat pump does not go down to a 25-Hz cap
  (export 2026-12-07: 25 Hz cap → 28–29 Hz at −3 °C, 26 Hz cap → 33 Hz at −6 °C). When it runs
  settled at least 2.5 Hz above a cap of at most 40 Hz, that frequency is learned for that 1-°C
  step (whole Hz, then 1 Hz per further observation); running at a cap below the learned value
  lowers it. The smallest-stage mode and the plan's smallest continuous heat use it. 0.111.1: only
  below `hp_freq_limit_low_zone_above_c`; from there up `hp_freq_limit_low_min_hz` holds. 0.87.3: a
  step more than 6 Hz above a colder step within 5 K is implausible and skipped (a defrost's
  ramp-up had taught 48 Hz at 0 °C next to 25 Hz at −2 °C, and the plan paused the night).
- **Learned line (`hp_freq_limit_floor_line`, 0.133.0, under trial, off):** the smallest frequency over the outdoor temperature comes from
  the time per frequency in the compressor profile, per 2 K the median of the lowest frequencies held (at least 60 min), never rising towards the warm side, straight
  between the steps and held for 3 K beyond the last. The 20–25 Hz range begins where the line falls below `hp_freq_limit_min_hz`.
  Where there is no line, `hp_freq_limit_low_zone_above_c`, `hp_freq_limit_low_min_hz` and the minima per 1 °C count as before. The plan's
  smallest heat, the smallest-stage mode and the forecast use it; the published limit does not go below `hp_freq_limit_min_hz`.
- **Learning gates since 0.46.0:** the open defrost balance no longer blocks the learning (at
  −3…−6 °C it was open in nearly every cycle, so nothing was ever learned); only the defrost and
  20 min after it (the NIBE runs ~15 min at its maximum, ignoring the cap). A cycle counts as
  settled when the frequency is within 2.5 Hz of the previous cycle's; 10 min settling, 20 min
  average. Frequencies are whole Hz.
- **Charts (0.46.0):** page Wärmepumpe, "Verdichtergrenze: Lernfortschritt": cap vs real
  frequency, wanted / predicted / measured heat and the evaporator gap (0.48.0: 24 h by default,
  or a chosen date / range), the icing
  relation (heat vs gap above the mean with the learned slope), profile vs measurement for every
  comparison, per 2-K bin the error left after the correction (0.118.0; green within 0.15 kW)
  with the learned correction, and the smallest frequency per °C.
- **Learning state (0.45.1):** the status line adds "Abgleich mit der Messung": the last
  comparison (time, measured vs profile heat at which Hz, deviation, "im Totband – nichts
  geändert" or "übernommen" with the new correction), and either how long the frequency has been
  steady and when the next comparison comes, or why the learning waits (start programme with the
  minutes left, hot water, defrost, after a defrost, compressor off, frequency changed) and the
  smallest frequencies learned. The sensor attribute
  `learn` holds the same values (`ref_hz`, `steady_min`, `avg_min`, `next_in_min`, `blocked`,
  `start_left_min`, `last`, since 0.53.2 `last_defrost`).
- **Status card in paragraphs (0.53.2):** the cap is shown as short paragraphs – *Verdichtergrenze*
  (Hz, wanted heat while running, the profile's heat at that Hz with the learned correction),
  *Vereisung* (evaporator gap, heat effect, and by how many Hz the cap was raised or lowered for it,
  with the cap without ice), *Minutenregler* (phase, heat trim), *Abgleich mit der Messung* and
  *Kleinste Frequenz gelernt*. The comparison always shows the heat as measured against the profile
  **with the icing of that moment**; when the ice deviates by 3 % or more it adds the ice share and
  the ice-free profile, and it says when it was taken before the last defrost. Example: 52 Hz just
  before a defrost, ice −23 %: measured 3,35 kW against 3,31 kW (ice-free 4,30 kW) – the same
  compressor gives about 4,4 kW at 53 Hz once the evaporator is free again.
- **Try it in shadow first:** with `mode: shadow` (or the switch off with the option on, which
  shows `switched_off`) compare `would_hz` with the actual compressor frequency before passing the
  number on.

**Limit, plan and measurement (0.82.2):** the card shows three different frequencies.
- The **limit** is computed for the heat of this cycle: the plan's net heat (after the soft start), divided by the defrost
  factor, corrected by the minute controller, through the profile and the icing correction.
- The **plan's** frequency (`storage.freq_hz`) is for the hour's mean heat at the forecast outdoor temperature,
  without the minute controller and icing. In a start hour or with icing it differs from the limit by a few Hz.
- The **measurement** is the compressor's real frequency, the one every page shows. The NIBE follows a lower
  limit only slowly. On the owner's log 01.–15.12. the frequency was more than 2 Hz above the limit in 153 of
  742 limited cycles: 96 episodes, median 10 min, longest 80 min, almost all right after a lowered limit, a
  start, hot water or a defrost.

`freqlimit.track` remembers the last of these events (`last_event`, `last_event_min`) and the minutes
above the limit (`above_min`). Within 30 min of an event the card calls the excess normal; after
30 min above the limit it asks to check the automation that passes the limit to the heat pump. The
overview's heat pump box names the limit next to the measured Hz.

## Time range of the charts (0.48.0, web dashboard since 0.64.0)
Every chart over past log data has a time range selector, always ending now:
- Verlauf and Wärmepumpe → Verdichtergrenze (the time charts and the profile-vs-measurement
  points): **6 h**, **24 h** (default), **3 T**, **7 T**; the choice is shared and kept in the browser;
- Speicher → expected savings and Plan gegen Wirklichkeit: **24 h**, **3 T** (default), **7 T**,
  **14 T**;
- Modell & Fit → log evaluation and the analysis export: **24 h**, **3 T**, **7 T** (default),
  **14 T**, **alles**.
Not included: the storage plan (the future) and the profile, COP and defrost maps (no time axis).

## Defrost profile (dashboard page "Wärmepumpe", 0.28.0)
An air source heat pump in frost weather delivers less than its compressor profile says: every
defrost takes heat back from the floor and stops heating for 10–25 minutes, and a high frequency
ices the evaporator faster. FloorTwin learns this from the Home Assistant history (first start:
the whole fit window in the background, then every night with the fit; button *Abtau-Profil aus
dem Verlauf lernen*):

- A **defrost cycle** runs from the end of one defrost to the end of the next, with the compressor
  running throughout and no hot water. Per cycle: heat and electricity (defrost included), mean
  frequency, outdoor temperature and humidity (the `humidity` attribute of the weather entity
  `openweathermap_temp_entity`), and the steady heat the compressor profile gives at those
  frequencies. Bins of 10 Hz × 2 K × humidity class (dry < 90 %, humid 90–96 %, wet ≥ 96 %; until 0.61 85 / 93 %,
  the old class bins were merged into "unknown" and are learned afresh), half-life
  `profile_half_life_days` (default 0 = never). A humidity-class bin with fewer than 12 cycles is
  topped up with the same bin of all classes to a weight of 12 (0.55.1): five wet cycles alone no
  longer set the net COP of the plan.
- **No steps between bins (0.62.0):** the value at a temperature is blended linearly between the
  centres of the two neighbouring 2-K bins, the humidity between the class centres 85 / 93 / 98 %.
  So the COP in the plan and on the chart "Außentemperatur und COP" changes smoothly with the
  forecast. Before, it jumped by about 0.5 at every bin edge (e.g. 2.0 °C). Between 6 and 7 °C
  the profile COP fades into the COP line used above 7 °C.
- **Stored defrosts (0.111.2):** every defrost and countdown start is stored, at most the newest 200 per class of
  10 Hz × 2 °C. Before, only the last 400 in all were kept. After the update the older ones are added once in the
  background from the history (import included). They feed the thresholds, the duration and the numbers on the card;
  the cycle bins, which the plan uses, always held every cycle and stay unchanged. The card shows the number of all
  defrosts and, once the limit applies, how many are stored.
- Per bin the page shows the runtime to the defrost, the defrost duration, net and steady heat,
  the **factor** net / steady and the **net COP**. On the owner's installation at −2 °C: factor
  about 0.8 at 20–30 Hz and 0.65–0.7 above 65 Hz (4.0–4.5 kW net instead of 6.4 kW).
- **Heating-phase COP (0.73.0):** each cycle is also split into its parts – the heating phase (from
  20 min after a defrost to the next one, with electricity measured: heat and electricity) and the
  defrost itself (heat taken back from the screed, electricity). The table gets a column
  **Heiz-COP** (heat ÷ electricity of the heating phase) next to the net COP of the whole cycle.
  "Warum?" uses it to explain the plan's COP (see Web dashboard). A store from before 0.73.0 keeps
  working and is learned afresh from the history once in the background after the update (needs
  `power_consumption_entity`). (0.74.0) That relearn starts at the beginning of the history: the
  start of an applied InfluxDB import, or the oldest defrost the old store knew – 0.73.0 read only
  the last `two_node_fit_window_days` and dropped the imported history, so a store from 0.73.0 is
  learned once more.
- **Storage plan (`storage_defrost_net_heat`, default on):** the per-hour smallest and largest
  heat of the compressor profile are multiplied with the factor at the smallest and the largest
  frequency, at the forecast outdoor temperature and humidity – the plan no longer counts on heat
  that the defrosts take back. The executed hour is turned back into the heat the compressor has to
  give while it runs (outlet and heat pump drive), e.g. 3.1 kW net → 3.9 kW while running.
  Above 7 °C or without data the factor is 1.
- **Defrost marginal cost (`storage_defrost_marginal_cost`, default on, 0.38.0):** for every
  frost hour the planner builds the net heat over whole defrost cycles at each frequency (steady
  heat × factor, 5-Hz steps from the smallest to the highest frequency) and from it how much more
  the compressor has to run for one more net kWh. Each piece of the hour's heat costs that much
  more electricity than the bottom of the range (factor 1 … at most 4; the supply-temperature
  loss stays as before). In wet weather around 0 °C the top of the range defrosts much more
  often (owner, 2026-12-04: 60 → 70 Hz +0.13 kW net for +0.16 kW electricity), so the plan uses it
  only when cheap hours or the comfort band pay for it. The largest net heat of the hour is the
  most heat that arrives at any frequency: it can lie below the highest frequency (−1 °C, wet:
  ~69 Hz 4.35 kW net, 77 Hz 3.87 kW); the heat pump drive then asks for the gross heat of that
  lower frequency. The storage page data report `defrost_marginal_source` and the highest factor
  per hour (`defrost_marginal_max_h`).
- **Optional sensors** `hp_evaporator_temperature_entity` (e.g. NIBE BT16) and
  `hp_time_to_defrost_entity`: the page shows below which evaporator temperature the countdown
  starts, its start values, early defrosts (countdown not yet expired) with their evaporator
  temperature and frequency, and the minutes to the next defrost. Nothing brand-specific is coded;
  a countdown value above 10000 counts as "not counting".
- Without a defrost sensor, defrosts are recognised by negative thermal power (≥ 2 min below
  −0.3 kW while the compressor runs). Ground source heat pumps (`hp_source_temperature_entity`)
  skip the profile.
- **Frequency curve changed?** The expander on the page forgets only the learned frequency
  distribution (stages, smallest/largest frequency per temperature) and learns it anew; the
  heat-per-frequency curve stays. Until there is enough new data, `hp_min_heat_kw` applies.

## Screed as storage (shadow / active)
`storage_mode`, also on top of the page *Einstellungen* as **Wer steuert die Heizung?** (0.124.0: *Speicherplan* = `active`,
*Regler C* = `shadow`, *Regler C ohne Speicherplan* = `off`):
- `off`: no plan; offsets and prices have no effect.
- `shadow`: the plan is computed and shown; controller C holds the plain target.
- `active`: **the outlet follows the plan** inside the band set by the offsets. The load
  forecast for EOS Connect contains the planned heat (`heat_source: storage_plan`) while the plan
  really controls (FloorTwin `mode: active`, inside `active_hours`, legacy add-on stopped). The heat
  pump only receives the outlet when `mode` is `active` as well; with `mode: shadow` you can
  watch the plan being executed without sending anything.

How the plan is executed: the planned heat of the current hour gives the outlet (screed + heat /
heat transfer); below 0.05 kW the outlet goes below the screed so the NIBE pauses. The plan is
re-computed every 10 minutes from the observer state, which corrects deviations. The safety chain
(clamps, steps, grace after DHW/defrost) and `active_hours` apply as before.

When there is no valid plan in a cycle:
- the solver finds no solution or the planner fails → controller C on the plain target;
- the target temperature or the operating mode is missing → no control ("Fühler fehlen") for
  `fallback_room_missing_min` minutes, then (0.133.1) the control goes on with the last value (row `inputs_held`);
  0 = never;
- the observer is not ready (first start, data gap > 2 h) → the model heating curve;
- the room temperature is missing (0.92.3): for `fallback_room_missing_min` minutes (default 30)
  nothing is sent ("Fühler fehlen"), then the model heating curve from target and outdoor
  temperature (`controller: room_missing`, row `room_fallback`), until the room is back; 0 = never;
- the room sensor stands still (0.134.0, `room_sensor_standstill`, under trial): the same at once, `room_fallback` with
  `still: true`, see [Room sensors that stand still](#room-sensors-that-stand-still-room_sensor_standstill-01340-under-trial-off);
- the outdoor temperature is missing: the weather forecast's value now with the learned correction (0.108.2; before, the
  value of +1 h, from which the correction was learned in turn), else (0.92.3) the last
  measured value (row `outdoor_held`), since 0.133.1 for as long as the room temperature is there, without it for up
  to 6 hours, else "Fühler fehlen". A forecast whose last hour is over does not count.
A plan whose room is outside the band (`band_violated`), missing prices (flat 0.30 €) or missing
prices for tomorrow do **not** make it invalid.

How to see whether the plan runs (`storage_mode: active`):
- `sensor.floortwin_status`: "OK – Speicherplan aktiv" (shadow: "Shadow – Speicherplan rechnet
  mit"); without a plan the text ends with "– Speicherplan ungültig, Regler C ohne Offsets". The
  attribute `storage_plan` is `executed` or `not executed: <reason>`, and `controller` is
  `storage`, `C`, `fallback`, `room_missing` (0.92.3) or `curve_outside_hours`;
- dashboard ("Warum?" on Übersicht): a warning "Speicherplan nicht ausgeführt (reason)", with what heats instead. "Heute geplant", the chart, the
  savings and the hot-water window follow the last plan only until the heating curve takes over, the heating is switched off or the plan is an hour old;
  then the pages say why there is no forecast (0.134.0);
- log: `Storage plan executed: …` every cycle, or the warning `Storage active but no valid plan
  this cycle (reason)`.

The planner: FloorTwin plans the heat for the next `storage_horizon_hours` hour by
hour. **24 h is recommended** (0.77.2): on the owner's log (1.–13.12., 292 h, real prices, PV and
outdoor known in advance) 48 h saved 0.08 € more in 12 days than 24 h (9.36 € against 9.28 €
against controller C) – the screed stores heat for hours, not days, and the end condition (stored
heat ≥ controller C's) already looks past the horizon; beyond ~35 h the prices are only forecasts.
48 h takes about five times the solve time; on a Home Assistant host that already needs several
seconds at 24 h the on/off plan may then run out of its 8-s limit and fall back to the plan without
on/off and minimum run. The statistics do not depend on the horizon (measured hours, controller-C
replay, the plan's first hour), and since 0.106.2 neither do the plan's costs and savings: they always
cover its first 24 h (a shorter plan: its hours). `savings_eur` = cost without storage − plan cost +
`stored_diff_eur`; the last is the heat the plan has stored more (+) or less (−) than controller C
after these hours (`stored_diff_kwh`: room and screed) at C's mean cost per kWh. It keeps charging for the
second day from looking like a loss, and the heat a hot-water charge takes from the floor from looking like
a saving. The heating-curve comparison has no such term. The goal is the lowest electricity cost within your comfort band, which reuses the target
offsets:
- **Lower limit:** target − `price_expensive_offset_k`, to coast through expensive hours.
- **Grid charging:** up to target + `price_cheap_offset_k`.
- **PV charging:** up to target + `pv_offset_k`. Only the PV-funded heat may use this higher band.

Inputs:
- the Tibber prices. With 15-min prices (0.39.0) each one-hour planning block, counted from now,
  gets the mean of the quarters it really covers (e.g. 10:20–11:20), not the clock hour at its
  middle; the price sensors and the hourly price list stay hourly. A block that runs past the
  published prices takes the mean of its known part while its middle is known;
- the PV forecast minus the household (0.95.0: its learned course over the day with
  `household_power_entity`, else `household_power_offset_kw`) and minus what the home battery still
  takes (`battery_soc_entity`, `battery_capacity_kwh`), see "Household and home battery (0.95.0)";
- the outdoor forecast, which gives the learned COP;
- `storage_cop_per_k`, the COP loss for the higher supply needed when charging;
- `storage_smoothing_eur_per_kw` (default 0.03 € since 0.54.0, before 0.002), a cost per kW change
  of the planned heat from hour to hour. Without it, price differences of about 1 ct between hours
  produce zig-zag plans (0 / 1.8 / 0 kW), i.e. extra compressor starts for a fraction of a cent.
  With 0.002–0.003 the plan still jumped between ~2 and ~4 kW net in frost (evening less, night
  more): 4 kW net needs 6–6.5 kW gross there (35–39 % goes into defrosting), i.e. 75–80 Hz at a
  net COP of about 2.5 instead of 3.1 at 40–50 Hz, for a planned saving of ~1 %. 0.03 keeps the heat
  steadier; an existing installation keeps its stored value, so set it in the configuration.
  0 switches it off;
- the two-node model.

**Electricity from the measured net COP (0.55.0):** in frost (up to 7 °C) and with a learned
defrost profile, the plan prices every kW of heat with the net COP of whole defrost cycles per
compressor frequency (`storage_cop_from_defrost_profile`, default on). For each frequency the
net heat is the steady heat × the net factor and the electricity is that heat / the net COP; the
cheapest way to make each kW (lower convex hull) gives the cost per kWh. Defrosts and the supply
of that power are inside the measurement, so the COP line, the defrost marginal factor and
`storage_cop_per_k` are not added on top in those hours; elsewhere the COP line stays. Example
(owner's NIBE, −1 °C): up to ~3.4 kW about 0.32 kWh electricity per kWh (COP ≈ 3.1), above that
≈ 0.6 kWh per extra kWh (COP ≈ 1.7) – the old line assumed COP 4.2. Checked against the
measurement: the expected heating cost of 07./08./09.12.2026 was 28–37 % too low with the COP
line and −7…+3 % with the net COP. The Speicher page names the source above the COP chart.

In an hour shared with hot water the floor heat has to fit into the rest of the hour, so it needs
more power. Since 0.96.2 each piece of the cost curve holds only the share of the hour that hot water
leaves (e.g. 60 % hot water: 1.8 kWh of heat are priced as 4.5 kW, not as 1.8 kW). This also counts
when the plan picks the hot-water start.

**Intermediate step (0.54.0):** the plan is computed again every cycle with hour 0 = the next
60 min, so a power jump shows up as a jump of the current hour's heat. When it differs from the
heat applied in the previous cycle by more than 0.8 kW, the middle is applied for that cycle; this
repeats while the gap is larger (4 → 3 → 2.5 → 2 kW over 20–30 min). Starts and stops stay
direct. The status card shows "Zwischenstufe" when it applies.

At the end of the horizon at least as much heat must be stored as without storage.

The planner runs in every heating-season cycle (also during DHW, defrost and grace) once the
observer is ready.

The plan is compared with heating without storage, i.e. controller C holding the target, using the
same prices and PV. Where to see it:
- `sensor.floortwin_storage_plan` (state: planned heat this hour; attributes: the plan per hour,
  costs, `savings_eur_per_day`; (0.72.0) `freq_hz`, the compressor frequency per plan hour);
- (0.72.0) the required compressor frequency per plan hour: the smallest whole Hz from the lowest
  allowed frequency up to `hp_freq_limit_max_hz` whose heat, from the learned compressor profile
  plus the frequency limit's learned correction, reaches the planned heat (gross: a plan net of
  defrosts is converted with the defrost profile). Empty in hours without heat. It needs
  `hp_compressor_frequency_entity` and a calibrated profile; icing is not foreseen (the frequency
  limit adds it minute by minute);
- (0.74.0) hours with a hot-water charge: the heat pump never heats the floor and the tank at the
  same time. The planner allows floor heat only in the rest of the hour
  (heat ≤ maximum × (1 − share of the hour taken by the charge)), so the planned heat of such an hour
  is a mean over the whole hour. The frequency is the one for the heat in the minutes without hot
  water (mean ÷ (1 − share)). While a charge planned for the current hour has not started, the
  storage plan drives that heat instead of the mean (capped at the hour's maximum; only when the
  charge takes at least 10 % of the hour; log `C.plan_mean_kw`, `C.plan_rate_kw`, `C.dhw_occ0`);
- (0.75.0) a third comparison, **nur Heizkurve**: what the heat pump would cost with no controller
  and no storage, strictly by the outdoor temperature. Heat per hour = the building's loss at the
  room target minus the model's base gain, U × (target − outdoor) − q0, never below 0 (no sun,
  fireplace or PV), plus `kv` × the expected open share of the return valves (0.132.1, `curve_valve_kwh`); electricity = that heat ÷ the measured hourly COP at that outdoor temperature
  (the COP map, defrost included); cost = electricity × the price of that hour, PV not used. Plan
  outputs `curve_heat_kwh`, `curve_el_kwh`, `curve_cost_eur`, `savings_vs_curve_eur` and per hour
  `curve_heat_kw`. Shown wherever the cost with and without storage appears: Übersicht card,
  "Warum?", the Plan table, the Speicher KPIs (also the simulation) and heat chart (dashed line),
  the expected savings over time, and Modell & Fit ① Speicherplan;
- (0.74.0) the planned fireplace heat is free: the plan and the comparison without storage heat that
  much less, so its saving is already in the plan's cost. It is shown as "Kamin spart x €" – the
  fireplace heat ÷ the hour's COP = the electricity the heat pump would need, × the hour's price
  (plan outputs `fire_heat_kwh`, `fire_el_kwh`, `fire_saving_eur`) – and not taken off the cost
  again;
- the dashboard page "Speicher": planned heat vs heat without storage, with the planned hot water
  charge (heat into the tank, purple, plan output `dhw_heat_kw`) and the expected fireplace heat
  (orange, stacked on the floor heat, `fire_kw` – the learned course of a burning fire) (0.36.0);
  a room chart with the
  band lines (room with and without storage); a chart "Estrich und erwarteter Vorlauf" with the
  screed and the expected supply (hourly mean, gaps = heat pump off), each with and without
  storage (`baseline_room_end_of_hour`, `baseline_screed_end_of_hour`, `supply_expected`,
  `baseline_supply_expected`). **Simulation:** change the three band values and the profile
  (Mehrkosten für Ruhe; under "Erweitert" the soft-start ramp and the minimum run), click *Simulieren* – the plan is
  recomputed from the inputs of the last cycle (`plan_inputs.json`) and shown against the current
  plan, as often as you like (table of runs). While you simulate the page is frozen; *Übernehmen*
  writes the values into the add-on configuration (Supervisor API) and FloorTwin uses them from the
  next cycle without a restart; *Zurücksetzen* (back to the configured values) or leaving the page ends the simulation;
- a log line `Storage plan (24h …)`;
- in the log evaluation.

Hours after the published Tibber prices (tomorrow's prices come at about 13:00) are filled
(0.31.0), in this order:
1. with the exchange price forecast of the **Energy Price Forecast EU** integration, if
   `price_forecast_entity` names its price sensor (e.g.
   `sensor.energy_price_forecast_eu_de_current_retail_price`). FloorTwin reads its `raw_today`,
   `raw_tomorrow` and `raw_forecast` attributes live (Home Assistant does not record them), takes
   the mean over each plan hour and converts it to the Tibber price with a line
   `Tibber = factor × forecast + offset` that it learns from the hours where both prices exist
   (last 7 days; at least 6 hours, factor 0.5–5, offset at most 0.50 €; otherwise only an offset);
2. otherwise with the Tibber price of the same time yesterday (the day's price profile);
3. otherwise with the mean of the known prices.

After 13:00 FloorTwin asks Tibber every 5 minutes until tomorrow's prices are there; then they
replace the estimate. `prices_known_hours` says how many hours came from Tibber, `price_source`
in the log says where each hour's price came from, and the storage page draws the estimated hours
dashed and names the learned line.

A slightly negative saving means the plan spends a little to stay closer to the target than the
baseline does (`storage_comfort_weight`). Details: `plans/SCREED_STORAGE.md`.


**Status text vs. Speicher chart (0.43.2):** the chart shows the plan's **net** heat (what
reaches the floor on average). In frost the compressor must give more while it runs, because
defrosts take heat back; the outlet sent is the screed now + this **gross** heat / loop
conductance, so it can be a few K above the chart's supply line, which is the net heat over the
hour's mean screed. The status text names both values, and the chart draws "Vorlauf gesendet
(brutto, mit Abtau-Zuschlag)" when they differ. Controller C's comparison value has no defrost
allowance.

## Hot water in the plan (0.33.0)
With `dhw_plan_enabled` FloorTwin plans the hot water charge itself and tells your own automation
when to start it. It needs `dhw_status_entity` (on while the heat pump makes hot water).

**Options:**
- `dhw_window_start` / `dhw_window_end` (e.g. 06:00 / 18:00, also over midnight as 22:00 / 06:00 since 0.133.1, the hours after
  midnight then belong to the evening before): the daily charge is **always**
  planned inside this window, however expensive the hours are – the price only decides *when*.
  After the window the next day's charge is planned.
- `dhw_target_c` (45 °C), `dhw_load_temp_entity` (NIBE: BT6), `dhw_top_temp_entity` (BT7),
  `dhw_volume_l` (start value, e.g. the data-sheet volume).
- `dhw_max_charges_per_day` (2) and `dhw_extra_charge_below_c` (43 °C): the first charge of a day
  is mandatory; another one is planned when the top sensor is below 43 °C or – from its learned
  cooling – will fall below it before the window ends (0.34.0).
- `dhw_go_entity` (`sensor.floortwin_dhw_go`), `dhw_go_format` (`on_off`, `true_false`, `1_0`),
  `dhw_go_minutes` (45).

**What FloorTwin computes:**
- heat = volume × 1.163 Wh/(l·K) × (target − load sensor);
- duration = heat ÷ the mean heat rate learned from earlier charges (defrosts and tapping during
  the charge included, per outdoor temperature) – a charge in the frost may take two hours;
- electricity = heat ÷ the DHW COP learned per outdoor temperature;
- the volume is learned from heat ÷ rise of the load sensor (from three charges on);
- a charge that ended while FloorTwin or Home Assistant was away for more than 30 min (0.95.1)
  counts for the day but teaches nothing: its end is unknown, and the history up to now may hold
  floor heating after it;
- the window keeps its clock time on the day of a daylight-saving change (0.95.1).

**Defrosts during a charge and the DHW COP (0.77.0):** when the heat pump defrosts during a hot
water charge it takes the heat from the floor, not from the tank. A charge therefore counts only
the positive heat (into the tank); the negative heat is heating (it is missing in the screed) and
goes to the statistics, the observer and the fit as heat taken from the floor; the whole
electricity, the defrosts' included, belongs to hot water. The DHW COP is a line over the outdoor
temperature (robust slope over pairs of charges, newest 120 charges of at least 0.5 kWh) whose
slope is at least 0.03 per K: a colder hour – typically the night – always costs more electricity
per kWh in the tank than a warmer one (until 0.76 the median of the charges within ±4 K made −5 °C
look cheaper than −2 °C on the owner's data). The plan also adds to each start the electricity to
heat back the floor's share: the mean floor heat of charges near that outdoor temperature ÷ the
heating COP of that hour. The hot-water calibration runs once after the update to split the charges
of the last 30 days.
Until three charges are learned: 5 kW, COP 2.9 + 0.1 × outdoor, `dhw_volume_l`. Heat and
electricity of a charge come from `thermal_power_entity` and `power_consumption_entity`.
Since 0.43.2 all charges of the history (and of the import) are kept, up to 2000 (before: the
newest 40). Each value is the median of the newest 60 charges at a similar outdoor temperature
(±4 K), so a change of the heat pump shows within weeks. The fireplace keeps up to 1000 fires
(before: 60).

**Compressor preheat (0.37.0):** with `hp_compressor_frequency_entity` FloorTwin sees that a charge
from standstill first preheats the compressor (hot water on, frequency 0) – the owner's NIBE needs
about 45 min in winter before it starts. The preheat time is learned per outdoor temperature:
median of the newest 60 valid charges from standstill within ±4 K. Since 0.44.0 a "preheat" under
10 min is a compressor started by hand for hot water and is not learned (the import of 2026-12-06
had 49 of 83 such charges, all winter ones among them, so the dashboard showed 2 min). With fewer
than 3 valid charges near the outdoor temperature the owner's value applies: 45 min at 0 °C and
below, linear to 15 min at 20 °C and above (the valid summer charges took 9–18 min). The heat
rate is learned only from the time the compressor really charges. In the plan every start has two variants: from a running heat pump (allowed only
where the floor runs right before) and from standstill (preheat + charge, the floor blocked for
both, and a compressor start). A running charge that still preheats lasts the rest of the preheat
plus the whole charge. Without the frequency entity the preheat stays inside the learned duration
as before.

**Window and charges outside it (0.34.0):**
- FloorTwin plans and starts charges (the mandatory one and extra ones) **only inside the
  window**. An extra charge is planned no earlier than the predicted crossing of the threshold and
  must end by the window end; if the top sensor will only fall below the threshold after the
  window, nothing is planned that day.
- Charges started by hand or by the heat pump are allowed **at any time** and always counted: a
  charge on a calendar day (also before the window, e.g. at 04:00) counts as that day's mandatory
  charge and towards `dhw_max_charges_per_day`.

**Learned tank cooling and calibration (0.34.0):**
- From the tank sensors FloorTwin learns how fast the load and the top sensor cool per hour of the
  day (losses and tapping, e.g. showers in the evening); hours with or within 1 h after a charge
  are left out. It uses it to predict when the top sensor falls below the threshold and how much
  heat a charge needs at each possible start (the later the start, the colder the tank).
- **One button for everything:** *Warmwasser kalibrieren* on the Warmwasser page learns the charges
  (duration, heat, electricity, COP, volume) and the cooling profiles anew from the last 30 days of
  the Home Assistant history. It runs in the background; the result is taken over in the next
  cycle. It runs once on its own when nothing is calibrated yet, and then every night at 03:40;
  between calibrations every new charge and every cycle keep learning.
- **One more charge today (0.61.0):** *Weitere Ladung heute planen* on the Warmwasser page
  asks for another charge after the mandatory one, e.g. when more hot water is needed in the
  evening and the top sensor is still above `dhw_extra_charge_below_c`. FloorTwin plans it like the
  mandatory charge – at the cheapest start (storage plan or price/PV), whatever it costs – but
  only **inside today's window**; `dhw_max_charges_per_day` and the top threshold do not apply.
  - The button is available inside the window, once the mandatory charge ran and nothing else is
    planned or running.
  - While requested, the page shows the planned start and *Anforderung zurücknehmen*.
  - A charge started by hand also fulfils it. A go the heat pump does not answer within
    `dhw_go_minutes` ends it as "kein Bedarf" when the top sensor is still warm; with a cold tank it stays requested (see *go output*).
  - Not started before the window ends: expired.
  - If the tank is full (needs less than 0.5 kWh) it waits until it has cooled.
  - As with every go: only in `mode: active` with the legacy add-on stopped.
  - The go output's attributes show `kind: manual` and `manual` (state of the day).

**When:**
- with the storage plan in control (`storage_mode: active`), the charge is part of the plan: the
  plan picks the start with the lowest total cost and moves the floor heat around it (the floor
  gets nothing during the charge; a run may continue across it). A charge that starts the heat pump
  from standstill costs a compressor start (`storage_start_cost_eur`), and the floor running on
  after the charge is no new start – so the plan prefers to put the charge next to a floor run.
  `storage_mode: shadow` shows it;
- otherwise FloorTwin picks the cheapest start in the window (price ÷ DHW COP, PV surplus at the
  feed-in tariff), and controller C raises its screed target in the 3 hours before the charge by
  the heat the floor misses (at most 1 K), so the room rides through it; afterwards C catches up
  as usual.

**Stable start (0.37.0):** the possible starts lie on full clock hours (plus the first possible
start; 0.39.0: on quarter hours in the next 4 h, at least 10 min after the first possible start,
priced with the 15-min prices of the quarters the charge really uses), so a planned start keeps its time from cycle to cycle instead of moving with the clock
("always in 3 h"). The start chosen before stays unless another one is at least 5 ct cheaper in
the whole plan. **0.55.2:** a start less than 30 min ahead is locked – the plan can no longer move
it. The hourly plan found a start split over two plan hours 5–7 ct cheaper than "now" in every
cycle, so the start moved with the clock (owner 2026-12-09: 06:45 → 15:23). The go is given only
when "start now" is chosen in two cycles in a row (or the planned time has arrived, within 5 min);
the last possible start in the window goes at once. The plan weighs
the comfort band when it picks the start, until the start is locked; after that the charge does not
wait for the room, even below the band. Waiting would hardly help: with the owner's data of
22.12.2026, starts 1–6 h later changed the violation by about 0.01 K·h, because the screed is slow.
A charge during a heating
run (compressor already running) starts without preheat and costs no compressor start; a charge
from standstill includes the learned preheat and a start (0.39.1: also when the plan does not
choose the start and the cheapest one is taken). The log shows the three
cheapest starts (`DHW starts …`, row `dhw_candidates`).

**The go output:**
- on at the planned start, at least `dhw_go_minutes`; a new plan never takes it back;
- if the hot water starts in that time, go stays on until it ends;
- otherwise go ends. With the top sensor at or above `dhw_extra_charge_below_c`, or a tank that needs less than 0.5 kWh, the charge
  counts as "not needed"; an extra charge may still follow;
- **0.131.0:** with a tank that needs heat the charge stays due, whatever the reason (an alarm, a lock). The next start is planned
  from 2 h after the end of the go, 1 h at the least when the window ends soon, and again after each failure. Any charge of at
  least 5 min ends this, also one started by hand; so does the end of the window. Attribute `retry` (`since`, `at`, `n`), event `retry`;
- only when FloorTwin controls (`mode: active`, legacy add-on stopped); in shadow it stays off
  (attribute `would_go` shows what it would do).
Attributes: status, kind, reason, planned start, duration, heat, electricity, window, charges
today, the learned values, `extra_from_h` (hours until the top sensor is below the threshold),
`from_standstill`, `calibrated_at`, `calibration_running`, `cooling_k_per_h`, `hold` (go held:
`confirm` / `comfort`), `preheating`, `compressor_hz`, `preheat_min`, `preheat_learned_from` and – for a transition – `total_wh`, `deadline_hours`, `ttl_minutes`
in the format of an EOS Connect DHW request.

**Blocking entities:** `dhw_boost_heater_entity` and `disinfection_status_entity` are only further
reasons to pause controller C. If they point at the same entity as `dhw_status_entity` (e.g. all
three `binary_sensor.warmwassermodus`) nothing goes wrong – a reason is listed once – but they add
nothing: point `dhw_boost_heater_entity` at the immersion heater's own entity, or leave it empty.

**Charges outside the plan** (by hand, or by the heat pump itself) are seen within 15 s: FloorTwin
re-plans at once, counts the charge, and publishes the load forecast with the running charge, so
EOS Connect gets it with its next planning. With the option on, the load forecast's DHW part is the
planned / running charge instead of the learned daily profile.

## Statistics (dashboard page "Statistik", 0.75.0)
Per day, month and year (local time): heat and electricity for heating and for hot water, the
performance factor (heat ÷ electricity: **TAZ** per day, **MAZ** per month, **JAZ** per year;
each for heating and for hot water), the costs and the savings. Heating and hot water are always
shown apart and never added up (0.75.1): no total heat, electricity, performance factor or cost.
- **Measured:** every hour from `thermal_power_entity` and `power_consumption_entity` (needed, plus
  `outdoor_temp_entity`). Minutes with `dhw_status_entity` on count as hot water, the rest as
  heating. A defrost's negative heat (taken back from the screed) counts against heating – since
  0.77.0 also a defrost during a hot-water charge (its electricity stays hot water); the store is
  read again once after the update. Heating
  electricity counts only while the compressor runs (`hp_power_min_on_w`); the rest is
  **standby**, shown on its own (0.75.2). The
  history is read in the background once (from the start of an applied InfluxDB import, else
  `two_node_fit_window_days`), then every hour; the button *Statistik neu berechnen* reads it all
  again (and drops hours the history no longer has). A rules change of an update re-reads the
  history too but keeps the hours it can no longer read (0.77.1).
- **Costs:**
  - actual = measured electricity × the price of that hour. Since 0.79.0 the part the PV surplus
    covers (PV minus `household_power_offset_kw`; needs `pv_power_entity`; the learned household
    profile of 0.95.0 is used by the plan only) costs the
    feed-in tariff (`feed_in_tariff_eur_kwh`), the rest the grid price; the comparisons below use
    the same rule. Column "PV-Strom": the heat pump's electricity the surplus covered;
  - **nur Heizkurve** (0.90.0, the owner's definition) = the heat pump sets the supply strictly by
    the outdoor temperature, ideally tuned for the room target, and knows nothing of the fireplace,
    the sun or the room temperature: heat = U·(target − outdoor) − q0 every hour, in the
    statistics and in the plan alike. Since 0.132.1 plus `kv` × the open share of the return valves in
    that hour (measured per hour, `valve_hours.json`, kept at night; `vo` of the cycle until then): the
    plan, C and the measured heat contain this heat, without it the curve looked too cheap. (0.79.0–0.89.0 replayed a curve that met the day's real
    gains; it needed hardly more heat than the real house and hid the gain of using sun and fire.)
  - **ohne Speicher** (0.75.2) = controller C, recomputed after the day has ended: from the
    house's state at midnight, with the day's real outdoor temperature and the real gains (fire,
    sun, people, airing – taken from how the room really moved), the heat C would have given; plus
    the difference of the heat stored in screed and room at the day's end (so a storage that ends
    the day fuller or emptier is not counted as a saving or a loss). Needs the cycle log of that
    day (at least 80 %); otherwise "–". Since 0.90.0 the real heat of the replay is the measured
    hourly floor heat (`stats_hours.json`), the logged energy only where an hour has none: on
    2.12.2026 the log rows had no energy field until 21:00, the replay saw 8 of 46 kWh, took −44 kWh
    as stored and gave C 9 kWh (−5.28 € that day). A day whose stored-heat correction exceeds half
    the day's heat is `implausible` and left out; days replayed before are replayed again once
    (`REPLAY_VERSION`), and an old day the log no longer covers is dropped when its real heat
    differs by more than 20 % from the measured heat. Until 0.75.1 the first hour of each new plan was used –
    each plan starts C from the house the storage had already charged, so those hours added up to
    a C that never existed (on the owner's data 57 / 28 / 39 kWh against a fair 51 / 31 / 36 kWh).
  - Electricity for both (0.90.0, `stats.ElModel`): the plan's model – in frost the measured net
    COP per power of the defrost profile (whole defrost cycles, so static defrost losses are in it,
    and more power costs more), fading into the COP line over the last 1 K below 7 °C; above that,
    or without a calibrated profile, the COP line. Per day the model is matched to the house:
    measured heating electricity ÷ the model's electricity of the measured heat; C and the curve get
    the same factor, so each pays the defrosts of its own power.
  Each saving compares with the actual heating cost of exactly the same hours (without standby):
  C only on the replayed days (`c_actual_eur`, `c_days`; card and chart "Ist (nachgerechnete
  Tage)", 0.92.0; before "Ist an diesen Tagen"; the curve's pair is "Ist (alle Stunden)" =
  `curve_actual_eur`, and the tooltip shows both savings),
  the curve over every priced hour (`curve_actual_eur`). Until 0.89.0 C's cost covered only the
  replayed days but was set against the actual cost of every priced hour.
- **Fair replay of C** (0.91.0): the replayed C's feed-forward sees the outdoor forecast the live
  controller had (each hour's first plan row, `fo`) instead of the real future; the gains stay real.
  `replay_days` show `ff_share` and `ff_err_k`. On the owner's December 2026 data this changed the
  saving against C only from 3.07 € to 3.27 € – the hindsight was not the reason it is small.
- **Storage saving split** (0.91.0), per replayed day and summed:
  - `save_timing_eur` – the real electricity × (C's mean price − the real mean price): heat moved
    into cheaper hours;
  - `save_qty_eur` – (C's electricity − the real electricity) × C's mean price: negative when
    charging costs more electricity for the same heat (COP at a higher supply, defrosts, losses);
  - the two add up to `savings_vs_c_eur`;
  - `save_bound_eur` – the most a storage could save without any loss: C's heat moved from the
    dearest hours into the cheapest hours as far as the heat pump's headroom there allows (most heat
    of the plan − C's heat), divided by the day's real COP, ignoring the order in time and the
    screed's limits;
  - `save_planned_eur` – what the plans expected on those days (mean of `savings_eur_per_day`).
  December 2026 (owner, 18 days): saving 3.27 € = timing 6.95 € − quantity 3.67 €; possible without
  losses 29.37 €; the plans expected 16.99 €. Card "Speicher: Zeitgewinn" and four table columns.
- **Cooling** (0.90.0): minutes in which `heating_control_entity` reports cooling go to `hc` / `ec`,
  not to heating; without that signal an hour with a net negative floor heat at an outdoor mean of
  15 °C or above counts as cooling (also for hours stored before). Shown as "Kühlen" where any.
- **Coverage** (0.90.0): each row has `hours` and `hours_possible` ("Messstunden"); months with
  gaps in the history show it. The average price counts only electricity with a price.
- **Prices:** Tibber gives only today and tomorrow, so FloorTwin keeps every hourly price from
  0.75.0 on and takes older ones once from the log's plan rows. A period shows costs only when at
  least 90 % of its hours have a price; otherwise "–" (energy and TAZ/MAZ/JAZ are always shown).
  `fixed_price_eur_kwh` (0.90.0, 0 = off) fills every hour without a recorded price, so older
  months get costs too (`fixed_price_hours`); without Tibber or a price sensor it is the price of
  the plan as well (`storage.flat_price`). The cost chart starts at the first period with costs.
- **Fireplace (0.136.0, `fireplace_savings`, `fireplace_water_jacket`, under trial, off; `firesave.py`):** heating and hot water apart, the sum in euros only.
  - Heating: heat into the room = learned fireplace heat (`k` · share of the temperature; with the on/off sensor only the constant heat). Saved = this minus the heat
    lost while the room is above the target and above its temperature at the start of the fire (`u` · K · h), at most the house's need (heating curve) from the start of the fire
    until 24 h after its end or the next fire. Electricity by the same model as the heating curve and the day factor; price = mean of these hours weighted with the need, PV
    surplus the heat pump left at the feed-in tariff.
  - Hot water: rise of `fireplace_water_temp_entity` or `dhw_load_temp_entity` while the fireplace is at least 2 K hotter than the tank (on/off sensor only: on, and 1 h after), no
    charge runs and none ended in the last 20 min. A rise counts from 1 K and 1 K/h; a fall by more than 0.3 K ends it. Heat = rise × litres (learned for the load
    sensor, `dhw_volume_l` for an own sensor); electricity by the learned hot-water COP; price = what hot water cost within 7 days before and after. Not seen: heat during a charge and heat
    tapped while the fire burns, so the number is rather too low.
  - File `two_node_data/fire_hours.json` (fireplace temperatures, room, rise per hour; collected with the features off too).
- Files: `two_node_data/stats_hours.json` (measured hours), `two_node_data/stats_plan_hours.json`
  (price, controller-C replay heat, COP and target per hour; replayed days); hours older than four
  years are dropped. Both are in the analysis export, with the day table `tables/stats_days.csv`.

## Heat pump load forecast (EOS Connect)
FloorTwin publishes the heat pump's electrical load forecast as
**`sensor.floortwin_wp_load_forecast`**, in shadow and in active mode. The format is the same as
the legacy `sensor.ml_heating_wp_load_forecast`; point EOS Connect at the FloorTwin sensor.
- **State:** kWh of the current hour, i.e. the electricity already measured in this hour plus the
  forecast for its rest.
- **`attributes.forecast`:** 48 rows `{"start": "<hour start, local time zone of Home Assistant>", "value": <kWh>}`,
  starting with the current hour.

How the forecast is built:
- **Heat:** the two-node model is simulated over 48 h while controller C controls it. This is
  the same control law FloorTwin uses, with the outdoor and PV forecasts, the fireplace and the
  decaying unexplained heat.
- **Electricity:** heat ÷ COP. The COP line over the outdoor temperature is learned from the
  thermal power and `power_consumption_entity` (`cop_*` options, same as legacy).
- **DHW and standby:** learned profiles; until enough data exists, `dhw_default_daily_kwh` and
  `standby_default_kw` apply. With `dhw_plan_enabled` the DHW part is the planned or running
  charge (attribute `dhw_source: plan`).

The attributes also contain:
- the split into heat, heating electricity, DHW and standby;
- the COP line, and whether it is calibrated;
- the learned profiles;
- the forecast accuracy of finished hours (`accuracy`).

## History import from InfluxDB (dashboard page "Einstellungen", section "Alte Messwerte importieren", 0.40.0 / 0.41.0)
Home Assistant's recorder usually keeps only about 10 days. If you also write to InfluxDB,
**Einstellungen → Alte Messwerte importieren** takes your whole history over, for every
calculation. Since 0.94.0 it is the one upload for old data: a FloorTwin fit grid (a CSV whose
first column is `ts` and which has the columns `ok` and `RT`, e.g. `two_node_seed.csv.gz`) is
recognised after the upload and moved to the nightly fit's start data (`two_node_data/seed/`,
a `.gz` name gets `.csv.gz`); a fit grid inside a ZIP is refused with a hint. The start data are
listed in the same card and the analysis skips such files.

1. **Export**, one or more files, for example one for sensors, one for the rooms, one for PV.
   Read are:
   - wide tables: one time column and one column per sensor, like the legacy add-on's
     `sensordaten` / `RT` exports or Grafana (read in chunks, so years of data fit). Times with a
     zone (`…Z`, `+01:00`) or as epoch numbers are taken as they are; times without a zone
     (Grafana's formatted export, `2026-12-01 10:00:00`) are Home Assistant's local time since
     0.95.1 (before: UTC, one or two hours off); the repeated hour of the autumn change is dropped;
     separated by commas, semicolons or tabs, UTF-8 with or without a mark or UTF-16, as Excel and PowerShell
     save them (0.133.1); two columns of the same name both count, the second with a number;
   - InfluxDB 1.x CSV, e.g.
     ```
     influx -database homeassistant -format csv -execute 'SELECT * FROM "°C","W" WHERE time > now() - 400d GROUP BY entity_id' > rt.csv
     ```
   - InfluxDB 2 annotated CSV;
   - Home Assistant's history export (`entity_id,state,last_changed`). Older times come as hourly means
     stamped with the end of the hour; FloorTwin puts them into their hour (0.106.1);
   - also as `.csv.gz` and `.zip`.
   Times before 2005 or in the future are left out, °F becomes °C, and a file that cannot be read is named and
   left out instead of stopping all others (0.133.1).
   Upload the files on the page (up to 1 GB each), or copy large ones to
   `addon_configs/<slug>/floortwin/import/files` (Samba or File editor) and press **Analysieren**.
   Zip or gzip large CSV files first: they shrink to about a tenth and are read without unpacking.
2. **Analysieren** reads all files, lines them up in time (the same sensor from several files is
   merged, duplicate times dropped) and lists every column with its unit, period, points, gaps and
   outliers.
3. **Assign a sensor** of your configuration to each column. Only columns with a sensor are taken
   over.
   - **Pre-assigned:** a column whose entity equals a configured sensor, and the legacy column
     names for configured sensors: `AT`, `VLT`, `RLT`, `Pth`, `Hz`, `BT16`, `BT53`, `Pel`, `Vol`,
     `WW`, `WWo`, `time_to_defrost`, `Sonnenschutz_aktiv`, `RT`.
   - **Helper columns:** `Pth_WW` (hot water heat), `Pth_H` (floor heat) and `Pth_PC` (cooling
     heat) feed the substitutes and the day classes.
   - **Factor** converts the unit (kW → W = 1000, suggested automatically).
   - **Room temperature:** `RT` (your HA mean) is pre-assigned. If you assign several room columns
     to **Raumtemperatur** instead, they are combined per minute, as weighted **Mittelwert** or
     **Median** of the rooms that have a value then (column **Gewicht**, e.g. Flur OG 2, as in
     the HA template; weight 0 leaves a room out). A room whose series ends drops out.
4. **Speichern** keeps the assignment, so you can continue later. **Übernehmen** (tick the
   confirmation first) builds the import in the background and relearns everything:
   - compressor profile, defrost profile, COP map, hot water calibration (all days, summer
     included) and fireplace learn from the **whole** import, every day with the same weight;
   - then the nightly fit rebuilds its data store over the whole import (fresh first fit) and
     compares the two windows (see "Fit window comparison" below). The fit keeps
     `two_node_fit_window_days` until you decide otherwise.
   The page shows each step's result.
   - **Home Assistant comes first** (0.106.1): from a sensor's first real value in Home Assistant's own history
     (two days in a row), only Home Assistant counts; the import fills the time before. The column
     **Home Assistant ab** shows the date per sensor. While these dates are unknown (import applied before 0.106.1,
     or Home Assistant did not answer), the import keeps its priority; the nightly run searches them every night
     (0.107.0) and then rebuilds the data store once. **Übernehmen** does it right away.
   - **Comparison:** over the newest common days (at most 10, at least 24 hours) the page warns when the
     energy of PV, heat or electricity differs by 15 % or more, or the mean room, outdoor, supply or return
     temperature by 0.15 K or more. If the import ends before Home Assistant's history begins, there is
     nothing to compare.
   - **System extended?** If you added modules, an inverter or a room and the old export lacks it, set its
     column to *— nicht übernehmen —* and press **Übernehmen** again. Days without any PV value do not count
     in the fit, so nothing wrong is learned from them; compressor, defrost and hot water profiles keep the
     old data.
   - **Per area** (`import_areas`, 0.108.0, default on since 0.142.0): the checklist *Wofür der Import zählt* keeps or separates
     each area. Many sensors serve several areas, so the choice is made per calculation, not per column:

     | Area | Learned from it |
     |---|---|
     | Hausmodell | house fit, pattern of the unexplained heat, room models, return valve, sun protection |
     | PV | the PV power, wherever it is used |
     | Wärmepumpe | compressor profile, defrosting, COP map |
     | Warmwasser | duration of the charges, cooling of the tank |
     | Kamin | course, energy and times of the fires, fireplace heat |
     | Statistik | heat and electricity of past months (no effect on the control) |

     A separated area learns only from what Home Assistant has, starting at most `two_node_fit_window_days` (60) back.
     **Auswahl anwenden** relearns only the areas you changed; the others keep their profiles untouched. The CSV data stay
     stored, so an area can use them again later. If a relearn fails, FloorTwin tries again every hour. The present
     parameters are the start values of the new house fit. With PV separated but the house kept, the days before Home
     Assistant's PV values do not count in the fit: nobody knows whether the sun was shining. Archived start data
     (fit grids) do not return into a separated house model. Switching the option off gives the import back to all areas.
5. **Import entfernen** forgets the import and relearns everything from Home Assistant alone, the heat pump's long
   history included.

**All data count the same** (0.41.0)
- The compressor and defrost profiles no longer forget old data: `profile_half_life_days` is 0 by
  default (set e.g. 45 to bring back a half-life).
- The COP map has its own option `cop_half_life_days` (default 45; 0 = never forget). The import
  page offers **Vergessen abschalten**, which sets it to 0.

**Fit window comparison** (page "Modell & Fit", section "Fenster-Vergleich")
- After Übernehmen (or with **Vergleich neu rechnen**) the next fit run fits two windows:
  `two_node_fit_window_days`, and all heating days of the import and HA.
- Both are checked on the same held-out days: the newest validation days and the 7 coldest heating
  days. Neither window trains on them.
- The table shows the MAE after 4 h on both, the outdoor range each window covers, the number of
  training windows and the run time.
- **Ganzen Zeitraum verwenden** sets `two_node_fit_use_import: true`; **… Tage behalten** sets it
  back. Nothing switches automatically.

**Cleaning**
- Gaps are not bridged: an analog sensor silent for more than 60 min (or 20 of its usual intervals)
  is "unavailable" until its next value; on/off sensors hold their state (HA only writes changes).
  When all columns are silent for more than 30 min (HA down), that is a gap for all of them.
- Outliers:
  - physical limits per sensor type (room 5–35 °C, other temperatures −40–95 °C, power
    −20…+60 kW, frequency 0–150 Hz, time to defrost up to 10000 min);
  - room temperatures also by a 30-min Hampel filter (> 5 MAD and > 2 K);
  - heat pump temperatures, power and frequency get no filter: BT16 during a defrost, BT53 at a
    fire start, the supply at a hot water switch, defrost dips and compressor starts are real.

**Day classes** (all days stay stored)
- **Heizen:** the local day's mean outdoor temperature is below 18 °C and the floor got at least
  1 kWh of heat (`Pth_H`, else Pth without hot water; without heat data: outdoor below 15 °C).
- **Kühlen:** at least 0.5 kWh cooling heat (`Pth_PC`) and more than the floor heat; without a
  cooling column, a net negative thermal power.
- **Neutral:** the rest.
- With "Heizberechnungen nur mit Heiztagen" (default on) the heating calculations see only heating
  days; the others look "unavailable" to them. The hot water calibration reads all days. The
  cooling days are kept for a later cooling phase.

**Substitute sensors** (can be switched off on the page)
- *Abtauung an/aus* missing: negative thermal power while the compressor runs, for at least
  2 minutes; without thermal power, the evaporator BT16 above +5 °C while running.
- *Kamin an/aus* missing: fireplace temperature above 55 °C.
- *Warmwasser an/aus* missing: the helper column "WW-Wärmeleistung" above 0.2 kW. Dips of up to
  15 min (a defrost during the charge, `Pth_WW` down to −7 kW) do not split the charge.
- *Wärmeleistung* missing: the sum of the helper columns "Heiz-Wärmeleistung" and
  "WW-Wärmeleistung".
- *Rücklauf-Ventil* history missing (0.43.1): the helper column "Kellertemperatur" (offered for
  `RT_Keller` or any column with "keller" in its name, when `return_valve_entities` is set). The
  basement heating valve opens when the basement is cold or aired, so the valve counts as open
  - while the basement is below 20 °C, until it is above 20.2 °C again (thermostat), and
  - after a fall of 0.5 K within 30 minutes (airing), until the basement is back within 0.1 K of
    the value before, at most 240 minutes.
  The limits can be changed under "Ersatzsensoren und Filter". Where the real valve column has
  data it is used, the basement temperature fills the time before; the result shows how often
  both agree where they overlap.
A real column always wins over a substitute. Without a defrost sensor, the compressor profile also
uses the negative-heat rule live, so defrost minutes never count as steady minutes.

**How it works:** the add-on keeps the import in `floortwin/import/` and lays it over Home
Assistant's history: inside the period the import covers, a history request for an imported
sensor is answered from the import; outside it, Home Assistant answers as before. The sensor is
looked up through your current configuration, so the import follows a renamed entity.

**Return valves in the import (0.42.0):** a column can be assigned to *Rücklauf-Ventil*; it fills
the history of the first entity in `return_valve_entities`.

## Valves that affect the return (0.42.0)
Some installations have a valve that takes water from the floor loop now and then, for example a
heating valve for the basement that opens so the basement heats along. While it is open, part of
the heat goes to the basement, the room mean gets less, and the cooler basement water lowers the
return temperature, so the return no longer tells the screed temperature.

Enter such valves (binary sensors, on = open) in `return_valve_entities`, several separated by
commas, e.g. `binary_sensor.keller_ug_hkv`. Then FloorTwin:
- stores the valves' open share with the fit data (a sensor change rebuilds the fit data once,
  from the import where one is applied);
- learns **kv**, the heat that leaves the floor loop while a valve is open (0–4 kW). It is learned
  only when the valves were open in at least 2 % of the training data; until then it stays 0;
- lets the observer ignore the return while a valve is open and for 30 minutes after it closed,
  and books kv as heat leaving the screed;
- plans with it: for the next hour the valve state now, after that the open share per hour of day
  of the last 14 days. Since 0.92.3 the plan, controller C (feed-forward), the load forecast,
  the predictions and the comfort start take this heat from the **screed**, like the observer and
  the fit. Before, the forecasts took it from the room, so an open valve made the room seem to
  cool within the hour instead of over the screed's hours.

The page **Status** shows the valves, their state, the learned kv and the open share per hour.

**Since 0.53.0: every switched circuit on its own, and the screed is measured the whole time.**
`return_valve_entities` takes any valves or room thermostats that switch circuits of the heat
pump's water (on = the circuit flows). You do not set a role: for each one FloorTwin learns two
values from the history:
- **abgezweigte Leistung** (kW): how much more heat the heat pump delivers while the circuit
  flows, at the same outdoor and supply temperature. It is heat that leaves the modelled rooms,
  e.g. a basement circuit.
- **Rücklauf-Verschiebung** (K): how much colder or warmer the common return gets while the
  circuit flows.

A circuit with neither effect is shown as „kein messbarer Einfluss“ and is left out. This is
typical for a thermostat of a room that is part of the room mean: its heat stays in the screed.
An estimate needs 20 open heating hours with the other circuits shut. Rows the data import
derived from the basement temperature do not count.

The return now stays the **screed measurement** also while a circuit flows. The cold basement
return lowers the water of all rooms, so it matters. The learned shift is taken off, and while a
circuit switches (and 30 min after) the reading counts somewhat less.

Why kv stayed at about 0: the room temperature alone cannot tell the diverted heat from the base
heat. On the owner's data a kv between 0 and 0.3 kW fitted equally well, and the fit kept the old
value 0. The fit now starts from the direct estimate and is pulled towards it; the owner's data
give about 0.21 kW and a return 0.2 K colder.

With several circuits the fit data keep one column per circuit, and the model works with their
effective share (weighted by each circuit's diverted heat). The page shows one line per circuit:
state now, open share, learned values, and the return correction applied right now.

kv is fixed when the valves were open more than half of the training time (0.43.2): then it
cannot be told apart from the base heat. If kv ends at the edge of its range (4 kW), it is kept at
its value and the rest of the fit is judged as usual; kv = 0 counts as "no measurable effect", not
as a bound. The fit page shows the valve hours and why kv was kept. The import page warns when
the valve derived from the basement temperature is open most of the time.

**Weakly determined parameters (0.59.0):** after the nightly fit FloorTwin computes the standard
error of every parameter from the data. A parameter whose standard error is larger than its value
(the data cannot tell it from zero) keeps its previous value unless the fit moves it by more than
two standard errors; the rest is fitted again around it. On the owner's grid these are q0, kv and
dpv (about ±0.05 kW around values near 0); validation MAE unchanged (0.0802 → 0.0803 K), but q0 no
longer wanders by a few hundredths of a kW from night to night. The fit page lists them under
"fixed"; `params_auto.json` keeps `weak_kept` and `std_err`.

kv is learned once the valves were open for **20 hours** in the training data (0.43.0; before:
2 % of the time, which a long fit window with only a few weeks of valve history never reaches).
For the valve's history before the HA recorder window, map its InfluxDB column to
"Rücklauf-Ventil" in the import and apply it again; without one, assign the basement temperature
(`RT_Keller`) as "Hilfsspalte: Kellertemperatur" and the valve is derived from it (0.43.1, see the
substitute sensors of the import).

## Airing, daily profile and afternoon sun (0.43.0)
Export 2026-12-05: over 18 704 forecast windows the error was largest for windows starting in a
room dip (airing: MAE 4 h 0.33 K) and in the morning (room warmer than forecast), and it repeated
every day. Three additions:

- **Airing** (`two_node_airing_drop_k`, default 0.25 K, 0 = off; `two_node_airing_window_min`,
  default 10 min, 10–60): the floor heating needs about 8 hours for 0.2 K and the loss to outside
  alone is about 0.1 K per hour, so a fall of that much within the window is airing or an open door.
  Not while the fireplace burns or within 2 hours after it (0.80.0, observer and fit): the room
  then falls fast as the fire's heat leaves. Since 0.46.0 the window is 10 minutes by default (before: one hour) – on 2026-12-07 the slow
  cooling after a sunny afternoon (22.66 → 22.58 °C in 40 min) was taken as airing and the room
  reading ignored for 3 hours. Until the room is back within 0.05 K of the value
  before, at most **one hour** (0.76.2; before: 3 hours), the observer does not use the room reading
  and keeps its unexplained heat; the plan then expects the room to come back. A fall that has not
  come back after an hour is real heat loss: the observer then takes the measured room, so the plan
  heats it back (the unexplained heat keeps its value from before, the airing is not learned as a
  lasting deficit). On the owner's log (6.–13.12., 0.07 K in 20 min) 7 of 10 dips ran the full 3
  hours with a model room up to 0.26 K above the measured one, and the room fell to 0.26 K below the
  target; with the one-hour limit the gap stays below 0.15 K. A threshold as low as 0.07 K also takes
  normal cooling as airing. Replayed over the owner's 41 days (25 Dec 2026) it still forecast best:
  mean error over 1, 2, 4 and 8 h 0.087 K with 0.07 K in 20 min, 0.089 K with 0.15 K in 20 min and
  0.090 K without the detection; 0.10 to 0.12 K in 60 min is as good as 0.07 K in 20 min. The Übersicht shows a card "Gerade gelüftet".
- **The room's own trend (`two_node_airing_own_trend`, 0.123.0, under trial, off):** a room that is cooling slowly anyway reaches a
  small threshold without airing (25 Dec 2026, 14:52: exactly 0.07 K, nobody at home). Switched on, the pace of the 2 hours
  before the window (median slope, only a fall, at least 4 readings over an hour) times the window is taken off the fall
  before it is compared with the threshold. Replayed over 45 days with 0.07 K in 20 min: 46 instead of 63 detections, mean error
  over 1, 2, 4 and 8 h 0.0883 K both times; with 0.08 K 32 instead of 38 detections, 0.0891 instead of 0.0888 K. The sudden fall of 25 Dec, 11:02, stays detected. A
  fall that starts right after a rise (sun gone) has no trend before it and still counts as airing. The nightly fit keeps its own rule.
- **Fall above the calculated room (`two_node_airing_not_above_model`, 0.133.0, under trial, off):** guests, cooking or sun warm the room
  fast, and it falls fast afterwards. Switched on, a fall only counts as airing when the room is then colder than the model's room; an airing under
  way ends as soon as the room is above it. Logged also while off (`observer.airing_fall.above_model`). Replay of the evening of 31 Dec
  2026: the room was held at 22.33 °C for over an hour while 22.5 to 22.7 °C were measured, about 2.7 kWh too much demand.
- **Airing in the nightly fit** (0.60.0, `two_node_fit_airing_drop_k`, default 0.25 K, 0 = off):
  the fit leaves out time windows in which the room fell this much **within one hour**. Until
  0.59.0 it used the observer's setting above. With the owner's sensitive observer setting
  (0.07 K in 20 min) the fit lost 30 % of its training windows, mostly around 8–10 h and 17–19 h,
  although they were predicted only a little worse (4-h MAE 0.104 vs 0.093 K). Calibrated on the
  owner's grid (validation over all windows, all horizons): 0.07 K / 20 min 0.0998 K, 0.15 K
  0.1000, **0.25 K 0.0992**, 0.40 K 0.0991, off 0.0987 – 0.25 K keeps real airing out in other
  houses at almost no cost. Replay of the owner's nightly fit: 5.7 % of the windows dropped
  instead of 30 %, new set accepted (4 h 0.112 → 0.110 K).
- **Fit page:** besides the validation on the filtered windows it shows the error over **all**
  windows (airing included) – the owner's was 0.110 K at 4 h while the filtered value read 0.080 K
  – and warns when the fit's airing filter drops more than 20 % of the training windows.
- **Daily profile** (`two_node_gain_profile`, default on): a smooth daily curve of extra heat
  (24-h, 12-h and 8-h waves, no daily mean) is fitted every night to the forecast errors of the
  fit data and added to the forecasts. It is only used when it lowers the forecast error on the
  validation days by at least 1 %; the page Modell & Fit ("Gelernte Einflüsse") shows the curve and whether it is used
  (see also *Daily pattern in the observer*, 0.109.0, under trial). On the
  owner's data it is about +0.9 kW in the evening, +0.3 kW in the morning and −0.5 kW at night.
- **Afternoon sun** (`two_node_dpv`, learned): extra room heat per kW PV after solar noon
  (12:00 − longitude / 15 in UTC from Home Assistant; 11:30 UTC without it), for houses whose windows face east and west differently. It is learned only when
  both halves of the day had sun in at least 5 % of the steps; otherwise it stays 0.
- **Wind** (`two_node_uw`, learned, optional): extra heat loss per m/s of wind and per kelvin
  between room and outdoors. It needs `wind_speed_entity` (a wind-speed sensor; m/s, km/h, mph,
  kn and ft/s are converted from its unit). The forecast takes the wind from the hourly forecast
  of the weather entity and blends the measured value into it over 3 hours. The fit learns `uw`
  only when the sensor reports in at least half of the fit steps with a mean of at least 0.5 m/s,
  and the new set must still lower the validation error; otherwise `uw` stays 0 and nothing
  changes. Setting the sensor rebuilds the fit store (the fitted values are kept); for history,
  map the InfluxDB column `Wind` in the import (suggested automatically). On the owner's data
  (Oct–Nov) `uw` came out at about 0.0026 kW/(K·m/s) and the 4-h / 8-h validation error fell by
  2.3 % / 4.5 %. The fit page says what the fit made of the wind (share of the time measured, mean
  speed, factor or why it stays 0). `uw` can stay 0 when the windy days of the 30-day window were
  also the mild ones: then wind times the temperature difference looks like the heating curve
  itself and adds nothing (owner's data, Nov 13–Dec 13).

The sun protection already has its own parameter (`two_node_bl`, the share of the sun's heat it
keeps out). Since 0.95.0 the forecasts use its learned course over the day, see "Sun protection
over the day (0.95.0)".

Room temperature as a template over several sensors: when one sensor drops out for a moment the
mean jumps by 0.15–0.2 K and comes back. Such jumps (≥ 0.15 K, back within 30 minutes) are
smoothed in the fit data, and the observer skips a single jump once. For the import, map the
InfluxDB column of the live room sensor (`RT`), not a median of other rooms, so the fit and the
live observer see the same room temperature.

## Switching back to legacy
Stop FloorTwin and start the legacy add-on. Both add-ons write the shared sensors with the same
entity ids:
- the outlet setpoint (`target_outlet_temp_entity`);
- `sensor.ml_heating_state`;
- `sensor.ml_heating_two_node_*`;
- the price sensors (`sensor.ml_heating_hp_expected_power`, `_cost_offset`, `_price_effective`,
  `_price_level`, `_price_window_hours`).

The load forecast is not shared: FloorTwin writes `sensor.floortwin_wp_load_forecast`, the legacy
add-on writes `sensor.ml_heating_wp_load_forecast`. When you switch add-ons, switch the EOS Connect
sensor too.

## PV in the charts
The plan only uses the PV **surplus** (forecast minus the household and the home battery, see
"Household and home battery (0.95.0)"); in winter it is
often 0 all day. The charts therefore also show the PV production: Plan (measured, dashed: forecast),
the plan table (PV kW, the surplus in brackets), Speicher ("PV-Prognose"), the Übersicht strip and
Verlauf (with the wind speed, right axis of the lower panel).

## PV forecast timing (0.80.0)
FloorTwin compares each day the PV forecast it used (the next 6 h, in the cycle log) with the PV
that was measured, for shifts from −60 to +90 min in 15-min steps over the last 14 days. When a
shift lowers the error by at least 3 % (with at least 300 pairs on 5 days with sun), the forecast's
times are moved by it, for controller C and the storage plan alike. The owner's forecast was 45 min
early (error 544 → 507 W). `pv_forecast_shift_min`: `auto` (learned, default), a number of minutes
(fixed), `0` (off). The page "Modell & Fit" shows the current shift.

## PV forecast per hour of day (0.96.0)
A time shift cannot describe a forecast that is too high in the morning and right in the
afternoon. On 22.12.2026 the owner's forecast promised 1.1 kW at 8 h and 2.9 kW at 9 h; 0.57 and
1.5 kW came. The storage plan had kept the room at the lower band edge (comfort reserve 0) and
planned the morning's heat with PV, so the room stayed up to 0.05 K below the band for ~2 h.
Each day FloorTwin now pairs the forecast of the last 21 days (+1 … +6 h, after the time shift)
with the measured PV and computes per local clock hour
f = (Σ measured + 20·mean forecast) / (Σ forecast + 20·mean forecast), limited to 0.3–1, and 1
for hours with fewer than 30 pairs or 5 days. Every forecast value is multiplied by the factor of
its hour – controller C, the storage plan and the charts alike. The log keeps the uncorrected
forecast (`C.pv_forecast_raw_w`), which both the profile and the time shift learn from, so there
is no feedback. `pv_forecast_profile`: `auto` (default) or `off`.

On the owner's 14 days (08.–22.12.2026, learned before, tested after a split day) only 8 h was
reliably too high (factor 0.4–0.6); factors above 1 (9–10 h, dusk) did not hold on the following
days and made the error larger. Hence the factor only lowers: the mean error fell 594 → 588 W and
477 → 447 W, the PV promised but not delivered by 28 % and 15 % (two split days).

## Unexplained heat in forecasts (0.97.0)
The comparison with "nur Heizkurve" does not know this heat: the curve only follows the outdoor temperature.
From 3 kWh in the plan's first 24 h on, the details say so (0.108.1, logged as `storage.unexplained_kwh`,
without the daily pattern, whose sum over a day is zero). The saving itself is not corrected for it.

Every forecast assumes that the unexplained heat of now (mostly a loss, e.g. airing) goes on: it
fades over 3 h, and the part that has lasted for hours stays over the whole horizon. On the owner's
logs (01.–22.12.2026, simulated with the weather and heat measured afterwards) that made the room
forecast worse 12 and 24 h ahead in three of four periods:

| Period | 6 h | 12 h | 24 h |
|---|---|---|---|
| 01.–04.12. | 0.150 → 0.150 K | 0.205 → 0.209 K | 0.102 → 0.110 K |
| 05.–08.12. | 0.096 → 0.092 K | 0.132 → 0.107 K | 0.299 → 0.214 K |
| 09.–14.12. | 0.108 → 0.103 K | 0.143 → 0.119 K | 0.240 → 0.147 K |
| 15.–22.12. | 0.097 → 0.095 K | 0.122 → 0.110 K | 0.210 → 0.166 K |

(mean error with → without carrying it on). The first period holds the day with a loss of 0.9 kW
from morning to evening for which the lasting part was built.

`disturbance_forecast`: `fade` (default) is this behaviour; `off` leaves the unexplained heat out of
the storage plan, its baseline, the heat forecast and the room prediction along the plan.
Controller C and
the comfort start always count it: C has no plan behind it, and the comfort start is the safety net
that must react to a sudden loss. The observer itself, its display and the fit are unchanged.

`off` is not the default because the better forecast did not pay off. In a closed-loop simulation
(observer and plan heat a copy of the house, 08.–22.12., reserve 0.05 K, no hot water, no comfort
start) `fade` and `off` cost 51.76 and 51.78 €. Below the band edge were 2.0 → 0.5 h in the first
week, but 1.3 → 2.7 h in the second (at most 0.05 K), and four runs with shifted starts showed the
same small disadvantage on the morning of 16.12., when the weather forecast was about 1.8 K too warm.

## Failed and exchanged sensors, new parameters (0.108.2)
One rule: what lasts must not learn from what is missing or momentary.

| Event | What FloorTwin does | Log |
|---|---|---|
| PV sensor without a value (sun higher than about 6°, no `sun_without_pv`) | the disturbance and its lasting part keep their value; the room follows the measurement; the current hour takes the PV forecast | `meas.missing: ["pv"]`, `observer.input_missing` |
| no thermal power, and supply or return missing (not during hot water) | the same; the heat is assumed to be what the floor gives off, and the screed becomes less certain, so room and return correct it | `meas.missing: ["heat"]` |
| hot water, defrost, disinfection, booster or fireplace status unavailable | last value for 30 minutes, then off; a charge whose end is unknown counts but teaches nothing | `status_held` |
| hot water, disinfection or booster status on for 6 hours, defrost status for 2 (0.133.2) | counts as off until it really has been off: the control goes on, all heat counts for the floor, the charge counts but teaches nothing, and a report names the entity. A gap of more than 90 minutes starts the count again | `status_hangs` (hours) |
| room sensor without a new value for hours (0.134.0, `room_sensor_standstill`, under trial) | counts as missing until its value changes: heating curve, or out of the room mean; a report names it; nothing is learned from these hours | `standstill` (since, hours, does) |
| another room or return sensor | the difference of the readings moves room or screed, the disturbance takes over its effect on floor heat and loss; the lasting part follows with 12 h; the replay uses only hours of this sensor | `new_sensor` |
| another sensor of a room, the fireplace, outdoor temperature, weather service, household or price | the learned values of that source start again (`rooms_sensors.json`, `fireplace.json`, `outdoor_bias.json`) | add-on log |
| options file unreadable while running | the current options stay, read again in the next cycle | add-on log |

The nightly store holds such hours as unknown: PV is empty when 200 W or more stand next to the gap by daylight (a silent
inverter at dusk stays 0), and heat is empty while the hot-water status has been unavailable for more than 30 minutes or
was on for more than 6 hours in one piece (0.133.2; the calibration of the hot water leaves such a "charge" out, too). The
store of earlier versions is not rebuilt. The statistics still book the heat of such hours as hot water.

**A status that hangs (0.133.2),** simulated house at −2 to 4 °C, target 22.3 °C, hot-water status on for 24 hours: while it
counts, the setpoint is the measured supply, so nobody controls. Highest room with controller C 24.3 °C, with the limit of 6
hours 22.8 °C; with the storage plan 22.8 °C both times, because the plan also ends the heat during hot water. A defrost
status that hangs changed the room by 0.2 K.

Checked on a simulated house, 8 hours without the sensor, error of the unexplained heat over 24 hours one hour after the
outage: PV 1.9–4.8 → 0.0–0.1 kWh, heat pump on average 1.1 → 0.1 kWh (largest 2.3 → 0.2). Room sensor reading 0.5 K more:
after 12 hours 5.8 → 1.1 kWh, 0.5 K less: 8.3 → 1.2 kWh. Limits: a new sensor that is warmer only for some hours (sun on
it) costs up to 6 kWh for that day; the first hours after an exchange are wrong by 5 to 7 kWh because the lasting part
follows slowly on purpose.

`tests/test_edge_cases.py` repeats this before every version: sensors fail and parameters change in a closed loop while the
house heats, the sun shines and a fire burns.

## Missing heat (0.97.0)
Even with measured weather and heat the forecast ended 0.1–0.2 K too cold after 24 h. The observer
hides this: every cycle the return temperature pulls the screed estimate up again. FloorTwin now
logs this correction (`observer.corr_screed_kw`, `corr_room_kw`, `corr_h`; not in the first 3 h
after a restart or a new parameter set) and learns once a day the mean of corrections plus
disturbance over the last 7 days (from 60 logged hours, at most ±0.5 kW). On the owner's data it is
about +0.25 kW.

Once a day it also checks whether adding it at the screed would have helped: from each logged start
of the last 14 days the room is simulated with the inputs measured afterwards, without and with the
value known at that time, 6, 12 and 24 h ahead. The correction takes the place of the unexplained
heat of now, whose mean it contains. It counts as better when the error 12 and 24 h ahead
falls by at least 5 %, 6 h ahead does not rise by more than 2 %, and the worst 5 % (room colder than
expected) stay within 0.15 K or grow by at most 0.05 K. Page "Modell & Fit" shows the value and the
result in one line. **Without the option below it changes neither the plan nor the control.** In the replay of the owner's
logs the error 12 h ahead fell from 0.130 to 0.115 K and 24 h ahead from 0.223 to 0.120 K, but the
worst 5 % became colder (24 h: 0.00 → −0.31 K), so it stayed an observation until 0.121.0.

**In the plan (`two_node_missing_heat`, 0.121.0, under trial, off).** Switched on, the storage plan, the room expected along it
and the heat forecast count the learned value instead of the observer's disturbance. It is missing in the screed, so it
reaches the room with the time constant r · cs. The daily check above decides: once it has 5 days and says "not better",
the value is not used. With `disturbance_forecast` = `off` it is not used either. The comfort start and controller C keep
the disturbance. Meanwhile the plan also expects return valves whose effective share has not changed for 48 hours to stay
as they are; otherwise the mean share of each hour over 14 days counts from the second hour on. The two belong together:
a valve open for eight days was expected 57 % open, about 0.18 kW too little loss, which hid most of the missing heat.
The nightly fit measures how long the valves have not moved, so this starts after the first night. Movements and gaps in the
history of up to half an hour do not count (0.121.1).

Replay of one house, 17 to 27 December 2026, learned only from the past, mean error of the room:

| | 6 h | 12 h | 24 h |
|---|---|---|---|
| as before | 0.122 K | 0.141 K | 0.160 K |
| only the valve corrected | 0.123 K | 0.145 K | 0.189 K |
| missing heat and valve | 0.121 K | 0.137 K | **0.142 K** |

The value in force is `storage.missing_heat_kw` in the log.

## Sun protection over the day (0.95.0)
The PV heat into the room is `gpv · PV · (1 − bl · sun)`, with `sun` the state of
`sun_protection_entity` (1 = closed). Up to 0.94.0 every forecast (controller C's lead, the storage
plan, the comfort start, the plan evaluation) took the state of *now* for the whole 24–48 h: blinds
open in the evening meant full PV room heat tomorrow at noon although they close then, so the plan
pre-heated too little.

Now the state of now holds for the first hour; after that each hour of day takes the share the
protection was closed while the sun shone over the last 28 days, weighted by the PV power (a
blind closed at night does not count). The nightly fit learns it from the fit store
(`sun_profile.json` in the fit folder); an hour of day with less than 1 kWh of PV in the window
keeps the state of now. **Modell & Fit → Gelernte Einflüsse** shows the course
("Sonnenschutz über den Tag"). Without `sun_protection_entity` nothing changes.

Owner's data, forecast of the room 24 h ahead (mean absolute error, K):

| Period | state of now | learned course | measured state |
|---|---|---|---|
| Feb 15 – May 15, 2026 | 0.433 | 0.368 | 0.368 |
| same, windows where the protection changed | 0.415 | 0.33 | – |
| Nov 1 – Dec 19, 2026 | 0.180 | 0.184 | 0.190 |

In spring the course is as good as knowing the real state; in December the sun term is weak
(`bl` ≈ 0.23) and the difference stays within the noise.

## Household and home battery (0.95.0)
The storage plan may heat with the PV **surplus**: the PV forecast minus what the house uses.
Up to 0.94.0 that was a fixed value (`household_power_offset_kw`) in every hour, and a home battery
charging from the same PV was ignored. Three expert options (group "Strompreis und Haushalt") refine
it:
- `household_power_entity`: the house's electricity use **including** the heat pump (W or kW,
  without battery charging). Each cycle learns the household without the heat pump
  (this sensor − `power_consumption_entity`) per hour of day, as a mean with a memory of about
  14 days. An hour of day with fewer than 18 samples (three days) uses `household_power_offset_kw`.
  The profile is kept in the state file and survives restarts;
- `battery_soc_entity` (charge in %) and `battery_capacity_kwh`: the battery takes the surplus
  first, hour by hour, until it is full; only the rest is left for the heat pump.
  `battery_charge_max_kw` limits what it takes per hour (0 = no limit). This is the cautious
  reading: PV the heat pump uses while the battery is not full is missing in the battery later.

**Modell & Fit → Gelernte Einflüsse** shows the household over the day ("Haushalt über den Tag")
next to the fixed value. The statistics and the expected-power sensor keep the fixed value.

## Heat carrier and spread (0.80.0)
- `heat_carrier`: `water`, `glycol_25` or `glycol_35` – the heat per litre is 4 % / 7 % lower with
  glycol. It is used for the heat from flow × spread (when there is no `thermal_power_entity`), the
  model's loop conductance and the hydraulic balancing.
- `floor_min_spread_k` (default 1.0 K, at least 0.3 K): the return counts as the screed temperature
  only while supply − return is at least this.

## Units, time zone and currency (0.79.0)
- **Units:** FloorTwin reads each input sensor's `unit_of_measurement` and converts power (W, kW,
  MW → W), temperatures (°C, °F, K → °C) and flow (l/min, l/h, m³/h, l/s → l/min), live and from
  the history. An unknown unit is logged once and the value is used as it is.
- **Location:** time zone, longitude, latitude (0.104.0) and currency come from Home Assistant's configuration
  (Settings → System → General). Local days and hours follow the time zone, solar noon for the
  afternoon PV term is 12:00 − longitude / 15 (UTC), and costs show the currency's symbol. Without
  an answer from Home Assistant the last known values (`location.json`) or Europe/Berlin, 50 °N,
  7.5 °E and € are used. The position is not written to the log.

## Sensors
| Sensor | Content |
|---|---|
| `target_outlet_temp_entity` | outlet setpoint (active mode only) |
| `sensor.ml_heating_state` | legacy status codes: 0 OK, 1 heating curve instead of controller C, 2 blocking or hold after blocking, 3 network, 4 missing sensors, 6 off or cooling, 7 error. The FloorTwin code is in the attribute `floortwin_code` |
| `sensor.ml_heating_two_node_slab_temp` | estimated screed temperature |
| `sensor.ml_heating_two_node_predicted_indoor` | room temperature in 4 h |
| `sensor.ml_heating_two_node_outlet_cascade` | outlet of controller C |
| `sensor.ml_heating_two_node_mae` / `_fit` | prediction accuracy / nightly fit |
| `sensor.floortwin_outlet` | outlet (also in shadow); attributes `actual_outlet` / `actual_outlet_source` (what the heating really runs with: `hp_setpoint`, `legacy`, `measured_supply`, or `floortwin` while sending) |
| `sensor.floortwin_controller` | screed target and controller details |
| `sensor.floortwin_status` | status text; attribute `code`: 0 controller C, 2 blocking, 3 network, 4 sensors, 5 hold after blocking, 6 off, 7 error, 8 heating curve, 9 cooling not active, 10 FloorTwin cools (0.139.0) |
| `sensor.floortwin_storage_plan` | screed-storage plan (shadow): heat this hour, plan per hour, expected savings |
| `sensor.floortwin_heating_curve` | learned heating curve [°C] (0.100.0): the supply that holds the plain target in steady state at the outdoor temperature of now, without PV, sun, fireplace, unexplained heat and storage plan; attributes `supply_at_0`, `rise_per_k` (supply = supply_at_0 − rise_per_k · outdoor), `lowest`, `highest` (`clamp_min_abs`, `clamp_max_abs`), `target_indoor`, `outdoor_temp`, `params_source`. Every cycle, every mode. The only MQTT sensor without an availability topic: it keeps its value while the add-on is stopped, for the fallback of the example automation |
| `sensor.floortwin_building_load_kw` | building heat load at the target room temperature [kW] = U · (target − outdoor), without gains (FloorTwin's counterpart of `sensor.ml_heating_building_curve_kw`); attributes: `net_load_now_kw` (minus the current gains: PV, fireplace, base gain, unexplained heat), `load_with_base_gain_kw`, U, balance outdoor temperatures and the curve `heating_outdoor_temps` / `heating_values` / `heating_poly_coeffs` (every cycle, every mode) |
| `sensor.floortwin_hp_expected_power` | expected heat pump + household power (every mode); in active mode also `sensor.ml_heating_hp_expected_power` |
| `sensor.floortwin_wp_load_forecast` | heat pump load forecast for EOS Connect, `attributes.forecast` (every mode) |
| `sensor.floortwin_cooling_plan` | hours until the best start of cooling (0.139.0: with `cooling_plan_enabled` or `cooling_control_enabled`, in every mode), `unknown` when none is needed; attributes `action`, `start_at`, `end_at`, `run_h`, `ends_by`, `peak_passive`, `peak_planned`, `limit`, `soc_start` |
| `sensor.floortwin_dhw_go` | hot-water release (`dhw_go_entity`, `dhw_go_format`) |
| `sensor.floortwin_room_weighted` | weighted room mean [°C] (0.84.0, room_control_mode shadow / active); attributes `target_ref`, `shift_k`, `weighted_error_k`, `room_control_mode`, `rooms` (temperature, weight, offset, deviation from its target, deviation in 3 h per room) |
| `sensor.floortwin_compressor_max_hz` | compressor frequency limit in Hz (`hp_freq_limit_entity`, 0.44.0); `hp_freq_limit_max_hz` when not limiting; with `hp_freq_limit_control_entity` the same value is set on that number entity (0.45.0) |
| `sensor.floortwin_backup` | time of the newest good backup (`device_class` timestamp, 0.137.0), only with `backup_enabled`; attributes `backups`, `size_mb`, `failed` |
| `sensor.floortwin_heating_limit`, `sensor.floortwin_cooling_start` | limits of the mean outdoor temperature [°C] (0.138.0), only with `hvac_demand_enabled`; attributes `outdoor_mean`, `outdoor_last_24h`, `outdoor_next_24h`, `gains_kw`, `gains_last_24h_kw`, `gains_next_24h_kw`, `unexplained_kw`, `target_indoor` |
| `sensor.floortwin_hvac_demand` | `heat`, `neutral` or `cool` (0.138.0), only with `hvac_demand_enabled`; attributes `since`, `heating_limit`, `cooling_start`, `outdoor_mean`, `held` |
| `sensor.floortwin_notification` | sensor health (0.89.0): state = number of input sensors unavailable now; attributes `failed` (role, entity, since), `last_event` (kind `failed` / `recovered` / `short` / `ha_unreachable`, entity, role, at, minutes), `message`, `event_id`, `events` (last 10), `watched` |

### Outages (0.89.0)
- **Inputs** (`health.inputs`): every `*_entity` option except the outputs
  (`target_outlet_temp_entity`, `hp_freq_limit_entity`, `dhw_go_entity`,
  `hp_freq_limit_control_entity`), `return_valve_entities`, and the room, return and supply
  sensors of the circuit setup.
- **Check** each cycle from the states already read: missing, `unavailable`, `unknown` or empty
  counts as failed, since 0.95.1 also `nan` / `inf` (e.g. from a template), which the control
  reads as no value, and since 0.133.1 a number no sensor of its kind can have (`units.RANGES`: room −20 to
  50 °C, target 0 to 45 °C, outdoor −60 to 65 °C, supply and return −30 to 110 °C …). A DS18B20 without
  contact reports −127 or 85 °C; such values are not learned from the history either. Since 0.133.2 also a hot-water or
  defrost status that hangs on "on" (`blocking.hanging`), and with `room_sensor_standstill` (0.134.0) a room sensor
  that stands still (at once, without waiting for the next check).
  Pending until the next check at least 5 min later → `failed`; back before →
  `short`; back after → `recovered` with minutes. A failed cycle (HA unreachable) gives one
  `ha_unreachable` event with its duration. Store `health.json`, last 200 events.
- **History:** hourly in the background, 7 days of HA history per input: outages and minutes
  (`/api/sensors`, Diagnose → Sensoren).
- **Push:** `notify_service` (e.g. `notify.mobile_app_x`), called with title FloorTwin and the
  message for each event; empty = off. 0.133.1: the push arrives (Home Assistant had refused the call), and one
  is sent after three cycles in a row that ended with an error.
- **Re-publish:** `needs_rerun` in the 15-s loop: 60 s after a network failure; otherwise at most
  once a minute it asks whether `target_outlet_temp_entity` (last cycle sent) or
  `sensor.floortwin_status` (REST) still exists, and runs a cycle when it is gone.
- **Heating control unavailable:** a configured `heating_control_entity` without a readable state
  gives status 4 (missing sensors) with the entity in `missing`, not 6 (off). Nothing is sent for
  `fallback_room_missing_min` minutes, then the last mode counts (0.133.1). `heat`, `auto`, `heat_cool` and `on`
  mean heating.

### Room sensors that stand still (`room_sensor_standstill`, 0.134.0, under trial, off)
- **Watched:** `indoor_temp_entity` and the sensors of the rooms on the page *Heizkreise*. Home Assistant's `last_changed`
  tells since when a sensor has had its value.
- **Limit:** the larger of `room_sensor_standstill_hours` (default 6, 3 to 48) and twice the longest standstill of the last 7
  days (`still_h` in `health.json`, hourly with the history of the outages). Outages do not end a standstill there, and one
  that ended with a jump (more than 0.1 K and more than twice the sensor's usual step) does not count: that was the new battery. A
  sensor that still reports the same value within the limit (`last_updated`, or `last_reported` by a template, Home Assistant
  2024.4) gets four times as long. A new sensor is judged after 2 hours, and so is every sensor after FloorTwin
  was stopped for more than an hour (after a power failure the clock may jump, and every value then looks hours old).
- **Until when:** until the value changes. Once found, a restart of Home Assistant or of FloorTwin and an outage in between do not
  end it. Before that, a restart of Home Assistant begins the count again, because it renews `last_changed`. Raising the hours ends
  it, too (a false alarm, not kept as a standstill).
- **What follows:** the reference sensor → the learned heating curve at once (status *Heizkurve*, source `room_missing`), in
  every `storage_mode`; with `fallback_room_missing_min` = 0 it is only reported and its old value still counts. A single room →
  out of the weighted mean (`room_control_mode`); without any room left the plain target counts. One event `failed` with the state
  `still` and one `recovered`, by sensor and push.
- **Learning:** the hours without a new value stay out of the house model, controller C's tuning, the room models and the balancing
  nights. The stored grids keep them.
- **Switched off** nothing changes, but the standstills are found and logged all the same (row `standstill`, state `room_still`), so
  the page *Entwicklung* can show what the feature would do in your house.
- **Checked:** simulation of a sensor that stands still for 24 h at 0.2 K beside the room: room up to +1.0 K off the target with
  controller C and up to +1.1 K with the storage plan, with the feature at most 0.24 and 0.31 K. In 47 days of 13 sensors the
  longest normal standstill was 4.2 h, so no false alarm. The same values rounded to steps of 0.1 K: 7 false alarms in all, with
  a fixed limit of 6 h 450.

### Heating limit, cooling start, demand (`hvac_demand_enabled`, 0.138.0, under trial, off)
- **Limits** (`hvacdemand.py`): heating limit = target − G / U, cooling start = cooling target (or target) + `cooling_comfort_band_k` − G / U, at least
  2 K above the heating limit; the heating limit stays between 0 °C and the target. G = lasting gains (sun, base gain, daily pattern, wind,
  walls) + unexplained heat smoothed over 96 h. Fireplace and absence are left out.
- **Means:** outdoor temperature and gains are each the mean of the last 24 h (hourly means, at least 20 of them) and of the forecast of the next
  24 h. The weather forecast has to reach 18 h ahead, the PV forecast 12 h; otherwise the past counts alone, and the other way round.
- **Demand:** mean outdoor temperature against the limits, hysteresis ±0.3 K, at least 6 h per demand, never straight from `heat` to `cool`.
  Without data the last answer holds 6 h, then the sensors are `unknown`.
- **Writing** (`heating_limit_control_entity`, `cooling_start_control_entity`, number or input_number, °C or °F): only while FloorTwin sends and the
  legacy add-on is not active, steps of 0.5 °C and of the entity, within its min and max, at most once an hour. The value found before the first
  write comes back once when the option or the entity is taken away or `mode` leaves active, unless it was changed by hand.
- Computed in every cycle, in every climate and storage mode, also while switched off (log `hvac_demand`, `hvac_written`; card on the page
  *Entwicklung*). Nothing in FloorTwin's own control reads it.
- **Replay** (owner's house, May to November 2026, perfect forecast): 68 changes, heating limit 13.4 to 16.1 °C as a monthly mean. 112 changes with
  only the past or only the forecast for both values.

### Backups (`backup_enabled`, 0.137.0, under trial, off)
- **File:** `/share/floortwin/floortwin_<date>_<time>_<kind>.zip` with `backup.json` (format, version, time, size and SHA-256 of every
  file), `options.json` (as saved, without the password) and `data/…`. Without `/share` the folder is `backups` in the data folder.
- **Content:** every file of the data folder except what is made anew within minutes or is true only for this installation (live values, MQTT and
  import status, sensor health, language, location), requests of the dashboard, logs of the processes, raw import files and files above 200 MB.
  The cycle log is in every backup by hand, before a restore, and in an automatic one when the last with it is 6.5 days old.
- **When:** automatic once a day from 4:30 (later when the add-on was off), not during the nightly fit or an import, next try after an hour; `update`
  before the first run of another version; `import` before a history import is applied or removed; `restore` before every restore, also while the
  option is off; `manual` and `upload` from the card.
- **Kept:** automatic ones the newest 7, the newest 4 with log and the first of each of 12 months; 3 `update`; 3 `restore` and `import` together;
  `manual` and `upload` for good. When a JSON file of the data is unreadable, nothing old is removed.
- **Restoring:** the card checks the file and leaves `backup_restore.json`; the control loop waits for the fit and the import, starts itself again and
  restores before it reads anything. Parts: everything; settings (options, heating circuits, room weights and offsets, import mapping); learned
  (the rest without statistics, grids and logs). Files of the part that are not in the backup are removed. Options first: when the Supervisor refuses
  them, nothing changes. Cut off in the middle it runs again at the next start, at most three times.
- **Not taken over:** the data folder and the password; `mode: active` unless FloorTwin is active now; what the heating was doing at
  that moment (pause, hot-water go, last setpoint, integral), so the control starts as after a standstill.
- **Older versions:** options are taken over under their new names (`config.RENAMED`), the state is converted (`state.UPGRADES`) and its old file kept as
  `floortwin_state.json.v<n>`. A backup of a newer version is refused.

### A cycle that ends with an error (0.133.1)
- Status 7 (*Fehler*) with `error`, `since` and `failed_cycles`; no setpoint. `last_updated` stays at the last good
  cycle, so the example automation takes the heating curve after 45 minutes. Before, the status stayed "OK".
- **The stored state:** one broken value in `floortwin_state.json` used to stop every cycle for good. After three
  failed cycles FloorTwin sets the file aside as `floortwin_state.json.failed` and goes on with its copy
  `floortwin_state.json.bak` (renewed every 3 hours), else with an empty one; when neither helps, the state is not
  the reason and stays. The state is written with fsync, and a file cut off by a power failure is replaced by the copy.
- **Options outside their limits** (`config.LIMITS`, e.g. 0 as heat capacity or as step limit): the default counts
  below the range, the largest value above it; `clamp_min_abs` above `clamp_max_abs` and the like are swapped. The
  add-on log names them once, and the expert settings refuse them. A time of day that is none ("25:00") gives the
  default, "24:00" is midnight. Entity ids lose spaces, invisible characters and capital letters (0.133.2), because Home
  Assistant would not find them.
- **The clock set back** (a computer without its own clock, after it was hours or days ahead): the next cycle follows
  after the usual time, and nothing booked in the future counts. Before, FloorTwin waited until the clock had caught up.
- **The cycle log after a power failure (0.133.2):** lines with characters that cannot be read are left out. Before, one of them
  stopped the evaluation, *Plan gegen Wirklichkeit* and the replay after new parameters.
- **The nightly run (0.133.2)** is ended when it has taken 20 hours; the next night starts a new one.

## Cooling
Under trial since 0.139.0, both options off. Switched off, FloorTwin sends nothing in cooling mode and reports status 9; `cooling_mode: shadow` logs the old,
simple plan. Use the legacy add-on then.

- **Planner (`coolplan.py`, `cooling_plan_enabled`):** passive room forecast over 36 h (house model, weather, sun, pattern, unexplained heat) plus the cold of
  the smallest stage, one course per full hour of the next 24 h. Of all starts within 0.1 K·h above the band of the best one the latest wins.
  - Limit = target + `cooling_comfort_band_k`. Each value of the forecast gets z(`cooling_certainty_pct`) · sigma · √(h / 24) on top.
  - Sigma: error of the forecast after 24 h, learned hourly (the cold that really came is carried along with the same model, airing is left out). Starts at
    0.3 K with the weight of 48 hours, memory 14 days, one forecast counts 1 K at most.
  - A run ends when the cold stored already keeps the room below the limit for 24 h, when the room gets `cooling_precool_k` below the target within 6 h, at
    the supply limit, or at the lower limit of the battery.
  - A start needs: supply of the smallest stage ≥ limit + `cooling_start_reserve_k`, and PV surplus ≥ its electricity or 2 h of cooling in the battery above
    `cooling_battery_min_soc`. A room 0.3 K above the limit is cooled all the same.
  - Outdoor temperature (0.140.0): no start below `cooling_min_outdoor_c` (15 °C), and the forecast counts no cooling there. A run that goes on below it is left to the
    heat pump.
  - Supply limit = max(`cooling_clamp_min_abs`, dew point + `cooling_dew_point_reserve_k`). Last dew point and room count for 3 h.
  - Power, spread and electricity of the smallest stage are learned from runs longer than 30 min (`cooling_min_power_kw` until then).
- **Control (`cooldrive.py`, `cooling_control_enabled`):** degree minutes change by supply − setpoint per minute. Start: setpoint below the supply, so that they
  reach `cooling_gm_start` + 15 in a cycle; run: held at + 25 (smallest stage); stop: setpoint above the supply. A run lasts at least 60 min (not at the supply
  limit), a pause 60 min; no compressor within 90 min = new try after a pause. Status 10, shared status 0.
- **Cooling mode:** `heating_control_entity` says `cool`; if it is a `sensor.`, also while the demand (`hvacdemand.py`, not older than 6 h) is `cool` or a run
  is on and the heat pump does not heat the floor (log `cooling_decided`). When it ends during a run, the setpoint stops the compressor first.
- The thermal power is negative while cooling. Sensors without a sign are corrected in cooling mode by supply and return.
- **Sensor:** `sensor.floortwin_cooling_plan`; log `cooling_plan`, `cooling`.
- **Replay** June to August 2026 (owner's house, 17 °C limit, forecast error 0.3 K after a day): 92 starts (measured 153), 12 % of the time above 23.3 °C (31 %),
  at most 24.2 °C (25.4 °C), 5 % more cold. With a lowest room of 22.8 °C: 103 starts, 21 %.
- **Open:** the nightly fit and the history import read the thermal power with the sensor's own sign.

When to cool at all also says `sensor.floortwin_hvac_demand` (`hvac_demand_enabled`, 0.138.0), for any heat pump.

## Logs
Every cycle writes a few lines to the add-on log that explain the decision, for example:
```
Observer: room 22.33 °C, screed 25.14 °C (±0.18), unexplained heat -0.00 kW, heat in 2.0 kW (interval_mean)
Controller C: target 22.30 (offset +0.00), room 22.33 → error -0.03 K; feed-forward 5.0 h: outdoor 3.0 °C,
  gains 1.07 kW (PV now 0.30 kW, forecast [939, 1200, 1420, 1500, 1290] W, unexplained -0.00 kW)
  → screed steady 23.4 °C, target 23.3 °C (now 25.1 °C, I +0.00 K) → heat 0.00 kW → outlet 23.1 °C (no heat needed)
Outlet: raw 23.14 °C → 23.1 °C (C; safety chain: none; baseline 25.8; not sent: shadow)
Load forecast: this hour 0.18 kWh (measured 0.00), next 24 h 10.8 kWh (...); COP 5.00 + 0.200·T (start curve, 0 samples)
```
If the steady screed is below the target ("gains exceed losses"), the sun, fireplace and gains
already cover the heat loss. The steady value is only a calculated value: the heat pump can only
heat, so FloorTwin sends "no heat needed" (an outlet below the screed), never a cooling value.
`log_level: DEBUG` adds all inputs and the parameter set. After a parameter change the log shows
`Observer: disturbance reset from … to 0`.

## Files
Everything is in the add-on config folder under `floortwin/`:
- `floortwin_state.json`: state; `.bak` its copy, `.failed` one that made every cycle fail (0.133.1);
- `floortwin_log.jsonl`: log, one row per cycle; at 20 MB it is renamed to `floortwin_log.jsonl.1`
  (the part before that is dropped). Since 0.77.1 every dashboard view and the export read both
  parts (before, they began at the rotation);
- `two_node_data/`: data store and nightly fit, compressor profile (`hp_profile.json`), defrost
  profile (`defrost_profile.json`), outdoor forecast bias (`outdoor_bias.json`), (0.75.0) the
  statistics (`stats_hours.json`, `stats_plan_hours.json`);
- `balance.json`: hydraulic balancing (circuit list, valve states, one record per night,
  recommendation);
- (0.84.0) `rooms_model.json`, `rooms_weights.json`, `rooms_offsets.json`, `rooms_grid.csv.gz`:
  room models, weights, offsets and the room history (also in the analysis export under `state/`);
- `import/`: InfluxDB history import (uploaded files, analysis, saved assignment, the applied
  import and the job status).

## Web dashboard (0.63.0)
The sidebar entry **FloorTwin** opens the new dashboard. On the phone it shows one column.

**Language (0.78.0).** The dashboard speaks English and German. It follows the language of your
Home Assistant profile (German for `de`, `de-AT` …, English for every other language); on port
8099 without Home Assistant it uses Home Assistant's system language, else the browser's. Add
`?lang=en` or `?lang=de` to the address to force one. The sensor names and status texts in Home
Assistant follow the system language; entity ids, states and codes never change. Texts that a
background job stores (for example the balancing advice of a night) keep the language they were
computed in. The page names below are the German ones, followed by the English ones in brackets
where they differ: Übersicht (Overview), Speicher (Storage), Statistik (Statistics), Verlauf
(History), Wärmepumpe (Heat pump), Heizkreise (Heating circuits), Warmwasser (Hot water), Kamin
(Fireplace), Modell & Fit (Model & fit), Einstellungen (Settings). The balancing CSV keeps its
German column names; the import also reads the English ones (`room`, `sensor`, `role`,
`area m²`, `circuit`, `return sensor`, `length m`, `flow l/min`, `fully open` …).

**Pages**
- **Übersicht**
  - energy flow: outside, heat pump, screed, room, PV; (0.135.0) an arrow from PV to the room with the sun's heat from
    0.05 kW up: `(gpv + dpv in the afternoon) · PV · (1 − bl · sun protection)` with the parameters in use, PV power and sun
    protection of now (without PV the estimated sun of the last cycle);
  - "Heute geplant": the price of each plan hour and the planned heat (0.63.1):
    - price colours: green cheap (more than 0.5 ct below the day's median), red expensive (more
      than 1 ct above), grey middle;
    - a planned hot-water charge shows as a light-blue bar; (0.74.0) in an hour shared with floor
      heat the bar is split across its width – the hot-water minutes, then the floor heat at the
      rate it has in the remaining minutes ("1,96 kW im Mittel = 4,56 kW in den 26 min ohne
      Warmwasser"); the hot-water card gives its time window;
    - (0.72.0) the heat bar's tooltip also gives the planned compressor frequency;
  - "Warum macht der Regler das?": the current decision in a few sentences (storage plan and its
    pauses, degree-minute steering and frequency cap, room against target, savings, blocking,
    shadow mode, hot water, airing); the COP sentence explains the plan's COP against the COP while
    only heating over a whole defrost cycle and (0.77.0) per hour: one defrost's electricity (the
    defrost plus heating back the heat taken from the screed) spread over the cycle against the
    heating electricity – at a low load one defrost in six hours costs over 10 %;
  - cards for room, heat pump, hot water and the plan's savings ((0.74.0) with "Kamin spart x €"
    while a fire is expected); (0.69.0) a card "Gerade gelüftet"
    while airing is detected;
  - "Warum?" (0.69.0) starts with a warning while the legacy add-on still writes (FloorTwin sends
    nothing) and when the storage plan was not executed in this cycle (with the reason);
  - (0.73.0) during a defrost the heat pump box says "Abtauung" and the arrow points from the
    screed back to the heat pump ("x kW zurück"); during hot water it says "Warmwasser". The header
    shows "Abtauung" / "Warmwasser" instead of "Sperre". A lock returns before controller C, so
    slab target, target and GM come from the last cycle before it ("vorher"); the screed
    is the observer's;
  - (0.73.0) "Warum?" explains the COP: the plan's COP this hour (the measured hourly COP at that
    outdoor temperature) against the heating-phase COP of the defrost profile, with the defrost per
    cycle (minutes, kWh taken back, electricity) and the calculation heating-phase COP × heat
    share ÷ electricity share = COP per cycle;
  - the fireplace moved to its own page **Kamin** (0.73.0); the fire box of the energy flow links
    to it. (0.74.0) Its card "Spart im Plan" gives the fireplace heat the plan expects, the
    electricity the heat pump saves and the money.
- **Plan**
  - the last 24 h and the next 24 h on one time axis: room with the comfort band (target minus
    `price_expensive_offset_k` to target plus `price_cheap_offset_k`), the planned room and the
    room without storage, heat (measured as area, planned as bars) and price. With the weighted room
    control the band follows the shifted target of each hour, past and coming (0.111.3); up to
    `pv_offset_k` it is yellow in hours with PV surplus;
  - the expected PV surplus (0.70.0) as a yellow line in the heat chart and a column "PV kW" in
    the hourly table; "Heute geplant" on Übersicht marks those hours with a yellow stroke;
  - hot water (0.63.1): the planned charge as a light-blue bar plus a shaded window labelled
    "Warmwasser"; past charges are shaded the same way. While controller C is in charge these are the charge it will make
    (0.140.1), not the one of the storage plan, which only compares. The expected fireplace heat, if any, is an
    outline on top of the planned heat. (0.74.0) The hot-water bar stands behind the heat bar
    instead of on top of it, and a short dash marks the floor heat in the minutes without hot water;
  - the plan as a table per hour, with the column "WW kW" for planned hot water; (0.74.0) in a
    hot-water hour "Wärme kW" adds the rate in the remaining minutes, e.g. "1,96 (4,56 in 26 min)",
    and the line under the table gives the fireplace saving;
  - (0.72.0) the required compressor frequency: a step line "Verdichter Hz (Plan)" on a right axis
    of the heat chart next to the measured frequency of the last 24 h, and a column "Hz" in the
    table.
- **Speicher** (0.68.0, with `storage_mode` shadow or active; "off" shows only the explanation)
  - Plan jetzt: savings, cost with and without storage ((0.75.0) and "Kosten nur Heizkurve"),
    starts, longest run, planner, plan change
    now, the median plan change and the withdrawn starts over 24 h;
  - four charts of the newest plan: heat (with hot water, fireplace and PV surplus), price and the
    heat limits; room with the band lines; screed and expected supply (the diamond is the supply
    sent now); outdoor temperature and COP. Captions say where the prices and the heat limits come
    from; (0.72.0) the heat chart has the planned compressor frequency on a right axis (a
    simulation shows its own and, dashed, the current plan's);
  - Simulation (through Home Assistant only): the three band values, the profile Sparsam 0 % /
    Ausgewogen 3 % / Ruhig 8 % / Eigene (`storage_cost_tolerance_pct`) and, under "Erweitert",
    the soft-start ramp and the minimum run, within fixed limits (0.82.0: the five € weights left
    the form; they stay expert options). "Simulieren" recomputes the current plan with these values (same
    forecasts and prices) and draws it over the plan (current plan dashed); each run adds a row to
    the runs table. While a simulation is shown the page does not refresh. "Übernehmen" (asks
    first) writes the six options, "Zurücksetzen" goes back to the plan;
  - Erwartete Ersparnis je Plan over 24 h to 14 days (each plan's next 24 h; rows logged before 0.106.2 with a
    longer plan are converted to one day);
  - COP-Kennfeld: the learned COP loss per kelvin of supply, the points outdoor × supply coloured
    by COP (size = hours), and "Aus dem Verlauf neu lernen";
  - Plan gegen Wirklichkeit over 24 h to 14 days: room error after 1, 3 and 6 h, time in the band,
    heat planned against delivered, the charts and the table per day; "Nachspielen" replays the
    range on the model (storage plan against controller C without storage) in the background and
    shows its progress and the result; "Automatisch abstimmen" (0.82.0) replays it with four
    tolerances and recommends one, "Übernehmen" stores it.
- **Modell & Fit**
  - the control loop as a block diagram with live values: inputs → storage plan → controller C →
    degree-minute steering → heat pump → screed → room → observer, with the dashed feedback to
    the plan;
  - tapping a block shows its details and a 24-h chart;
  - (0.73.0) ③ GM-Steuerung and ④ Wärmepumpe explain "So entsteht die Frequenz" step by step:
    the plan's net heat and the gross heat while the compressor runs (defrost factor), the minute
    controller's trim, the frequency the profile gives with the learned correction, the icing
    correction (evaporator against outdoor, heat lost in %, the extra Hz and the step limit of
    2 Hz per cycle), the hold, the measured frequency and the plan's frequency for this hour;
  - nightly fit (0.66.0): the last run in words, data basis, next run, which parameter set the
    controller uses, "Fit jetzt starten", the parameter sets (fixed, fitted, last proposal) with
    the changes, and the previous runs (to expand);
  - fit window comparison (0.66.0): the fit over `two_node_fit_window_days` against the fit over
    all heating days, with "Vergleich neu rechnen", "Ganzen Zeitraum verwenden" and "N Tage
    behalten" (the last two change `two_node_fit_use_import`);
  - log evaluation (0.66.0): pick 24 h to the whole log, press "Auswerten": accuracy, comfort,
    states and the comparison in words, all numbers to expand;
  - export (0.66.0): pick the log range and download the analysis ZIP. It holds the options, so
    it is offered only through Home Assistant.
  - The start data (`two_node_seed.csv.gz`) are uploaded on the Einstellungen page (0.67.0; since
    0.94.0 through the one upload of *Alte Messwerte importieren*).
  - Gelernte Einflüsse (0.69.0): the switched circuits (state, open share, learned branch and
    return effect, the hourly open share) and the daily profile of the unexplained heat (with
    whether it is used, and the hourly values); since 0.95.0 also the sun protection over the day
    and the household over the day, when their sensors are set;
  - "Was bedeuten die Begriffe?" (0.69.0): the glossary.
- **Statistik** (0.75.0): chips Tag · Monat · Jahr; KPIs of today / this month / this year in two
  rows, *Heizen* (heat, electricity, TAZ/MAZ/JAZ Heizen, costs with the mean price, nur Heizkurve,
  ohne Speicher with the savings) and *Warmwasser* (heat, electricity, TAZ/MAZ/JAZ Warmwasser,
  costs with the mean price); a chart of heat and electricity with one performance-factor line each
  for heating and hot water; a cost chart (actual heating and hot water as separate bars, nur
  Heizkurve, ohne Speicher); the table per period with heating and hot-water columns (no totals);
  the button *Statistik neu berechnen*. See "Statistics".
- **Verlauf** (0.64.0)
  - range chips 6 h · 24 h · 3 T · 7 T (the choice is remembered in the browser);
  - cards: room mean and span, mean distance to the target, heat delivered for heating (hot-water
    heat shown apart, 0.75.1), outdoor span;
  - one chart with two panels on one time axis (pinch or scroll to zoom):
    - room, target, planned room and outdoor temperature (right axis);
    - supply set by FloorTwin, measured supply, screed, the screed target of controller C (only
      where no storage plan ran) and the planned screed.
  - Planned values belong to the end of their hour and are drawn 1 h later, as before.
- **Wärmepumpe** (0.64.0)
  - compressor profile: kind, steady hours, classes, the fitted formula, measured classes with
    the fitted curve per temperature, a table per temperature (frequency range, heat, the plan's
    largest gross and net heat, stages) and the smallest continuous heat against
    `hp_min_heat_kw`;
  - frequency distribution as a heat map per temperature class (the stages stand out);
  - frequency limit (with `hp_freq_limit_enabled`): (0.71.0) the current state in a few paragraphs
    (limit and why, icing, minute controller, last comparison with the measurement, learned smallest
    frequencies), learned values, limit against real frequency,
    wanted / predicted / measured heat, (0.72.0) "Plan-Hz" (the plan's frequency for the current
    hour) in the limit-against-real-frequency chart, icing and the minute controller's trim, profile against
    measurement, icing against heat, the correction per 2-K range and the smallest frequency per
    outdoor temperature (0.111.1: points = learned, line = what the plan uses, with the step at
    `hp_freq_limit_low_zone_above_c`);
  - defrost (air source): cycles, defrosts, duration, countdown, the learned thresholds, the net
    factor per frequency and outdoor range, and the full table.
  - "Lernen und Zurücksetzen" (0.70.0, through Home Assistant only): "Verdichterprofil jetzt aus
    dem Verlauf lernen" and (air source) "Abtau-Profil aus dem Verlauf lernen" read the Home
    Assistant history in the background (a status line shows progress and the result; the
    nightly learning stays as it was); "hp_min_heat_kw = X übernehmen" appears when the profile's
    smallest continuous heat differs by 0.1 kW or more and writes it to the options (the value is
    computed on the server); "Frequenzkurve der Wärmepumpe geändert?" forgets the learned
    frequency distribution after ticking the box (the heat-per-frequency curve stays).
- **Heizkreise** (0.65.0)
  - phase, revision, last run and the key figures: spread at night, mean against the target,
    energy balance, valid nights;
  - the recommendation, when it is current: spread now and after, supply change, sum of flows,
    the circuits to change (with "expected at the end" once the coupling is learned), the order,
    the pump hint, and the expected room temperatures;
  - the rooms table;
  - each regulated room's deviation from the mean per night, with lines at new valve
    revisions;
  - one table per distributor;
  - the nights and the revisions (to expand).
  - "Bearbeiten" (0.67.0, through Home Assistant only): enter a new valve reading, choose the
    goal, lock nights with a note, and edit the setup (rooms, distributors, circuits, pump and
    night window) as tables or load it from a CSV; "Als CSV herunterladen" gives the setup in
    the same CSV format.
  - "Import und Export" (0.70.0, through Home Assistant only): "Heizkreis-Daten exportieren (ZIP)"
    (setup, revisions, every night, means, recommendation and a README); "Mit Rohdaten aus Home
    Assistant laden" builds a second ZIP with the 5-min history of every sensor per evaluated
    night in the background and offers it when done. Import: upload CSV files of the room, return
    and supply sensors (also .gz / .zip; files in `import/files` of the data import appear too and
    are only deselected, never deleted), "Dateien einlesen", assign each series to a sensor,
    "Übernehmen und Nächte auswerten", "Import zurücknehmen"; "Ausgangsstand gilt seit" sets the
    day from which the first revision applies.
- **Warmwasser** (0.65.0, with `dhw_plan_enabled`)
  - cards: tank top and load temperature, status and reason, need, today's charges and the
    window;
  - "Weitere Ladung heute planen", or "Anforderung zurücknehmen" while one is requested; a
    disabled button says why;
  - learned values (rate, COP, volume, charges) and the cooling per hour of day;
  - "Warmwasser kalibrieren";
  - the tank over the last 48 h with past charges and the planned charge.
- **Kamin** (0.73.0, was on Übersicht): fire now (burns / embers / out, heat into the room,
  temperature, expected remaining heat), a chart of the last 24 h (fire heat, fireplace
  temperature) with the heat the plan still expects, what was learned, the typical course of a fire
  and "Kamin neu lernen" (starts the nightly fit now). Without `fireplace_temp_entity` a short
  explanation.
- **Einstellungen** (0.67.0)
  - Order (0.113.1): the expert settings first (view *Experte*), then the cards below, folded; a card or group stays as
    you left it, also after saving. While the setup check has open points or no fit exists yet, the setup comes first.
  - Einrichtung prüfen (0.94.0): the setup check with the sensor picker (see "Setup check");
  - Einrichtung: the house data form with a live preview (parameters new / current / fitted,
    plausibility checks, heating curve and heat load, step response); "Übernehmen" writes the
    start values to the options and sets `two_node_params_source` to `auto`;
  - Alte Messwerte importieren: upload files (up to 1 GB each), delete them, "Analysieren", assign a
    sensor, factor and weight per column, the substitute sensors and filters, "Speichern" /
    "Übernehmen" (after ticking "Ja, alle Berechnungen neu lernen") / "Import entfernen", then
    the job's steps, the applied sensors and the days per month;
  - "Vergessen abschalten" while the COP map still forgets old data;
  - start data for the nightly fit (`two_node_seed.csv.gz`): uploaded through the same upload
    (recognised, 0.94.0), listed and deleted in that card.
  - While a form has unsaved changes the page does not refresh by itself; "Verwerfen" drops
    them.

Buttons (0.65.0): "Jetzt auswerten" (Heizkreise), "Weitere Ladung heute planen" /
"Anforderung zurücknehmen" and "Warmwasser kalibrieren" (Warmwasser); (0.66.0) "Fit jetzt
starten", "Vergleich neu rechnen", "Ganzen Zeitraum verwenden" and "N Tage behalten" (Modell & Fit);
(0.67.0) the forms on Einstellungen and Heizkreise and the file uploads; (0.68.0) "Simulieren",
"Übernehmen", "Aus dem Verlauf neu lernen" and "Nachspielen" (Speicher); (0.69.0) "Kamin neu
lernen" (Übersicht); (0.70.0) learning, `hp_min_heat_kw` and the frequency reset (Wärmepumpe), the
balancing import and export (Heizkreise).
- They leave a request that the next control cycle picks up, store what the form shows, or (for
  reading the Home Assistant history) start a background job whose status line shows the result.
- The buttons that change an option ask for confirmation first.
- They only appear when the dashboard is opened through Home Assistant; on port 8099 there are
  none.

Fireplace (0.63.2, with `fireplace_temp_entity`), shown while a fire burns or still gives heat:
- a pill "Kamin an" in the header;
- a Kamin box in the energy flow with its heat into the room;
- a Kamin card (temperature, kW, expected remaining kWh and hours);
- a sentence in "Warum?";
- in "Heute geplant" and on the Plan page the expected fireplace heat is stacked in yellow on the
  heat bars, the past fireplace heat on the measured heat; the plan table gets "Kamin kW";
- on the control loop the input block shows the fire's kW.

The page refreshes every minute, energy flow and cards every 15 s.

**Port 8099**
- Off by default since 0.101.0. To switch it on, open the add-on's *Configuration → Network* and
  enter `8099` (or another free port). The same dashboard then also runs at
  `http://<home-assistant>:8099`, for a wall tablet or a browser bookmark.
- There is **no login**: everyone in your home network can read it, including when you are usually
  at home and how warm the rooms are.
- It is **read-only**: buttons, forms, uploads and the downloads that hold the options or the
  house data are reachable only through Home Assistant.
- To switch the port off, clear the port field there.

## Room models and weighted control (0.84.0, Diagnose → Räume)
The house model, its fit and the observer stay on the reference sensor (`indoor_temp_entity`).
On top of it, every room of the circuit setup (*Diagnose → Heizkreise*) that has a sensor gets a
first-order model of its **deviation** from the reference, d = T_room − T_ref, per 10-min step:

d(t+1) − d(t) = a·d + b_fire·fire + b_pv·PV [kW] + b_heat·heat [kW] + b_out·(T_out − T_ref) + k

With a **PV split** (0.86.0) the PV term is b_pv_am·PV before local noon (Home Assistant's time
zone) and b_pv·PV after it.

- **Learning** (nightly with the fit, not in mode `off`): the room sensors' history (60 days,
  `rooms_grid.csv.gz`) against the fit store; values more than 0.15 K away from the 70-min median
  are dropped (shower, airing); hot-water rows are left out. Robust least squares (Huber), rows
weighted 0.5^(age / 14 days) so recent days count more (0.86.0);
  τ = −1/(6·a) h is limited to 2–48 h. **Validation:** 3-h simulation from every 30-min start of
  the last 7 days against "the deviation stays as now"; a model is **accepted** with at least 50
  starts and an error at least 2 % lower (0.86.0; before: no larger). Each room is fitted with one
  PV coefficient and with the PV split; the split is kept only when its error is at least 2 %
  lower (`pv_split`, `pv_am_k_per_h_kw`, `mae3h_split` in `rooms_model.json`). An accepted model is then fitted once more on all rows, so the last
  7 days count too (0.85.2, `refit_all`); the shown validation errors stay those of the hold-out
  run. A room without an accepted model keeps its current deviation in the
  forecast. Stored in `rooms_model.json` with `version` 2 (0.85.1); a file of another version is
  ignored until the next fit. Units: the fit store has heat `P` in kW and `PV` in W (→ kW).
  Each model keeps the 1st/99th percentile of its training inputs (`x_lo`, `x_hi`); live inputs
  are clipped to that range, and a forecast deviation moves at most ±3 K from its start value
  (0.86.0; 0.85.1 clipped the absolute deviation, which forced a room 3.7 K below the reference
  to −3 K and failed its validation).
- **Live** (every cycle): the measured deviation is filtered (gain 0.3, innovation clipped to
  ±0.2 K, so a shower hardly moves it) and forecast over the plan horizon with the PV and
  outdoor forecast, the fireplace course and the previous plan's heat. The state
  (`rooms_live` in `floortwin_state.json`) restarts at the measurement when a new model is
  learned, and when the measurement stays more than 0.5 K away for 6 cycles in a row (≈ 30 min;
  0.85.2) – since 0.87.5 only when those last 6 measurements are steady (standard deviation
  < 0.05 K), so a level change snaps but a shower or airing that lasts an hour does not. Each room
  keeps its last 6 measured deviations in `hist`.
- **Weights** (0–5, *Diagnose → Räume*, `rooms_weights.json`): default 1 for a room with role
  regulate or passive, 0 for low_priority and ignore.
- **Offsets** (0.85.0, ±2 K in 0.05-K steps, *Diagnose → Räume*, `rooms_offsets.json`): each
  room's own offset to the global target; the room is on target at target + offset. Default: the
  circuit setup's `target_offset_k` (the balancing keeps using that one). The row block `rooms`
  has per room `room_target` and `error_k` (T_room − target − offset) and `weighted_error_k` =
  Σ w·(T_i − target − off_i) / Σ w from the measurements. Since 0.87.5 the block also has the
  smoothed values the control uses: per room `temp_smooth` (reference + filtered deviation) and
  `error_smooth_k`, and `weighted_mean_smooth` / `weighted_error_smooth_k` – the control holds
  the smoothed weighted error at 0. *Diagnose → Räume* shows the smoothed values first and the
  measured ones beside them.
- **Target for the reference:** target_ref(t) = target − Σ w·(d̂(t) − offset) / Σ w, limited to
  ±`room_control_max_shift_k` (default 0.5 K). With the fireplace burning, a high bath weight and a
  low living-room weight raise target_ref: the heat pump keeps heating. One heat pump and one
  supply temperature cannot hold every room: the weights set the trade-off.
- **`room_control_mode`:** `off` – nothing learned or computed; `shadow` (default) – learned,
  shown and published as `sensor.floortwin_room_weighted`, control unchanged; `active` – controller
  C uses target_ref(now), the storage plan moves its band edges and the comfort term per step
  (`storage.plan(target_shift=…)`, result `target_shift_k`; since 0.95.5 the baseline "ohne
  Speicher" and with it the savings use the same shift – `loadforecast.simulate_heat(target_shift=…)`
  – only the heating curve keeps the plain target), the comfort start uses target_ref(now). The band
  in the plan chart follows the target of each hour (history: `target_eff`, plan: target +
  `target_shift_k`); since 0.95.6 the PV band (target + cheap … target + PV offset) is drawn on top
  in yellow in the hours with PV surplus, in the plan chart and in the room chart of the storage page. The cycle row has the block `rooms`.
  The page switches the mode with the buttons *Aus*, *Nur anzeigen (shadow)*, *Regelung aktiv*.
- **Input for the hydraulic balancing** (0.87.0, option `balance_room_source`, `nights` default |
  `room_model`): nightly the room models also store, per room and local day of the last 21 days,
  the daily mean of the room temperature (`day`), the same with the fireplace and sun response of
  the room's own model removed (`corr`: e(t+1) = (1 + a)·e(t) + b_fire·fire + b_pv(am/pm)·PV,
  subtracted), and the night value as the balancing takes it (`night`, 02–06 h without a fire in
  the 3 h before); a day counts with ≥ 12 h of usable rows (`balance_input` in
  `rooms_model.json`). Per room the source with the smaller day-to-day scatter (std of the daily
  difference / √2) is chosen: `corrected` or `day` – all rooms stay on a whole-day basis, no mix with
  nights. With `room_model` the balancing replaces each room's temperature in its summary by the
  mean over the whole days after the current revision's settle time (`balance.with_room_temps`;
  bias, bias to the mean and spread anew; `room_source` per room, `temp_nights` kept); with fewer
  than 3 days for a regulated room the nights stay (`room_source_note: too_few_days`). The heat per
  circuit still comes from the nights. *Diagnose → Räume* shows night, day and corrected means,
  their scatter and the source, with buttons to switch. The table needs the first room fit after
  the update (night run or *Fit jetzt*); until then (0.87.1) the card says so, and also when the
  room mode is `off` or no whole day has passed since the last flow change.
  Owner's data (34 days to 18.12.): mean scatter nights 0.22 K, chosen day sources 0.17 K; WZ 0.32 →
  0.18, Bad OG 0.67 → 0.22 (showers at night), Küche 0.22 → 0.14; AZ (0.14 → 0.24) and SZ (0.23 →
  0.37) are quieter at night.
- **Owner's data (Oct–Nov 2026, offline):** all 11 rooms accepted; fireplace +0.12 K/h WZ,
  +0.07 K/h Küche, −0.03 / −0.02 K/h Bad EG / Bad OG; PV −0.015 / −0.009 K/h per kW in the
  baths; τ 8–16 h (AZ 37 h); 3-h error Bad EG 0.084 K against 0.115 K constant.

## Dashboard pages and options since 0.81.0
- **Pages:** five main pages – Übersicht (Overview), Plan & Speicher (Plan & storage: the Plan and
  Speicher pages below, one after the other), Statistik (Statistics), Wärmepumpe & Warmwasser
  (Heat pump & hot water), Einstellungen (Settings) – and a **Diagnose** (Diagnostics) menu with
  Verlauf, Heizkreise, Kamin, Modell & Fit and (0.84.0) Räume. Old addresses (`#/speicher`, `#/warmwasser`) open
  the new page. `/api/meta` lists the installation's `features` (fireplace, dhw, nibe_gm,
  freqlimit, defrost, wind, valves, price_sensor); the Kamin page and the hot-water card and part
  are hidden without their sensors.
- **Savings:** one headline number, *Ersparnis gegenüber normaler Regelung* (plan against
  controller C without storage). The heating-curve comparison is in a collapsed *Details* block; a
  negative value carries a short reason.
- **Labels:** "Regler C" is shown as "Regelung (C)", "GM" as "Gradminuten (GM)".
- **Options:** the add-on's Configuration tab lists only `config.BASIC` (26 options). All other
  options are optional in the schema (`type?`), so Home Assistant hides them under "Show unused
  optional configuration options" and FloorTwin uses its defaults. **Einstellungen →
  Experteneinstellungen** lists them in groups with help text, value and default; *Speichern*
  writes changed values through the Supervisor, *Auf Standard aufräumen* removes saved expert
  values that equal their defaults.
- **Price sensor (`price_entity`):** instead of `tibber.get_prices`, the prices are read from a
  sensor's attributes: Nord Pool `raw_today` / `raw_tomorrow` (`start`, `value`), EPEX Spot `data`
  (`start_time`, `price_per_kwh`), Octopus Energy `rates` (`start`, `value_inc_vat`), or generic
  `prices` / `forecast` / `today` / `tomorrow` lists with a start (`start`, `start_time`,
  `startsAt`, `from`, `valid_from`, `period_start`, `time`) and a price (`price_per_kwh`, `price`,
  `value_inc_vat`, `value`, `total`, `price_ct_per_kwh`). `unit_of_measurement` in ct, c, p, øre
  per kWh divides by 100, per MWh by 1000. Times without a zone get the home time zone.
  15-minute and (0.133.1) half-hourly prices are merged to hours as with Tibber. The storage page names the
  sensor as the source.

## Dashboard: navigation and refresh
The pages refresh every minute; header, energy flow and cards of the overview every 15 s (0.120.0). Measured values come from
Home Assistant's states now (cached 10 s; after a failed request the last cycle's values for 30 s), also as the last point of
the charts. The limit in force and the account of the running heating window come from `live.json` (written by the minute loop,
used up to 3 min). Plan, targets, screed, smoothed room values and reasons are those of the newest cycle. A page stays as it is while a form has unsaved changes, an input
has the focus, or (Speicher) a simulation is shown. The previous Streamlit dashboard ("Altes
Dashboard") was removed in 0.71.0; everything it did is on the pages above.

## Dashboard: the screed value
"Estrich" on the dashboard (Übersicht, Verlauf, the control loop) is the observer's estimate of the mean temperature of the
whole screed mass, not a sensor. While heating it is about return + s0 (s0 from the fit, e.g.
−0.4 K). Without heating the model keeps computing, while the return sensor only measures the
standing water in the pipe, so the two can differ by some tenths.
While the storage plan runs, the screed target ("Soll") is the plan's screed at the end of the
current hour; controller C's slab target is shown when C controls.

## Dashboard: export for analysis
The card "Export für die Analyse" (page Modell & Fit, through Home Assistant only) builds one ZIP:
`state/` (the raw files above plus the 10-min grid `grid.csv.gz`), `options.json` (effective
options), `log/cycles.jsonl` and `log/cycles_flat.csv` (cycle log of the chosen period),
`tables/` (current storage plan per hour, compressor profile, planner min/max heat per outdoor
temperature, defrost profile bins, COP line, COP map) and `README.txt` (what each file is and where
FloorTwin uses it). It holds no tokens or passwords. The log is written row by row (0.133.2), so the whole log (40 MB) needs about
10 MB of memory instead of 400.
