"""FloorTwin configuration.

Options come from the Home Assistant add-on file ``/data/options.json`` (or
the file named by ``FLOORTWIN_OPTIONS``).  Every option is exposed as an upper
case module attribute (``indoor_temp_entity`` -> ``INDOOR_TEMP_ENTITY``).  A few
aliases keep the attribute names of the modules taken over from the legacy
add-on (``INDOOR_TEMP_ENTITY_ID``, ``TWO_NODE_CR``, ...).

Option names are the same as in the legacy add-on wherever the meaning is the
same, so the YAML can be copied over.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sys
from typing import Any, Dict, Optional, Tuple

LOGGER = logging.getLogger(__name__)

DEFAULTS: Dict[str, Any] = {
    # --- operation ---------------------------------------------------------
    "mode": "shadow",                       # shadow | active
    "active_hours": "",                     # e.g. "08:00-20:00" (empty = always)
    "cycle_interval_minutes": 10,
    "log_level": "INFO",
    "legacy_lock_minutes": 15,
    # --- Home Assistant entities (legacy names) -----------------------------
    "target_indoor_temp_entity": "",
    "target_indoor_temp_cooling_entity": "",
    "indoor_temp_entity": "",
    "outdoor_temp_entity": "",
    "heating_control_entity": "",
    "outlet_temp_entity": "",
    "inlet_temp_entity": "",
    "flow_rate_entity": "",
    "thermal_power_entity": "",
    "power_consumption_entity": "",
    "pv_power_entity": "",
    "pv_forecast_entity": "",
    "pv_south_kwp": 0.0,                   # 0.104.0: PV size to the south, east and west; both 0 = unknown or none
    "pv_north_kwp": 0.0,                   # 0.104.0: PV size to the north
    "pv_forecast_shift_min": "auto",       # 0.80.0: minutes the PV forecast is moved later; auto = learned
    "pv_forecast_profile": "auto",         # 0.96.0: learned PV forecast factor per clock hour; off = none
    "openweathermap_temp_entity": "weather.home",
    "outdoor_forecast_bias_correction": True,   # forecast shifted by the measured outdoor error (0.27.0)
    "outdoor_forecast_bias_decay_hours": 3.0,   # the current error fades with this time constant
    "fireplace_status_entity": "",
    "fireplace_temp_entity": "",
    "sun_protection_entity": "",
    "wind_speed_entity": "",       # 0.76.0: wind speed sensor (optional; forecast from the weather entity)
    "fireplace_savings": False,             # 0.136.0 (under trial): what the fireplace saves, in the statistics
    "fireplace_water_jacket": False,        # 0.136.0 (under trial): it heats the hot water too
    "fireplace_water_temp_entity": "",      # ... seen by this tank sensor; empty = dhw_load_temp_entity
    "irradiance_entity": "",       # 0.106.0: brightness or global irradiance (only used without a PV sensor)
    "return_valve_entities": "",   # 0.42.0: valves that take heat from the floor loop (comma list)
    "dhw_status_entity": "",
    "defrost_status_entity": "",
    "disinfection_status_entity": "",
    "dhw_boost_heater_entity": "",
    "target_outlet_temp_entity": "sensor.ml_vorlauftemperatur",
    "hp_supply_setpoint_entity": "",        # 0.57.0: the heat pump's own supply setpoint (shadow comparison)
    # --- outlet limits -----------------------------------------------------
    "clamp_min_abs": 18.0,
    "clamp_max_abs": 35.0,
    "max_step_up_k": 1.0,                   # per cycle
    "max_step_down_k": 2.0,                 # per cycle
    "deadband_k": 0.2,
    "outlet_round_digits": 1,
    "off_margin_k": 2.0,                    # "no heat needed" without a measured supply: screed - margin
    "fallback_room_missing_min": 30,        # 0.92.3: room sensor missing this long → model heating curve (0 = never)
    "room_sensor_standstill": False,        # 0.134.0 (under trial): a room sensor without a new value for hours counts as missing
    "room_sensor_standstill_hours": 6.0,    # ... at least this long; longer by itself for sensors with coarse steps
    # --- heat pump drive via degree minutes (0.16.0) ------------------------------
    "hp_start_estimate_entity": "",         # e.g. sensor.wp_minuten_bis_start_heizen (gm_now, gm_start ...)
    "hp_off_below_supply_k": 0.5,           # "no heat": outlet this far below the measured supply
    "hp_start_max_delay_min": 45,           # heat wanted: compressor start within this time
    "hp_min_heat_kw": 1.5,                  # smaller demands may wait longer (then run a block)
    "hp_gm_start": 0,                       # 0.125.0: compressor starts at these GM, if the sensor does not tell; 0 = unknown
    "hp_gm_stop": 0,                        # 0.125.0: ... and stops above these
    "hp_gm_aux_start_difference": 150,      # GM floor = gm_start − this (NIBE: start difference aux heat, 0.37.0)
    "hp_heat_feedback_k_per_kwh": 1.0,      # running: K of outlet per kWh of heat short / too much
    # --- compressor frequency limit (0.44.0) -----------------------------------------
    "hp_freq_limit_enabled": False,         # publish the compressor's max. frequency for the wanted heat
    "hp_freq_limit_switch_entity": "",      # optional input_boolean: live on/off (empty = the option decides)
    "hp_freq_limit_entity": "sensor.floortwin_compressor_max_hz",   # output: the cap in Hz
    "hp_freq_limit_min_hz": 25,             # the heat pump's lowest settable cap
    "hp_freq_limit_max_hz": 120,            # published when the limit is not used (= no limit)
    "hp_freq_limit_control_entity": "",     # optional number./input_number. FloorTwin sets directly (0.45.0)
    "heating_limit_control_entity": "",     # 0.138.0: optional number./input_number. that gets the heating limit (hvacdemand.py)
    "cooling_start_control_entity": "",     # ... and the cooling start
    "hp_freq_limit_gm_target": -325,        # GM depth while limiting (NIBE stage 3 below gm_start − 3/4 · 150)
    "hp_freq_limit_low_zone_above_c": 1.0,  # 0.48.0: from this outdoor °C the NIBE itself runs 20–25 Hz (GM-led)
    "hp_freq_limit_low_min_hz": 20,         # ... down to its configured minimum frequency
    "hp_freq_limit_low_gm_tolerance": 20,   # ... with the GM steered to gm_start − this
    # --- compressor power profile (0.24.0) -------------------------------------------
    "hp_compressor_frequency_entity": "",   # e.g. sensor.nibe_eb101_ep14_actual_cpr_frequency_outdoor_unit
    "hp_source_temperature_entity": "",     # ground source: brine in; empty = outdoor temperature
    "hp_evaporator_temperature_entity": "",  # e.g. NIBE BT16 (0.28.0, defrost thresholds)
    "hp_time_to_defrost_entity": "",         # minutes to the next defrost, if the heat pump reports it
    "storage_defrost_net_heat": True,        # plan with the net heat of whole defrost cycles (0.28.0)
    "storage_defrost_marginal_cost": True,   # top of the power range costs its defrosts (0.38.0)
    "storage_cop_from_defrost_profile": True,  # 0.55.0: frost electricity from the net COP per frequency
    "storage_heat_limits_from_profile": True,   # storage plan: min/max heat per hour from the profile
    "grace_minutes": 15,
    # --- two-node model ----------------------------------------------------
    # Defaults: nightly fit on the reference installation (2026-10-01..12-01,
    # fireplace = BT53 >= 55 °C, s0 from observer consistency).  With
    # two_node_params_source: auto they are only the fallback and the start
    # point of the first nightly fit.
    "two_node_cr": 28.7465,
    "two_node_cs": 6.0639,
    "two_node_r": 0.7862,
    "two_node_u": 0.1278,
    "two_node_gpv": 1.0263,
    "two_node_bl": 0.3765,
    "two_node_gfp": 4.4685,
    "two_node_q0": -0.1322,
    "two_node_s0": -0.41,
    "two_node_eta": 1.0,
    "two_node_kv": 0.0,
    "two_node_dpv": 0.0,                        # 0.43.0: extra PV gain after solar noon
    "two_node_uw": 0.0,                         # 0.76.0: extra heat loss per K and m/s wind [kW/(K·m/s)]
    "two_node_flow_lpm": 13.2,
    "heat_carrier": "water",               # 0.80.0: water, glycol_25, glycol_35 (heat per litre)
    "floor_min_spread_k": 1.0,             # 0.80.0: supply − return for the return to measure the screed
    "two_node_p_max_kw": 8.0,
    "two_node_horizon_hours": 12,
    "two_node_disturbance_sigma_kw": 0.001,
    "two_node_disturbance_decay_hours": 3.0,
    "two_node_disturbance_slow_hours": 12.0,    # 0.41.3: what lasted this long stays in forecasts; 0 = off
    "disturbance_forecast": "fade",             # 0.97.0: storage plan and heat forecast; off = do not carry it on
    "two_node_gain_profile": True,              # 0.43.0: daily pattern of the unexplained heat in forecasts
    "two_node_profile_observer": False,         # 0.109.0 (under trial): this pattern is known heat for the observer
    "two_node_missing_heat": False,             # 0.121.0 (under trial): the plan counts the missing heat measured over 7 days
    "two_node_weather_loss": False,             # 0.111.0 (under trial): learned delay of the walls and wind loss
    "lowering_log": False,                      # 0.112.0 (under trial): what planned lowerings and raises really cost and the times outside the band, observation only
    "two_node_airing_drop_k": 0.25,             # 0.43.0: room fall that counts as airing; 0 = off
    "two_node_airing_window_min": 10,           # 0.46.0: ... within this many minutes (10–60; was 60)
    "two_node_airing_own_trend": False,         # 0.123.0 (under trial): the room's own slow fall before does not count as airing
    "two_node_airing_not_above_model": False,   # under trial: a fall that ends above the calculated room is no airing
    "two_node_fit_airing_drop_k": 0.25,         # 0.60.0: the fit's own airing filter (fall in 60 min); 0 = off
    "two_node_fit_heat_balance": False,         # 0.99.0 (under trial): use the set fitted with the measured heat
    "pv_forecast_formats": False,               # 0.103.0 (under trial): Solcast, lists, several forecast sensors
    "sun_season": False,                        # 0.105.0 (under trial): yearly course of the sun heat per kW PV
    "sun_without_pv": False,                    # 0.106.0 (under trial): sun heat from sky and weather, no PV needed
    "fire_forecast_ramp": False,                # 0.107.0 (under trial): calm forecast in the first hour of a fire
    "import_areas": True,                       # 0.108.0 (on by default since 0.142.0): history import per area, or Home Assistant alone
    "setup_guide": False,                       # 0.103.0 (under trial): guided setup with the mode switch
    "two_node_disturbance_keep": True,          # 0.99.0 (on by default since 0.142.0): carry the unexplained heat over to a new set
    "two_node_params_source": "auto",       # auto (0.98.0: default) = nightly fit once it has learned; config
    "fireplace_duration_hours": 3.5,
    # --- controller C ------------------------------------------------------
    "cascade_kp": 2.0,
    "cascade_ti_hours": 12.0,
    "cascade_slab_hours": 2.5,
    "cascade_calm": False,                  # 0.131.0 (under trial): controller C with the filtered room and a minimum pause
    "cascade_after_gains": False,           # 0.145.0 (under trial): controller C aims higher after fire and sun, its pause ends when heat is needed soon
    "forecast_course": False,               # 0.141.0 (under trial): evenest heat over the next 12 h (foresight.py); the plan aims higher around a fire
    "pv_snow": False,                       # 0.141.0 (under trial): snow on the PV modules (snowpv.py)
    "cascade_after_dhw": False,             # 0.132.0 (under trial): controller C goes on heating right after hot water, by its demand then
    "cascade_cop": False,                   # under trial: the tuning of controller C counts electricity by the learned net COP (ctune.py)
    "cascade_autotune": False,              # 0.124.0 (under trial): controller C tunes itself (ctune.py)
    "cascade_i_zone_k": 0.15,               # integrate only room errors within ±this [K]
    # --- nightly fit -------------------------------------------------------
    "two_node_fit_enabled": True,
    "two_node_fit_time": "03:15",
    "two_node_fit_window_days": 60,
    "two_node_fit_use_import": False,
    "two_node_fit_validation_days": 4,
    "two_node_fit_max_step": 0.15,
    # --- target offsets: cheap / expensive power, PV surplus ------------------
    "electricity_price_enabled": False,
    "price_entity": "",                    # 0.81.0: HA price sensor (Nordpool, EPEX Spot, Octopus …); empty = Tibber
    "price_cheap_offset_k": 0.2,
    "price_expensive_offset_k": 0.2,
    "pv_offset_k": 0.5,
    "price_window_hours": 24,
    "household_power_offset_kw": 0.7,
    "household_power_entity": "",          # 0.95.0: house electricity (heat pump included) → hourly profile
    "battery_soc_entity": "",              # 0.95.0: home battery state of charge (%)
    "battery_capacity_kwh": 0.0,           # 0.95.0: usable capacity; 0 = no battery in the PV surplus
    "battery_charge_max_kw": 0.0,          # 0.95.0: highest charge power; 0 = no limit
    "price_cache_refresh_minutes": 60,
    "price_forecast_entity": "",           # Energy Price Forecast EU sensor: hours beyond Tibber (0.31.0)
    "feed_in_tariff_eur_kwh": 0.079,
    "fixed_price_eur_kwh": 0.0,            # 0.90.0: fixed grid price; 0 = off (Tibber / price sensor only)
    "hp_expected_power_fallback_kw": 1.5,
    "hp_power_min_samples": 1,
    "hp_power_window_hours": 6,
    "hp_power_min_on_w": 300,
    "heating_min_thermal_power_kw": 0.5,
    "cooling_min_thermal_power_kw": -0.5,
    "defrost_recovery_grace_minutes": 30,   # max. recovery after a defrost before the rest is a shortfall
    # --- heat pump load forecast (EOS Connect; legacy names) -----------------
    "heat_forecast_enabled": True,
    "heat_forecast_horizon_hours": 48,
    "heat_forecast_include_dhw": True,
    "cop_start_intercept": 5.0,
    "cop_start_slope": 0.2,
    "cop_min_value": 1.5,
    "cop_max_value": 10.0,
    "cop_half_life_days": 45.0,
    "profile_half_life_days": 0.0,
    "cop_min_hours_per_bin": 2.0,
    "cop_bin_width_k": 2.0,
    "cop_max_bin_weight_share": 0.4,
    "standby_default_kw": 0.05,
    "dhw_default_daily_kwh": 1.1,
    # --- hot water in the plan (0.33.0) ----------------------------------------
    "dhw_plan_enabled": False,
    "dhw_precharge_steady": False,              # 0.130.0 (under trial): controller C pre-charges by the steady demand
    "dhw_window_start": "06:00",
    "dhw_window_end": "18:00",
    "dhw_target_c": 45.0,
    "dhw_load_temp_entity": "",
    "dhw_top_temp_entity": "",
    "dhw_volume_l": 400.0,
    "dhw_max_charges_per_day": 2,
    "dhw_extra_charge_below_c": 43.0,
    "dhw_go_entity": "sensor.floortwin_dhw_go",
    "dhw_go_format": "on_off",
    "dhw_go_minutes": 45,
    # --- screed as storage (plans/SCREED_STORAGE.md) ---------------------------
    "storage_mode": "off",                  # off | shadow | active (C executes the plan)
    "storage_horizon_hours": 24,
    "storage_max_screed_c": 29.0,
    "storage_comfort_weight": 0.05,         # €/(K·h) below the target
    "storage_cop_per_k": 0.025,             # COP loss per K of extra supply temperature
    "storage_deviation_cost_eur_per_kwh": 0.02,   # 0.58.0: graduated cost of leaving controller C's heat
    "storage_smoothing_eur_per_kw": 0.03,   # 0.54.0: was 0.002 – steadier heat, fewer 70–80-Hz phases
    "storage_start_cost_eur": 0.15,         # € per compressor start in the plan (fewer starts)
    "storage_min_run_hours": 3,             # a run started by the plan lasts at least this long
    "hp_delay_in_plan": False,              # 0.131.0 (under trial): start delay, warm-up, run-on and decided pauses in the plan (hpdelay.py)
    "storage_min_pause_hours": 3,           # 0.110.0, default since 0.127.0: a planned pause lasts at least this long; 0 = off
    "storage_defrost_due": True,            # 0.110.0, default since 0.127.0: the plan expects the heat the next defrost will take
    "hp_gm_no_step_limit": True,            # 0.110.0, default since 0.127.0: degree minutes without the step limit, heat again in a defrost
    "hp_freq_limit_window": False,          # 0.115.0 (under trial): one frequency per heating window, setpoint and hot water calm
    "hp_freq_limit_window_budget_kwh": 0.5,  # under trial with it: the limit changes only for more than this at the window's end
    "hp_freq_limit_floor_line": False,      # under trial: smallest frequency over the outdoor temperature, learned (floorline.py)
    "hp_freq_limit_window_carry_all": False,  # 0.143.0 (under trial): all missing heat goes on to the next windows, not once and 1 kWh at most
    "hp_freq_limit_window_adapt": False,    # 0.144.0 (under trial): the window's length follows the last windows and how it began; counts down to the end
    "hp_freq_limit_correction_by_hz": False,  # under trial: profile correction per frequency, converted when the profile is relearned
    "storage_comfort_reserve_k": 0.05,      # planning reserve above the lower band edge (0.37.0)
    "storage_reserve_k_per_k": 0.0,         # 0.91.0: extra reserve per K of outdoor forecast error and hour into a dear stretch (0 = off)
    "storage_plan_change_eur_per_kwh": 0.03,  # € per kWh the new plan deviates from the previous one (0.30.0)
    "storage_objective": "goals",           # 0.82.0: goals (cost → starts → run hours) | weights (before 0.82.0)
    "storage_cost_tolerance_pct": 3.0,      # 0.82.0: extra cost allowed for fewer starts and longer runs
    "storage_ramp_kw_per_h": 0.8,           # 0.82.0: soft start – rise of the heat per hour (0 = off)
    "presence_entities": "",                # 0.114.0 (under trial): zone.home or persons (comma list), empty = off
    "comfort_start_after_fall": False,      # 0.113.0 (under trial): measured room, its fall and the fall after a start
    "comfort_start_enabled": True,          # 0.83.0: start before the room leaves the band (comfortguard)
    "room_control_mode": "shadow",          # 0.84.0: off | shadow | active – weighted room mean (rooms.py)
    "room_control_max_shift_k": 0.5,        # 0.84.0: limit of the reference target shift
    "balance_compare": False,              # 0.128.0 (under trial): test change and before/after comparison on Heizkreise
    "balance_room_source": "nights",        # 0.87.0: nights | room_model – room temperatures for the balancing
    # --- cooling (prepared, 0.4.0 logs only) ---------------------------------
    "cooling_mode": "shadow",               # off | shadow
    "cooling_clamp_min_abs": 18.0,
    "cooling_shutdown_margin_k": 1.0,
    "cooling_min_power_kw": 1.5,
    "cooling_comfort_band_k": 0.3,
    "cooling_plan_enabled": False,          # 0.139.0 (under trial): best start for a long cooling run (coolplan.py)
    "cooling_control_enabled": False,       # 0.139.0 (under trial): FloorTwin leads the heat pump while cooling (cooldrive.py)
    "cooling_battery_enabled": True,        # the plan counts PV and the battery's state of charge
    "cooling_battery_min_soc": 20.0,        # % that stay in the battery for the house
    "cooling_certainty_pct": 80.0,          # the room stays below the band with this certainty; 50 = the bare forecast
    "cooling_precool_k": 0.5,               # lowest room, this far below the target
    "cooling_start_reserve_k": 1.3,         # warmth of the screed a start needs (long runs)
    "cooling_min_outdoor_c": 15.0,          # the heat pump cools only from this outdoor temperature on
    "cooling_dew_point_entity": "",         # the highest dew point of the cooled rooms; empty = no dew point limit
    "cooling_dew_point_reserve_k": 2.0,     # supply at least this far above it
    "cooling_gm_entity": "",                # degree minutes of the heat pump; empty = gm_now of hp_start_estimate_entity
    "cooling_gm_start": 100.0,                # the compressor starts to cool from here (NIBE menu 1.9.5)
    # --- sensor health (0.89.0, health.py) -------------------------------------
    "notify_service": "",                   # e.g. notify.mobile_app_phone: push on sensor outages (empty = off)
    # --- own sensors via MQTT discovery (0.88.0, mqtt.py) ----------------------
    "mqtt_discovery": True,                 # off: REST as before (no unique ID in Home Assistant)
    "mqtt_host": "",                        # empty: the Supervisor's MQTT service (Mosquitto add-on)
    "mqtt_port": 1883,
    "mqtt_username": "",
    "mqtt_password": "",
    "mqtt_discovery_prefix": "homeassistant",
    # --- storage -----------------------------------------------------------
    "data_dir": "/config/floortwin",
    "backup_enabled": False,                # 0.137.0 (under trial): a backup every day and before every update (backup.py)
    "hvac_demand_enabled": False,           # 0.138.0 (under trial): sensors heating limit, cooling start, demand (hvacdemand.py)
}

# Attribute names used by the modules taken over from the legacy add-on.
ALIASES: Dict[str, str] = {
    "INDOOR_TEMP_ENTITY_ID": "indoor_temp_entity",
    "OUTDOOR_TEMP_ENTITY_ID": "outdoor_temp_entity",
    "ACTUAL_OUTLET_TEMP_ENTITY_ID": "outlet_temp_entity",
    "INLET_TEMP_ENTITY_ID": "inlet_temp_entity",
    "THERMAL_POWER_ENTITY_ID": "thermal_power_entity",
    "PV_POWER_ENTITY_ID": "pv_power_entity",
    "DHW_STATUS_ENTITY_ID": "dhw_status_entity",
    "FIREPLACE_STATUS_ENTITY_ID": "fireplace_status_entity",
    "SUN_PROTECTION_ENTITY_ID": "sun_protection_entity",
    "TWO_NODE_CR": "two_node_cr", "TWO_NODE_CS": "two_node_cs", "TWO_NODE_R": "two_node_r",
    "TWO_NODE_U": "two_node_u", "TWO_NODE_GPV": "two_node_gpv", "TWO_NODE_BL": "two_node_bl",
    "TWO_NODE_GFP": "two_node_gfp", "TWO_NODE_Q0": "two_node_q0", "TWO_NODE_S0": "two_node_s0",
    "TWO_NODE_ETA": "two_node_eta", "TWO_NODE_KV": "two_node_kv",
    "TWO_NODE_DPV": "two_node_dpv",
    "TWO_NODE_UW": "two_node_uw",
}

# 0.81.0: the options shown in Home Assistant's configuration tab; every other option is "expert":
# optional in the schema (HA hides it until set) and edited on the dashboard's settings page.
BASIC = (
    "mode", "log_level",
    "target_indoor_temp_entity", "indoor_temp_entity", "outdoor_temp_entity", "heating_control_entity",
    "outlet_temp_entity", "inlet_temp_entity", "flow_rate_entity", "thermal_power_entity",
    "power_consumption_entity", "pv_power_entity", "pv_forecast_entity", "openweathermap_temp_entity",
    "fireplace_temp_entity", "dhw_status_entity", "defrost_status_entity", "target_outlet_temp_entity",
    "clamp_min_abs", "clamp_max_abs",
    "electricity_price_enabled", "price_entity", "feed_in_tariff_eur_kwh",
    "storage_mode", "dhw_plan_enabled", "cooling_mode",
)

# 0.88.0: never shown on the dashboard, in the export or in the log
SECRET_OPTIONS = ("mqtt_password",)
# 0.137.0: old name → new name of an option; a value saved (or backed up) under the old name still counts
RENAMED: Dict[str, str] = {}

OPTIONS_FILE = os.environ.get("FLOORTWIN_OPTIONS", "/data/options.json")

_module = sys.modules[__name__]


# Limits of the number options that have none in the add-on's schema.  A value outside can be stored there; the control
# must not stop because of it (0 as heat capacity, step limit or cycle time): below → the default, above → the largest.
LIMITS: Dict[str, Tuple[float, float]] = {
    "cycle_interval_minutes": (1, 60), "legacy_lock_minutes": (0, 1440), "clamp_min_abs": (5.0, 60.0), "clamp_max_abs": (10.0, 70.0),
    "max_step_up_k": (0.1, 50.0), "max_step_down_k": (0.1, 50.0), "deadband_k": (0.0, 5.0), "outlet_round_digits": (0, 3),
    "off_margin_k": (0.0, 20.0), "grace_minutes": (0, 240), "defrost_recovery_grace_minutes": (0, 240),
    "two_node_cr": (0.1, 500.0), "two_node_cs": (0.1, 500.0), "two_node_r": (0.01, 50.0), "two_node_u": (0.005, 5.0),
    "two_node_gpv": (0.0, 50.0), "two_node_bl": (0.0, 1.0), "two_node_gfp": (0.0, 50.0), "two_node_q0": (-10.0, 10.0),
    "two_node_s0": (-10.0, 10.0), "two_node_eta": (0.05, 2.0), "two_node_flow_lpm": (0.5, 500.0), "two_node_p_max_kw": (0.5, 200.0),
    "two_node_horizon_hours": (2, 48), "two_node_disturbance_sigma_kw": (0.0, 1.0), "two_node_disturbance_decay_hours": (0.0, 240.0),
    "fireplace_duration_hours": (0.0, 24.0), "cascade_kp": (0.0, 50.0), "cascade_ti_hours": (0.0, 1000.0), "cascade_slab_hours": (0.5, 24.0),
    "two_node_fit_window_days": (1, 3650), "two_node_fit_validation_days": (1, 60), "two_node_fit_max_step": (0.0, 10.0),
    "price_cache_refresh_minutes": (5, 1440), "feed_in_tariff_eur_kwh": (-1.0e4, 1.0e4), "hp_expected_power_fallback_kw": (0.0, 50.0),
    "hp_power_min_samples": (1, 1000), "hp_power_window_hours": (1, 168), "hp_power_min_on_w": (0, 5000),
    "heating_min_thermal_power_kw": (0.0, 50.0), "cooling_min_thermal_power_kw": (-50.0, 0.0), "cooling_clamp_min_abs": (5.0, 30.0),
    "cooling_shutdown_margin_k": (0.0, 20.0), "cooling_min_power_kw": (0.1, 50.0), "cooling_comfort_band_k": (0.0, 5.0),
}
PAIRS = (("clamp_min_abs", "clamp_max_abs"), ("hp_freq_limit_min_hz", "hp_freq_limit_max_hz"), ("cop_min_value", "cop_max_value"))
_WARNED: Dict[str, str] = {}               # one line in the log per bad value, not one per reload
_GIVEN: Dict[str, Any] = {}                # the options as stored, before the limits
SWAPPED: set = set()                       # lower options of PAIRS that stand above their upper one now


def _warn(key: str, text: str, mark: str = "") -> None:
    if _WARNED.get(mark or key) != text:
        _WARNED[mark or key] = text
        LOGGER.warning("Option %s: %s", key, text)


def limited(key: str, value: Any) -> Any:
    """``value`` of a number option inside :data:`LIMITS`; "nan" / "inf" count as not set."""
    default = DEFAULTS[key]
    if isinstance(default, bool) or not isinstance(value, (int, float)):
        return value
    if not math.isfinite(value):
        _warn(key, f"{value} is no number, {default} is used")
        return default
    lo, hi = LIMITS.get(key, (-math.inf, math.inf))
    if lo <= value <= hi:
        _WARNED.pop(key, None)
        return value
    used = default if value < lo else hi
    _warn(key, f"{value} is outside {lo} to {hi}, {used} is used")
    return used


def _check_pairs() -> None:
    """Limits that contradict each other: a lower one above the upper one would hold the control on one value."""
    SWAPPED.clear()
    for low, high in PAIRS:
        a, b = getattr(_module, low.upper()), getattr(_module, high.upper())
        if a > b:
            SWAPPED.add(low)
            _warn(low, f"{a} is above {high} ({b}), both are swapped", mark=f"{low} > {high}")
            setattr(_module, low.upper(), b)
            setattr(_module, high.upper(), a)
        else:
            _WARNED.pop(f"{low} > {high}", None)


_ENTITY_KEY = re.compile(r"_(entity|entities)$|^notify_service$")
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"))


def typed(key: str, value: Any) -> Any:
    """0.133.2: a text option as it was meant.  An entity copied with a space, an invisible character or a capital letter
    was not found in Home Assistant, and its sensor counted as missing."""
    if not isinstance(value, str) or key in SECRET_OPTIONS:
        return value
    value = value.translate(_INVISIBLE).strip()
    return value.lower() if _ENTITY_KEY.search(key) else value


def _coerce(default: Any, value: Any) -> Any:
    if value is None:
        return default
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if isinstance(default, str) and isinstance(value, bool):
        # YAML 1.1 reads an unquoted ``off`` as false (list options such as storage_mode).
        return default if value else "off"
    if isinstance(default, int) and not isinstance(default, bool):
        try:
            return int(float(value))
        except (TypeError, ValueError, OverflowError):
            return default
    if isinstance(default, float):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default
    return value if isinstance(value, str) else str(value)


def renamed(options: Dict[str, Any]) -> Dict[str, Any]:
    """``options`` with the names of today; a value under the new name wins."""
    out = {k: v for k, v in options.items() if k not in RENAMED}
    for old, new in RENAMED.items():
        if old in options:
            out.setdefault(new, options[old])
    return out


def apply(options: Dict[str, Any]) -> None:
    """Set the module attributes from ``options`` (missing keys -> defaults)."""
    global _GIVEN
    options = renamed(options)
    _GIVEN = dict(options)
    for key, default in DEFAULTS.items():
        setattr(_module, key.upper(), limited(key, _coerce(default, typed(key, options.get(key)))))
    _check_pairs()
    if not str(_module.DATA_DIR).strip():
        _module.DATA_DIR = DEFAULTS["data_dir"]   # an empty data_dir would crash-loop the add-on
    for alias, key in ALIASES.items():
        setattr(_module, alias, getattr(_module, key.upper()))
    _module.OPTIONS = {k: getattr(_module, k.upper()) for k in DEFAULTS}


def set_option(key: str, value: Any) -> None:
    """Change one option at runtime (tests, dashboard previews)."""
    apply({**_GIVEN, key: value})


_OPTIONS_MTIME: Dict[str, float] = {}
_LOADED: Dict[str, bool] = {}               # files read successfully once


def reload_if_changed(path: str = "") -> bool:
    """Reload the options when the options file changed since the last (re)load."""
    path = path or OPTIONS_FILE
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return False
    last = _OPTIONS_MTIME.get(path)
    if last is None:
        _OPTIONS_MTIME[path] = mtime
        return False
    if mtime == last:                       # 0.108.2: also an older file put back (backup)
        return False
    load(path)
    return _OPTIONS_MTIME.get(path) != last


def load(path: str = "") -> Dict[str, Any]:
    path = path or OPTIONS_FILE
    options: Dict[str, Any] = {}
    # 0.108.2: before reading – a file that changes meanwhile is read again in the next cycle
    try:
        mtime: Optional[float] = os.path.getmtime(path)
    except OSError:
        mtime = None
    try:
        with open(path, encoding="utf-8") as fh:
            options = json.load(fh) or {}
        if not isinstance(options, dict):
            raise ValueError("no set of options")
        _LOADED[path] = True
    except (OSError, ValueError) as exc:
        if _LOADED.get(path):
            # 0.108.2: a file caught half-written must not switch a running control to the defaults (no
            # sensors, shadow mode); the time stamp stays, so the next cycle reads it again
            LOGGER.warning("Options file %s unreadable (%s) – keeping the current options", path, exc)
            return dict(getattr(_module, "OPTIONS", {}))
        options = {}
        if isinstance(exc, FileNotFoundError):
            LOGGER.info("No options file %s – using defaults", path)
        else:
            LOGGER.warning("Options file %s unreadable (%s) – using defaults", path, exc)
    if mtime is not None:
        _OPTIONS_MTIME[path] = mtime
    apply(options)
    return options


def blocking_entities() -> list:
    return [e for e in (DHW_STATUS_ENTITY, DEFROST_STATUS_ENTITY,  # noqa: F821
                        DISINFECTION_STATUS_ENTITY, DHW_BOOST_HEATER_ENTITY) if e]  # noqa: F821


def time_of_day(text: Any, default: Tuple[int, int]) -> Tuple[int, int]:
    """(hour, minute) of an option like "03:15"; "24:00" is midnight, anything else that is no time of day gives
    ``default`` (0.133.1: "25:00" was never reached, so the nightly learning never ran)."""
    try:
        hour, minute = (int(x) for x in str(text).strip().split(":", 1))
    except ValueError:
        return default
    hour = 0 if (hour, minute) == (24, 0) else hour
    return (hour, minute) if 0 <= hour <= 23 and 0 <= minute <= 59 else default


def climate_mode(state: Any) -> str:
    """'heating', 'cooling' or 'off' from the heating control entity state."""
    if state is None:
        return "off"
    s = str(state).lower().strip()
    if s in ("heat", "auto", "heating", "heat_cool", "on"):       # heat_cool: a thermostat that switches by itself
        return "heating"
    if s in ("cool", "cooling"):
        return "cooling"
    return "off"


apply({})
