# Plan: FloorTwin – zweites Add-on mit Regler C (ab 0.4.0)

## TL;DR
- **ML Heating Underfloor** (Legacy, 0.3.x) bleibt, wie es ist. Es wird eingefroren und bekommt
  nur noch Fehlerbehebungen. Weiterhin regelt es Heizen und Kühlen mit der Trajektorie und
  sammelt im Shadow die Daten des Zwei-Knoten-Modells.
- **FloorTwin** (neu, ab 0.4.0) ist ein eigenes, separat installierbares Add-on in einem eigenen
  Repository (`jhilkert90-wq/FloorTwin`). Es regelt das Heizen mit dem Zwei-Knoten-Modell und Regler C (Estrich-Kaskade).
  Übernommen wird nur, was dafür nötig ist. Trajektorie, Bias-Lerner, ML-Modelle und
  Kalibrierung entfallen.
- **Wechsel in beide Richtungen:** ein Add-on stoppen, das andere starten. Gemeinsame
  Ausgabesensoren haben in beiden Add-ons dieselbe Entity-ID und dieselbe Bedeutung.
- **Kühlen:** In 0.4.0 ist der Kühlplaner nur vorbereitet (Rechnung und Log im Kühlmodus,
  kein Eingriff). Im Sommer regelt Legacy. Aktiv wird das Kühlen erst, wenn der Winterbetrieb
  ausgereift und mit Sommerdaten geprüft ist.

## Entscheidungen
| Thema | Entscheidung |
|---|---|
| Name / Slug | FloorTwin / `floortwin`, eigenes Repository `jhilkert90-wq/FloorTwin`: Add-on-Ordner `floortwin/`, Python-Paket `app/floortwin/` |
| Regler | C: Raumabweichung → Estrich-Soll → Vorlauf (Vorsteuerung aus Modell + Prognose) |
| Legacy | bleibt installiert, eingefroren auf 0.3.x, nur Fixes |
| Code | eigenes Repository (seit 01.12.2026), keine Abhängigkeit vom Legacy-Repo; übernommene Module sind Kopien |
| Preis/PV | bestehende Logik übernommen (Perzentil- und Kostenmodus inkl. PV-Offset), wirkt als Soll-Offset |
| „WP aus“ | übernimmt die NIBE über die Gradminuten: FloorTwin sendet einen Vorlauf unter dem aktuellen, je tiefer, desto schneller aus |
| Kühlen | 0.4.0 nur vorbereitet (Shadow-Log), aktiv in einer späteren 0.4.x/0.5 |

## Was übernommen wird – und was nicht
| Übernommen (neu geschrieben oder schlank kopiert) | Entfällt |
|---|---|
| HA-Anbindung (Zustände lesen, Sensoren schreiben, Verlauf, Wetter-/Tibber-Dienste) | Trajektoriensuche, Binärsuche, FD-Newton, Selector |
| Sperren: Warmwasser, Enteisen, Desinfektion, Zuheizer | Referenzband, Basis-Kurven-Referenz |
| Grace nach Sperren (vereinfacht: letzten Vorlauf halten) | Trajectory-Bias, Gradual Control, EMA |
| Klimamodus aus `heating_status_entity` | ThermalEquilibriumModel, Physik-Kalibrierung |
| Zwei-Knoten-Modell, Beobachter, nächtlicher Fit, Bericht | Heating-/Cooling-ML (LightGBM), Obs-Buffer |
| Preisoptimierer (Perzentil + Kostenmodus + PV) | Heat-Forecast, Gebäudekurven, HLC-Lerner |
| Prognosen: Außentemperatur (weather), PV (forecast.solar `watts`) | InfluxDB-Anbindung, Backups des Altmodells |
| Clamps, Schrittbegrenzung, Rundung | Counterfactual/Replay-Werkzeuge des Altmodells |
| Dashboard (schlank: Status, Regler, Fit, Log-Auswertung) | Profile, Mode-Profile-Umschaltung |

## Architektur FloorTwin
```
app/floortwin/
  config.py        Optionen aus /data/options.json (Großbuchstaben-Attribute)
  ha.py            schlanker HA-REST-Client
  model.py         Zwei-Knoten-Modell (P3b)
  observer.py      Kalman-Beobachter [Raum, Estrich, Störwärme], Messwerte, Intervall-Leistung
  controller.py    Regler C (PI mit Anti-Windup, Schrittbegrenzung, Totband, „aus“), Notfall-Heizkurve
  forecast.py      Außentemperatur- und PV-Prognose stündlich
  price.py         Preisoptimierer (aus Legacy übernommen) + Soll-Offset
  blocking.py      Sperren, Grace, Klimamodus
  outputs.py       Sensor-Vertrag, Veröffentlichung, Sperre gegen Doppelbetrieb
  state.py         Zustandsdatei (atomar)
  cycle.py         ein Regelzyklus (testbar mit Fake-HA)
  data.py fit.py report.py   nächtlicher Fit + Texte (aus Legacy übernommen)
  legacy_import.py einmalige Übernahme der Legacy-Daten
  cooling.py       Kühlplaner (vorbereitet, nur Log)
  __main__.py      Schleife: Zyklus alle 10 min, dazwischen Sperren-Abfrage
  dashboard/app.py Streamlit (Ingress)
floortwin/         Add-on-Ordner: config.yaml, CHANGELOG.md, README.md, translations/
repository.yaml, Dockerfile, .github/workflows/build.yaml
```

### Regelzyklus (Heizen, Modus `active`)
1. Alle Zustände lesen; Klimamodus. Bei „aus“: Status 6, nichts senden.
2. Sperre (WW, Enteisen, …): Beobachter weiter (Leistung im Intervall, WW → 0), Status 2,
   nichts senden. Nach Sperrende Grace (`grace_minutes`, Standard 15): letzten Vorlauf halten,
   I-Anteil eingefroren.
3. Beobachter aktualisieren (Intervallmittel der Wärmeleistung aus dem HA-Verlauf).
4. Soll = Zielentity + Preis-/PV-Offset (auf das Soll, wie bisher).
5. Regler C:
   - Vorsteuerung: stationärer Estrich für Soll bei mittlerer Außentemperatur/PV/Störwärme der
     nächsten 2 × Estrichzeit.
   - Estrich-Soll = stationär + Kp·(Fehler + I/Ti); I mit Anti-Windup (eingefroren bei
     Begrenzung, Kamin, Sperre, Grace).
   - Leistung = Cs·(Estrich-Soll − Estrich)/Estrichzeit + Wärmestrom Estrich→Raum.
   - Leistung ≤ 0 → „keine Wärme nötig“: Vorlauf = Estrich − `off_margin_k` (unter dem
     aktuellen Vorlauf, NIBE baut Gradminuten ab).
   - sonst Vorlauf = Estrich + Leistung/(η·ṁcp).
6. Sicherheitskette: Clamp min/max → Schrittbegrenzung je Zyklus (nach oben/unten getrennt) →
   Totband → Rundung.
7. Senden, Status 0, Diagnose-Sensoren, Log-Zeile.
8. Rückfall auf Notfall-Heizkurve (Modell-Heizkurve bei Soll und Außentemperatur, ohne
   Beobachter), Status 8, wenn: Beobachter > 2 h veraltet, Raum-/Außenfühler fehlt,
   Parameter ungültig. Fehlen Vorlauf/Rücklauf/Leistung, läuft der Beobachter nur mit Raum.

### Modus
- `mode: shadow` – rechnet alles, schreibt nur `sensor.floortwin_*`. **Kann parallel zu
  Legacy laufen** (empfohlen für den Start).
- `mode: active` – schreibt die gemeinsamen Sensoren und den Vorlauf. Startet nur, wenn
  Legacy nicht aktiv ist (siehe Sperre).

### Sensor-Vertrag (gemeinsam mit Legacy)
| Entity | Bedeutung | FloorTwin |
|---|---|---|
| `target_outlet_temp_entity` (Standard `sensor.ml_vorlauftemperatur`) | Vorlauf-Soll für die NIBE | ✔ |
| `sensor.ml_heating_state` | Status-Code (0 OK, 2 Sperre, 3 Netz, 4 Fühler, 6 aus, 7 Fehler; neu 5 Grace, 8 Notfall-Kurve, 9 Kühlen nicht aktiv) | ✔ + Attribut `producer: floortwin` |
| `sensor.ml_heating_two_node_slab_temp`, `…_predicted_indoor`, `…_outlet_cascade`, `…_mae`, `…_fit` | Zwei-Knoten-Werte | ✔ |
| `sensor.ml_heating_cost_offset`, `…_price_effective`, `…_hp_expected_power`, `…_price_window_hours`, `…_price_level` | Preis/Kosten | ✔ (wenn aktiviert) |
| übrige Legacy-Sensoren (Learning, COP, Features, Gebäudekurve, …) | Altmodell | – (bleiben stehen, werden nicht aktualisiert) |

Neu: `sensor.floortwin_controller` (aktiver Regler bzw. Rückfall, Estrich-Soll, I-Anteil,
Begrenzung), `sensor.floortwin_outlet` (im Shadow: was gesendet würde).

### Sperre gegen Doppelbetrieb
Im Modus `active` prüft FloorTwin vor jedem Senden `sensor.ml_heating_state`: Wurde er in den
letzten 15 min **ohne** `producer: floortwin` aktualisiert, läuft Legacy noch. Dann sendet
FloorTwin nicht, meldet das im Status und im Log und versucht es im nächsten Zyklus erneut.

### Daten und Übernahme von Legacy
- FloorTwin hat seinen eigenen Ordner (`/config/` im Container = `/addon_configs/…_floortwin`).
- Lesezugriff auf alle Add-on-Ordner (`all_addon_configs:ro`): Beim ersten Start übernimmt
  FloorTwin einmalig von Legacy den Datenspeicher (`two_node_data/grid.csv.gz`, Seeds),
  `params_auto.json`, die Fit-Historie und den Beobachterzustand. Danach ist FloorTwin
  unabhängig.
- Parameter: `params_source: config | auto` wie bisher. Empfehlung für den Start: `auto`, wenn
  der nächtliche Fit bei Legacy stabil lief, sonst `config`.

### Rückweg
FloorTwin stoppen, Legacy starten. Die gemeinsamen Sensoren und der Vorlauf werden wieder von
Legacy geschrieben. Legacy fängt mit seinem alten Zustand an. Der gelernte Bias kann nach
Wochen Pause veraltet sein, deshalb können die ersten 1–2 Tage unruhiger sein.

## Phasen
### 0.4.0 – Winterbetrieb mit C (dieser Schritt)
Alles oben Beschriebene. Akzeptanz:
- Tests für Regler, Beobachter, Zyklus (Fake-HA), Sperren, Grace, Rückfall, Sperre gegen
  Doppelbetrieb, Preis-Offset, Legacy-Import.
- Kühlmodus: nur Log des Kühlplaners, Status 9, nichts senden.

### 0.4.x – Einführung (Betrieb)
1. FloorTwin installieren, `mode: shadow` parallel zu Legacy (1–2 Wochen). Dashboard:
   C-Vorlauf gegen Legacy-Vorlauf, Vorhersagegüte.
2. `mode: active` erst tagsüber (`active_hours: "08:00-20:00"`), Legacy gestoppt.
3. Rund um die Uhr. Erfolgskriterien:
   - RT ≥ 90 % der Zeit innerhalb Soll ± 0,2 K
   - nachts nie > 0,3 K unter Soll
   - Vorlaufänderungen ≤ 1 K/h außerhalb von Sprüngen
   - nicht mehr WP-Starts und nicht mehr Energie pro Gradtag als Legacy
4. Nachstellen von Kp / Ti / Estrichzeit aus den Apply-Daten (Replay im Simulator).

### 0.5 – Estrich als Speicher (optional)
Planer über 12–24 h mit Strompreis und PV-Prognose (Maschinerie von Regler B) liefert einen
Estrich-Soll-Fahrplan, den C ausführt: Vorladen bei günstigem Strom/PV, ohne das Komfortband zu
verlassen. Ersetzt dann die pauschalen Preis-/PV-Offsets.

### 0.6 – Kühlen mit C
Voraussetzungen: Sommerdaten (Export folgt), Offline-Replay gegen die heutige
Früherkennung, Fit der Kühlkennwerte (minimale Verdichterleistung, Spreizung,
Abschaltgrenze).
1. **Machbarkeit:** Der Verdichter kann auf Minimalleistung nur laufen, solange
   Estrich − ΔT_min ≥ Abschaltgrenze (17/18 °C) + Marge. Der Beobachter liefert die
   Estrichtemperatur und ersetzt so das heutige RECOVERY-Gate.
2. **Kühlplaner:** passive Prognose (WP aus) über 12–24 h. Liegt die Spitze über dem Ziel,
   werden Fahrpläne „an ab X bis Y bei Minimalleistung“ simuliert; gewählt wird der späteste
   bzw. günstigste, der die Spitze ≤ Ziel + Band hält (PV-Stunden bevorzugt). Keine feste
   Vorlaufzeit, keine PV-Deckel.
3. **Ausführung:** an = max(Grenze + Marge, Estrich − ΔT_min), aus = Rücklauf senden;
   Mindestlauf-/Mindestpausenzeit. Optional taupunktabhängige Untergrenze.
4. Dann ganzjährig FloorTwin; Legacy nur noch als Rückweg.

## Offene Punkte
- Sommerdaten-Export (Kühlbetrieb 2026) für 0.6.
- Taupunkt: Sind 17/18 °C NIBE-Grenze oder Taupunktschutz? Feuchtesensor vorhanden?
