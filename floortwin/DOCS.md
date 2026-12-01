# FloorTwin

Control for underfloor heating with a heat pump, built on a **two-node model** (room + screed)
and **controller C** (screed cascade). FloorTwin is a separate add-on next to
**ML Heating Underfloor** (legacy); you can switch between the two at any time.

## How it works
- **Observer:** every cycle it estimates the screed temperature and the "unexplained heat"
  (people, ventilation). Inputs are the room temperature, the return temperature and the thermal
  power.
- **Controller C:** works out how warm the screed has to be for the room to hold its target,
  and the outlet that brings the screed there in about 2.5 h. It uses the outdoor-temperature
  and PV forecasts, the fireplace and the sun protection.
- **Pausing:** when the screed needs no heat, FloorTwin sends an outlet below the current one.
  The NIBE then reduces its degree minutes and pauses.
- **Price and PV:** the offsets shift the room target, as in the legacy add-on.
- **Nightly fit (FloorTwin learns on its own):** every night the model parameters are refitted
  from the Home Assistant history. A new set is accepted only if it predicts the held-out days at
  least 0.5 % better, so the parameters do not wander without a reason.
  - s0 (screed vs return) is re-estimated every night so that the observer needs no unexplained
    heat on average.
  - As a check, the mean unexplained heat on the held-out days must stay within ±0.5 kW.

## Introduction, step by step
1. **Install and start in shadow** (`mode: shadow`, the default). FloorTwin only computes and
   writes `sensor.floortwin_*`, so it can run **next to the legacy add-on**. On the first start it
   imports the legacy data store, fitted parameters and observer state once.
2. **Options:** entity options have the same names as in the legacy add-on and can be copied.
   - Leave `flow_rate_entity` empty: FloorTwin then uses the heating-circuit flow
     `two_node_flow_lpm`, not the heat-pump flow.
   - Set `two_node_params_source: auto`. FloorTwin starts from the imported legacy data and fit,
     and corrects s0 in its first nightly run.
   - **Legacy learner:** once the FloorTwin dashboard shows a successful nightly fit ("accepted" or
     "s0 nachgeführt"), switch off the legacy fit with `two_node_fit_enabled: false` in the legacy
     add-on. FloorTwin then learns alone from the Home Assistant history. If FloorTwin already had
     its own data when it imported legacy data, the legacy data store is merged in as a seed.
3. **Watch for 1–2 weeks:** the dashboard's "Log-Auswertung" shows the prediction accuracy and how
   the FloorTwin outlet differs from the legacy outlet, and ends with an assessment.
4. **Active during the day:** stop the legacy add-on, then set `mode: active` and
   `active_hours: "08:00-20:00"`. Outside this window FloorTwin sends the model's heating curve
   without controller C, so the outlet is never left at the last daytime value.
5. **Around the clock:** clear `active_hours`.

FloorTwin never sends while the legacy add-on is still writing `sensor.ml_heating_state` (lock
against running together, `legacy_lock_minutes`).

## Switching back to legacy
Stop FloorTwin and start the legacy add-on. Both add-ons write the shared sensors with the same
entity ids:
- the outlet setpoint (`target_outlet_temp_entity`);
- `sensor.ml_heating_state`;
- `sensor.ml_heating_two_node_*`;
- the price sensors.

## Sensors
| Sensor | Content |
|---|---|
| `target_outlet_temp_entity` | outlet setpoint (active mode only) |
| `sensor.ml_heating_state` | legacy status codes: 0 OK, 1 heating curve instead of controller C, 2 blocking or hold after blocking, 3 network, 4 missing sensors, 6 off or cooling, 7 error. The FloorTwin code is in the attribute `floortwin_code` |
| `sensor.ml_heating_two_node_slab_temp` | estimated screed temperature |
| `sensor.ml_heating_two_node_predicted_indoor` | room temperature in 4 h |
| `sensor.ml_heating_two_node_outlet_cascade` | outlet of controller C |
| `sensor.ml_heating_two_node_mae` / `_fit` | prediction accuracy / nightly fit |
| `sensor.floortwin_outlet` | outlet (also in shadow); attribute `legacy_outlet` for comparison |
| `sensor.floortwin_controller` | screed target and controller details |
| `sensor.floortwin_status` | status text; attribute `code`: 0 controller C, 2 blocking, 3 network, 4 sensors, 5 hold after blocking, 6 off, 7 error, 8 heating curve, 9 cooling not active |
| `sensor.floortwin_cooling_plan` | cooling planner (prepared, cooling mode only) |

## Cooling
In 0.4.x FloorTwin does not control cooling. In cooling mode it sends nothing and reports status 9,
but the cooling planner computes and logs. Use the legacy add-on in summer.

## Files
Everything is in the add-on config folder under `floortwin/`:
- `floortwin_state.json`: state;
- `floortwin_log.jsonl`: log, one row per cycle;
- `two_node_data/`: data store and nightly fit.
