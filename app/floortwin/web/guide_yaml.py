"""The example automations of the add-on documentation, for the guided setup (0.103.0).

The German text is the one of ``floortwin/DOCS.de.md``, the English one (``locale/en.json``) that of
``floortwin/DOCS.md``; ``tests/test_guide.py`` compares them, so change both places together.
``guide.automation`` puts the installation's own entities in."""

from ..i18n import N_

SUPPLY = N_("""alias: FloorTwin Vorlauf an die Wärmepumpe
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
  max_age_min: 45       # schweigt = so lange kein Lebenszeichen
  age_min: >-
    {% set at = as_timestamp(state_attr('sensor.floortwin_status', 'last_updated'), none) %}
    {{ ((as_timestamp(now()) - at) / 60) | round(0) if at is not none else 9999 }}
  floortwin_mode: "{{ state_attr('sensor.floortwin_status', 'mode') }}"
actions:
  - choose:
      # FloorTwin läuft und regelt: seinen Wert weitergeben
      - conditions: >-
          {{ age_min | float < max_age_min and floortwin_mode == 'active'
             and has_value('sensor.ml_vorlauftemperatur') }}
        sequence:
          - action: number.set_value
            target:
              entity_id: number.heat_pump_supply_setpoint
            data:
              value: "{{ states('sensor.ml_vorlauftemperatur') | float | round(1) }}"
    # FloorTwin schweigt oder ist im Schattenbetrieb: die gelernte Heizkurve bei der aktuellen
    # Außentemperatur. Schweigt es, erst 5 Minuten warten (Home Assistant ist vielleicht gerade
    # gestartet; ein neuer Wert startet diese Automation neu). Die Zahlen in float(...) zählen
    # nur, wenn die Heizkurve oder der Außenfühler fehlt.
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
""")

SILENT = N_("""alias: FloorTwin schweigt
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
      title: "⚠️ FloorTwin schweigt"
      message: >-
        Die Wärmepumpe folgt jetzt der gelernten Heizkurve
        (Vorlauf {{ states('number.heat_pump_supply_setpoint') }} °C). Bitte das Add-on prüfen.
""")

# 0.133.1: stands above the message in SILENT when FloorTwin sets the compressor's frequency limit itself
LIMIT = N_("""  # FloorTwin schweigt: seine letzte Frequenzgrenze aufheben, sonst bleibt sie in der Wärmepumpe
  - action: number.set_value
    target:
      entity_id: number.heat_pump_max_frequency
    data:
      value: 120
""")
