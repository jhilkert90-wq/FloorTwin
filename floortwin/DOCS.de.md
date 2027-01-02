# FloorTwin

**[This guide in English](https://github.com/jhilkert90-wq/FloorTwin/blob/main/floortwin/DOCS.md)**

FloorTwin regelt eine Fußbodenheizung mit Wärmepumpe. Es führt einen kleinen digitalen Zwilling
deines Hauses: den **Raum** und den **Estrich** (die Bodenplatte mit den Heizrohren). Aus Wetter,
Sonne, Strompreis und Effizienz der Wärmepumpe berechnet es, wie viel Wärme der Boden braucht und
wann diese Wärme am günstigsten ist. Dann gibt es eine Vorlauftemperatur aus (den
Vorlauf-Sollwert), die eine Automation von dir an die Wärmepumpe weitergibt.

Diese Seite ist die Kurzanleitung. Alle Einzelheiten (Formeln, alle Optionen, jeder Sensor) stehen
auf Englisch in der
[vollständigen Referenz](https://github.com/jhilkert90-wq/FloorTwin/blob/main/docs/REFERENCE.md).

## Was FloorTwin macht
- **Hält den Raum auf dem Sollwert.** Es schätzt alle paar Minuten die Estrichtemperatur und
  berechnet die Vorlauftemperatur, die den Estrich und damit den Raum dorthin bringt, wo sie sein
  sollen. Das ist die *normale Regelung* („Regelung (C)“ im Dashboard).
- **Nutzt den Estrich als Wärmespeicher.** Die Platte speichert Wärme für viele Stunden. Mit
  Preisen, PV-Überschuss und der Effizienz der Wärmepumpe (COP) je Stunde heizt der *Speicherplan*
  in günstigen oder sonnigen Stunden mehr und in teuren weniger, immer innerhalb eines
  Komfortbands um deinen Sollwert.
- **Lernt von selbst.** Jede Nacht passt es das Modell an den Verlauf in Home Assistant an:
  Wärmeverlust, Speicher, Sonne, Kamin, Abtauungen, den Zeitversatz der PV-Prognose und wie viel
  der vorhergesagten PV in jeder Stunde des Tages wirklich ankommt. Neue Werte übernimmt es nur,
  wenn sie die zurückgehaltenen Tage besser vorhersagen.
- **Arbeitet mit jeder Wärmepumpe.** Teile nur für NIBE (Gradminuten, Begrenzung der
  Verdichterfrequenz, Abtaudaten) sind freiwillig und bleiben aus, solange ihre Sensoren leer sind.

## Was es braucht
- **System:** 64 Bit, `aarch64` oder `amd64`, mit Home Assistant OS oder Supervised.
- **Arbeitsspeicher:** höchstens etwa 550 MB, während des nächtlichen Laufs (gemessen). Lass 1 GB frei; 2 GB
  im Gerät sind die Untergrenze, 4 GB sind bequem (geschätzt).
- **Speicherplatz:** etwa 600 MB für das Add-on (geschätzt), seine Daten bleiben unter 100 MB.
- **Rechenleistung:** Auf einem Prozessor, gebremst auf ein Viertel eines Server-Kerns, brauchte ein
  Regelzyklus 0,1 s, der Speicherplan 1,5 s und der nächtliche Lauf 2 Minuten (dort gemessen, nicht auf einem
  kleinen Gerät). Lass `storage_horizon_hours` auf einem langsamen Gerät bei 24: Ein Plan über 48 h
  brauchte 15 s und doppelt so viel Arbeitsspeicher.

## Erste Einrichtung
**Geführte Einrichtung (0.103.0, in Erprobung):** Schalte sie unter **Entwicklung → Geführte Einrichtung**
ein (Ansicht *Experte*). Sie steht dann ganz oben auf der Seite **Einstellungen** und führt durch die
folgenden Schritte: Sensoren, Hausdaten, Grenzen für den Vorlauf, die Wärmepumpe (0.125.0: Gradminuten, kleinste und
größte Leistung, Frequenzbegrenzung), Extras, die Automation mit deinen eigenen
Entitäten fertig zum Kopieren und der Umschalter zwischen Schatten und Aktiv. Der Umschalter prüft vorher
alles Nötige und wirkt ab dem nächsten Zyklus.

1. **Installiere** das Add-on und trage die Sensoren ein, entweder im Reiter **Konfiguration** (er
   zeigt nur die Grundoptionen, siehe unten) oder im Dashboard: **Einstellungen → Einrichtung
   prüfen** listet die passenden Entitäten aus Home Assistant auf (die wahrscheinlichen zuerst), hat
   ein Suchfeld und speichert deine Wahl in derselben Konfiguration. Seit 0.102.0 lässt sich dort
   jeder Sensor auswählen, den FloorTwin liest: die nötigen oben, die übrigen nach Themen unter
   *Weitere Sensoren (freiwillig)*; dort kannst du einen Sensor auch wieder abwählen. Trage
   mindestens ein:

   | Option | Was |
   |---|---|
   | `indoor_temp_entity` | Raumtemperatur (der Mittelwert der Räume) |
   | `target_indoor_temp_entity` | Sollwert für den Raum, z. B. ein `input_number` |
   | `outdoor_temp_entity` | Außentemperatur (die Wetter-Entität überbrückt nur einen Ausfall) |
   | `outlet_temp_entity` | Vorlauftemperatur des Fußbodenkreises |
   | `inlet_temp_entity` | Rücklauftemperatur, nötig, um das Haus zu lernen |
   | `thermal_power_entity` | Wärmeleistung, falls du einen Wärmemengenzähler hast; ohne ihn gilt Wärme = Durchfluss × Spreizung, dann `flow_rate_entity` oder den Durchfluss in der Einrichtung eintragen |

   **Welcher Raumfühler?** FloorTwin lernt das Haus von genau einem Sensor, dem in `indoor_temp_entity`. Speicherplan und
   Regler C nutzen beide diesen Sensor.
   - Gut geeignet ist der Mittelwert mehrerer Räume oder ein einzelner Fühler im Flur, ohne direkte Sonne, Kamin, Zugluft oder
     Heizkreisverteiler in der Nähe. In einem Testhaus sagte das Modell die Raumtemperatur mit einem Flurfühler genauso gut
     voraus wie mit dem Mittelwert.
   - Nur das Wohnzimmer ist eine Notlösung. Kamin, Sonne und Personen wirken dort direkt: Im Testhaus war der Fehler der
     Vorhersage doppelt so groß (nach 8 Stunden 0,24 statt 0,12 K), und wenn der Kamin brennt, werden die anderen Räume
     leicht zu kühl. Ein zweiter Fühler in einem ruhigen Raum, mit dem ersten gemittelt, hilft schon deutlich.
   - Räume, deren Komfort dir wichtig ist, gewichtest du unter **Diagnose → Räume**. So zählen sie, ohne das Hausmodell zu
     stören.
   - Wechselst du den Sensor später, lernt FloorTwin das Haus aus dem Verlauf des neuen Sensors in Home Assistant neu.

   Die Einheit liest FloorTwin von jedem Sensor (W oder kW, °C oder °F, l/min oder m³/h); Zeitzone
   und Währung kommen aus den allgemeinen Einstellungen von Home Assistant.
2. **Prüfe die Einrichtung.** **Einstellungen → Einrichtung prüfen** (0.94.0) zeigt jeden Punkt
   grün, blau (ein Hinweis), gelb oder rot, mit einem Satz, was zu tun ist:
   - jeder nötige Sensor: eingetragen, in Home Assistant gefunden, verfügbar, Einheit bekannt, Wert
     plausibel (Raum und Sollwert 10 … 30 °C, außen −40 … 45 °C, Vorlauf und Rücklauf 5 … 70 °C,
     Wärmeleistung −20 … 50 kW); ein freiwilliger, der eingetragen ist, wird genauso geprüft, mit
     einem Hinweis, wenn FloorTwin ihn nicht lesen kann, z. B. eine PV-Prognose ohne das Attribut
     `watts` (0.102.0);
   - die Wetter-Entität (ohne sie hat der Plan keine Prognose der Außentemperatur);
   - Vorlauf und Rücklauf vertauscht (Vorlauf in den meisten Heizzyklen der letzten 24 h kälter als
     der Rücklauf);
   - der Durchfluss im Modell gegen Wärmeleistung und Spreizung (mehr als 15 % Abstand: gelb) und
     ein fehlender Warmwasser-Status, ohne den eine Ladung als Heizwärme zählt (0.98.0);
   - das Modell: gelernt, Startwerte, oder gelb, solange es noch das Referenzhaus ist oder ein
     Sensor fehlt, den der nächtliche Fit braucht; das Alter des letzten Regelzyklus, die Betriebsart;
   - die Ausgabe an die Wärmepumpe (Schritt 5) und, solange es noch läuft, das alte Add-on.

   Ein roter Punkt erscheint auch auf der **Übersicht** als Karte *Einrichtung · n offen*.
3. **Beginne im Schattenbetrieb** (`mode: shadow`, die Vorgabe). FloorTwin rechnet dann nur und
   schreibt seine eigenen Sensoren `sensor.floortwin_*`; an die Wärmepumpe geht nichts. Gib unter
   **Einstellungen → Einrichtung** ein paar Hausdaten ein (Heizlast, Wohnfläche, Estrichdicke,
   Bodenbelag). Daraus entstehen die ersten Modellwerte; der nächtliche Fit verfeinert sie. Lass
   diesen Schritt nicht aus: Bis zum ersten Fit würde FloorTwin sonst mit dem Referenzhaus rechnen.
   Alte Messwerte (InfluxDB, der Verlauf von Home Assistant, breite Tabellen oder ein Fit-Raster von
   FloorTwin) kommen auf derselben Seite in **Alte Messwerte importieren**. Eigene Werte von Home Assistant
   haben immer Vorrang; der Import füllt nur die Zeit davor. Die Seite warnt, wenn beide nicht zusammenpassen,
   zum Beispiel weil einem alten Export ein zweiter Wechselrichter fehlt.
   Tabellen aus Excel (Semikolon oder Tabulator, UTF-8 oder UTF-16) und Werte in °F gehen auch; eine Datei, die sich
   nicht lesen lässt, wird genannt und ausgelassen, und ein Import, den ein Neustart des Add-ons abbricht, läuft noch
   einmal (0.133.1).
   Mit der Checkliste *Wofür der Import zählt* dort (`import_areas`, seit 0.142.0 an) wählst du aus: Hausmodell, PV,
   Wärmepumpe, Warmwasser, Kamin, Statistik. Ein getrennter Bereich lernt nur aus Home Assistant, höchstens 60 Tage zurück.
4. **Beobachte ein paar Tage.** Vergleiche `sensor.floortwin_outlet` mit deiner Heizkurve. Die Seite
   **Diagnose → Modell & Fit** zeigt, wie gut das Modell den Raum vorhersagt.
5. **Schalte auf aktiv.** Setze `mode: active`. FloorTwin schreibt dann den Vorlauf-Sollwert in den
   Sensor `target_outlet_temp_entity` (Vorgabe `sensor.ml_vorlauftemperatur`). An die Wärmepumpe
   selbst schreibt es nicht: Das übernimmt eine Automation. `clamp_min_abs` und `clamp_max_abs` sind
   harte Grenzen, die immer zuletzt gelten. Beispiel für die Automation – ersetze
   `number.heat_pump_supply_setpoint` durch die Entität für den Vorlauf-Sollwert deiner Wärmepumpe
   (bei einem `input_number` nimm `input_number.set_value`) und `sensor.outdoor_temperature` durch
   deinen Außenfühler:

   ```yaml
   alias: FloorTwin Vorlauf an die Wärmepumpe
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
   ```

   Der Zeitauslöser schreibt den Wert alle 10 Minuten neu, falls die Wärmepumpe ihn verloren hat.
   Während FloorTwin schweigt oder im Schattenbetrieb ist, folgt der Vorlauf der Außentemperatur.

   Mit dieser Automation folgt die Wärmepumpe also schon im Schattenbetrieb der Heizkurve von
   FloorTwin: ein guter Test der Verbindung, bevor du auf aktiv schaltest. Lass die Automation aus,
   solange etwas anderes den Vorlauf regelt (deine eigene Heizkurve, das alte Add-on).

   Eine zweite Automation meldet dir einmal, wenn FloorTwin schweigt:

   ```yaml
   alias: FloorTwin schweigt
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
   ```

   Bekommt deine Wärmepumpe ihre Frequenzgrenze von FloorTwin, über `hp_freq_limit_control_entity` oder über eine
   eigene Automation mit `sensor.floortwin_compressor_max_hz`? Dann füge diese Zeilen über `- action: notify…` ein
   (0.133.1). Sonst bleibt die letzte Grenze in der Wärmepumpe, solange das Add-on steht, und an einem kalten Tag
   kann sie dann zu niedrig sein. Die Entität ist die deiner Wärmepumpe, der Wert dein `hp_freq_limit_max_hz`:

   ```yaml
     # FloorTwin schweigt: seine letzte Frequenzgrenze aufheben, sonst bleibt sie in der Wärmepumpe
     - action: number.set_value
       target:
         entity_id: number.heat_pump_max_frequency
       data:
         value: 120
   ```

   Gibt eine eigene Automation die Grenze weiter? Dann füge ganz am Ende, unter der Meldung, auch diese Zeilen an
   (0.134.0). `sensor.floortwin_compressor_max_hz` hat oft noch denselben Wert wie vorher, wenn FloorTwin wieder da
   ist. Deine Automation sieht dann keine Änderung, und die Wärmepumpe läuft ohne Grenze weiter:

   ```yaml
     # FloorTwin ist wieder da: seine Grenze gilt wieder
     - wait_template: >-
         {% set at = as_timestamp(state_attr('sensor.floortwin_status', 'last_updated'), none) %}
         {{ at is not none and as_timestamp(now()) - at < 45 * 60 }}
     - action: number.set_value
       target:
         entity_id: number.heat_pump_max_frequency
       data:
         value: "{{ states('sensor.floortwin_compressor_max_hz') | int(120) }}"
   ```

   **Warum das Alter geprüft wird (0.98.0):** Wenn das Add-on stoppt oder hängt, behält
   `sensor.ml_vorlauftemperatur` seinen letzten Wert. Eine Automation, die ihn nur kopiert, würde
   diesen Wert tagelang senden, auch wenn es kälter wird. `sensor.floortwin_status` trägt in jedem
   Zyklus `last_updated`, auch während Warmwasser läuft oder ein Sensor fehlt.

   **Die gelernte Heizkurve (0.100.0):** `sensor.floortwin_heating_curve` ist der Vorlauf, der deinen
   Sollwert bei der aktuellen Außentemperatur hält, ohne Sonne, Kamin und Speicherplan. FloorTwin
   berechnet ihn in jedem Zyklus aus dem gelernten Haus, und seine Attribute beschreiben die ganze
   Gerade: Vorlauf = `supply_at_0` − `rise_per_k` × Außentemperatur, zwischen `lowest` und `highest`
   (deinen Grenzen `clamp_*`). Mit MQTT behält der Sensor seinen Wert, solange das Add-on steht und
   nach einem Neustart von Home Assistant. Ohne MQTT fehlt er nach einem Neustart von Home Assistant,
   bis FloorTwin wieder läuft; nur dann zählen die Zahlen in `float(...)`. Trage dort am besten einmal
   deine eigenen Werte aus den Attributen des Sensors ein.

   **Die Prüfung der Betriebsart (0.101.0):** Zurück im Schattenbetrieb läuft FloorTwin weiter,
   schreibt aber `sensor.ml_vorlauftemperatur` nicht mehr; der Sensor behält seinen letzten Wert. Die
   Automation gibt ihn deshalb nur weiter, solange `sensor.floortwin_status` das Attribut
   `mode: active` hat.

   **Du nutzt eine ältere Fassung dieser Automation? Bitte ersetze sie.** Ohne `floortwin_mode` sendet
   sie nach dem Wechsel von aktiv auf Schatten weiter den letzten Vorlauf; die mit fester
   Ersatztemperatur folgt dem Wetter nicht.

   Schalte auf der Seite des Add-ons in Home Assistant auch **Watchdog** ein: Der Supervisor startet
   FloorTwin dann neu, wenn die Regelschleife 45 Minuten geschwiegen hat (`/api/health`). Ein nicht
   erreichbares Home Assistant zählt nicht als Schweigen.

   Trage danach in der Expertenoption `hp_supply_setpoint_entity` den Sollwert der Wärmepumpe als
   Sensor ein. Die Prüfliste vergleicht ihn mit dem Wert von FloorTwin: grün, wenn er in mindestens
   80 % der sendenden Zyklen der letzten zwei Stunden auf ±1 K stimmt, sonst gelb.
6. **Freiwillig: Speicher.** Setze `storage_mode: shadow`, um den Plan zu sehen, ohne ihn zu nutzen,
   danach `active`, damit er die Wärme in günstige Stunden verschiebt. Umschalten kannst du auch im Dashboard, oben
   auf der Seite **Einstellungen** unter *Wer steuert die Heizung?* (0.124.0): *Speicherplan* ist `active`, *Regler C* ist
   `shadow`, *Regler C ohne Speicherplan* ist `off`.
   Solange Regler C heizt, zeigen die Diagramme und die Stunden auf **Übersicht** und **Plan & Speicher** seine eigene
   Vorhersage; der Speicherplan ist nur zum Vergleich eingezeichnet (0.125.0).
7. **Gradminuten (0.125.0).** Eine Wärmepumpe wie die NIBE startet und stoppt über Gradminuten. Hat dein Start-Sensor
   (`hp_start_estimate_entity`) die Attribute `gm_start`, `gm_stop` und `gm_aux_start_difference`, nimmt FloorTwin diese.
   Für einen Wert, den er nicht liefert, trage `hp_gm_start`, `hp_gm_stop` und `hp_gm_aux_start_difference` so ein, wie sie
   im Menü der Wärmepumpe stehen. `hp_gm_start` 0 heißt unbekannt.

Sicherheit: FloorTwin sendet nie, solange das alte Add-on **ML Heating Underfloor** noch aktiv ist
(es beobachtet `sensor.ml_heating_state`). Um zurückzugehen, stoppe FloorTwin und starte das alte
Add-on; beide schreiben dieselben gemeinsamen Sensoren.

## Das Dashboard
Fünf Hauptseiten und ein Menü **Diagnose** für die Einzelheiten. Seiten und Karten für Teile, die du
nicht eingerichtet hast (Kamin, Warmwasser, Gradminuten von NIBE, Frequenzbegrenzung, Abtauung), sind
ausgeblendet.

**Standard | Experte** (oben rechts, 0.93.0). *Standard* zeigt, was du im Alltag brauchst, mit höchstens
zwei Diagrammen je Seite. *Experte* ergänzt die Einzelheiten: die stündliche Plantabelle, die Simulation,
Estrich und Vorlauf, COP, Plan gegen Wirklichkeit und Nachrechnungen auf *Plan & Speicher*; Leistungsprofil,
Frequenzbegrenzung, Netto-Abtauwärme und Lernen auf *Wärmepumpe & Warmwasser*; die Experteneinstellungen;
die Seite **Entwicklung**; und das Menü **Diagnose**. Jeder Browser merkt sich seine Wahl; ein neuer
Browser beginnt mit Standard. Ein Link auf eine Diagnoseseite (z. B. *Heizkreise* aus den Einstellungen)
öffnet sie in beiden Ansichten.

| Seite | Was du siehst |
|---|---|
| **Übersicht** | Energiefluss jetzt (der Pfeil von PV zum Raum ist die Sonnenwärme durch die Fenster, aus der PV-Leistung geschätzt), den Plan von heute als Streifen, „Warum macht der Regler das?“, Raum, Wärmepumpe, *Im Komfortband* (unten) und die Ersparnis |
| **Plan & Speicher** | die letzten 24 h und den Plan auf einer Zeitachse, Ersparnis und Kosten des Plans und die Ersparnis je Plan; in *Experte* auch die Stundentabelle, Wärme, Preis und Grenzen je Stunde, Raumband, Estrich, COP, eine Was-wäre-wenn-Simulation, geplant gegen geliefert und Nachrechnungen vergangener Tage |
| **Statistik** | Wärme, Strom, Arbeitszahl (COP über den Zeitraum) und Kosten je Tag, Woche, Monat und Jahr; Heizen und Warmwasser getrennt; Ersparnis gegen zwei Vergleiche (unten) |
| **Wärmepumpe & Warmwasser** | die Wärmepumpe jetzt, ihre Frequenzbegrenzung und die Abtauungen von heute, dann Warmwasserspeicher und Plan (falls eingerichtet); in *Experte* das gelernte Leistungsprofil, die Diagramme zu Begrenzung und Abtauung und die Lernknöpfe |
| **Einstellungen** | oben, wer die Heizung steuert: Speicherplan oder Regler C (0.124.0); in *Experte* danach die Experteneinstellungen (siehe unten); danach eingeklappt die Prüfliste mit der Sensorauswahl, der Einrichtungsassistent (Startwerte) und der Import alter Messwerte. Solange die Einrichtung nicht fertig ist, steht sie oben (0.113.1) |
| **Entwicklung** | nur in *Experte*: Funktionen in Erprobung, jede aus, bis du sie einschaltest (0.98.0), mit einer Tabelle der Ergebnisse aus deinem Haus (0.99.0) |
| **Diagnose → Verlauf** | alle Messwerte über 6 h bis 7 Tage |
| **Diagnose → Heizkreise** | hydraulischer Abgleich je Heizkreis |
| **Diagnose → Kamin** | Kaminwärme, gelernter Verlauf des Feuers (nur mit einem Kaminsensor) |
| **Diagnose → Modell & Fit** | Schaubild der Regelschleife, nächtlicher Fit, Parameter mit ihrer Unsicherheit, Auswertung des Protokolls, Zeitversatz der PV-Prognose und stündliche Korrektur |
| **Diagnose → Sensoren** | jeden Eingang, den FloorTwin liest (auch die Sensoren der Heizkreise), mit seinem Wert jetzt, Ausfällen und Minuten ohne Wert in 7 Tagen, dazu die Liste der gemeldeten Ausfälle (0.89.0) |
| **Diagnose → Räume** | Raummodelle, das gewichtete Raummittel, Gewichte und Sollwert-Abweichungen je Raum und den Schalter für die Raumregelung (0.84.0) |

**Live-Werte (0.120.0).** Alles Gemessene kommt direkt aus Home Assistant: Temperaturen, Wärme, PV, Frequenz,
Gradminuten, Warmwasser, Abtauung und ihr Countdown. Die Kopfzeile zeigt *live* mit der Uhrzeit. Die Übersicht
aktualisiert sich alle 15 Sekunden, alle Seiten jede Minute, und die Diagramme reichen bis jetzt. Die geltende Grenze und das
laufende Heizfenster sind höchstens eine Minute alt. Plan, Ziele, Estrich und die Begründungen entstehen in der Berechnung
alle 10 Minuten; wann die letzte war, steht beim Zeigen auf die Uhrzeit in der Kopfzeile. Ist sie älter als 30 Minuten,
steht das dort in Gelb. Ohne Verbindung zu Home Assistant zeigen die Seiten die Werte der letzten Berechnung.

Alte Links wie `#/speicher` oder `#/warmwasser` öffnen weiter die richtige Seite.

In den Legenden der Diagramme zeigt die Marke das Linienmuster: ein Balken für eine durchgezogene Linie,
Striche für eine gestrichelte (meist der Plan oder ein Sollwert), Punkte für eine gepunktete (0.95.4).

Mit der Raumregelung in der Betriebsart `active` zeigt die Raumkachel der Übersicht den Referenzsensor
und seinen verschobenen Sollwert, daneben den eingestellten, z. B. *Ziel 22,5 (Soll 22,3 +0,2 K Räume)*:
Der Referenzsensor misst wärmer als das gewichtete Raummittel und muss daher 22,5 °C erreichen, damit
die Räume im Mittel 22,3 °C halten.

### Im Komfortband
Die Karte *Im Komfortband · 7 Tage* auf der Übersicht zeigt, wie viel der letzten 7 Tage der gemessene
Raum im Komfortband lag, und die Stunden darunter und darüber. Mit `storage_mode: active` reicht das Band
von Sollwert − `price_expensive_offset_k` bis Sollwert + dem größeren Wert aus `price_cheap_offset_k` und
`pv_offset_k` (mindestens 0,1 K je Seite); gewolltes Vorheizen und Absenken zählt also als Komfort. Ohne
Speicherplan ist es Sollwert ± 0,2 K. An beiden Rändern gelten 0,02 K Toleranz. Zeiten mit Kamin und
Kühlung zählen nicht. Die Raumkarte sagt nach demselben Band *im Band*, *zu warm* oder *zu kalt*.

### Ersparnis
Überall gilt eine Hauptzahl: **Ersparnis gegenüber normaler Regelung**: was der Speicherplan gegenüber der
eigenen Regelung von FloorTwin ohne Estrichspeicher spart, bei gleichem Komfort. An einzelnen Tagen kann
sie negativ sein: Der Plan hat dann mehr für den Komfort geheizt, oder die Prognose (Preise, Sonne,
Außentemperatur) lag falsch. Der Vergleich mit einer einfachen Heizkurve (einer Wärmepumpe ohne FloorTwin)
steht darunter in den eingeklappten **Details**.

Die Zahl eines Plans ist eine Erwartung für die **nächsten 24 Stunden**, auch wenn der Plan 48 Stunden
vorausschaut. Hat der Plan danach mehr oder weniger Wärme im Haus gespeichert als die normale Regelung, ist der
Wert dieser Wärme eingerechnet und steht neben dem Betrag. Das Diagramm *Erwartete Ersparnis je Plan* zeigt
diese Erwartungen; die gemessene Ersparnis steht unter **Statistik**. Gegenüber der Heizkurve kann die
Erwartung negativ sein, solange FloorTwin einen zu kühlen Raum aufheizt: Die Heizkurve sieht nur die
Außentemperatur.

### Wie der Speicherplan entscheidet
Der Plan hat drei Ziele, in dieser Reihenfolge: **niedrigste Stromkosten** (aus dem Verdichterprofil weiß
er, dass volle Leistung weniger effizient ist als mittlere), dann **möglichst wenige Verdichterstarts**,
dann **möglichst lange Läufe**. Eine Zahl legt fest, wie viel Ruhe kosten darf: **Mehrkosten für Ruhe**
(`storage_cost_tolerance_pct`). Wähle ein Profil unter **Plan & Speicher → Simulation**: *Sparsam* 0 %,
*Ausgewogen* 3 % (Vorgabe), *Ruhig* 8 % oder *Eigene*. Der Plan ist nie teurer als die Regelung ohne
Speicher. Das Warmwasser nimmt daran nicht teil: es bleibt zu der Zeit, die nach Preis und PV-Überschuss am günstigsten ist
(0.140.1).

Jeder Lauf beginnt sanft: die erste Stunde mit der kleinsten Leistung (+ 0,2 kW), danach höchstens
`storage_ramp_kw_per_h` (Vorgabe 0,8 kW) mehr je Stunde. Der Plan beginnt dafür früher mit dem Heizen,
statt von aus auf volle Leistung zu springen.

**Notstart** (`comfort_start_enabled`, Vorgabe an): Würde der Raum ohne Heizen unter den unteren Bandrand
fallen, bevor die Wärmepumpe starten kann, startet FloorTwin sofort. Der Vorlauf-Sollwert geht auf das
Maximum, bis der Verdichter läuft (die Gradminuten fallen schneller), danach gilt der sanfte Start. Einen
schon laufenden Start nimmt ein neuer Plan nicht zurück.

**Automatisch abstimmen** (in *Plan gegen Wirklichkeit*) rechnet 7, 14 (Vorgabe) oder alle Tage im
Protokoll (es reicht etwa 2–4 Wochen zurück) mit 0, 2, 5 und 10 % nach und empfiehlt die Stufe, ab der mehr
Ruhe kaum noch Starts spart; *Übernehmen* speichert sie. Dazu steht, welche Außentemperaturen, PV-Mengen und
Preisunterschiede der Zeitraum enthielt. Es dauert etwa eine halbe Minute je Tag und Stufe und läuft im
Hintergrund weiter. Wiederhole es im Winter etwa jeden Monat.

**Vorheizen/Absenken vergleichen** (0.92.0, gleicher Zeitraum) rechnet die Tage mit vier Bändern nach, das
Vorheizen mit PV ist dabei immer an:
- die Werte von heute;
- nur Vorheizen (`price_expensive_offset_k` 0);
- nur Absenken (`price_cheap_offset_k` 0);
- ein Mittelweg (0,1 K mehr Vorheizen, 0,1 K Absenken).

Für jedes zeigt es Kosten und Ersparnis je Tag, den mittleren Raum gegen den Sollwert, den tiefsten Wert,
die Stunden unter Sollwert − seiner Absenkung und die Stunden über Sollwert + seinem Vorheizen (0.92.2: die
Absenkung einer Variante ist erlaubt; 0,02 K rechnerische Toleranz; ohne Speicher der Sollwert selbst). Es
empfiehlt die günstigste Variante, deren Raum in höchstens 2 % der Stunden unter Sollwert − ihrer Absenkung
fällt; *Übernehmen* schreibt beide Werte.

Was der Dezember 2026 im Haus des Entwicklers zeigte (18 Tage, perfekte Prognose), noch gegen einen festen
Sollwert − 0,1 K gezählt (0.92.0):

| Vorheizen / Absenken K | Ersparnis gegen C | Stunden < Sollwert − 0,1 K |
|---|---|---|
| 0,2 / 0 | 12,55 € | 5 |
| 0,3 / 0,1 | 14,62 € | 5 |
| 0 / 0,2 | 15,93 € | 119 |
| 0,2 / 0,2 (Vorgabe) | 17,24 € | 95 |

- Absenken spart am meisten, zum Teil nur, weil der Raum kühler ist.
- Mit Absenken verbraucht der Plan die vorgeheizte Wärme und lässt den Raum bis zum unteren Rand fallen;
  eine zu warme Prognose führt dann zum Nachheizen bei hohen Preisen.
- Ohne Absenken ist die vorgeheizte Wärme eine echte Reserve.

### PV, Haushalt und Sonnenschutz im Plan (0.95.0)
- **PV-Überschuss:** Der Plan heizt nur mit der PV, die das Haus nicht selbst braucht. Ohne weitere Sensoren
  ist das die PV-Prognose minus `household_power_offset_kw` in jeder Stunde. Mit `household_power_entity`
  (Verbrauch des Hauses einschließlich Wärmepumpe) lernt FloorTwin den Haushalt je Stunde des Tages; mit
  `battery_soc_entity` und `battery_capacity_kwh` lädt zuerst der Hausakku (höchstens
  `battery_charge_max_kw` je Stunde). Die Sensoren wählst du unter „Einrichtung prüfen“, die Werte stehen in
  der Expertengruppe „Strompreis und Haushalt“.
- **Sonnenschutz:** Mit `sun_protection_entity` übernehmen die Prognosen den Zustand der Jalousien von jetzt
  nicht mehr für den ganzen Tag: Nach der ersten Stunde gilt der gelernte Anteil jeder Stunde, in der die
  Jalousien bei Sonne geschlossen waren (letzte 28 Tage).
- **Modell & Fit → Gelernte Einflüsse** zeigt beide Verläufe.

## Optionen
Der Reiter **Konfiguration** zeigt nur die Grundoptionen. Alle anderen (rund 160 Expertenoptionen) behalten
die Vorgaben von FloorTwin; Home Assistant blendet sie aus, bis du dir auch die nicht genutzten optionalen
Konfigurationsoptionen anzeigen lässt.

### Grundoptionen
| Option | Bedeutung |
|---|---|
| `mode` | `shadow` (nur rechnen) oder `active` (Vorlauf-Sollwert senden) |
| `log_level` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `target_indoor_temp_entity` … `outlet_temp_entity`, `inlet_temp_entity` | die Sensoren aus „Erste Einrichtung“ |
| `heating_control_entity` | Betriebsart der Wärmepumpe (Heizen/aus); leer = es wird immer geheizt |
| `flow_rate_entity` | Durchfluss im Fußbodenkreis; leer = der gelernte Durchfluss |
| `thermal_power_entity`, `power_consumption_entity` | Wärme in den Boden und Strom der Wärmepumpe |
| `pv_power_entity`, `pv_forecast_entity` | PV-Leistung jetzt und ihre Prognose |
| `openweathermap_temp_entity` | Wetter-Entität mit stündlicher Prognose |
| `fireplace_temp_entity` | Temperatur am Kamin oder Rauchrohr; leer = kein Kamin |
| `fireplace_water_temp_entity` | nur mit Wassertasche: der Fühler im Speicher, der steigt, wenn der Kamin ihn heizt; leer = `dhw_load_temp_entity` (NIBE: BT6) |
| `dhw_status_entity`, `defrost_status_entity` | Warmwasser- und Abtaustatus der Wärmepumpe |
| `target_outlet_temp_entity` | wohin der Vorlauf-Sollwert geschrieben wird |
| `clamp_min_abs`, `clamp_max_abs` | niedrigste und höchste Vorlauftemperatur, die je gesendet wird |
| `electricity_price_enabled` | Strompreise nutzen |
| `price_entity` | ein Preissensor statt Tibber (siehe „Preise“) |
| `feed_in_tariff_eur_kwh` | was eine kWh PV-Überschuss wert ist, wenn sie zum Heizen dient |
| `storage_mode` | Estrichspeicher: `off`, `shadow`, `active` |
| `dhw_plan_enabled` | Warmwasser in günstige Stunden planen |
| `cooling_mode` | `off` oder `shadow` (Kühlen wird gerechnet, nicht geregelt) |

### Expertenoptionen
**Einstellungen → Experteneinstellungen** im Dashboard zeigt alle Expertenoptionen in Gruppen
mit Hilfetext, aktuellem Wert und Vorgabe. Seit 0.113.1 stehen Optionen, die dasselbe betreffen, zusammen, in
fünf Bereichen:

- **Raum und Vorlauf:** Räume und Komfort (mit dem Komfortband), Regler C, Vorlauf
- **Wärmepumpe:** Verdichter (Frequenz, Leistung, Laufzeit, Starts), Gradminuten und Abtauung, Warmwasser, Kühlung
- **Speicherplan und Strom:** Speicherplan, Strompreis und Haushalt, PV- und Wetterprognose, Stromprognose und COP
- **Hausmodell:** Modell und Fit, Unerklärte Wärme und Lüften, Modellwerte
- **System:** Betrieb, Zusätzliche Sensoren, MQTT

Oben in jeder Gruppe steht, was man am ehesten braucht, der Rest darunter unter
*Feinabstimmung*; das Suchfeld findet eine Option über Namen oder Hilfetext, und *nur geänderte* zeigt nur
die Werte, die du geändert hast (0.102.0). Ändere einen Wert und drücke *Speichern*; FloorTwin schreibt ihn
in die Konfiguration des Add-ons und nutzt ihn ab dem nächsten Zyklus.

*Auf Standard aufräumen* entfernt jeden gespeicherten Expertenwert, der seiner Vorgabe entspricht; der
Reiter Konfiguration wird dadurch wieder kurz. Werte, die du geändert hast, bleiben.

## Preise
- **Tibber** (Vorgabe): Mit `electricity_price_enabled: true` und leerer `price_entity` fragt FloorTwin die
  Integration Tibber (`tibber.get_prices`) nach heute und morgen.
- **Jeder andere Preissensor:** Trage seine Entität in `price_entity` ein. FloorTwin liest die Stunden-,
  Halbstunden- (0.133.1) oder Viertelstundenpreise aus seinen Attributen:

  | Integration | Attribute |
  |---|---|
  | Nord Pool | `raw_today`, `raw_tomorrow` (`start`, `value`) |
  | EPEX Spot | `data` (`start_time`, `price_per_kwh`) |
  | Octopus Energy | `rates` (`start`, `value_inc_vat`) |
  | andere | `prices` oder `forecast` mit einem Beginn (`start`, `start_time`, `from`) und einem Preis (`price`, `value`, `total`) |

  Die Einheit kommt aus `unit_of_measurement` des Sensors: ct/kWh wird durch 100 geteilt, …/MWh durch 1000,
  alles andere gilt als Währung je kWh. Preise für weniger als eine Stunde bleiben für das Warmwasser erhalten
  und werden für den Plan zu Stunden gemittelt.
- Stunden ohne bekannten Preis füllt FloorTwin aus der Day-Ahead-Prognose, gelernten Mustern oder dem
  Mittelwert; die Speicherseite sagt, wie viele Stunden woher kamen.
- **Festpreis** (0.90.0): `fixed_price_eur_kwh` (Experteneinstellungen, 0 = aus). Ohne Tibber oder
  Preissensor ist er der Preis für Plan und Statistik; mit ihnen füllt er Stunden ohne bekannten Preis, z. B.
  die Monate, bevor FloorTwin Preise gespeichert hat.

## PV-Prognose
Mit `pv_forecast_entity` plant FloorTwin die Sonne im Voraus.
- **Attribut `watts`:** ein Sensor, dessen Attribut `watts` Zeiten auf die Leistung in W abbildet. Das geht
  immer.
- **Forecast.Solar in Home Assistant:** Seine Sensoren enthalten die Stundenwerte nicht, aber die Aktion
  `forecast_solar.get_forecast` liefert sie. Dieser Template-Sensor (in `configuration.yaml`) legt sie im
  Attribut `watts` ab; trage ihn in `pv_forecast_entity` ein. Den Text für `config_entry` bekommst du, wenn du
  unter *Entwicklerwerkzeuge → Aktionen* deinen Eintrag auswählst und in den YAML-Modus wechselst. Fehlt die
  Aktion dort, aktualisiere Home Assistant.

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
        - name: PV-Prognose für FloorTwin
          unit_of_measurement: W
          state: "{{ forecast.watts.values() | max }}"
          attributes:
            watts: "{{ forecast.watts }}"
  ```

- **Ruhige Regelung je Heizfenster (0.115.0, in Erprobung):** bei Frost heizt die Wärmepumpe in Fenstern von einer Abtauung
  zur nächsten. Direkt nach einer Abtauung liefert sie bei gleicher Frequenz mehr Wärme als später. Schalte **Entwicklung →
  Ruhige Regelung je Heizfenster** ein. FloorTwin wählt dann eine Frequenz, deren mittlere Wärme für das ganze Fenster passt,
  die nächste Abtauung eingerechnet, und ändert sie nur, wenn am Ende mehr als 0,5 kWh fehlen oder zu viel wären. Was übrig
  bleibt, geht einmal ins nächste Fenster. Aus jedem Fenster lernt FloorTwin Dauer, Wärme und Abtauverlust. Ein ähnliches
  Fenster startet dann gleich mit der passenden Frequenz; übertragene Wärme zählt dabei nicht mit. Der Vorlauf-Sollwert bleibt
  stehen, solange die Gradminuten passen, und vor dem Warmwasser dreht die Wärmepumpe nicht mehr hoch. Nötig sind die
  Verdichtergrenze und die Sensoren für Verdichterfrequenz und thermische Leistung. Die Karte vergleicht beide Regelungen,
  auch solange die Funktion aus ist. Das Diagramm *Wärme je Heizfenster* ist die erste Karte der Seite *Wärmepumpe &
  Warmwasser* in der Ansicht *Experte*. Es zeigt auch das laufende Fenster und solche, die Warmwasser oder eine Pause beendet
  hat. Seit 0.122.0 steht jede Frequenz eines Fensters einzeln mit ihrer Dauer da; ältere Fenster zeigen den Mittelwert (Ø). Seit 0.119.0 kommt die Dauer vom Abtau-Countdown der Wärmepumpe (`hp_time_to_defrost_entity`), sobald er läuft. Minuten
  mehr als 10 Hz über der Grenze zählen als Wärme, FloorTwin lernt aber nicht daraus. Alte Werte werden nach dem
  Update einmal korrigiert; der Stand davor bleibt in `freqlimit_before_0119.json` im Datenordner. Seit 0.126.0 lernt
  FloorTwin auch aus Fenstern, die ohne Abtauung enden, und rechnet die Wärme für die nächste Abtauung nur so weit ein, wie
  ähnliche Fenster wirklich mit einer endeten. Seit 0.129.0 stellst du die 0,5 kWh selbst ein: **Entwicklung → Ruhige Regelung
  je Heizfenster**, Feld *Erlaubte Abweichung am Fensterende* (`hp_freq_limit_window_budget_kwh`, 0,1 bis 1,0). Kleiner folgt
  dem Plan genauer und ändert die Frequenz öfter, größer ist ruhiger. Das gilt mit dem Speicherplan und mit Regler C.
- **Fehlende Wärme ganz nachholen (0.143.0, in Erprobung):** Eine frühe oder lange Abtauung, zum Beispiel bei Schnee, lässt am
  Ende eines Heizfensters Wärme fehlen. Bisher geht davon höchstens 1 kWh ins nächste Fenster, und nur einmal. Schalte
  **Entwicklung → Fehlende Wärme ganz nachholen** (`hp_freq_limit_window_carry_all`) ein. Dann bleibt alle geplante Wärme, die
  fehlt, auf dem Konto, bis sie geliefert ist, auch über eine Warmwasserladung von bis zu 3 Stunden hinweg. Beim Nachholen geht
  FloorTwin höchstens 1,6 kW über den Bedarf. Eine geplante Pause beendet das Konto. Das braucht die ruhige Regelung je
  Heizfenster und wirkt mit dem Speicherplan und mit Regler C. Die Karte zeigt, wie viel Wärme fehlte und wie viel das nächste
  Fenster übernahm.
- **Dauer der Heizfenster lernt mit (0.144.0, in Erprobung):** Im Idealfall ist am Ende jedes Heizfensters kein Rest offen.
  Schalte **Entwicklung → Dauer der Heizfenster lernt mit** (`hp_freq_limit_window_adapt`) ein. Waren die letzten Fenster kürzer
  als gelernt, zum Beispiel bei Schnee, erwartet FloorTwin auch das nächste kürzer. Fenster nach Warmwasser und nach einer Pause
  lernt es getrennt, denn sie beginnen mit altem Eis. Läuft der Countdown der Wärmepumpe, plant FloorTwin bis 15 statt 30 Minuten
  vor der Abtauung auf ihr Ende hin. Zum Nachholen darf die Wärme bis 2,3 statt 1,6 kW über dem Bedarf liegen. Das braucht die
  ruhige Regelung je Heizfenster, wirkt mit dem Speicherplan und mit Regler C und gehört am besten zusammen mit *Fehlende Wärme
  ganz nachholen* eingeschaltet. Die Karte zeigt den Rest je Fenster mit beiden Wegen.
- **Profilkorrektur je Frequenz (0.118.0, in Erprobung):** FloorTwin vergleicht die gemessene Wärme mit dem gelernten
  Verdichterprofil und korrigiert die Abweichung. Bisher gilt ein Wert je 2 °C Außentemperatur für alle Frequenzen. Schalte
  **Entwicklung → Profilkorrektur je Frequenz** ein. Dann wird die Korrektur auch je Frequenz gelernt und bei jedem neu
  gelernten Profil umgerechnet. Die Karte vergleicht den verbleibenden Fehler beider Wege, auch solange die Funktion aus ist.
  Das Diagramm *Korrektur je 2-K-Bereich* auf der Seite *Wärmepumpe & Warmwasser* zeigt diesen Fehler als Balken: Grün heißt
  höchstens 0,15 kW, Orange mehr. Die Rauten sind die Korrektur selbst; sie muss nicht null sein.
- **Anwesenheit (0.114.0, in Erprobung):** Menschen, Kochen und Geräte heizen mit, und das gelernte Tagesmuster rechnet
  damit auch dann, wenn niemand da ist. Schalte **Entwicklung → Anwesenheit** ein. FloorTwin liest dann `zone.home`, lernt,
  wie viel Wärme bei leerem Haus fehlt, und nutzt es nur, wenn die Vorhersage damit nachweislich besser wird. In
  `zone.home` müssen die Handys aller Bewohner stehen, nimm sie also vorher auf: Aufgezeichnet wird erst ab dem
  Einschalten. Nötig sind mindestens 14 Tage und 5 Abwesenheiten von 2 Stunden oder länger. Die Karte zeigt beide Fehler.
  Andere Personen, Handys oder Schalter trägst du mit Komma getrennt in `presence_entities` ein; leer ist das Haus, wenn
  alle weg sind.
- **Früherer Notstart (0.113.0, in Erprobung):** Der Notstart schaut nur bis zum Verdichterstart voraus, danach fällt der
  Raum aber meist noch weiter. Schalte **Entwicklung → Früherer Notstart** ein. Dann zählen auch die gemessene
  Raumtemperatur, ihr Fallen in der letzten Stunde und das Nachfallen, das FloorTwin aus den Starts deiner Wärmepumpe
  lernt. Die Wärmepumpe wird früher gerufen, manchmal in einer teuren Stunde. Die Tabelle zeigt, wann er gekommen wäre und
  was der bisherige Notstart tat, auch solange die Funktion aus ist.
- **Absenk-Protokoll (0.112.0, in Erprobung):** In teuren Stunden lässt der Plan den Raum absinken. Er rechnet alle
  10 Minuten neu und heizt einen Fehler der Vorhersage deshalb weg, bevor du ihn siehst. Schalte
  **Entwicklung → Absenk-Protokoll** ein. Einmal am Tag vergleicht FloorTwin den Plan vom Beginn jeder Absenkung mit dem,
  was kam: den Raum, die zusätzliche Wärme und den Anteil von Sonne, Außentemperatur, Rücklaufventilen und Startwert. Die
  Tabelle zeigt die letzten 10. Seit 0.116.0 werden Anhebungen mit PV oder günstigem Strom genauso ausgewertet, und eine
  zweite Tabelle zeigt jede Zeit außerhalb des Komfortbands: wie lange, wie weit, warum und ob sie vermeidbar war. *Ja*
  heißt, dass rechtzeitiges Gegensteuern gereicht hätte und der Plan es kommen sah, oder dass andere Wärme kam als geplant.
  *Nur mit besserer Vorhersage* heißt, dass der Plan rechtzeitig noch gut aussah. *Zum Teil* heißt, dass volles
  Gegensteuern beim Verlassen des Bands mindestens eine Stunde gespart hätte. Eine vermeidbare Stunde kann trotzdem die
  günstigere Wahl gewesen sein. Seit 0.117.0 zeigt eine dritte Tabelle, wie weit und wie lange der Raum nach dem Heizende
  noch stieg, auch innerhalb des Bands, und was der Plan erwartet hatte. Es beobachtet nur, die Regelung ändert sich nicht. Beim Einschalten wertet es
  auch die gespeicherten Regelzyklen aus.
- **Verzögerung der Wände und Wind (0.111.0, in Erprobung):** Eine Änderung der Außentemperatur kommt erst Stunden
  später innen an, und Wind kostet zusätzlich Wärme. Schalte **Entwicklung → Verzögerung der Wände und Wind** ein.
  FloorTwin findet selbst heraus, wie groß die Verzögerung in deinem Haus ist und ob der Wind zählt (braucht
  `wind_speed_entity`). Es nutzt beides nur, wenn die Vorhersage deiner Raumtemperatur damit nachweislich besser wird,
  und prüft das jede Woche neu. Einzustellen gibt es nichts. Nötig sind mindestens 21 Tage Heizbetrieb; die Tabelle
  dort zeigt das Ergebnis, auch solange die Funktion aus ist.
- **Ruhiger Start der Kaminprognose (0.107.0, in Erprobung):** Aus den ersten Minuten eines Feuers lässt sich kaum
  ablesen, wie viel Wärme noch kommt. Schalte **Entwicklung → Ruhiger Start der Kaminprognose** ein (braucht
  `fireplace_temp_entity`). Zu Beginn zählt der gelernte mittlere Verlauf, nach einer Stunde nur die gemessene
  Temperatur. Die Tabelle dort vergleicht beide Prognosen mit der Wärme deiner letzten Feuer, auch solange die
  Funktion aus ist.
- **Weniger unnötige Stopps der Wärmepumpe (0.110.0, seit 0.127.0 für alle an):** Du musst nichts tun. Der Plan
  berücksichtigt die Wärme der kommenden Abtauung und sieht deshalb keinen Überschuss, der Minuten später weg ist (braucht
  `defrost_status_entity` und ein gelerntes Abtauprofil). Pausen plant er mit mindestens 3 Stunden. Der Vorlauf steigt sofort,
  wenn die Gradminuten bei laufendem Verdichter fallen sollen (NIBE). Ändern kannst du das unter **Einstellungen →
  Experteneinstellungen** mit `storage_defrost_due`, `storage_min_pause_hours` und `hp_gm_no_step_limit`.
- **Fehlende Wärme im Plan (0.121.0, in Erprobung):** FloorTwin lernt die unerklärte Wärme langsam, deshalb rechnet der
  Plan mit zu wenig davon. Schalte **Entwicklung → Fehlende Wärme im Plan** (`two_node_missing_heat`) ein. Der Plan nimmt
  dann die Wärme, die dem Modell in den letzten 7 Tagen wirklich fehlte, und erwartet, dass ein Rücklaufventil, das seit
  zwei Tagen gleich steht, so bleibt. FloorTwin prüft jeden Tag, ob die Vorhersage damit besser ist, und nutzt den Wert
  nicht mehr, wenn sie es nach 5 Tagen nicht ist.
- **Regler C stimmt sich selbst ab (0.124.0, in Erprobung):** Regler C arbeitet mit Verstärkung, Nachstellzeit und
  Estrichzeit. Schalte **Entwicklung → Regler C stimmt sich selbst ab** (`cascade_autotune`) ein. Einmal pro Woche spielt
  FloorTwin nachts die letzten 4 Wochen mit 48 Kombinationen nach und übernimmt eine andere, wenn sie an Tagen, die beim
  Auswählen nicht mitzählten, um mindestens 5 % besser regelt. Dafür braucht es 7 Tage Heizbetrieb. Beim Einschalten rechnet
  FloorTwin gleich mit den vorhandenen Tagen und wartet nicht auf die Nacht (0.126.0). Die Tabelle dort zeigt
  das Ergebnis auch, solange die Funktion aus ist. Ausgeschaltet gelten wieder deine Einstellungen. Nur für Wärmepumpen,
  die wie die NIBE über Gradminuten starten und stoppen und ihre Leistung anpassen; mit einer anderen lass sie aus.
- **Regler C achtet auf den Stromverbrauch (0.133.0, in Erprobung):** Bei hoher Frequenz braucht die Wärmepumpe mehr Strom für
  dieselbe Wärme. Schalte **Entwicklung → Regler C achtet auf den Stromverbrauch** (`cascade_cop`) ein. Die wöchentliche
  Abstimmung von Regler C zählt dann auch den Strom, nach dem COP je Frequenz, den FloorTwin jede Nacht weiterlernt. 1 % weniger
  Strom zählt so viel wie 0,02 K, und der Raum darf im Mittel höchstens 0,05 K weiter vom Soll abweichen. Die Werte gehen
  denen von `cascade_autotune` vor. Die Tabelle dort zeigt Strom und Abstand zum Soll, auch solange die Funktion aus ist.
- **Kleinste Frequenz lernen (0.133.0, in Erprobung):** Je kälter es ist, desto höher ist die kleinste Frequenz, die die Wärmepumpe
  erreicht. Schalte **Entwicklung → Kleinste Frequenz je Außentemperatur lernen** (`hp_freq_limit_floor_line`) ein. FloorTwin
  liest sie dann aus dem Verdichterprofil und findet selbst heraus, ab welcher Außentemperatur die Wärmepumpe unter der
  kleinsten Grenze läuft. `hp_freq_limit_low_zone_above_c` und `hp_freq_limit_low_min_hz` zählen dann nur noch, solange nichts
  gelernt ist. Das Diagramm auf der Seite *Wärmepumpe & Warmwasser* zeigt die Linie.
- **Vorheizen vor dem Warmwasser (0.130.0, in Erprobung):** Während einer Warmwasserladung bekommt der Boden keine Wärme,
  deshalb hebt Regler C den Estrich in den 3 Stunden davor an. Wie viel, richtet sich bisher nach seinem Bedarf kurz davor,
  auch wenn er da gerade eine Heizpause nachholt. Schalte **Entwicklung → Vorheizen vor Warmwasser mit aktuellem Bedarf**
  (`dhw_precharge_steady`) ein, dann zählt der Bedarf, der den Raum in den nächsten Stunden auf dem Sollwert hält. Die Tabelle
  dort vergleicht beides, auch solange die Funktion aus ist. Der Speicherplan plant das Warmwasser selbst ein; heizt er,
  ändert sich nichts.
- **Start- und Stoppverzögerung einrechnen (0.131.0, in Erprobung):** Bevor der Verdichter startet, müssen die Gradminuten
  fallen und er wärmt auf; nach „keine Wärme“ läuft er weiter, bis sie gestiegen sind. Schalte **Entwicklung → Start- und
  Stoppverzögerung einrechnen** (`hp_delay_in_plan`) ein. Der Speicherplan beginnt und stoppt dann früher und hält eine
  beschlossene Heizpause durch, außer das Beenden lohnt sich deutlich oder der Raum würde zu kalt. Beide Zeiten misst
  FloorTwin selbst (braucht `hp_compressor_frequency_entity`); die Tabelle dort zeigt sie, auch solange die Funktion aus ist.
  Heizt Regler C, nutzt sie nur seine Selbstabstimmung.
- **Regler C ruhiger regeln (0.131.0, in Erprobung):** Ein Raumfühler springt oft in Schritten von 0,05 K, und Regler C
  antwortet jedes Mal mit einem anderen Wärmebedarf. Schalte **Entwicklung → Regler C ruhiger regeln** (`cascade_calm`) ein.
  Er rechnet dann wie der Speicherplan mit der geglätteten Raumtemperatur und hält eine Heizpause mindestens
  `storage_min_pause_hours` durch. Früher heizt er nur, wenn der Raum mehr als 0,05 K unter dem Sollwert liegt oder Warmwasser
  ansteht. Einen begonnenen Start nimmt er nicht zurück (0.133.0). Die Tabelle dort vergleicht beide Bedarfe.
- **Nach dem Warmwasser direkt weiterheizen (0.132.0, in Erprobung):** Pausiert die Heizung vor einer Warmwasserladung, geht die
  Wärmepumpe danach aus und braucht fast eine Stunde für einen neuen Start, auch wenn der Boden ausgekühlt ist. Schalte **Entwicklung →
  Nach dem Warmwasser direkt weiterheizen** (`cascade_after_dhw`) ein. Regler C rechnet dann während der Ladung aus, ob er an ihrem Ende
  oder in der Stunde danach Wärme braucht, und die Wärmepumpe heizt ohne Pause weiter. Braucht `hp_start_estimate_entity`. Die Tabelle
  dort vergleicht beides, auch solange die Funktion aus ist. Der Speicherplan plant das selbst; heizt er, ändert sich nichts.
- **Vorausschauend gleichmäßig heizen (0.141.0, in Erprobung):** Regler C rechnet mit einem Mittelwert der kommenden Stunden. Nach
  einem Feuer schaltet er deshalb oft zu lange ab, der Boden kühlt aus, und am frühen Morgen muss er mit hoher Leistung nachheizen,
  während der Raum zu kalt ist. Schalte **Entwicklung → Vorausschauend gleichmäßig heizen** (`forecast_course`) ein. Er nimmt dann den
  stündlichen Verlauf von Außentemperatur, Sonne, Kamin und übriger Wärme für die nächsten 12 Stunden und fordert die gleichmäßigste
  Wärme an, die den Raum auf dem Sollwert hält. Der Speicherplan rechnet schon stündlich; er zielt mit der Funktion während eines
  Feuers und 12 Stunden danach 0,05 K höher. Die Tabelle dort zeigt für beide die Zeit, in der es zu kalt war, und den Bedarf von
  Regler C auf beiden Rechenwegen, auch solange die Funktion aus ist.
- **Nach Kamin und Sonne rechtzeitig heizen (0.145.0, in Erprobung):** Heizt der Kamin oder die Sonne, ruht Regler C, und der Estrich
  kühlt aus. Der Raum fällt danach stundenlang, am tiefsten oft erst am nächsten Morgen. Schalte **Entwicklung → Nach Kamin und Sonne
  rechtzeitig heizen** (`cascade_after_gains`) ein. Regler C zielt dann währenddessen und 12 Stunden danach 0,05 K höher. Die kürzeste
  Heizpause (`storage_min_pause_hours`, bei Regler C nur mit `cascade_calm`) endet, sobald die Vorhersage für die nächsten 4 Stunden im Mittel
  fast die kleinste Heizstufe verlangt. Soll es gar keine kürzeste Pause geben, setze `storage_min_pause_hours` auf 0, das gilt auch für
  den Speicherplan. Hast du den Sollwert wegen kalter Morgen erhöht, stell ihn zurück. Der Speicherplan hat eine eigene Reserve; heizt
  er, ändert sich nichts. Die Tabelle dort zeigt, wie lange es nach Kamin und Sonne zu kalt war, auch solange die Funktion aus ist.
- **Schnee auf den PV-Modulen (0.141.0, in Erprobung):** Schnee hält den Strom auf, nicht die Sonnenwärme durch die Fenster. Schalte
  **Entwicklung → Schnee auf den PV-Modulen** (`pv_snow`) ein. Meldet die Wetter-Entität Schnee (`snowy`, `snowy-rainy`) bei 1 °C
  oder weniger oder sagt sie ihn voraus, rechnet FloorTwin mit wenig PV-Strom, bis der Schnee getaut ist oder die Module wieder
  liefern. Die Sonnenwärme kommt so lange aus `irradiance_entity`, aus dem Attribut `shortwave_radiation` der Wetter-Entität oder aus
  der PV-Prognose. Aus dem PV-Strom dieser Stunden lernt FloorTwin nichts. Braucht `pv_power_entity` und
  `openweathermap_temp_entity`. Das wirkt beim Speicherplan wie bei Regler C.
- **Ausgefallenes Warmwasser (0.131.0):** Lädt die Wärmepumpe nach dem Go nicht, obwohl der Speicher Wärme braucht, plant
  FloorTwin ab 2 Stunden später eine weitere Ladung, bis das Fenster endet. Eine Ladung, die du inzwischen von Hand startest,
  ersetzt sie. Nach zwei Fehlversuchen bittet dich die Seite *Warmwasser*, an der Wärmepumpe nach einem Alarm zu sehen.
- **Hydraulischen Abgleich prüfen (0.128.0, in Erprobung):** Verstellst du viele Ventile nur ein wenig, geht die Wirkung
  im Rauschen der Nächte unter. Schalte **Entwicklung → Abgleich prüfen: vorher und nachher** (`balance_compare`) ein. Die Seite
  *Heizkreise* schlägt dann eine Testverstellung vor: wenige Ventile, dafür so weit, dass es messbar ist. Sie sagt, wann genug
  Nächte mit dem jetzigen Regler da sind. Stell die Ventile ein, lies **alle** Kreise neu ab und trag die Ablesung ein. FloorTwin
  hält fest, was es erwartet, und zeigt nach 5 Nächten je Raum und je Ventil, was erwartet war und was gemessen wurde, bei
  gleicher Außentemperatur. Es zählt nur Nächte desselben Reglers (Speicherplan oder Regler C), wenn genug davon da sind. Bleib
  deshalb von den Nächten davor bis zu den Nächten danach bei einem Regler. Die Ventile stellst immer du ein, und an der
  Regelung ändert sich nichts.
- **Langsames Abkühlen ist kein Lüften (0.123.0, in Erprobung):** Fällt der Raum schnell, hält FloorTwin das für Lüften und
  nutzt die gemessene Raumtemperatur bis zu eine Stunde lang nicht. Bei einer kleinen Schwelle (`two_node_airing_drop_k`) reicht
  dafür auch das normale Abkühlen in einer Heizpause. Schalte **Entwicklung → Langsames Abkühlen ist kein Lüften**
  (`two_node_airing_own_trend`) ein. Dann zählt nicht mehr mit, wie schnell der Raum in den 2 Stunden davor schon fiel. Die
  Tabelle dort zeigt jeden schnellen Abfall und wie er gewertet wurde, auch solange die Funktion aus ist.
- **Nach Besuch und Kochen kein Lüften annehmen (0.133.0, in Erprobung):** War der Raum ungewöhnlich warm, fällt er danach schnell,
  und FloorTwin hält das für Lüften. Schalte **Entwicklung → Nach Besuch und Kochen kein Lüften annehmen**
  (`two_node_airing_not_above_model`) ein. Ein Abfall zählt dann nur als Lüften, wenn der Raum danach kälter ist als berechnet.
- **Tagesmuster im Beobachter (0.109.0, in Erprobung):** FloorTwin lernt, zu welcher Uhrzeit das Haus regelmäßig
  wärmer oder kühler ist als erwartet. Bisher hat dieses Muster die unerklärte Wärme im Plan je nach Uhrzeit um
  mehrere kWh verschoben. Schalte **Entwicklung → Tagesmuster im Beobachter** ein, dann bleibt der Plan ruhiger. Die
  Tabelle dort vergleicht jeweils den letzten Tag mit jeder Einstellung.
- **Sonnenwärme ohne PV-Anlage (0.106.0, in Erprobung):** Ohne PV-Sensor kennt FloorTwin keine Sonne und heizt an
  sonnigen Tagen zu viel. Schalte **Entwicklung → Sonnenwärme ohne PV** ein. FloorTwin schätzt die Sonne dann aus
  Sonnenstand und Bewölkung von `openweathermap_temp_entity`, besser aus einem Helligkeits- oder Strahlungssensor
  (`irradiance_entity`, lx oder W/m²). Die Schätzung zählt nur als Wärme, nie als Strom. Mit einem PV-Sensor ändert
  sich nichts; die Tabelle vergleicht die Schätzung dann mit deiner PV.
- **Jahresgang der Sonnenwärme (0.105.0, in Erprobung):** Im Sommer kommt bei gleicher PV-Leistung weniger
  Sonne durch die Fenster als im Winter. Trage `pv_south_kwp` und `pv_north_kwp` ein (nur die Module, die dein
  PV-Sensor misst) und schalte **Entwicklung → Jahresgang der Sonnenwärme** ein. Die Tabelle dort vergleicht
  beide Rechnungen Monat für Monat mit deinen eigenen Daten, auch solange die Funktion aus ist.
- **Solcast, Listen und mehrere Sensoren (0.103.0, in Erprobung):** Schalte **Entwicklung → Weitere
  PV-Prognosen** ein. FloorTwin liest dann auch Solcast (`detailedForecast` oder `detailedHourly`; in den
  Optionen der Integration dürfen diese Attribute nicht ausgeschaltet sein) und Listen mit Zeit und
  Leistung. Du kannst mehrere Sensoren auswählen: Heute und morgen folgen aufeinander, Prognosen für dieselbe
  Zeit (zwei Dachflächen) werden addiert. Wähle bei Solcast mindestens die
  Sensoren für heute und morgen. Mit anderen Sensoren lernt FloorTwin die Korrektur der Prognose neu. Wähle wieder einen einzelnen Sensor mit `watts`, bevor du die Funktion ausschaltest.

## Sensoren, die FloorTwin schreibt
| Sensor | Inhalt |
|---|---|
| `target_outlet_temp_entity` | der Vorlauf-Sollwert (nur in der Betriebsart aktiv) |
| `sensor.floortwin_outlet` | der Vorlauf, den FloorTwin möchte, auch im Schattenbetrieb |
| `sensor.floortwin_status` | Statustext mit einem Code |
| `sensor.floortwin_heating_curve` | gelernte Heizkurve: Vorlauf bei der aktuellen Außentemperatur, die Gerade als Attribute; bleibt, solange das Add-on steht |
| `sensor.floortwin_storage_plan` | Wärme in dieser Stunde, Plan je Stunde, erwartete Ersparnis |
| `sensor.floortwin_wp_load_forecast` | Lastprognose der Wärmepumpe (z. B. für EOS Connect) |
| `sensor.floortwin_room_weighted` | gewichtetes Mittel der Räume und der Sollwert für den Referenzsensor (Raumregelung) |
| `sensor.floortwin_notification` | Zahl der Eingänge ohne Wert; Attribute `failed`, `last_event`, `message`, `event_id`, `events` |
| `sensor.floortwin_backup` | Zeit der letzten Sicherung, nur mit `backup_enabled`; Attribute `backups`, `size_mb`, `failed` |
| `sensor.floortwin_cooling_plan` | Stunden bis zum besten Start der Kühlung, nur mit `cooling_plan_enabled` oder `cooling_control_enabled` |
| `sensor.floortwin_heating_limit`, `sensor.floortwin_cooling_start`, `sensor.floortwin_hvac_demand` | Grenzen der mittleren Außentemperatur und was jetzt zu tun ist, nur mit `hvac_demand_enabled` |
| `sensor.ml_heating_state`, `sensor.ml_heating_two_node_*` | gemeinsam mit dem alten Add-on, gleiche Bedeutung |

Die vollständige Liste mit jedem Attribut steht in der Referenz.

**Eindeutige IDs über MQTT (0.88.0).** Über die REST-Schnittstelle geschrieben, sagt Home Assistant zu diesen
Sensoren, dass die Entität keine eindeutige ID hat, und ihre Einstellungen lassen sich nicht ändern. Mit einem
MQTT-Broker legt FloorTwin seine eigenen Sensoren `sensor.floortwin_*` als Entitäten eines Geräts *FloorTwin*
in der Integration MQTT an – gleiche Entitäts-IDs, jetzt mit Einstellungen (Name, Bereich, Symbol, Einheit).
Mit dem Add-on Mosquitto ist nichts einzutragen. Einen anderen Broker trägst du unter *Einstellungen →
Experteneinstellungen → MQTT* ein: Adresse, Port, Benutzer, Passwort. Die gemeinsamen
`sensor.ml_heating_*` bleiben bei der REST-Schnittstelle. Die Experteneinstellungen zeigen, welchen Weg die
Sensoren nehmen, wie zuletzt von der Regelschleife gemeldet (0.92.1: „MQTT“ mit Broker und Alter der Meldung,
„REST“ oder „unbekannt“ direkt nach einem Start).

## Statistik: womit die Ersparnis verglichen wird (0.90.0)
Drei Arten, dasselbe Haus bei demselben Wetter zu heizen, jeweils mit dem Preis der Stunde (PV-Strom zur
Einspeisevergütung):
- **Aktuell (mit Speicher):** was wirklich geschah – FloorTwin heizt in günstigen Stunden und mit PV vor.
- **Ohne Speicher (Regler C):** die eigene Regelung von FloorTwin auf den Raumsollwert, nach jedem Tag mit dem
  echten Wetter, Kamin und der echten Sonne nachgerechnet, ohne Vorheizen. Verglichen mit den echten Kosten
  derselben Tage („Ist (nachgerechnete Tage)“); die Heizkurve wird mit den echten Kosten aller Stunden mit
  Preis verglichen („Ist (alle Stunden)“). Das Kostendiagramm zeigt beide Paare nebeneinander, die Ersparnis
  steht im Tooltip.
- **Nur Heizkurve:** Die Wärmepumpe stellt den Vorlauf streng nach der Außentemperatur, ideal eingestellt für
  den Raumsollwert; sie weiß nichts von Kamin, Sonne oder Raumtemperatur und heizt an einem sonnigen Frosttag
  deshalb weiter. Die Wärme offener Rücklauf-Ventile (`return_valve_entities`, zum Beispiel ein Kellerkreis)
  zählt bei ihr wie bei den anderen beiden mit (0.132.1).

**Was der Kamin spart (0.136.0, in Erprobung).** Schalte auf der Seite **Entwicklung** `fireplace_savings` ein. *Statistik* zeigt dann je
Tag, Monat und Jahr, wie viel Wärme, Strom und Geld der Kamin spart. Wärme, die den Raum nur über den Sollwert aufheizt, und Wärme, die das Haus in den
24 Stunden danach nicht braucht, zählt nicht. Hat dein Kamin eine Wassertasche, die den Warmwasserspeicher heizt? Dann schalte auch
`fireplace_water_jacket` ein: Warmwasser steht dann neben dem Heizen, mit einer Summe in Euro. FloorTwin erkennt diese Wärme daran, dass die
Speichertemperatur steigt, während der Kamin heiß ist und keine Ladung läuft. Welcher Fühler passt, hängt von der Anlage ab: Bei NIBE ist es BT6, sonst
der Fühler auf der Höhe des Speichers, die der Kamin heizt. Ein Pufferspeicher nur fürs Heizen ist kein Warmwasser, trage seinen Fühler also nicht ein. Die
Wärme in den Raum ist aus der Kamintemperatur gerechnet, nicht gemessen.

Für C und die Heizkurve kommt der Strom aus demselben Modell wie beim Plan: bei Frost der gemessene
Netto-COP je Leistung mit den Abtauungen, jeden Tag abgeglichen mit dem, was das Haus wirklich brauchte.

Seit 0.91.0 sieht das nachgerechnete C die Prognose der Außentemperatur, die es gehabt hätte, nicht das echte
Wetter der nächsten Stunden. Die Karte **Speicher: Zeitgewinn** teilt die Ersparnis gegen C auf:
- **Zeitgewinn**: Wärme, die in günstigere Stunden verschoben wurde;
- **Ladeverlust**: der zusätzliche Strom fürs Laden (höherer Vorlauf bei Frost, mehr Abtauungen, ein wärmerer
  Estrich verliert mehr);
- **möglich ohne Verluste**: das Meiste, was ein Speicher an diesen Tagen mit den Preisen und der
  Leistungsreserve der Wärmepumpe hätte sparen können;
- **die Pläne erwarteten**: was die Pläne versprochen hatten.

Eine kleine Ersparnis gegen C kommt von kleinen Preisunterschieden am Tag, wenig Leistungsreserve bei Frost
und Nachheizen in teuren Stunden nach einer zu warmen Prognose. Die Expertenoption `storage_reserve_k_per_k`
(Vorgabe aus) lässt den Plan vor einer langen teuren Strecke mehr Reserve halten.

Lass `storage_comfort_reserve_k` über 0 (Vorgabe 0,05 K). Mit 0 zielt der Plan genau auf den unteren Bandrand,
und jede kleine Überraschung – eine kalte Nacht, PV später als vorhergesagt, eine Warmwasserladung am tiefsten
Punkt – bringt den Raum darunter.

**PV-Prognose je Stunde (0.96.0).** PV-Prognosen sind morgens oft zu hoch (tiefe Sonne, Schatten, Reif auf den
Modulen). FloorTwin lernt jeden Tag aus den letzten 21 Tagen, wie viel der vorhergesagten PV in jeder Uhrzeit
wirklich ankam, und senkt die Prognose entsprechend (Faktor 0,3–1, bei wenigen Daten näher an 1; erst nach 5
Tagen; nie angehoben). Der Plan wartet dann nicht mehr auf PV-Wärme am Morgen, die nicht kommt. „Modell & Fit“
listet die korrigierten Stunden. Option `pv_forecast_profile`: `auto` (Vorgabe) oder `off`.

**Unerklärte Wärme (0.97.0).** FloorTwin schätzt immer, wie viel Wärme es gerade nicht erklären kann (Lüften,
Kochen, Gäste). Der Speicherplan nimmt an, dass das eine Weile anhält und dann nachlässt. Ändert sich das Hausmodell, zum
Beispiel nach dem nächtlichen Lernen, rechnet FloorTwin sie um, statt von vorn zu beginnen (`two_node_disturbance_keep`,
seit 0.142.0 an). Mit der Option
`disturbance_forecast` = `off` (Vorgabe `fade`) lässt der Plan sie weg. In Tests war die Vorhersage für 12–24 h
damit bei gleichen Kosten genauer, an einem kalten Morgen lag der Raum aber etwas länger unter dem Band. Der
Notstart und der Regler C rechnen sie immer mit. Die Option steht im Dashboard unter Einstellungen →
Experteneinstellungen → Unerklärte Wärme und Lüften (Ansicht Experte).

**Fehlende Wärme (0.97.0).** „Modell & Fit“ zeigt, wie viel Wärme dem Modell im Mittel der
letzten 7 Tage fehlt und ob die Vorhersage damit genauer wäre. Das wird nur protokolliert, außer
du schaltest **Entwicklung → Fehlende Wärme im Plan** ein.

## Sensorausfälle und Benachrichtigungen (0.89.0)
In jedem Zyklus prüft FloorTwin jeden Eingang, den es liest: alle Entitäten aus den Optionen, die geschalteten
Rücklaufventile und die Raum-, Rücklauf- und Vorlaufsensoren der Heizkreise. Ein Eingang, der fehlt oder
`unavailable` oder `unknown` meldet, gilt als ausgefallen, ebenso ein Wert, den kein solcher Sensor haben kann,
etwa −127 °C oder 85 °C im Wohnzimmer (0.133.1), und ein Status von Warmwasser oder Abtauung, der seit Stunden an
ist (0.133.2). Er wird als *ausgefallen* gemeldet, wenn er
bei der nächsten Prüfung noch fehlt (nach etwa 5 Minuten oder mehr), als *wieder da* mit der Dauer, wenn er
zurück ist, und als *kurz ausgefallen*, wenn er bis zur nächsten Prüfung zurück war. Ein Zyklus, der Home
Assistant nicht erreichte, wird als *Home Assistant nicht erreichbar* mit der Dauer gemeldet.

`sensor.floortwin_notification` enthält die Zahl der ausgefallenen Eingänge; sein Attribut `message` ist ein
fertiger Text, `event_id` zählt mit jeder neuen Meldung hoch, und `last_event` / `events` nennen Art
(`failed` = ausgefallen, `recovered` = wieder da, `short` = kurz, `ha_unreachable`) und Zeit (`at`) jeder
Meldung. Eine Nachricht aufs Handy:
Lege eine neue Automation an, wähle ⋮ → *Als YAML bearbeiten*, ersetze alles durch den Text unten und trage den
Benachrichtigungsdienst deines Handys ein (Entwicklerwerkzeuge → Aktionen, `notify.mobile_app_…`):

```yaml
alias: FloorTwin – Sensormeldungen aufs Handy
description: Ausfall (≥ 5 min), wieder da, Home Assistant nicht erreichbar; kurze Ausfälle nur im Dashboard.
mode: queued
max: 10
triggers:
  - trigger: state
    entity_id: sensor.floortwin_notification
    attribute: event_id
conditions:
  # nur eine neue Meldung: nach einem Neustart von Home Assistant wird der Sensor neu angelegt
  - condition: template
    value_template: >-
      {% set f = trigger.from_state %}
      {% set n = trigger.to_state %}
      {{ f is not none and n is not none
         and f.attributes.event_id is defined and f.attributes.event_id is not none
         and (n.attributes.event_id | int(0)) > (f.attributes.event_id | int(0)) }}
actions:
  # die Arten aller Meldungen dieses Zyklus (gleiche Zeit wie die letzte)
  - variables:
      kinds: >-
        {% set a = trigger.to_state.attributes %}
        {% set at = (a.last_event or {}).get('at') %}
        {{ (a.events or []) | selectattr('at', 'eq', at) | map(attribute='kind') | list }}
  # nur kurze Ausfälle: keine Nachricht
  - condition: template
    value_template: "{{ kinds | reject('eq', 'short') | list | count > 0 }}"
  - action: notify.mobile_app_my_phone
    data:
      title: >-
        {%- if 'failed' in kinds -%}⚠️ FloorTwin: Sensor ausgefallen
        {%- elif 'ha_unreachable' in kinds -%}⚠️ FloorTwin: Home Assistant war nicht erreichbar
        {%- else -%}✅ FloorTwin: Sensor wieder da{%- endif -%}
      message: "{{ trigger.to_state.attributes.message }}"
      data:
        push:                       # iPhone: ein Ausfall durchbricht Fokus-Modi
          thread-id: floortwin
          interruption-level: "{{ 'time-sensitive' if 'failed' in kinds else 'active' }}"
```

Auf Android ersetze das innere `data:` durch `priority: high` und `channel: FloorTwin` (oder `ttl: 0`). Eine
Meldung mit einem kurzen Ausfall neben einem echten wird mit dem Titel des Ausfalls gesendet.

Oder trage den Benachrichtigungsdienst (z. B. `notify.mobile_app_my_phone`) in der Expertenoption
`notify_service` ein; dann sendet FloorTwin jede Meldung selbst, dazu eine Nachricht, wenn drei Regelzyklen
hintereinander mit einem Fehler endeten (0.133.1). **Diagnose → Sensoren** zählt zusätzlich die
Ausfälle der letzten 7 Tage aus dem Verlauf von Home Assistant, damit Sensoren auffallen, die ab und zu
aussetzen.

**Was FloorTwin sendet, während ein Sensor fehlt (0.92.3).**
- **Raumfühler:** Die ersten 30 Minuten sendet es nichts (Status *Fühler fehlen*), wie bisher; die Wärmepumpe
  behält ihren letzten Sollwert. Danach sendet FloorTwin die Heizkurve des Modells aus Sollwert und
  Außentemperatur (Status *Heizkurve*, unter „Warum?“ steht *Raumfühler fehlt*), bis der Raum wieder da ist.
  Die Expertenoption `fallback_room_missing_min` stellt die Wartezeit ein (0 = nie ohne den Raum senden).
- **Raumfühler, der stehen bleibt (0.134.0, in Erprobung):** Ist seine Batterie leer, zeigt Home Assistant oft den letzten
  Wert weiter an, und FloorTwin regelt nach einer Temperatur, die es nicht mehr gibt. Mit `room_sensor_standstill` (Seite
  **Entwicklung**) wird ein Raumfühler, der seit `room_sensor_standstill_hours` (Standard 6) keinen neuen Wert mehr hatte,
  gemeldet und zählt als fehlend, bis sich sein Wert ändert. Für die Raumtemperatur übernimmt sofort die gelernte
  Heizkurve, beim Speicherplan wie bei Regler C (unter „Warum?“ steht *Raumfühler steht still*); ein einzelner Raum der
  Seite *Heizkreise* fällt nur aus dem gewichteten Mittel heraus. Die Grenze passt sich an den Fühler an: Sie ist
  mindestens doppelt so lang wie sein längster Stillstand der letzten 7 Tage und viermal so lang, wenn er sich noch
  meldet, nur immer mit demselben Wert. Bildet Home Assistant deine Raumtemperatur aus mehreren Fühlern? Dann bewegt sie
  sich weiter, wenn einer davon stehen bleibt. Trage deshalb die einzelnen Fühler auf der Seite *Heizkreise* ein; der
  stehen gebliebene wird dann dort gemeldet.
- **Außentemperatur:** Ohne den Sensor nimmt FloorTwin den Wert der Wetterprognose für jetzt; fehlt auch der,
  den letzten Messwert (unter „Warum?“ steht *Außentemperatur fehlt*). Seit 0.133.1 gilt das, solange der
  Raumfühler misst, denn der Raum gleicht aus, was daran falsch ist; ohne den Raum gilt sie nach 6 Stunden als
  fehlend.
- **Solltemperatur oder Betriebsart (0.133.1):** Für die Zeit aus `fallback_room_missing_min` wird nichts gesendet;
  danach rechnet FloorTwin mit dem letzten Wert weiter (unter „Warum?“ steht *Solltemperatur fehlt* oder
  *Betriebsart fehlt*).
- **Frequenzgrenze (0.133.1):** Setzt FloorTwin sie selbst, hebt es sie nach 30 Minuten ohne Berechnung einmal auf,
  bei ausgeschalteter Heizung und beim Kühlen sofort, und lässt sie dann in Ruhe.
- **PV-Sensor am Tag oder Werte der Wärmepumpe (0.108.2):** Die Regelung läuft weiter. Die unerklärte Wärme behält
  ihren Wert, bis der Sensor wieder da ist, denn nicht gemessene Wärme ist keine unerklärte Wärme.
- **Status von Warmwasser, Abtauung oder Kamin (0.108.2):** Der letzte Wert gilt 30 Minuten weiter, damit eine Ladung
  nicht doppelt zählt. Danach gilt der Status als aus.
- **Status von Warmwasser oder Abtauung, der an bleibt (0.133.2):** Keine Ladung dauert länger als 6 Stunden und keine
  Abtauung länger als 2. Danach meldet FloorTwin den Status, regelt ohne ihn weiter (unter „Warum?“ steht *Status
  hängt*) und verwendet ihn wieder, sobald er einmal aus war. Das kommt vor, wenn ein Helfer nicht zurückgeschaltet
  wird, weil Home Assistant während der Ladung neu gestartet ist.

**Wenn eine Berechnung mit einem Fehler endet (0.133.1).** Der Status heißt dann *Fehler*, es wird kein Sollwert berechnet,
und `last_updated` bleibt beim letzten guten Zyklus stehen; deine Automation geht deshalb nach 45 Minuten auf die
Heizkurve über. FloorTwin versucht es in jedem Zyklus wieder. Liegt es an seinem eigenen Gedächtnis, macht es nach drei
Zyklen mit einer wenige Stunden alten Kopie weiter oder lernt ohne sie neu, und hebt das alte als
`floortwin_state.json.failed` in seinem Datenordner auf.

**Einen Sensor austauschen (0.108.2).** Trage die neue Entität in den Einstellungen ein, mehr ist nicht nötig. FloorTwin
bemerkt den Wechsel:
- **Raum und Rücklauf:** Der Unterschied der beiden Messwerte wird sofort umgerechnet. Der dauerhafte Anteil der
  unerklärten Wärme zieht innerhalb etwa eines Tages nach.
- **Ein Raum der Heizkreise, Kamin, Außentemperatur, Wetterdienst, Haushalt oder Preise:** Was vom alten Sensor
  gelernt ist, wird verworfen, wo es in die Irre führen würde, und aus Home Assistant neu gelernt.
- **Wärmepumpen- und Abtauprofil** bleiben: Ein umbenannter Sensor soll dich nicht ihre Historie kosten.

**Schnell wieder da.** Sensoren, die über die REST-Schnittstelle geschrieben werden, verschwinden beim Neustart
von Home Assistant. FloorTwin prüft jede Minute, ob sein Vorlauf-Sollwert (oder sein Status) noch da ist, und
rechnet sonst sofort einen Zyklus. Nach einem Zyklus, der Home Assistant nicht erreichte, versucht es das nach
einer statt nach zehn Minuten wieder.

## Sicherung und Neuinstallation (0.137.0)
Auf der Seite **Entwicklung** macht die Karte *Sicherung* jederzeit eine Sicherung (*Jetzt sichern*), bietet jede zum Herunterladen an
und spielt sie zurück. Eine Sicherung enthält die Einstellungen, das Hausmodell, alles Gelernte, die Heizkreise und die Statistik. Nicht
dabei sind das MQTT-Passwort und Rohdateien, die du für einen Verlaufsimport hochgeladen hast.

Mit `backup_enabled` (Seite **Entwicklung**, ab Werk aus) macht FloorTwin jeden Tag um 4:30 Uhr eine, etwa einmal in der Woche mit
dem Regelprotokoll, dazu eine vor dem ersten Lauf einer neuen Version und vor einem Verlaufsimport. Es bleiben die letzten 7 Tage,
4 Wochen und 12 Monate. Von Hand gemachte und hochgeladene bleiben, bis du sie löschst. Gelingt zwei Tage lang keine, kommt eine
Meldung über `notify_service`.

**Wo sie liegen.** In `/share/floortwin`. Dieser Ordner bleibt beim Deinstallieren des Add-ons erhalten. Gegen ein defektes Gerät hilft nur
eine Kopie an einem anderen Ort: Lade eine herunter, oder nimm den Ordner *share* in das automatische Backup von Home Assistant auf. Nur dieses
Backup enthält auch deine Automationen und Helfer.

**Nach einer Neuinstallation:**
1. Installiere und starte FloorTwin. Solange kein Raumfühler eingetragen ist, steht die Karte *Sicherung* auch auf der Seite **Einstellungen**.
2. Wähle eine Sicherung aus der Liste, oder lade zuerst eine heruntergeladene Datei hoch.
3. Wähle, was zurückkommt: alles, nur Einstellungen oder nur Gelerntes. Drücke *Zurückspielen*.
4. FloorTwin sichert den jetzigen Stand, startet sich neu und spielt die Sicherung zurück. Das dauert weniger als eine Minute.
5. Die Karte nennt Fühler, die Home Assistant nicht kennt. FloorTwin läuft im Schattenbetrieb und sendet nichts, bis du `mode` auf
   `active` stellst.

War FloorTwin schon in der Betriebsart aktiv, gilt die Betriebsart aus der Sicherung. *Nur Gelerntes* hilft, wenn das Modell etwas
Falsches gelernt hat: Einstellungen, Heizkreise und Statistik bleiben, wie sie sind. Eine beschädigte Datei oder eine aus einer neueren
Version lehnt FloorTwin ab, und nichts ändert sich.

## Heizgrenze und Kühlstart für jede Wärmepumpe (0.138.0, in Erprobung)
Mit `hvac_demand_enabled` (Seite **Entwicklung**, ab Werk aus) schreibt FloorTwin drei Sensoren:

| Sensor | Inhalt |
|---|---|
| `sensor.floortwin_heating_limit` | unter dieser mittleren Außentemperatur braucht das Haus Wärme |
| `sensor.floortwin_cooling_start` | über dieser braucht es Kühlung |
| `sensor.floortwin_hvac_demand` | was jetzt zu tun ist: `heat` (heizen), `neutral` (nichts von beidem) oder `cool` (kühlen) |

**Wie die Grenzen entstehen.** Bei einer bestimmten Außentemperatur hält das Haus seinen Sollwert ohne Heizen und Kühlen, weil Sonne,
Menschen und Geräte den Verlust ersetzen. FloorTwin rechnet sie aus dem Hausmodell. Viel Sonne senkt beide Grenzen, trübe Tage heben sie.
Außentemperatur und Sonne zählen je zur Hälfte aus den letzten 24 Stunden und aus der Vorhersage für die nächsten 24 Stunden. Fehlt eines
von beiden, zählt das andere allein. Der Kühlstart richtet sich nach `target_indoor_temp_cooling_entity` und `cooling_comfort_band_k` und liegt immer
mindestens 2 K über der Heizgrenze.

**Wie der Bereich gewählt wird.** FloorTwin vergleicht das Mittel der Außentemperatur dieser 48 Stunden mit beiden Grenzen. Ein Bereich gilt
mindestens 6 Stunden, und zwischen `heat` und `cool` liegt immer `neutral`. Der Zustand ist `unknown`, wenn FloorTwin länger als 6 Stunden
Daten fehlen und nachdem die Funktion ausgeschaltet wurde. Die Raumtemperatur von jetzt und den Taupunkt beachtet sie nicht: Den Boden vor
Tauwasser zu schützen ist Sache der Wärmepumpe oder deiner Automation.

**Was deine Wärmepumpe daraus macht, legst du fest.** Die Regelung von FloorTwin ändert sich nicht. Zwei Wege:
- **Eigene Automation:** Sie liest `sensor.floortwin_hvac_demand` und schaltet deine Wärmepumpe.
- **Einstellungen der Wärmepumpe:** Hat sie Heizgrenze und Kühlstart als `number` oder `input_number`, trage sie in
  `heating_limit_control_entity` und `cooling_start_control_entity` ein (*Einstellungen → Sensoren → Wärmepumpe*). FloorTwin schreibt beide Grenzen dann hinein, nur im
  aktiven Betrieb, in Schritten von 0,5 °C und höchstens einmal je Stunde. Schaltest du die Funktion aus, kommen die Werte von vorher zurück. Die Wärmepumpe
  vergleicht sie mit ihrer eigenen mittleren Außentemperatur, sie kann also früher oder später umschalten als der Sensor.

**Beispiel: Filterzeit der mittleren Außentemperatur (NIBE).** Eine NIBE-Wärmepumpe vergleicht eine mittlere Außentemperatur mit ihrer Heizgrenze und
ihrem Kühlstart. Jede Änderung der Filterzeit lässt dieses Mittel bei der Außentemperatur von jetzt neu beginnen (Angabe eines Nutzers). Das
Beispiel wechselt sie deshalb zwischen 23 und 24 Stunden, aber nur, wenn das Mittel der Wärmepumpe nicht zum Bereich passt, die Außentemperatur von jetzt aber schon.
Dann folgt die Wärmepumpe sofort. Die Grenzen in der Wärmepumpe müssen dieselben sein, trage also auch die beiden Entitäten von oben ein. Ersetze
`sensor.outdoor_temperature`, `sensor.heat_pump_mean_outdoor` und `number.filter_time` durch deine eigenen Entitäten:

```yaml
alias: FloorTwin – Filterzeit der Wärmepumpe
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

## Kühlung (0.139.0, in Erprobung)

Beide Teile sind ab Werk aus und stehen auf der Seite **Entwicklung** im Reiter **Kühlung**. Bisher sind sie nur in der Simulation erprobt, noch an keiner Wärmepumpe.

**Planer (`cooling_plan_enabled`).** Er rechnet aus, wann die Kühlung beginnen und enden soll, und sendet nichts. Ziel ist ein Raum von höchstens Sollwert plus
`cooling_comfort_band_k`. Nicht die Raumtemperatur von jetzt entscheidet, sondern die Vorhersage für die nächsten 24 Stunden:

- **Start:** die späteste volle Stunde, mit der der Raum noch unter der Grenze bleibt. Der Estrich muss warm genug sein, sonst erreicht der Vorlauf bald seine
  Untergrenze und die Wärmepumpe schaltet ab.
- **Ende:** sobald die Kälte im Estrich reicht. Bis dahin läuft sie weiter, so gibt es wenige und lange Läufe.
- **Sicherheit:** FloorTwin lernt, wie weit seine Vorhersage in deinem Haus danebenliegt, und hält Abstand.
- **Lüften** beendet einen Lauf nicht.

**Regelung (`cooling_control_enabled`).** FloorTwin führt die Wärmepumpe nach diesem Plan über denselben Vorlauf-Sollwert wie beim Heizen, nur im aktiven Betrieb.
Der Sollwert steuert die Gradminuten: Start, Lauf auf kleinster Stufe, Stopp. Es gibt eine Art zu kühlen, Preise zählen nicht, und beim Speicherplan
ist alles gleich wie bei Regler C.

**Wer über das Kühlen entscheidet.** Ist `heating_control_entity` ein Sensor, der nur zeigt, was die Wärmepumpe gerade macht, entscheidet FloorTwin selbst, nach
dem Bedarf aus dem Abschnitt davor. Ein Thermostat, ein Schalter oder eine Auswahl ist deine Vorgabe: Dann wird nur gekühlt, solange dort `cool` steht. Manuelles
Warmwasser geht immer vor. **Die Wärmepumpe selbst muss das Kühlen erlauben**, zum Beispiel über ihren eigenen Kühlstart; einschalten kann FloorTwin das nicht.

**Was du einträgst** (*Einstellungen → Sensoren*):

| Option | Was |
|---|---|
| `target_indoor_temp_cooling_entity` | Soll-Raumtemperatur beim Kühlen, zum Beispiel 23 °C; leer = der Sollwert vom Heizen |
| `cooling_dew_point_entity` | der höchste Taupunkt der gekühlten Räume; ohne ihn zählt nur die Grenze der Wärmepumpe, und der Boden kann feucht werden |
| `cooling_gm_entity` | Gradminuten der Wärmepumpe; leer = `gm_now` aus `hp_start_estimate_entity` |
| `battery_soc_entity`, `battery_capacity_kwh` | Ladestand und Größe des Akkus |
| `cooling_clamp_min_abs` | niedrigste Vorlauftemperatur, derselbe Wert wie in der Wärmepumpe |

**Einstellungen:**

| Option | Standard | Bedeutung |
|---|---|---|
| `cooling_battery_enabled`, `cooling_battery_min_soc` | an, 20 % | den Akku mitrechnen: kühlen mit übrigem PV-Strom oder aus dem Akku bis zu diesem Ladestand |
| `cooling_certainty_pct` | 80 % | wie sicher der Raum unter der Grenze bleiben soll; 50 = die Vorhersage ohne Abstand |
| `cooling_precool_k` | 0,5 K | niedrigste Raumtemperatur, so weit unter dem Ziel (nur ein Schutz) |
| `cooling_start_reserve_k` | 1,3 K | Wärme, die der Estrich für einen Start braucht, für lange Läufe |
| `cooling_dew_point_reserve_k` | 2 K | so weit bleibt der Vorlauf mindestens über dem Taupunkt |
| `cooling_min_outdoor_c` | 15 °C | ab dieser Außentemperatur kann die Wärmepumpe kühlen (Datenblatt); darunter kein Start, und kommt danach Hitze, wird rechtzeitig vorher gekühlt |
| `cooling_gm_start` | 100 | Gradminuten, bei denen die Wärmepumpe mit dem Kühlen beginnt (NIBE Menü 1.9.5) |

Fehlen Raumtemperatur, Sollwert oder Außentemperatur, oder der Taupunkt länger als 3 Stunden, kühlt FloorTwin nicht. Ein Raum, der mehr als 0,3 K über der Grenze
liegt, wird auch bei leerem Akku gekühlt.

## Häufige Fragen
**FloorTwin heizt nicht.**
Sieh in die Kopfzeile des Dashboards: *Schatten* heißt Schattenbetrieb, es wird nichts gesendet. *Sperre* heißt,
Warmwasser oder Abtauung läuft. Steht im Status *Fühler fehlen*, liefert ein nötiger Sensor keinen Wert. In der
Betriebsart aktiv prüfe, ob deine Automation `target_outlet_temp_entity` an die Wärmepumpe weitergibt.

**Die Ersparnis ist negativ.**
An einem einzelnen Tag ist das normal: Der Plan hat mehr für den Komfort geheizt, oder die Prognose lag falsch.
Über Wochen sollte die Zahl positiv sein. Ist sie es nicht, öffne **Plan & Speicher → Plan gegen Wirklichkeit** (Ansicht Experte)
und vergleiche. Ein zu enges Speicherband oder Preise, die sich kaum ändern, lassen wenig zu gewinnen.

**Ich habe keine Wärmepumpe von NIBE.**
Lass die Optionen für NIBE leer (Gradminuten, Startschätzung, Verdichterfrequenz und ihre Begrenzung,
Abtaudaten). FloorTwin regelt dann nur über den Vorlauf-Sollwert, und das Dashboard blendet diese Karten aus.
Das Verdichterprofil braucht einen Frequenzsensor; ohne ihn nutzt der Plan `hp_min_heat_kw` und
`two_node_p_max_kw`.

**Wie wechsle ich zurück zum alten Add-on?**
Stoppe FloorTwin und starte ML Heating Underfloor. Beide schreiben die gemeinsamen Sensoren mit denselben
Entitäts-IDs. Die Lastprognose ist nicht gemeinsam: Stelle auch den Sensor für EOS Connect um.

**Wo sind die Protokolle?**
Im Reiter **Protokoll** des Add-ons. Das Zyklusprotokoll und die gelernten Daten liegen in `/config/floortwin`
(`data_dir`). **Diagnose → Modell & Fit → Export für die Analyse** packt alles für eine Auswertung in eine
Zip-Datei.

**Der Reiter Konfiguration zeigt immer noch viele Optionen.**
Das sind Werte, die eine frühere Version gespeichert hat. Drücke *Auf Standard aufräumen* unter
**Einstellungen → Experteneinstellungen**.
