# FloorTwin

Regelung für Fußbodenheizungen mit Wärmepumpe. Grundlage ist ein **Zwei-Knoten-Modell** (Raum + Estrich),
geregelt wird mit dem **Regler C** (Estrich-Kaskade). FloorTwin ist ein eigenes Add-on neben
**ML Heating Underfloor** (Legacy). Du kannst jederzeit zwischen beiden wechseln.

## So funktioniert es
- Ein Beobachter schätzt in jedem Zyklus die Estrichtemperatur und die „unerklärte Wärme“ (Personen, Lüften).
  Er nutzt dafür Raumtemperatur, Rücklauf und Wärmeleistung.
- Regler C rechnet aus, wie warm der Estrich sein muss, damit der Raum das Ziel hält. Daraus ergibt sich der
  Vorlauf, der den Estrich in etwa 2,5 h dorthin bringt. Außentemperatur- und PV-Prognose, Kamin und
  Sonnenschutz fließen ein.
- Braucht der Estrich keine Wärme, sendet FloorTwin einen Vorlauf unter dem aktuellen. Die NIBE baut dann
  Gradminuten ab und pausiert.
- Preis- und PV-Offset wirken wie bisher auf das Raumziel.
- Jede Nacht werden die Modellparameter aus dem HA-Verlauf neu gefittet. Übernommen werden sie nur, wenn sie
  die letzten Tage besser vorhersagen.

## Einführung Schritt für Schritt
1. **Installieren und im Shadow starten** (`mode: shadow`, Standard). FloorTwin rechnet und schreibt nur
   `sensor.floortwin_*`. Es kann **parallel zum Legacy-Add-on** laufen. Beim ersten Start übernimmt es
   einmalig Datenspeicher, gefittete Parameter und Beobachterzustand von Legacy.
2. **Optionen:** Die Entitäten haben dieselben Namen wie bei Legacy und lassen sich übernehmen.
   `flow_rate_entity` bleibt leer, dann gilt der Heizkreis-Durchfluss `two_node_flow_lpm`, nicht der
   WP-Durchfluss. Hat der nächtliche Fit bei Legacy stabil gearbeitet: `two_node_params_source: auto`.
3. **1–2 Wochen beobachten:** Im Dashboard unter „Log-Auswertung“ siehst du die Genauigkeit und wie sich der
   FloorTwin-Vorlauf vom Legacy-Vorlauf unterscheidet. Am Ende steht eine Bewertung.
4. **Aktiv tagsüber:** Legacy-Add-on stoppen, `mode: active`, `active_hours: "08:00-20:00"`.
   Außerhalb dieses Fensters sendet FloorTwin die Heizkurve des Modells, ohne Regler C. Der Vorlauf
   bleibt also nachts nicht auf dem letzten Tageswert stehen.
5. **Rund um die Uhr:** `active_hours` leeren.

FloorTwin sendet nie, solange Legacy noch `sensor.ml_heating_state` schreibt (Sperre gegen Doppelbetrieb,
`legacy_lock_minutes`).

## Zurück zu Legacy
FloorTwin stoppen, Legacy starten. Die gemeinsamen Sensoren haben bei beiden Add-ons dieselbe Entity-ID:
- der Vorlauf-Sollwert (`target_outlet_temp_entity`)
- `sensor.ml_heating_state`
- `sensor.ml_heating_two_node_*`
- die Preis-Sensoren

## Sensoren
| Sensor | Inhalt |
|---|---|
| `target_outlet_temp_entity` | gesendeter Vorlauf (nur aktiv) |
| `sensor.ml_heating_state` | Status mit den Legacy-Codes: 0 OK, 1 Heizkurve statt Regler C, 2 Sperre oder Haltezeit danach, 3 Netz, 4 Fühler fehlen, 6 aus bzw. Kühlen, 7 Fehler. Der genaue FloorTwin-Code steht im Attribut `floortwin_code` |
| `sensor.ml_heating_two_node_slab_temp` | geschätzte Estrichtemperatur |
| `sensor.ml_heating_two_node_predicted_indoor` | Raumtemperatur in 4 h |
| `sensor.ml_heating_two_node_outlet_cascade` | Vorlauf von Regler C |
| `sensor.ml_heating_two_node_mae` / `_fit` | Vorhersagegüte / nächtlicher Fit |
| `sensor.floortwin_outlet` | Vorlauf (auch im Shadow), Attribut `legacy_outlet` zum Vergleich |
| `sensor.floortwin_controller` | Estrich-Soll und Reglerdetails |
| `sensor.floortwin_status` | Status als Text, Attribut `code`: 0 Regler C, 2 Sperre, 3 Netz, 4 Fühler, 5 Haltezeit nach Sperre, 6 aus, 7 Fehler, 8 Heizkurve, 9 Kühlen nicht aktiv |
| `sensor.floortwin_cooling_plan` | Kühlplaner (vorbereitet, nur im Kühlmodus) |

## Kühlen
In 0.4.0 regelt FloorTwin das Kühlen noch nicht. Im Kühlmodus sendet es nichts und meldet Status 9. Der
Kühlplaner rechnet aber mit und schreibt ins Log. Im Sommer also Legacy verwenden.

## Dateien
Alles liegt im Add-on-Konfigurationsordner unter `floortwin/`:
- `floortwin_state.json` (Zustand)
- `floortwin_log.jsonl` (Log je Zyklus)
- `two_node_data/` (Datenspeicher und Fit)
