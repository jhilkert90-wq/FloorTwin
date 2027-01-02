# FloorTwin

**[Diese Anleitung auf Deutsch](https://github.com/jhilkert90-wq/FloorTwin/blob/main/floortwin/DOCS.de.md)**

FloorTwin controls underfloor heating with a heat pump. It keeps a small digital twin of your
house: the **room** and the **screed** (the concrete slab with the heating pipes). From the
weather, the sun, the electricity price and the heat pump's efficiency it works out how much
heat the floor needs, and when that heat is cheapest. It then sends a supply temperature
(outlet setpoint) that an automation of yours passes to the heat pump.

This page is the short guide. Every detail (formulas, all options, every sensor) is in the
[full reference](https://github.com/jhilkert90-wq/FloorTwin/blob/main/docs/REFERENCE.md).

## What FloorTwin does
- **Holds the room on target.** It estimates the screed temperature every few minutes and
  computes the supply temperature that brings the screed, and with it the room, where it has to
  be. This is the *normal control* ("Regelung (C)" on the dashboard).
- **Uses the screed as a heat store.** The slab holds many hours of heat. With prices, PV
  surplus and the heat pump's efficiency (COP) per hour, the *storage plan* heats more in cheap or
  sunny hours and less in expensive ones, always inside a comfort band around your target.
- **Learns by itself.** Every night it refits the model from the Home Assistant history: heat
  loss, storage, sun, fireplace, defrosts, the PV forecast's timing and how much of the forecast
  PV really arrives in each hour of the day. A new set is only taken when
  it predicts the held-out days better.
- **Works with any heat pump.** NIBE-specific parts (degree minutes, compressor frequency limit,
  defrost data) are optional and stay off while their sensors are empty.

## What it needs
- **System:** 64 bit, `aarch64` or `amd64`, with Home Assistant OS or Supervised.
- **Memory:** about 550 MB at most, during the nightly run (measured). Leave 1 GB free; 2 GB in the device
  are the lower limit, 4 GB are comfortable (estimated).
- **Disk:** about 600 MB for the add-on (estimated), its data stay below 100 MB.
- **Computing power:** on a processor slowed down to a quarter of a server core a control cycle took 0.1 s,
  the storage plan 1.5 s and the nightly run 2 minutes (measured there, not on a small device). Leave
  `storage_horizon_hours` at 24 on a slow device: a plan over 48 h took 15 s and twice the memory.

## First setup
**Guided setup (0.103.0, under trial):** switch it on under **Entwicklung → Geführte Einrichtung** (view
*Experte*). It then stands on top of **Einstellungen** and leads through the steps below: sensors, house
data, supply limits, the heat pump (0.125.0: degree minutes, smallest and largest output, frequency limit), extras, the automation with your own entities ready to copy, and the switch between
shadow and active. The switch checks everything needed first and works from the next cycle.

1. **Install** the add-on and set the sensors, either in the **Configuration** tab (it shows only
   the basic options, see below) or on the dashboard: **Einstellungen → Einrichtung prüfen** lists
   the entities of Home Assistant that fit (the likely ones first), has a search field and saves
   your choice into the same configuration. Since 0.102.0 every sensor FloorTwin reads can be
   picked there: the required ones on top, the others by topic under *Weitere Sensoren
   (freiwillig)*, where you can also stop using one. Set at least:

   | Option | What |
   |---|---|
   | `indoor_temp_entity` | room temperature (the mean of the rooms) |
   | `target_indoor_temp_entity` | room target, e.g. an `input_number` |
   | `outdoor_temp_entity` | outdoor temperature (the weather entity only bridges an outage) |
   | `outlet_temp_entity` | supply temperature of the floor loop |
   | `inlet_temp_entity` | return temperature, needed to learn the house |
   | `thermal_power_entity` | heat output, if you have a heat meter; without it heat = flow × spread, so set `flow_rate_entity` or the flow in the setup |

   **Which room sensor?** FloorTwin learns the house from exactly one sensor, the one in `indoor_temp_entity`. The storage
   plan and controller C both use it.
   - A good choice is the mean of several rooms or a single sensor in a hallway, away from direct sun, a fireplace, draughts and
     the floor-heating manifold. In a test house the model predicted the room temperature as well with a hallway sensor as with
     the mean.
   - The living room alone is a stopgap. Fireplace, sun and people act on it directly: in the test house the error of the
     forecast was twice as large (0.24 instead of 0.12 K after 8 hours), and while the fireplace burns the other rooms easily
     get too cool. A second sensor in a quiet room, averaged with the first, already helps a lot.
   - Rooms whose comfort matters to you get their weight under **Diagnose → Räume**. They count that way without disturbing
     the house model.
   - If you change the sensor later, FloorTwin learns the house again from the new sensor's history in Home Assistant.

   Units are read from each sensor (W or kW, °C or °F, l/min or m³/h); time zone and currency
   come from Home Assistant's general settings.
2. **Check the setup.** **Einstellungen → Einrichtung prüfen** (0.94.0) marks each point green,
   blue (a note), yellow or red, with one sentence of what to do:
   - each required sensor: set, found in Home Assistant, available, unit known, value plausible
     (room and target 10 … 30 °C, outdoor −40 … 45 °C, supply and return 5 … 70 °C, thermal power
     −20 … 50 kW); an optional one that is set gets the same check, and a note when FloorTwin
     cannot read it, e.g. a PV forecast without the attribute `watts` (0.102.0);
   - the weather entity (without it the plan has no outdoor forecast);
   - supply and return swapped (supply colder than the return in most heating cycles of 24 h);
   - the flow the model uses against heat output and spread (more than 15 % apart: yellow), and a
     missing hot-water status, without which a charge counts as space heating (0.98.0);
   - the model: learned, start values, or yellow while it is still the reference house or a sensor
     is missing that the nightly fit needs; the age of the last control cycle, the mode;
   - the output to the heat pump (step 5) and, while it still runs, the legacy add-on.

   A red point also shows on the **Übersicht** as a card *Einrichtung · n offen*.
3. **Start in shadow** (`mode: shadow`, the default). FloorTwin only computes and writes its own
   `sensor.floortwin_*` sensors; nothing goes to the heat pump. On **Einstellungen → Einrichtung**
   enter a few house data (heat load, floor area, screed thickness, floor covering). This gives
   the first model values; the nightly fit refines them. Do not skip this step: until the first fit
   FloorTwin would compute with the reference house. Old measurements (InfluxDB, the Home
   Assistant history, wide tables or a FloorTwin fit grid) go into **Alte Messwerte importieren**
   on the same page. Home Assistant's own values always come first; the import only fills the time before.
   The page warns when both do not fit, for example because an old export lacks a second inverter.
   Tables saved by Excel (semicolons or tabs, UTF-8 or UTF-16) and values in °F work too; a file that cannot be read
   is named and left out, and an import cut off by a restart of the add-on runs once more (0.133.1).
   With the checklist *Wofür der Import zählt* there (`import_areas`, on by default since 0.142.0) you choose: house model, PV,
   heat pump, hot water, fireplace, statistics. A separated area learns from Home Assistant alone, at most 60 days back.
4. **Watch for a few days.** Compare `sensor.floortwin_outlet` with your heating curve. The page
   **Diagnose → Modell & Fit** shows how well the model predicts the room.
5. **Go active.** Set `mode: active`. FloorTwin then writes the supply setpoint to the sensor
   `target_outlet_temp_entity` (default `sensor.ml_vorlauftemperatur`). It does not write to the
   heat pump itself: an automation passes the value on. `clamp_min_abs` and `clamp_max_abs` are
   hard limits that are always applied last. Example automation – replace
   `number.heat_pump_supply_setpoint` with your heat pump's supply setpoint entity (for an
   `input_number` use `input_number.set_value`) and `sensor.outdoor_temperature` with your outdoor
   sensor:

   ```yaml
   alias: FloorTwin supply setpoint to the heat pump
   mode: restart
   triggers:
     - trigger: state
       entity_id: sensor.ml_vorlauftemperatur
     - trigger: state
       entity_id: sensor.floortwin_status
       attribute: last_updated
     - trigger: homeassistant
       event: start
     - trigger: time_pattern
       minutes: "/10"
   variables:
     max_age_min: 45       # silent = no sign of life for this long
     age_min: >-
       {% set at = as_timestamp(state_attr('sensor.floortwin_status', 'last_updated'), none) %}
       {{ ((as_timestamp(now()) - at) / 60) | round(0) if at is not none else 9999 }}
     floortwin_mode: "{{ state_attr('sensor.floortwin_status', 'mode') }}"
   actions:
     - choose:
         # FloorTwin is alive and controls: pass its value on
         - conditions: >-
             {{ age_min | float < max_age_min and floortwin_mode == 'active'
                and has_value('sensor.ml_vorlauftemperatur') }}
           sequence:
             - action: number.set_value
               target:
                 entity_id: number.heat_pump_supply_setpoint
               data:
                 value: "{{ states('sensor.ml_vorlauftemperatur') | float | round(1) }}"
       # FloorTwin is silent or in shadow mode: the learned heating curve at the outdoor temperature
       # of now. When silent, wait 5 minutes first (Home Assistant may just have started; a new value
       # restarts this automation). The numbers in float(...) only count if the curve or the outdoor
       # sensor is missing.
       default:
         - delay:
             minutes: "{{ 0 if floortwin_mode == 'shadow' else 5 }}"
         - variables:
             outdoor: "{{ states('sensor.outdoor_temperature') | float(-5) }}"
             at_0: "{{ state_attr('sensor.floortwin_heating_curve', 'supply_at_0') | float(30) }}"
             rise: "{{ state_attr('sensor.floortwin_heating_curve', 'rise_per_k') | float(0.3) }}"
             lowest: "{{ state_attr('sensor.floortwin_heating_curve', 'lowest') | float(20) }}"
             highest: "{{ state_attr('sensor.floortwin_heating_curve', 'highest') | float(35) }}"
             curve_c: "{{ ([lowest, at_0 - rise * outdoor, highest] | sort)[1] | round(1) }}"
         - condition: template
           value_template: >-
             {{ (states('number.heat_pump_supply_setpoint') | float(0) - curve_c) | abs > 0.4 }}
         - action: number.set_value
           target:
             entity_id: number.heat_pump_supply_setpoint
           data:
             value: "{{ curve_c }}"
   ```

   The time trigger writes the value again every 10 minutes, in case the heat pump lost it. While
   FloorTwin is silent or in shadow mode it lets the supply follow the outdoor temperature.

   So with this automation switched on, the heat pump follows FloorTwin's heating curve already in
   shadow mode: a good test of the connection before you go active. Leave the automation off while
   something else controls the supply (your own heating curve, the legacy add-on).

   A second automation tells you once when FloorTwin goes silent:

   ```yaml
   alias: FloorTwin is silent
   mode: single
   triggers:
     - trigger: template
       value_template: >-
         {% set at = as_timestamp(state_attr('sensor.floortwin_status', 'last_updated'), none) %}
         {{ at is none or as_timestamp(now()) - at > 45 * 60 }}
     - trigger: homeassistant
       event: start
   actions:
     - delay: "00:10:00"
     - condition: template
       value_template: >-
         {% set at = as_timestamp(state_attr('sensor.floortwin_status', 'last_updated'), none) %}
         {{ at is none or as_timestamp(now()) - at > 45 * 60 }}
     - action: notify.mobile_app_my_phone
       data:
         title: "⚠️ FloorTwin is silent"
         message: >-
           The heat pump now follows the learned heating curve
           (supply {{ states('number.heat_pump_supply_setpoint') }} °C). Please check the add-on.
   ```

   Does your heat pump get its frequency limit from FloorTwin, through `hp_freq_limit_control_entity` or through an
   automation of your own with `sensor.floortwin_compressor_max_hz`? Then add these lines above
   `- action: notify…` (0.133.1). Otherwise the last limit stays in the heat pump while the add-on is stopped, and
   on a cold day it can then be too low. The entity is the one of your heat pump, the value your
   `hp_freq_limit_max_hz`:

   ```yaml
     # FloorTwin is silent: lift its last frequency limit, else it stays in the heat pump
     - action: number.set_value
       target:
         entity_id: number.heat_pump_max_frequency
       data:
         value: 120
   ```

   Is it an automation of your own that passes the limit on? Then add these lines at the very end as well, below the
   message (0.134.0). `sensor.floortwin_compressor_max_hz` often has the same value as before when FloorTwin is back.
   Your automation then sees no change, and the heat pump goes on without a limit:

   ```yaml
     # FloorTwin is back: its limit counts again
     - wait_template: >-
         {% set at = as_timestamp(state_attr('sensor.floortwin_status', 'last_updated'), none) %}
         {{ at is not none and as_timestamp(now()) - at < 45 * 60 }}
     - action: number.set_value
       target:
         entity_id: number.heat_pump_max_frequency
       data:
         value: "{{ states('sensor.floortwin_compressor_max_hz') | int(120) }}"
   ```

   **Why the age check (0.98.0):** when the add-on stops or hangs, `sensor.ml_vorlauftemperatur`
   keeps its last value. An automation that only copies it would send that value for days, also
   when it gets colder. `sensor.floortwin_status` carries `last_updated` from every cycle, also
   while hot water runs or a sensor is missing.

   **The learned heating curve (0.100.0):** `sensor.floortwin_heating_curve` is the supply that
   holds your target at the current outdoor temperature, without sun, fireplace and storage plan.
   It is computed from the learned house in every cycle, and its attributes describe the whole
   line: supply = `supply_at_0` − `rise_per_k` × outdoor temperature, between `lowest` and
   `highest` (your `clamp_*` limits). With MQTT the sensor keeps its value while the add-on is
   stopped and after a restart of Home Assistant. Without MQTT it is gone after a restart of Home
   Assistant until FloorTwin runs again; only then do the numbers in `float(...)` count. Best copy
   your own values from the sensor's attributes there once.

   **The mode check (0.101.0):** back in shadow mode FloorTwin stays alive but no longer writes
   `sensor.ml_vorlauftemperatur`, which keeps its last value. The automation therefore only passes it
   on while `sensor.floortwin_status` has the attribute `mode: active`.

   **Using an older version of this automation? Please replace it.** Without `floortwin_mode` it
   keeps sending the last supply after a change from active to shadow; the one with a fixed fallback
   temperature does not follow the weather.

   Also switch on **Watchdog** on the add-on's page in Home Assistant: the Supervisor then restarts
   FloorTwin when its control loop has been silent for 45 minutes (`/api/health`). An unreachable
   Home Assistant does not count as silent.

   Then set the expert option `hp_supply_setpoint_entity` to the heat pump's setpoint as a
   sensor. The setup check compares it with FloorTwin's value: green when it is within ±1 K in at
   least 80 % of the last two hours of sending cycles, yellow otherwise.
6. **Optional: storage.** Set `storage_mode: shadow` to see the plan without using it, then
   `active` to let it move the heat to cheap hours. You can also switch in the dashboard, on top of the page
   **Einstellungen** under *Wer steuert die Heizung?* (0.124.0): *Speicherplan* is `active`, *Regler C* is `shadow`,
   *Regler C ohne Speicherplan* is `off`. While controller C heats, the charts and the hours on **Übersicht** and **Plan &
   Speicher** show its own forecast; the storage plan is drawn only as a comparison (0.125.0).
7. **Degree minutes (0.125.0).** A heat pump like the NIBE starts and stops by degree minutes. If your start sensor
   (`hp_start_estimate_entity`) has the attributes `gm_start`, `gm_stop` and `gm_aux_start_difference`, FloorTwin uses them.
   For a value that it does not have, set `hp_gm_start`, `hp_gm_stop` and `hp_gm_aux_start_difference` as in the heat pump's
   menu. `hp_gm_start` 0 means unknown.

Safety: FloorTwin never sends while the legacy add-on **ML Heating Underfloor** is still active
(it watches `sensor.ml_heating_state`). To go back, stop FloorTwin and start the legacy add-on;
both write the same shared sensors.

## The dashboard
Five main pages, plus a **Diagnose** menu for the details. Pages and cards for parts you have
not set up (fireplace, hot water, NIBE degree minutes, frequency limit, defrost) are hidden.

**Standard | Experte** (top right, 0.93.0). *Standard* shows what you need day to day, with at
most two charts per page. *Experte* adds the details: the hourly plan table, the simulation,
screed and supply, COP, plan against reality and replays on *Plan & Speicher*; the power profile,
frequency limit, net defrost heat and learning on *Wärmepumpe & Warmwasser*; the expert settings;
the page **Entwicklung**; and the **Diagnose** menu. Each browser remembers its choice; a new browser starts in Standard.
A link to a Diagnose page (e.g. *Heizkreise* from the settings) opens it in both views.

| Page | What you see |
|---|---|
| **Übersicht** | energy flow now (the arrow from PV to the room is the sun's heat through the windows, estimated from the PV power), today's plan as a strip, "Why is the controller doing this?", room, heat pump, *Im Komfortband* (below) and the savings |
| **Plan & Speicher** | the last 24 h and the plan on one time axis, the plan's saving and costs and the saving per plan; in *Experte* also the hourly table, heat, price and limits per hour, room band, screed, COP, a what-if simulation, planned against delivered and replays of past days |
| **Statistik** | heat, electricity, performance factor (COP over the period) and cost per day, week, month and year; heating and hot water separately; savings against two references (below) |
| **Wärmepumpe & Warmwasser** | the heat pump now, its frequency limit and today's defrosts, then the hot-water tank and plan (if set up); in *Experte* the learned power profile, the limit's and defrost's charts and the learning buttons |
| **Einstellungen** | on top what controls the heating: storage plan or controller C (0.124.0); in *Experte* next the expert settings (see below); then, folded, the setup check with the sensor picker, the installation assistant (start values) and the import of old measurements. While the setup is not finished it stands on top (0.113.1) |
| **Entwicklung** | only in *Experte*: features under trial, each switched off until you switch it on (0.98.0), with a table of results from your house (0.99.0) |
| **Diagnose → Verlauf** | all measured values over 6 h to 7 days |
| **Diagnose → Heizkreise** | hydraulic balancing per circuit |
| **Diagnose → Kamin** | fireplace heat, learned fire course (only with a fireplace sensor) |
| **Diagnose → Modell & Fit** | control-loop diagram, nightly fit, parameters with their uncertainty, log evaluation, PV forecast timing and hourly correction |
| **Diagnose → Sensoren** | every input FloorTwin reads (also the circuit sensors) with its value now, outages and minutes unavailable over 7 days, and the list of reported outages (0.89.0) |
| **Diagnose → Räume** | room models, the weighted room mean, weights and target offsets per room, and the switch for the room control (0.84.0) |

**Live values (0.120.0).** Everything that is measured comes straight from Home Assistant: temperatures, heat, PV,
frequency, degree minutes, hot water, defrost and its countdown. The header shows *live* with the time. The overview
refreshes every 15 seconds, all pages every minute, and the charts reach the present. The limit in force and the running
heating window are at most one minute old. Plan, targets, screed and the reasons arise in the calculation every 10 minutes;
point at the time in the header to see when the last one was. If it is more than 30 minutes old, the header says so in
yellow. Without a connection to Home Assistant the pages show the values of the last calculation.

Old links such as `#/speicher` or `#/warmwasser` still open the right page.

In the chart legends the mark shows the line pattern: a bar for a solid line, dashes for a dashed
line (usually the plan or a target), dots for a dotted one (0.95.4).

With the room control in mode `active`, the room tile of the overview shows the reference sensor
and its shifted target, with the set target next to it, e.g. *Ziel 22,5 (Soll 22,3 +0,2 K Räume)*:
the reference sensor reads warmer than the weighted room mean, so it has to reach 22.5 °C for the
rooms to hold 22.3 °C on average.

### Im Komfortband
The overview card *Im Komfortband · 7 Tage* shows how much of the last 7 days the measured room
spent inside the comfort band, and the hours below and above it. With `storage_mode: active` the
band is target − `price_expensive_offset_k` … target + the larger of `price_cheap_offset_k` and
`pv_offset_k` (at least 0.1 K per side), so intended pre-heating and lowering count as comfort;
without the storage plan it is target ± 0.2 K. 0.02 K tolerance on both edges. Fireplace and
cooling times do not count. The room card says *im Band*, *zu warm* or *zu kalt* by the same band.

### Savings
There is one headline number everywhere: **Ersparnis gegenüber normaler Regelung**: what the
storage plan saves against FloorTwin's own control without the screed store, at the same comfort.
It can be negative on single days: the plan then heated more for comfort, or the forecast
(prices, sun, outdoor temperature) was wrong. The comparison with a plain heating curve (a heat
pump without FloorTwin) is in the collapsed **Details** below it.

The number of a plan is an expectation for the **next 24 hours**, also when the plan looks 48 hours ahead.
If the plan then has more or less heat stored in the house than normal control, the value of that heat is
included and shown next to the amount. The chart *Erwartete Ersparnis je Plan* shows these expectations;
the measured saving is in **Statistik**. Against the heating curve the expectation can be negative while
FloorTwin reheats a room that is too cool: the heating curve only sees the outdoor temperature.

### How the storage plan decides
The plan has three goals, in this order: **lowest electricity cost** (it knows from the
compressor profile that full power is less efficient than medium power), then **fewest
compressor starts**, then **the longest runs**. One number sets how much calm may cost:
**Mehrkosten für Ruhe** (`storage_cost_tolerance_pct`). Pick a profile in **Plan & Speicher →
Simulation**: *Sparsam* 0 %, *Ausgewogen* 3 % (default), *Ruhig* 8 %, or *Eigene*. The plan is
never dearer than control without the store. Hot water does not take part in this: it stays at the time that is cheapest by
price and PV surplus (0.140.1).

Every run starts gently: the first hour at the smallest power (+ 0.2 kW), then at most
`storage_ramp_kw_per_h` (default 0.8 kW) more per hour. The plan starts heating earlier for it,
instead of jumping from off to full power.

**Notstart** (`comfort_start_enabled`, default on): would the room fall below the lower band edge
without heating before the heat pump can start, FloorTwin starts at once. The supply setpoint goes
to the maximum until the compressor runs (the degree minutes fall faster), then the gentle start
applies. A start already under way is not withdrawn by a new plan.

**Automatisch abstimmen** (in *Plan gegen Wirklichkeit*) replays 7, 14 (default) or all logged
days (the log holds about 2–4 weeks) with 0, 2, 5 and 10 % and recommends the step after which
more calm hardly saves starts; *Übernehmen* stores it. It shows which outdoor temperatures, PV
and price spreads the period covered. It takes about half a minute per day and step and keeps
running in the background. Repeat it about monthly in winter.

**Vorheizen/Absenken vergleichen** (0.92.0, same range) replays the days with four bands, with PV
pre-heating always on:
- today's offsets;
- pre-heating only (`price_expensive_offset_k` 0);
- lowering only (`price_cheap_offset_k` 0);
- a compromise (0.1 K more pre-heating, 0.1 K lowering).

For each it shows the cost and the saving per day, the mean room against the target, the lowest
value, the hours below target − its lowering and the hours above target + its pre-heating (0.92.2:
the lowering a variant uses is allowed; 0.02 K numerical tolerance; without storage the target
itself). It recommends the cheapest variant whose room falls lower than target − its lowering in
at most 2 % of the hours; *Übernehmen* writes both offsets.

What the owner's December 2026 (18 days, perfect forecast) showed, still counted against a fixed
target − 0.1 K (0.92.0):

| Pre-heat / lower K | Saving against C | Hours < target − 0.1 K |
|---|---|---|
| 0.2 / 0 | 12.55 € | 5 |
| 0.3 / 0.1 | 14.62 € | 5 |
| 0 / 0.2 | 15.93 € | 119 |
| 0.2 / 0.2 (default) | 17.24 € | 95 |

- Lowering saves the most, partly just because the room is cooler.
- With lowering, the plan uses up the pre-heated heat and lets the room fall to the lower edge, so
  a forecast that is too warm leads to catching up at dear prices.
- Without lowering, the pre-heated heat is a real reserve.

### PV, household and sun protection in the plan (0.95.0)
- **PV surplus:** the plan heats with PV only what the house does not use. Without further
  sensors that is the PV forecast minus `household_power_offset_kw` in every hour. With
  `household_power_entity` (the house's use including the heat pump) FloorTwin learns the
  household per hour of day; with `battery_soc_entity` and `battery_capacity_kwh` the home
  battery is filled first (at most `battery_charge_max_kw` per hour). Pick the sensors under
  "Einrichtung prüfen"; the values are expert options in the group "Strompreis und Haushalt".
- **Sun protection:** with `sun_protection_entity` the forecasts no longer keep the blinds' state
  of now for the whole day: after the first hour they take the learned share of each hour the
  blinds were closed while the sun shone (last 28 days).
- **Modell & Fit → Gelernte Einflüsse** shows both courses.

## Options
The **Configuration** tab shows only the basic options. All other options (about 160 expert
options) keep FloorTwin's defaults and are hidden by Home Assistant under *Show unused optional
configuration options*.

### Basic options
| Option | Meaning |
|---|---|
| `mode` | `shadow` (compute only) or `active` (send the outlet setpoint) |
| `log_level` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `target_indoor_temp_entity` … `outlet_temp_entity`, `inlet_temp_entity` | the sensors from "First setup" |
| `heating_control_entity` | the heat pump's heating/off state; empty = always heating |
| `flow_rate_entity` | floor-loop flow; empty = the fitted flow |
| `thermal_power_entity`, `power_consumption_entity` | heat into the floor and the heat pump's electricity |
| `pv_power_entity`, `pv_forecast_entity` | PV production now and its forecast |
| `openweathermap_temp_entity` | weather entity with an hourly forecast |
| `fireplace_temp_entity` | temperature at the fireplace or flue; empty = no fireplace |
| `fireplace_water_temp_entity` | only with a water jacket: the tank sensor that rises when the fireplace heats it; empty = `dhw_load_temp_entity` (NIBE: BT6) |
| `dhw_status_entity`, `defrost_status_entity` | hot-water and defrost state of the heat pump |
| `target_outlet_temp_entity` | where the outlet setpoint is written |
| `clamp_min_abs`, `clamp_max_abs` | lowest and highest supply temperature ever sent |
| `electricity_price_enabled` | use electricity prices |
| `price_entity` | a price sensor instead of Tibber (see "Prices") |
| `feed_in_tariff_eur_kwh` | what a kWh of PV surplus is worth when used for heating |
| `storage_mode` | screed store: `off`, `shadow`, `active` |
| `dhw_plan_enabled` | plan the hot water into cheap hours |
| `cooling_mode` | `off` or `shadow` (cooling is computed, not controlled) |

### Expert options
**Einstellungen → Experteneinstellungen** on the dashboard lists every expert option in groups
with its help text, the current value and the default. Since 0.113.1 options that act on the same
thing stand together, in five areas:

- **Raum und Vorlauf:** Räume und Komfort (with the comfort band), Regler C, Vorlauf
- **Wärmepumpe:** Verdichter (frequency, power, run time, starts), Gradminuten und Abtauung, Warmwasser, Kühlung
- **Speicherplan und Strom:** Speicherplan, Strompreis und Haushalt, PV- und Wetterprognose, Stromprognose und COP
- **Hausmodell:** Modell und Fit, Unerklärte Wärme und Lüften, Modellwerte
- **System:** Betrieb, Zusätzliche Sensoren, MQTT

The options used most stand on top of each group, the rest
below under *Feinabstimmung*; the search field finds an option by its name or help text, and
*nur geänderte* shows only the values you changed (0.102.0). Change a value and press *Speichern*;
FloorTwin writes it into the add-on configuration and picks it up in the next cycle.

*Auf Standard aufräumen* removes every saved expert value that equals its default, so the
Configuration tab gets short again. Values you changed stay.

## Prices
- **Tibber** (default): with `electricity_price_enabled: true` and an empty `price_entity`,
  FloorTwin asks the Tibber integration (`tibber.get_prices`) for today and tomorrow.
- **Any price sensor:** put its entity into `price_entity`. FloorTwin reads the hourly,
  half-hourly (0.133.1) or 15-minute prices from its attributes:

  | Integration | Attributes |
  |---|---|
  | Nord Pool | `raw_today`, `raw_tomorrow` (`start`, `value`) |
  | EPEX Spot | `data` (`start_time`, `price_per_kwh`) |
  | Octopus Energy | `rates` (`start`, `value_inc_vat`) |
  | others | `prices` or `forecast` with a start (`start`, `start_time`, `from`) and a price (`price`, `value`, `total`) |

  The unit comes from the sensor's `unit_of_measurement`: ct/kWh is divided by 100, …/MWh by
  1000, everything else is taken as currency per kWh. Prices of less than an hour are kept for hot
  water and averaged to hours for the plan.
- Hours without a known price are filled from the day-ahead forecast, learned patterns or the
  mean; the storage page says how many hours came from where.
- **Fixed price** (0.90.0): `fixed_price_eur_kwh` (expert settings, 0 = off). Without Tibber or a
  price sensor it is the price for the plan and the statistics; with them it fills hours without a
  known price, e.g. the months before FloorTwin kept prices.

## PV forecast
FloorTwin plans the sun ahead with `pv_forecast_entity`.
- **Attribute `watts`:** a sensor whose attribute `watts` maps times to the power in W. This always works.
- **Forecast.Solar in Home Assistant:** its sensors do not carry the hourly values, but the action
  `forecast_solar.get_forecast` returns them. This template sensor (in `configuration.yaml`) stores them in
  the attribute `watts`; put it into `pv_forecast_entity`. You get the text for `config_entry` when you
  choose your entry under *Developer tools → Actions* and change to YAML mode. If the action is not listed
  there, update Home Assistant.

  ```yaml
  template:
    - triggers:
        - trigger: time_pattern
          minutes: "/30"
        - trigger: homeassistant
          event: start
      actions:
        - action: forecast_solar.get_forecast
          data:
            config_entry: YOUR_CONFIG_ENTRY_ID
          response_variable: forecast
      sensor:
        - name: PV forecast for FloorTwin
          unit_of_measurement: W
          state: "{{ forecast.watts.values() | max }}"
          attributes:
            watts: "{{ forecast.watts }}"
  ```

- **Calm control per heating window (0.115.0, under trial):** in frost the heat pump heats in windows from one defrost to the
  next. Right after a defrost it gives more heat at the same frequency than later on. Switch on **Entwicklung → Ruhige
  Regelung je Heizfenster**. FloorTwin then picks one frequency whose mean heat fits the whole window, the next defrost
  included, and changes it only when more than 0.5 kWh would be missing or too much at the end. What is left goes to the next
  window once. From every window it learns the length, the heat and the loss of the defrost, so a similar window starts with
  the right frequency at once; heat carried over does not count for that. The supply setpoint stays while the degree minutes
  fit, and the heat pump no longer speeds up before hot water. It needs the frequency limit and the sensors for compressor
  frequency and thermal power. The card compares both ways of control, also while it is off. The chart *Wärme je Heizfenster*
  is the first card of the page *Wärmepumpe & Warmwasser* in the view *Experte*. It also shows the window that is still
  running and those that hot water or a pause ended. Since 0.122.0 every frequency of a window is shown on its own with its
  minutes; older windows show the mean (Ø). Since 0.119.0 the length comes from the heat pump's countdown to the
  next defrost (`hp_time_to_defrost_entity`) as soon as it runs. Minutes more than 10 Hz above the limit count as heat, but
  FloorTwin does not learn from them. Old values are corrected once after the update; the state before is kept in
  `freqlimit_before_0119.json` in the data folder. Since 0.126.0 FloorTwin also learns from windows that end without a
  defrost, and adds the heat for the next defrost only as far as similar windows really ended with one. Since 0.129.0 you set
  the 0.5 kWh yourself: **Entwicklung → Ruhige Regelung je Heizfenster**, field *Allowed deviation at the end of the window*
  (`hp_freq_limit_window_budget_kwh`, 0.1 to 1.0). Smaller follows the plan more closely with more frequency changes, larger is
  calmer. It works with the storage plan and with controller C.
- **Make up for all missing heat (0.143.0, under trial):** an early or long defrost, for example in snow, leaves heat missing at
  the end of a heating window. So far at most 1 kWh of it goes to the next window, and only once. Switch on **Entwicklung →
  Fehlende Wärme ganz nachholen** (`hp_freq_limit_window_carry_all`). Then all planned heat that is missing stays in the account
  until it was delivered, also through a hot-water charge of up to 3 hours. While catching up FloorTwin goes at most 1.6 kW above
  the demand. A planned pause ends the account. It needs the calm control per heating window and works with the storage plan and
  with controller C. The card shows how much heat was missing and how much the next window took over.
- **Length of the heating windows learns along (0.144.0, under trial):** ideally nothing is left open at the end of a heating
  window. Switch on **Entwicklung → Dauer der Heizfenster lernt mit** (`hp_freq_limit_window_adapt`). If the last windows were
  shorter than learned, for example in snow, FloorTwin expects the next one to be shorter too. Windows after hot water and after
  a pause are learned apart, because they begin with old ice. Once the heat pump's countdown runs, FloorTwin plans for its end
  down to 15 instead of 30 minutes before the defrost. To catch up, the heat may be up to 2.3 instead of 1.6 kW above the demand.
  It needs the calm control per heating window, works with the storage plan and with controller C, and is best used together with
  *Fehlende Wärme ganz nachholen*. The card shows the rest per window with both ways.
- **Profile correction per frequency (0.118.0, under trial):** FloorTwin compares the measured heat with the learned
  compressor profile and corrects the difference. So far one value per 2 °C of outdoor temperature holds for all frequencies.
  Switch on **Entwicklung → Profilkorrektur je Frequenz**. The correction is then learned per frequency too, and converted
  whenever the profile is relearned. The card compares the error that is left with both ways, also while it is off. The chart
  *Korrektur je 2-K-Bereich* on the page *Wärmepumpe & Warmwasser* shows this error as bars: green means at most 0.15 kW,
  orange more. The diamonds are the correction itself; it need not be zero.
- **Presence (0.114.0, under trial):** people, cooking and devices heat the house too, and the learned daily pattern counts
  on that even when nobody is there. Switch on **Entwicklung → Anwesenheit**. FloorTwin then reads `zone.home`, learns how
  much heat is missing in an empty house, and uses it only when the forecast gets demonstrably better with it. The phones of
  everybody living there must be in `zone.home`, so add them first: the record starts when you switch this on. It needs at
  least 14 days and 5 absences of 2 hours or longer. The card shows both errors. For other persons, phones or switches enter
  them in `presence_entities`, separated with commas; the house counts as empty when all of them are away.
- **Earlier comfort start (0.113.0, under trial):** the comfort start (*Notstart*) looks ahead only to the start of the
  compressor, but the room usually keeps falling after it. Switch on **Entwicklung → Früherer Notstart**. Then the measured
  room temperature, its fall over the last hour and the fall after a start, learned from your heat pump's starts, count as
  well, and the heat pump is called earlier, sometimes in a dear hour. The table shows when it would have come and what the
  previous comfort start did, also while it is off.
- **Lowering log (0.112.0, under trial):** in dear hours the plan lets the room cool down. It is renewed every 10 minutes,
  so an error of the forecast is heated away before you see it. Switch on **Entwicklung → Absenk-Protokoll**. Once a day
  FloorTwin compares the plan from the start of every lowering with what followed: the room, the added heat, and what sun,
  outdoor temperature, return valves and the start contributed. The table shows the last 10. Since 0.116.0 raises
  with PV or cheap power are judged the same way, and a second table lists every time outside the comfort band: how long,
  how far, the reason, and whether it could have been avoided. *Yes* means that reacting in time would have been enough and
  the plan saw it coming, or that the heat was not the planned one; *only with a better forecast* that the plan still
  looked fine in time; *partly* that reacting fully when the room left the band would have saved at least an hour. An
  avoidable hour may still have been the cheaper choice. Since 0.117.0 a third table shows how far and how long the room
  still rose after the heating stopped, also inside the band, and what the plan expected. It only observes, the control does not change. When you switch it on, it also evaluates the stored control cycles.
- **Delay of the walls and wind (0.111.0, under trial):** a change of the outdoor temperature arrives inside only
  hours later, and wind costs extra heat. Switch on **Entwicklung → Verzögerung der Wände und Wind**. FloorTwin finds
  out itself how long the delay is in your house and whether the wind matters (needs `wind_speed_entity`). It uses
  them only when they demonstrably improve the forecast of your room temperature, and checks that again every week.
  There is nothing to set. It needs at least 21 days of heating; the table there shows the result, also while it is off.
- **Calm start of the fire forecast (0.107.0, under trial):** the first minutes of a fire say little about how much
  heat is still to come. Switch on **Entwicklung → Ruhiger Start der Kaminprognose** (needs `fireplace_temp_entity`).
  At first the learned mean course counts, after an hour the measured temperature alone. The table there compares
  both forecasts with the heat of your last fires, also while it is off.
- **Fewer unnecessary stops of the heat pump (0.110.0, on for everyone since 0.127.0):** nothing to do. The plan takes the
  heat of the coming defrost into account, so it does not see a surplus that is gone minutes later (needs
  `defrost_status_entity` and a learned defrost profile). It plans pauses of at least 3 hours. The supply rises at once when
  the degree minutes of the running compressor should fall (NIBE). To change it: **Einstellungen → Experteneinstellungen**,
  `storage_defrost_due`, `storage_min_pause_hours` and `hp_gm_no_step_limit`.
- **Missing heat in the plan (0.121.0, under trial):** FloorTwin learns the unexplained heat slowly, so the plan counts
  too little of it. Switch on **Entwicklung → Fehlende Wärme im Plan** (`two_node_missing_heat`). The plan then takes the heat the
  model really lacked over the last 7 days, and expects a return valve that has not moved for two days to stay so. FloorTwin
  checks every day whether the forecast is better with it, and stops using the value if it is not after 5 days.
- **Controller C tunes itself (0.124.0, under trial):** controller C works with a gain, an integral time and a screed time.
  Switch on **Entwicklung → Regler C stimmt sich selbst ab** (`cascade_autotune`). Once a week, at night, FloorTwin replays the
  last 4 weeks with 48 combinations and takes another one when it controls at least 5 % better on days that did not count for
  the choice. That needs 7 days of heating. When you switch it on, FloorTwin computes at once with the days
  it has and does not wait for the night (0.126.0). The table there shows the result while the function is off, too. Switched off,
  your settings apply again. Only for heat pumps that start and stop by degree minutes like the NIBE and adapt their output;
  leave it off with any other.
- **Controller C minds the electricity (0.133.0, under trial):** at a high frequency the heat pump needs more electricity for the
  same heat. Switch on **Entwicklung → Regler C achtet auf den Stromverbrauch** (`cascade_cop`). The weekly tuning of
  controller C then counts the electricity too, by the COP per frequency that FloorTwin goes on learning every night. 1 % less
  electricity counts as much as 0.02 K, and the room may be at most 0.05 K further from the target on average. Its values come
  before those of `cascade_autotune`. The table there shows electricity and distance to the target, also while the function is off.
- **Learn the smallest frequency (0.133.0, under trial):** the colder it is, the higher the smallest frequency the heat pump reaches.
  Switch on **Entwicklung → Kleinste Frequenz je Außentemperatur lernen** (`hp_freq_limit_floor_line`). FloorTwin then
  takes it from the compressor profile and finds out itself from which outdoor temperature the heat pump runs below the
  lowest limit. `hp_freq_limit_low_zone_above_c` and `hp_freq_limit_low_min_hz` then only count until something is learned. The
  chart on the page *Wärmepumpe & Warmwasser* shows the line.
- **Pre-heating before hot water (0.130.0, under trial):** the floor gets no heat during a hot water charge, so controller C
  raises the screed in the 3 hours before. So far the amount follows its demand right before that, even if it was catching up
  after a heating pause. Switch on **Entwicklung → Vorheizen vor Warmwasser mit aktuellem Bedarf** (`dhw_precharge_steady`),
  and the demand that keeps the room at the target in the next hours counts. The table there compares both, also while the
  function is off. The storage plan plans the hot water itself; while it heats, nothing changes.
- **Count the start and stop delay (0.131.0, under trial):** before the compressor starts the degree minutes have to fall and it
  warms up; after "no heat" it runs on until they have risen. Switch on **Entwicklung → Start- und Stoppverzögerung einrechnen**
  (`hp_delay_in_plan`). The storage plan then begins and stops earlier and keeps a decided heating pause unless ending it is
  clearly worth it or the room would get too cold. FloorTwin measures both times itself (needs
  `hp_compressor_frequency_entity`); the table there shows them, also while the function is off. With controller C in charge only
  its self-tuning uses it.
- **Calmer controller C (0.131.0, under trial):** a room sensor often moves in steps of 0.05 K, and controller C answers each one
  with another heat demand. Switch on **Entwicklung → Regler C ruhiger regeln** (`cascade_calm`). It then works with the filtered
  room temperature, like the storage plan, and keeps a heating pause for at least `storage_min_pause_hours`. It heats earlier
  only when the room is more than 0.05 K below the target or hot water is due. A start once begun is not taken back (0.133.0).
  The table there compares both demands.
- **Go on heating right after hot water (0.132.0, under trial):** if the heating pauses before a hot water charge, the heat pump
  stops after it and needs almost an hour for a new start, even when the floor has cooled down. Switch on **Entwicklung → Nach dem
  Warmwasser direkt weiterheizen** (`cascade_after_dhw`). Controller C then works out during the charge whether it will want heat at its
  end or in the hour after it, and the heat pump goes on without a pause. Needs `hp_start_estimate_entity`. The table there compares
  both, also while the function is off. The storage plan plans this itself; while it heats, nothing changes.
- **Heat ahead evenly (0.141.0, under trial):** controller C works with one average of the coming hours. After a fire it therefore
  often stops for too long, the floor cools down, and in the early morning it has to catch up with high power while the room is too
  cold. Switch on **Entwicklung → Vorausschauend gleichmäßig heizen** (`forecast_course`). It then takes the hourly course of outdoor
  temperature, sun, fireplace and other gains for the next 12 hours and asks for the evenest heat that keeps the room at the target.
  The storage plan already works hour by hour; with this feature it aims 0.05 K higher during a fire and for 12 hours after it.
  The table there shows the time too cold for both, and controller C's demand both ways, also while the function is off.
- **Heat in time after fire and sun (0.145.0, under trial):** while the fireplace or the sun heats the house controller C rests and the
  screed cools down. The room then falls for hours and is often coldest only the next morning. Switch on **Entwicklung → Nach Kamin und
  Sonne rechtzeitig heizen** (`cascade_after_gains`). Controller C then aims 0.05 K higher meanwhile and for 12 hours after it. The
  shortest pause (`storage_min_pause_hours`, with controller C only together with `cascade_calm`) ends as soon as the forecast for the next 4
  hours asks for nearly the smallest stage on average. For no shortest pause at all set `storage_min_pause_hours` to 0, which holds for the
  storage plan, too. If you raised the target because of cold mornings, set it back. The storage plan has its own reserve; while it
  heats, nothing changes. The table there shows how long it was too cold after fire and sun, also while the function is off.
- **Snow on the PV modules (0.141.0, under trial):** snow stops the electricity, not the sun's heat through the windows. Switch on
  **Entwicklung → Schnee auf den PV-Modulen** (`pv_snow`). When the weather entity reports snow (`snowy`, `snowy-rainy`) at 1 °C or
  less or forecasts it, FloorTwin counts on little PV electricity until the snow has thawed or the modules deliver again. The sun's
  heat meanwhile comes from `irradiance_entity`, from the attribute `shortwave_radiation` of the weather entity or from the PV
  forecast. Nothing is learned from the PV of these hours. Needs `pv_power_entity` and `openweathermap_temp_entity`. It works the
  same with the storage plan and with controller C.
- **Hot water that did not come (0.131.0):** if the heat pump does not charge after the go although the tank needs heat,
  FloorTwin plans another charge from 2 hours later on, until the window ends. A charge you start by hand in the meantime takes its
  place. After two failures the page *Warmwasser* asks you to look for an alarm at the heat pump.
- **Check the hydraulic balancing (0.128.0, under trial):** changing many valves a little has an effect that is lost in the
  scatter of the nights. Switch on **Entwicklung → Abgleich prüfen: vorher und nachher** (`balance_compare`). The page *Heizkreise*
  then proposes a test change: few valves, but far enough to be measured. It says when enough nights with the current
  controller are there. Set the valves, read **all** circuits again and enter the reading. FloorTwin keeps what it expects and, after
  5 nights, shows per room and per valve what was expected and what was measured, at the same outdoor temperature. It counts only
  nights of the same controller (storage plan or controller C) when there are enough. So stay with one controller from
  the nights before to the nights after. The valves are always set by you, and the control does not change.
- **Slow cooling is not airing (0.123.0, under trial):** when the room falls fast, FloorTwin takes it for airing and does not
  use the measured room temperature for up to an hour. With a small threshold (`two_node_airing_drop_k`) ordinary cooling in a
  heating pause reaches it too. Switch on **Entwicklung → Langsames Abkühlen ist kein Lüften** (`two_node_airing_own_trend`). The
  pace at which the room was already falling in the 2 hours before then no longer counts. The table there shows every fast fall
  and how it was counted, also while the function is off.
- **No airing after visitors and cooking (0.133.0, under trial):** if the room was unusually warm, it falls fast afterwards, and
  FloorTwin takes that for airing. Switch on **Entwicklung → Nach Besuch und Kochen kein Lüften annehmen**
  (`two_node_airing_not_above_model`). A fall then only counts as airing when the room is colder afterwards than calculated.
- **Daily pattern in the observer (0.109.0, under trial):** FloorTwin learns at which time of day the house is
  regularly warmer or cooler than expected. So far this pattern moved the unexplained heat in the plan with the time
  of day, by several kWh. Switch on **Entwicklung → Tagesmuster im Beobachter**, and the plan stays calmer. The table
  there compares the last day of each setting.
- **Sun heat without a PV system (0.106.0, under trial):** without a PV sensor FloorTwin knows no sun and heats too
  much on sunny days. Switch on **Entwicklung → Sonnenwärme ohne PV**. FloorTwin then estimates the sun from its
  position and the clouds of `openweathermap_temp_entity`, or better from a brightness or irradiance sensor
  (`irradiance_entity`, lx or W/m²). The estimate only counts as heat, never as electricity. With a PV sensor nothing
  changes; the table then compares the estimate with your PV.
- **Yearly course of the sun heat (0.105.0, under trial):** in summer less sun comes through the windows at the
  same PV power than in winter. Enter `pv_south_kwp` and `pv_north_kwp` (only the modules your PV sensor
  measures) and switch on **Entwicklung → Jahresgang der Sonnenwärme**. The table there compares both ways
  month by month with your own data, also while it is off.
- **Solcast, lists and several sensors (0.103.0, under trial):** switch on **Entwicklung → Weitere
  PV-Prognosen**. FloorTwin then also reads Solcast (`detailedForecast` or `detailedHourly`; the
  integration's options must not switch these attributes off) and lists of time and power. You can choose
  several sensors: today and tomorrow follow each other, forecasts for the same time (two roof areas) add
  up. For Solcast choose at least the sensors for today and tomorrow. With other
  sensors FloorTwin learns the correction of the forecast again.
  Before switching the feature off again choose a single sensor with `watts`.

## Sensors FloorTwin writes
| Sensor | Content |
|---|---|
| `target_outlet_temp_entity` | the outlet setpoint (active mode only) |
| `sensor.floortwin_outlet` | the outlet FloorTwin wants, also in shadow |
| `sensor.floortwin_status` | status text with a code |
| `sensor.floortwin_heating_curve` | learned heating curve: supply at the current outdoor temperature, the line as attributes; stays while the add-on is stopped |
| `sensor.floortwin_storage_plan` | heat this hour, plan per hour, expected savings |
| `sensor.floortwin_wp_load_forecast` | heat-pump load forecast (e.g. for EOS Connect) |
| `sensor.floortwin_room_weighted` | weighted mean of the rooms and the target for the reference sensor (room control) |
| `sensor.floortwin_notification` | number of input sensors unavailable now; attributes `failed`, `last_event`, `message`, `event_id`, `events` |
| `sensor.floortwin_backup` | time of the last backup, only with `backup_enabled`; attributes `backups`, `size_mb`, `failed` |
| `sensor.floortwin_cooling_plan` | hours until the best start of cooling, only with `cooling_plan_enabled` or `cooling_control_enabled` |
| `sensor.floortwin_heating_limit`, `sensor.floortwin_cooling_start`, `sensor.floortwin_hvac_demand` | limits of the mean outdoor temperature and what to do now, only with `hvac_demand_enabled` |
| `sensor.ml_heating_state`, `sensor.ml_heating_two_node_*` | shared with the legacy add-on, same meaning |

The full list with every attribute is in the reference.

**Unique IDs via MQTT (0.88.0).** Written over the REST API, Home Assistant says of these sensors
"this entity has no unique ID" and their settings cannot be changed. With an MQTT broker FloorTwin
creates its own `sensor.floortwin_*` sensors as entities of a device *FloorTwin* in the MQTT
integration – same entity ids, now with settings (name, area, icon, unit). With the Mosquitto
add-on nothing needs to be set. With another broker enter it under *Settings → Expert settings →
MQTT*: address, port, user, password. The shared `sensor.ml_heating_*` stay on the REST API. The
expert settings show which way the sensors take, as last reported by the control loop (0.92.1:
"MQTT" with the broker and the age of the report, "REST", or "unknown" right after a start).

## Statistics: what the savings compare (0.90.0)
Three ways to heat the same house with the same weather, each priced with the hour's price (PV
electricity at the feed-in tariff):
- **Aktuell (mit Speicher):** what really happened – FloorTwin uses cheap hours and PV to heat
  ahead.
- **Ohne Speicher (Regler C):** FloorTwin's own control on the room target, recomputed after each
  day with the real weather, fireplace and sun, without heating ahead. Shown against the actual
  cost of the same days ("Ist (nachgerechnete Tage)"); the heating curve is shown against the
  actual cost of all priced hours ("Ist (alle Stunden)"). The cost chart shows the two pairs side
  by side, and its tooltip gives each saving.
- **Nur Heizkurve:** the heat pump sets the supply strictly by the outdoor temperature, ideally set
  for the room target; it knows nothing of the fireplace, the sun or the room temperature, so it
  keeps heating on a sunny frost day. The heat of open return valves (`return_valve_entities`, e.g. a
  basement circuit) counts for it as for the other two (0.132.1).

**What the fireplace saves (0.136.0, under trial).** Switch on `fireplace_savings` on the page **Entwicklung**. *Statistik* then shows
per day, month and year the heat, the electricity and the money the fireplace saves. Heat that only warms the room above the target, and heat the
house does not need in the 24 hours after, does not count. Does your fireplace have a water jacket that heats the hot-water tank? Then switch on
`fireplace_water_jacket` too: hot water is shown next to heating, with a sum in euros. FloorTwin sees this heat by the tank temperature rising while the
fireplace is hot and no charge runs. Which sensor fits depends on the system: NIBE has BT6, otherwise take the one at the height of the tank the fireplace
heats. A buffer tank for heating only is not hot water, so do not enter its sensor. The heat into the room is calculated from the fireplace temperature, not measured.

For C and the curve the electricity comes from the same model as the plan: in frost the measured
net COP per power with the defrosts, matched each day to what the house really used.

Since 0.91.0 the recomputed C sees the outdoor forecast it would have had, not the real weather
ahead. The card **Speicher: Zeitgewinn** splits the saving against C:
- **Zeitgewinn**: heat moved into cheaper hours;
- **Ladeverlust**: the extra electricity charging costs (higher supply in frost, more defrosts,
  a warmer screed loses more);
- **möglich ohne Verluste**: the most a storage could have saved on those days with the prices and
  the heat pump's headroom;
- **die Pläne erwarteten**: what the plans had promised.

Small savings against C come from small price differences within a day, little headroom in frost
and catching up in dear hours after a forecast that was too warm. The expert option
`storage_reserve_k_per_k` (default off) makes the plan keep more reserve before a long dear stretch.

Keep `storage_comfort_reserve_k` above 0 (default 0.05 K). With 0 the plan aims exactly at the
lower band edge, and every small surprise – a cold night, PV that comes later than forecast, a
hot-water charge at the low point – takes the room below it.

**PV forecast per hour (0.96.0).** PV forecasts are often too high in the morning (low sun,
shade, frost on the panels). FloorTwin learns each day, over the last 21 days, how much of the
forecast PV really arrived in each clock hour and lowers the forecast by it (factor 0.3–1, pulled
towards 1 while there are few data; only after 5 days; never raised). The plan then no longer waits for morning
PV heat that will not come. "Modell & Fit" lists the corrected hours. Option
`pv_forecast_profile`: `auto` (default) or `off`.

**Unexplained heat (0.97.0).** FloorTwin always estimates how much heat it cannot explain right now
(airing, cooking, guests). The storage plan assumes that this goes on for a while and fades. When
the house model changes, for example after the nightly fit, FloorTwin recomputes it instead of starting again
(`two_node_disturbance_keep`, on since 0.142.0). With the option `disturbance_forecast` = `off` (default `fade`) the plan leaves it out. In tests that made
the forecast 12–24 h ahead more accurate at the same cost, but on one cold morning the room was
below the band a little longer. The comfort start and controller C always count it. The option is in the
dashboard under Einstellungen → Experteneinstellungen → Unerklärte Wärme und Lüften (view Experte).

**Missing heat (0.97.0).** "Modell & Fit" shows how much heat the model lacks on
average over the last 7 days and whether the forecast would be more accurate with it. It is only
logged, unless you switch on **Entwicklung → Fehlende Wärme im Plan**.

## Sensor outages and notifications (0.89.0)
Every cycle FloorTwin checks each input it reads: all entity options, the switched return valves
and the room, return and supply sensors of the circuit setup. An input that is missing,
`unavailable` or `unknown` counts as failed, and so does a value no sensor of its kind can have, such
as −127 °C or 85 °C in the living room (0.133.1), or a hot-water or defrost status that has been on for hours
(0.133.2). It is reported as *failed* when it is still gone at
the next check (about 5 minutes or more), as *recovered* with its duration when it is back, and as
a *short outage* when it was back by the next check. A cycle that could not reach Home Assistant
is reported as *Home Assistant unreachable* with its duration.

`sensor.floortwin_notification` holds the number of failed inputs; its attribute `message` is a
ready text, `event_id` counts up with every new report, and `last_event` / `events` give each
report's kind (`failed`, `recovered`, `short`, `ha_unreachable`) and time (`at`). A push to the
phone: create a new automation, choose ⋮ → *Edit in YAML*, replace everything with the text below
and put in your phone's notify service (Developer tools → Actions, `notify.mobile_app_…`):

```yaml
alias: FloorTwin – sensor reports to the phone
description: Outage (≥ 5 min), back again, Home Assistant unreachable; short outages stay on the dashboard.
mode: queued
max: 10
triggers:
  - trigger: state
    entity_id: sensor.floortwin_notification
    attribute: event_id
conditions:
  # only a new report: after a Home Assistant restart the sensor is created again
  - condition: template
    value_template: >-
      {% set f = trigger.from_state %}
      {% set n = trigger.to_state %}
      {{ f is not none and n is not none
         and f.attributes.event_id is defined and f.attributes.event_id is not none
         and (n.attributes.event_id | int(0)) > (f.attributes.event_id | int(0)) }}
actions:
  # the kinds of all reports of this cycle (same time as the last one)
  - variables:
      kinds: >-
        {% set a = trigger.to_state.attributes %}
        {% set at = (a.last_event or {}).get('at') %}
        {{ (a.events or []) | selectattr('at', 'eq', at) | map(attribute='kind') | list }}
  # short outages only: no push
  - condition: template
    value_template: "{{ kinds | reject('eq', 'short') | list | count > 0 }}"
  - action: notify.mobile_app_my_phone
    data:
      title: >-
        {%- if 'failed' in kinds -%}⚠️ FloorTwin: sensor failed
        {%- elif 'ha_unreachable' in kinds -%}⚠️ FloorTwin: Home Assistant was unreachable
        {%- else -%}✅ FloorTwin: sensor back{%- endif -%}
      message: "{{ trigger.to_state.attributes.message }}"
      data:
        push:                       # iPhone: an outage breaks through focus modes
          thread-id: floortwin
          interruption-level: "{{ 'time-sensitive' if 'failed' in kinds else 'active' }}"
```

On Android replace the inner `data:` by `priority: high` and `channel: FloorTwin` (or `ttl: 0`).
A report that holds a short outage next to a failure is sent with the failure's title.

Or enter the notify service (e.g. `notify.mobile_app_my_phone`) in the expert option
`notify_service`; FloorTwin then sends each report itself, and a message when three control cycles in
a row ended with an error (0.133.1). **Diagnose → Sensoren** also counts the
outages of the last 7 days from the Home Assistant history, so sensors that drop out now and then
stand out.

**What FloorTwin sends while a sensor is away (0.92.3).**
- **Room sensor:** for the first 30 minutes nothing is sent (status *Fühler fehlen*), as before;
  the heat pump keeps its last setpoint. After that FloorTwin sends the model heating curve from
  the target and the outdoor temperature (status *Heizkurve*, "Warum?" says *Raumfühler fehlt*)
  until the room is back. The expert option `fallback_room_missing_min` sets the wait (0 = never
  send without the room).
- **Room sensor that stands still (0.134.0, under trial):** when its battery is empty, Home Assistant often goes on showing
  the last value, and FloorTwin controls a temperature that no longer exists. With `room_sensor_standstill` (page
  **Entwicklung**) a room sensor that has had no new value for `room_sensor_standstill_hours` (default 6) is reported and
  counts as missing until its value changes. For the room temperature the learned heating curve takes over at once, with the
  storage plan and with controller C alike ("Warum?" says *Raumfühler steht still*); a single room of the page *Heizkreise*
  only leaves the weighted mean. The limit adapts to the sensor: it is at least twice its longest standstill of the last 7
  days, and four times as long for a sensor that still reports, always with the same value. Does Home Assistant form your
  room temperature from several sensors? Then it goes on moving when one of them stops. So enter the single sensors on the
  page *Heizkreise*; the one that stops is then reported there.
- **Outdoor temperature:** without the sensor FloorTwin takes the weather forecast's value for
  now; without that too, the last measured value ("Warum?" says *Außentemperatur fehlt*). Since 0.133.1
  that holds for as long as the room sensor works, because the room corrects what is wrong with it;
  without the room it counts as missing after 6 hours.
- **Target temperature or operating mode (0.133.1):** nothing is sent for the time set with
  `fallback_room_missing_min`; after that FloorTwin goes on with the last value ("Warum?" says
  *Solltemperatur fehlt* or *Betriebsart fehlt*).
- **Frequency limit (0.133.1):** if FloorTwin sets it itself, it lifts the limit once after 30 minutes
  without a calculation, and at once when the heating is off or cooling, and then leaves it alone.
- **PV sensor by day, or the heat pump's values (0.108.2):** the control goes on. The unexplained heat keeps its value
  until the sensor is back, because heat nobody measured is not unexplained.
- **Hot-water, defrost or fireplace status (0.108.2):** the last value holds for 30 minutes, so a charge is not counted
  twice. After that the status counts as off.
- **Hot-water or defrost status that stays on (0.133.2):** no charge takes longer than 6 hours and no defrost longer than 2.
  After that FloorTwin reports the status, controls without it ("Warum?" says *Status hängt*) and uses it again once it has
  been off. It happens when a helper is not switched back because Home Assistant restarted during the charge.

**When a calculation ends with an error (0.133.1).** The status says *Fehler*, no setpoint is computed, and `last_updated`
stays at the last good cycle, so your automation changes to the heating curve after 45 minutes. FloorTwin tries again
every cycle. If its own memory is the reason, it goes on after three cycles with a copy that is a few hours old, or
learns again without it, and keeps the old one as `floortwin_state.json.failed` in its data folder.

**Exchanging a sensor (0.108.2).** Enter the new entity in the settings; nothing else is needed. FloorTwin notices it:
- **Room and return:** the difference of the two readings is converted at once. The lasting part of the unexplained heat
  follows within about a day.
- **A room of the circuits, the fireplace, the outdoor temperature, the weather service, the household or the prices:** what
  was learned from the old sensor is dropped where it would mislead, and learned again from Home Assistant.
- **Heat pump and defrost profiles** stay: a renamed sensor must not cost you their history.

**Fast re-publish.** Sensors written over the REST API disappear when Home Assistant restarts.
FloorTwin checks once a minute whether its outlet setpoint (or its status) is still there and, if
not, runs a cycle at once. After a cycle that could not reach Home Assistant it tries again after
one minute instead of ten.

## Backup and new installation (0.137.0)
On the page **Entwicklung** the card *Sicherung* makes a backup at any time (*Jetzt sichern*), offers each one for download and
restores it. A backup holds the settings, the house model, everything learned, the heating circuits and the statistics. The MQTT
password is not in it, nor are raw files you uploaded for a history import.

With `backup_enabled` (page **Entwicklung**, off by default) FloorTwin makes one every day at 4:30, about once a week with the
control log, and one before the first run of a new version and before a history import. The last 7 days, 4 weeks and 12 months
stay, and those made by hand or uploaded stay until you delete them. If none succeeds for two days, a message comes via
`notify_service`.

**Where they are.** In `/share/floortwin`. This folder stays when the add-on is uninstalled. Against a broken device only a copy in
another place helps: download one, or include the folder *share* in the automatic backup of Home Assistant. That backup is also the only one
that holds your automations and helpers.

**After a new installation:**
1. Install and start FloorTwin. While no room sensor is entered, the card *Sicherung* is on the page **Einstellungen**, too.
2. Choose a backup of the list, or upload a downloaded file first.
3. Choose what to restore: everything, settings only or learned data only. Press *Zurückspielen*.
4. FloorTwin backs up the present state, restarts itself and restores the backup. This takes less than a minute.
5. The card names sensors Home Assistant does not know. FloorTwin runs in shadow mode and sends nothing until you set `mode` to
   `active`.

If FloorTwin was already in active mode, the mode of the backup counts. *Learned data only* helps when the model has learned something
wrong: settings, heating circuits and statistics stay as they are. A damaged file or one of a newer version is refused, and
nothing changes.

## Heating limit and cooling start for any heat pump (0.138.0, under trial)
With `hvac_demand_enabled` (page **Entwicklung**, off by default) FloorTwin writes three sensors:

| Sensor | Content |
|---|---|
| `sensor.floortwin_heating_limit` | below this mean outdoor temperature the house needs heat |
| `sensor.floortwin_cooling_start` | above this one it needs cooling |
| `sensor.floortwin_hvac_demand` | what to do now: `heat`, `neutral` (neither) or `cool` |

**How the limits come about.** At a certain outdoor temperature the house holds its target without heating or cooling, because sun,
people and appliances replace the loss. FloorTwin computes it from the house model. Much sun lowers both limits, dull days raise them.
Outdoor temperature and sun count half from the last 24 hours and half from the forecast of the next 24 hours. If one of the two is missing,
the other counts alone. The cooling start follows `target_indoor_temp_cooling_entity` and `cooling_comfort_band_k` and is always at least
2 K above the heating limit.

**How the demand is chosen.** FloorTwin compares the mean outdoor temperature of these 48 hours with both limits. A demand lasts at least
6 hours, and `neutral` always lies between `heat` and `cool`. The state is `unknown` when FloorTwin lacks data for more than 6 hours and
after the function was switched off. The room temperature of now and the dew point are not looked at: protecting the floor against
condensation is up to the heat pump or your own automation.

**What your heat pump does with it is up to you.** FloorTwin's own control does not change. Two ways:
- **Own automation:** it reads `sensor.floortwin_hvac_demand` and switches your heat pump.
- **Settings of the heat pump:** if it has a heating limit and a cooling start as `number` or `input_number`, enter them in
  `heating_limit_control_entity` and `cooling_start_control_entity` (*Settings → Sensors → Heat pump*). FloorTwin then writes both limits there, only in
  active mode, in steps of 0.5 °C and at most once an hour. When you switch the function off, the values from before come back. The heat pump
  compares them with its own mean outdoor temperature, so it may switch earlier or later than the sensor.

**Example: filter time of the mean outdoor temperature (NIBE).** A NIBE heat pump compares a mean outdoor temperature with its heating limit and
its cooling start. Every change of the filter time lets this mean start again at the outdoor temperature of now (reported by a user). So the
example changes it between 23 and 24 hours, but only when the mean of the heat pump does not fit the demand and the outdoor temperature of now does.
Then the heat pump follows at once. The limits in the heat pump have to be the same, so enter the two entities above as well. Replace
`sensor.outdoor_temperature`, `sensor.heat_pump_mean_outdoor` and `number.filter_time` with your own entities:

```yaml
alias: FloorTwin – filter time of the heat pump
mode: single
triggers:
  - trigger: time_pattern
    minutes: "/10"
variables:
  all: >-
    {{ ['sensor.floortwin_hvac_demand', 'sensor.floortwin_heating_limit', 'sensor.floortwin_cooling_start',
        'sensor.outdoor_temperature', 'sensor.heat_pump_mean_outdoor', 'number.filter_time'] | map('states') | list }}
  demand: "{{ states('sensor.floortwin_hvac_demand') }}"
  limit: "{{ states('sensor.floortwin_heating_limit') | float(0) }}"
  start: "{{ states('sensor.floortwin_cooling_start') | float(0) }}"
  outdoor: "{{ states('sensor.outdoor_temperature') | float(0) }}"
  mean: "{{ states('sensor.heat_pump_mean_outdoor') | float(0) }}"
conditions:
  - condition: template
    value_template: "{{ 'unknown' not in all and 'unavailable' not in all }}"
  - condition: template
    value_template: >-
      {{ (demand == 'heat' and outdoor <= limit - 1 and mean > limit - 1)
         or (demand == 'neutral' and limit < outdoor < start and not limit < mean < start)
         or (demand == 'cool' and outdoor >= start + 1 and mean < start + 1) }}
actions:
  - action: number.set_value
    target:
      entity_id: number.filter_time
    data:
      value: "{{ 23 if states('number.filter_time') | float(0) == 24 else 24 }}"
```

## Cooling (0.139.0, under trial)

Both parts are off by default and are on the page **Entwicklung**, tab **Kühlung**. So far they were only tried in a simulation, not on a heat pump.

**Planner (`cooling_plan_enabled`).** It computes when cooling should begin and end, and sends nothing. The aim is a room of at most the target plus
`cooling_comfort_band_k`. The room temperature of now does not decide, the forecast for the next 24 hours does:

- **Start:** the latest full hour with which the room still stays below the limit. The screed has to be warm enough, or the supply soon reaches its lower
  limit and the heat pump switches off.
- **End:** as soon as the cold stored in the screed is enough. Until then it goes on, so runs are long and few.
- **Certainty:** FloorTwin learns how far its forecast is off in your house and keeps a distance.
- **Airing** does not end a run.

**Control (`cooling_control_enabled`).** FloorTwin leads the heat pump after this plan through the same supply setpoint as for heating, only in active mode.
The setpoint controls the degree minutes: start, a run at the smallest stage, stop. There is one way of cooling; prices do not count, and it is the
same with the storage plan and with controller C.

**Who decides about cooling.** If `heating_control_entity` is a sensor that only shows what the heat pump does now, FloorTwin decides itself, by the
demand of the section above. A thermostat, a switch or a selection is your order: then it cools only while that says `cool`. Manual hot water always
goes first. **The heat pump itself has to allow cooling**, for example by its own cooling start; FloorTwin cannot switch that on.

**What to enter** (*Settings → Sensors*):

| Option | What |
|---|---|
| `target_indoor_temp_cooling_entity` | target room temperature for cooling, for example 23 °C; empty = the target for heating |
| `cooling_dew_point_entity` | the highest dew point of the cooled rooms; without it only the heat pump's own limit counts, and the floor can get wet |
| `cooling_gm_entity` | degree minutes of the heat pump; empty = `gm_now` of `hp_start_estimate_entity` |
| `battery_soc_entity`, `battery_capacity_kwh` | state of charge and size of the battery |
| `cooling_clamp_min_abs` | lowest supply temperature, the same value as in the heat pump |

**Settings:**

| Option | Default | Meaning |
|---|---|---|
| `cooling_battery_enabled`, `cooling_battery_min_soc` | on, 20 % | count the battery: cool with PV that is left over, or from the battery down to this charge |
| `cooling_certainty_pct` | 80 % | how sure the room should stay below the limit; 50 = the bare forecast |
| `cooling_precool_k` | 0.5 K | lowest room temperature, this far below the target (only a guard) |
| `cooling_start_reserve_k` | 1.3 K | warmth of the screed a start needs, for long runs |
| `cooling_dew_point_reserve_k` | 2 K | supply at least this far above the dew point |
| `cooling_min_outdoor_c` | 15 °C | the heat pump can cool from this outdoor temperature on (data sheet); below it no start, and cooling comes in good time before when heat follows |
| `cooling_gm_start` | 100 | degree minutes at which the heat pump starts cooling (NIBE menu 1.9.5) |

If room, target or outdoor temperature are missing, or the dew point for more than 3 hours, FloorTwin does not cool. A room that is more than 0.3 K above the limit
is cooled even with an empty battery.

## FAQ
**FloorTwin does not heat.**
Check the header of the dashboard: *Schatten* means shadow mode, nothing is sent. *Sperre* means
hot water or defrost is running. If the status says *Fühler fehlen*, a required sensor is
unavailable. In active mode, check that your automation passes `target_outlet_temp_entity` to the
heat pump.

**The savings are negative.**
On a single day this is normal: the plan heated more for comfort, or the forecast was wrong. Over
weeks the number should be positive. If it is not, open **Plan & Speicher → Plan gegen
Wirklichkeit** (view Experte) and compare. A storage band that is too narrow, or prices that hardly change, leave
little to gain.

**I have no NIBE heat pump.**
Leave the NIBE options empty (degree minutes, start estimate, compressor frequency and its limit,
defrost data). FloorTwin then controls only through the supply setpoint, and the dashboard hides
those cards. The compressor profile needs a frequency sensor; without one the plan uses
`hp_min_heat_kw` and `two_node_p_max_kw`.

**How do I switch back to the legacy add-on?**
Stop FloorTwin and start ML Heating Underfloor. Both write the shared sensors with the same
entity ids. The load forecast is not shared: switch the EOS Connect sensor too.

**Where are the logs?**
The add-on's **Log** tab. The cycle log and the learned data are in `/config/floortwin`
(`data_dir`). **Diagnose → Modell & Fit → Export für die Analyse** packs everything you need for an analysis into a zip.

**The Configuration tab still shows many options.**
These are values saved by an earlier version. Press *Auf Standard aufräumen* under
**Einstellungen → Experteneinstellungen**.
