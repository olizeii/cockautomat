# 🥊 Boxautomat – DIY Punch Machine

Ein selbstgebauter Boxautomat: Ein **Seeed XIAO ESP32-S3** misst mit einem **H3LIS331**-Beschleunigungssensor
(bis ±400 g) die Schlagkraft und schickt sie per USB an einen **Ubuntu-Laptop**. Dort läuft auf dem **Zweitbildschirm**
eine Arcade-Oberfläche in Python/pygame:

- **Idle:** Pixel-Art-Boxvideo in Endlosschleife, unten eine Leiste mit Highscore und blinkendem „HAU DRAUF“
- **Schlag:** Blitz und Funkenregen, die Punktzahl zählt in einer leuchtenden 7-Segment-Anzeige hoch, darunter
  ein LED-Kraftbalken mit Rekordmarke. Danach eine Bewertung („GANZ NETT“ … „KNOCKOUT“) und „NEUER REKORD“
  mit Konfetti bzw. „PLATZ x“
- **Danach:** zurück in den Loop, mit „Ready Fight“-Overlay
- **Scoreboard-Schalter:** Top 10 im Synthwave-Look, der letzte Schlag ist markiert
- Über allem liegt ein Röhrenmonitor-Effekt (Scanlines, dunkle Ecken), abschaltbar mit `crt_effect = false`

```
┌──────────────┐  USB (115200 Baud)  ┌──────────────────────────────┐   HDMI   ┌───────────────┐
│   ESP32-S3   │ ──── "H 734 52100" ─▶│ Laptop: python -m boxautomat │ ───────▶ │ Zweitbildschirm│
│  + H3LIS331  │ ──── "S1" / "S0" ──▶ │  (pygame + OpenCV)           │          │  (Vollbild)    │
└──────────────┘                     └──────────────────────────────┘          └───────────────┘
```

## Projektstruktur

```
arduino/boxautomat_sensor/   Firmware ESP32-S3 + H3LIS331 (Schlagerkennung, Kalibrierung, Schalter)
arduino/boxautomat_simple/   alte einfache Variante: Arduino Nano + MPU-6050 (nur Schlag, kein Schalter)
boxautomat/                  Python-App
  app.py                     Fenster, Hauptschleife, Tastatur
  game.py                    Zustandsautomat IDLE → COUNTING → RESULT → IDLE (+ SCOREBOARD)
  serial_link.py             USB-Verbindung im Hintergrund-Thread, automatischer Reconnect
  protocol.py                Parser für die Zeilen vom Arduino
  video.py                   Video-Loop & transparentes Overlay (OpenCV)
  ui.py                      Zeichnen von Score, Balken, Scoreboard
  slot.py                    Slotmaschine „Lucky Punch“ (Walzen, Auszahlung, Münzen)
  slot_ui.py                 Eigenständiges Casino-Vollbild-UI für die Slotmaschine
  highscores.py              Top-10 mit Namen als JSON (absturzsicher gespeichert, Monatsarchiv)
  mqtt_bridge.py             Verbindung zu Ted über MQTT
assets/                      Videos, Schriften, Icon, Slot-Grafiken (assets/slot/)
tests/                       pytest – läuft auch ohne Bildschirm und Arduino
config.example.toml          alle Einstellungen
install.sh / run_boxautomat.sh
```

## 1. Hardware verkabeln

| Adafruit H3LIS331 | XIAO ESP32-S3 |
|---|---|
| VIN | 3V3 |
| GND | GND |
| SDA | D4 (GPIO 5) |
| SCL | D5 (GPIO 6) |

Die I²C-Adresse (0x18 oder 0x19) erkennt die Firmware selbst.

Scoreboard-Schalter: **D1 (GPIO 2) → Schalter → GND** (kein Widerstand nötig, interner Pull-up).
Beim Kippschalter mit 3 Beinen: mittleres Bein an D1, ein äußeres an GND.

Anderes ESP32-S3-Board: oben im Sketch `I2C_SDA`, `I2C_SCL` und `SWITCH_PIN` auf die **GPIO-Nummern**
ändern (nicht die D-Beschriftung). Nicht nehmen: GPIO 0, 3, 45, 46 (Startverhalten) und 19/20 (USB).

Messbereich: `RANGE_G` oben im Sketch, 100, 200 oder 400 g (Standard, nötig wenn die Kalibrierung „UEBERSTEUERT“ meldet). Kleiner = feinere Auflösung bei
leichten Schlägen, größer = mehr Reserve für harte.

Tipps zur Montage:
- Sensor **fest** mit dem Schlagpolster verschrauben/verkleben – jedes Spiel verfälscht die Werte.
- I²C-Kabel kurz halten (< 30 cm) und verdrillen. Bei langen Kabeln stört der Schlag gern den Bus.
- USB-Kabel mit Zugentlastung befestigen. Falls es doch mal wackelt, verbindet sich die Software jetzt von selbst neu.

## 2. ESP32-S3 flashen

1. In der Arduino IDE das Board-Paket **esp32** von Espressif installieren (Boardverwalter)
2. `arduino/boxautomat_sensor/boxautomat_sensor.ino` öffnen, Board **XIAO_ESP32S3**
3. **Werkzeuge → USB CDC On Boot → Enabled** (beim XIAO schon Standard), sonst bleibt der
   Serielle Monitor leer.
4. Hochladen. Eine zusätzliche Bibliothek braucht es nicht.
5. Serieller Monitor auf **115200 Baud**: Nach einem Reset oder dem Befehl `?` erscheint `READY 4.1`.
   Bei einem Schlag kommt `H <punkte> <spitzenwert_mg> <clip>`.
6. Beim allerersten Start ist noch nichts gespeichert, deshalb beginnt sofort die
   **Kalibrierung** (siehe Abschnitt 5). Am besten läuft dabei schon die App, sie führt durch die Schritte.

Befehle im Seriellen Monitor: `?` zeigt die Einstellungen, `c` misst die Ruhelage neu, `k` startet
die Kalibrierung, `x` bricht sie ab, `r` schaltet den Rohwert-Stream für den **Seriellen Plotter**
ein/aus, `t` sendet einen Test-Schlag.

## 3. Software installieren (Ubuntu)

```bash
git clone https://github.com/olizeii/cockautomat.git ~/boxautomat
cd ~/boxautomat
./install.sh               # oder ./install.sh --autostart
```

Das Skript erledigt Folgendes:
- legt die Python-Umgebung `.venv` an und installiert die Pakete
- fügt dich zur Gruppe `dialout` hinzu (danach **einmal ab- und wieder anmelden**)
- bietet an, `brltty` zu entfernen, das unter Ubuntu Nano-Klone mit CH340-Chip blockiert
- übernimmt deine alte `highscore.json` aus `~/Dokumente/boxautomat`
- legt den Starter im Startmenü und auf dem Schreibtisch an

## 4. Starten

```bash
./run_boxautomat.sh                         # normal: Vollbild auf Bildschirm 1
./run_boxautomat.sh --windowed --no-serial  # Test am Laptop ohne Arduino
./run_boxautomat.sh --debug                 # jede Arduino-Zeile landet im Log
```

| Taste | Funktion |
|---|---|
| `Leertaste` | Test-Schlag mit Zufallswert |
| `1`–`9` | Test-Schlag mit 111 … 999 |
| `Tab` | Scoreboard ein/aus |
| `S` | Slotmaschine an/aus |
| `K` | Kalibrierung starten / abbrechen (mit `--no-serial`: Demo-Ablauf) |
| `Esc` / `Q` | Beenden |

Das Log liegt in `logs/boxautomat.log`.

Unten rechts steht der Sensorstatus: **KEIN USB** (ESP32 nicht verbunden), **KEIN SENSOR** (ESP32 da, aber der
H3LIS331 antwortet nicht; in der Mitte steht dann „SENSOR NICHT ERKANNT“) oder 30 Sekunden lang **SENSOR OK**,
sobald er erkannt wurde. Ohne Sensor startet auch die Kalibrierung nicht.

## 5. Einstellen / Kalibrieren

**Bildschirm:** In `config.toml` unter `[display]` die Option `display_index` setzen (0 = Laptop, 1 = Zweitbildschirm).
Wenn Vollbild auf deinem Desktop Probleme macht, nimm `mode = "borderless"`. devilspie2 wird nicht mehr gebraucht.
`video_fit = "contain"` zeigt das ganze Video (bei 5:4-Monitoren mit Rand oben und unten, dort stehen Titel und
Highscore). `video_fit = "cover"` füllt den Bildschirm und schneidet dafür links und rechts ab.

**Schlagkraft-Kalibrierung:** Wie viel g ein Schlag ergibt, hängt stark davon ab, wo der Sensor sitzt:
Je weiter weg vom Drehpunkt (Scharnier / Drehwirbel), desto größer der Ausschlag. Deshalb misst der
ESP32 Schwelle und 999-Punkte-Wert selbst und speichert sie im Flash.

**Punkte aus der Wucht (Firmware 4.0):** Gewertet wird nicht die Spitze, sondern die **Wucht**: die
Fläche unter der Beschleunigungskurve in den 120 ms nach dem Auslösen (Summe der g-Werte, Einheit g·ms).
Sie entspricht dem Schwung, den das Pad bekommt. Die Spitze zappelt stark von Schlag zu Schlag und ist
bei harten Schlägen oft für 1–2 ms am Messlimit abgeschnitten. Dann sahen alle harten Schläge gleich aus
und gaben 999. Die Wucht stört das kaum. Nach dem Flashen von 4.0 startet die Kalibrierung automatisch,
weil die alten Werte nicht mehr passen.

Kalibrierung starten:
- automatisch beim ersten Start (noch nichts gespeichert)
- **Scoreboard-Schalter 6× schnell hin- und herkippen** (innerhalb von 4 Sekunden), genauso abbrechen
- Taste `K` in der App oder `k` im Seriellen Monitor

Ablauf (die App zeigt dabei Live-Kurve, Spitzen und Wucht der Schläge, Rauschen, Abtastrate,
Messbereich, Lage des Sensors sowie alte und neue Werte):
1. **Ruhe:** Bag **unten hängen lassen** und etwa 3 Sekunden nicht berühren. Dabei werden Ruhelage,
   Rauschen und die Lage „Bag unten“ gemessen.
2. **3× leicht klopfen:** Die Auslöseschwelle wird 70 % der Spitze des schwächsten Klopfers.
3. **3× voll draufhauen, so hart wie im echten Spiel:** 999 Punkte = Wucht des härtesten Schlags
   + 50 % Reserve. Der härteste Kalibrierschlag ergibt damit etwa 720 Punkte, 999 bleibt fast
   unerreichbar (`CAL_RESERVE` im Sketch). Ein harter Schlag, dessen Wucht nicht mindestens 1,5× so
   groß ist wie die des stärksten leichten, zählt nicht.

**Bag oben / unten:** Die Firmware erkennt an der Richtung der Schwerkraft, ob der Bag unten hängt
oder oben eingerastet ist (Anzeige „BAG“ im Kalibrier-Bildschirm). Ein Schlag zählt nur, wenn der Bag
vorher unten und ruhig war. Runterlassen und Nachpendeln zählen deshalb nicht, auch nicht beim Kalibrieren.
Ist der Bag oben, steht im Spiel „BAG RUNTERLASSEN“ statt „HAU DRAUF“. Nach einem Treffer werden
weitere Schläge außerdem 3 Sekunden lang ignoriert (`min_hit_interval` in `config.toml`).

Meldet die App **„SPITZE AM ANSCHLAG“**, war die Spitze eines harten Schlags kurz am Messlimit.
Für die Wucht ist das kaum schlimm. Passiert es bei fast jedem Schlag, den Sensor näher an den
Drehpunkt setzen (halber Abstand ≈ halbe g-Werte) und neu kalibrieren.
Nach einer Neukalibrierung sind alte Highscores nicht mehr ganz vergleichbar.

Weitere Konstanten oben im Sketch: `SCORE_EXPONENT` (< 1 gibt schwachen Schlägen mehr Punkte),
`PEAK_WINDOW_MS` (wie lange nach dem Auslösen die Wucht gemessen wird), `DEADTIME_MS`
(Sperrzeit gegen Nachschwingen), `CAL_RESERVE`, `TOGGLE_COUNT` / `TOGGLE_WINDOW_MS`.

## Ted / MQTT (optional)

Der Boxautomat kann Schläge an Ted (Home Assistant, Mosquitto) melden und Befehle annehmen
(`boxautomat/mqtt_bridge.py`). Ohne Broker, ohne Netz oder mit `enabled = false` läuft alles wie bisher.

Einschalten in `config.toml`:

```toml
[mqtt]
enabled = true
host = "10.0.0.98"
username = "mqtt-module"
password = "…"            # nur hier, nie ins Repo (oder Umgebungsvariable BOXAUTOMAT_MQTT_PASSWORD)
```

Danach `./install.sh` noch einmal ausführen (installiert `paho-mqtt`) und den Automaten neu starten.

| Topic | Richtung | Inhalt |
| --- | --- | --- |
| `ted/boxautomat/status` | Automat → Ted | `online` / `offline` (retained, Last Will) |
| `ted/boxautomat/hit` | Automat → Ted | `{"punkte": 640, "rang": 2, "rekord": false, "wucht": 1234, "peak_mg": 8800, "zeit": "…", "id": "1765560000-1", "name_gesucht": true}` pro gewertetem Schlag |
| `ted/boxautomat/state` | Automat → Ted | `{"zustand": "idle", "bildschirm": true, "modus": "boxen", "muenzen": 100, …}` (retained); Zustand `idle`, `counting`, `result`, `scoreboard`; Modus `boxen` oder `slot` |
| `ted/boxautomat/slot` | Automat → Ted | `{"walzen": ["SIEBEN", "SIEBEN", "SIEBEN"], "einsatz": 5, "faktor": 100, "art": "jackpot", "gewinn": 500, "muenzen": 595, "jackpot": true, "aufgefuellt": false, "schlag": 912, "zeit": "…"}` pro Dreh im Slot-Modus (statt `hit`) |
| `ted/boxautomat/highscores` | Automat → Ted | `{"monat": "2026-12", "eintraege": [{"platz": 1, "punkte": 912, "name": "OLLI", "datum": "12.12.2026", "id": "…"}]}` (retained, nach jeder Änderung) |
| `ted/boxautomat/cmd` | Ted → Automat | `scoreboard_an`, `scoreboard_aus`, `scoreboard` (umschalten), `bildschirm_an`, `bildschirm_aus`, `kalibrieren`, `kalibrieren_abbrechen`, `highscores_reset` (auch `reset`), `highscores` (Liste neu senden), `{"aktion": "name", "name": "Olli", "id": "…"}`, `slot_an` (auch `slotmaschine`), `slot_aus` (auch `boxen`), `slot` (umschalten), `muenzen_auffuellen` |

Befehle gehen als Text oder als JSON (`{"aktion": "scoreboard_an"}`). `bildschirm_aus` zeigt ein schwarzes Bild; mit
`screen_off_command` / `screen_on_command` (z. B. `xset dpms force off`) schaltet zusätzlich der Monitor ab. Ein
Schlag weckt den Bildschirm von selbst wieder. Testschläge per Tastatur werden nicht gemeldet.

**Bestenliste mit Namen:** Kommt ein Schlag in die Top 10, steht in der Meldung `name_gesucht: true` und die `id`
des Eintrags. Ted fragt dann „Wer bist du?“ und schickt den Namen zurück (`{"aktion": "name", "name": "Olli"}`, ohne
`id` gilt er für den letzten Schlag). Der Name steht danach im Scoreboard und in `ted/boxautomat/highscores`.
Wann gefragt wird, stellt `ask_name` unter `[game]` ein: `"top10"` (Standard), `"rekord"` oder `"nie"`. Namen werden
in Großbuchstaben ohne Umlaute gespeichert (Ä → AE), höchstens 10 Zeichen, weil die Arcade-Schrift nur A–Z und 0–9 kann.

**Zurücksetzen:** `highscores_reset` leert die Bestenliste (beim Stream Deck: Boxautomat-Seite, lang drücken). Mit
`monthly_reset = true` (Standard) passiert das am Monatsersten von selbst, im Leerlauf und spätestens eine Minute
nach Mitternacht. Die alte Liste geht nie verloren, sie landet in `data/highscore_archiv/<monat>.json`.

**Slotmaschine („Lucky Punch“):** Mit `slot_an` wird der Boxautomat zum einarmigen Banditen, der Sandsack ist der
Hebel. Statt der Punkte zeigt der Bildschirm drei Walzen. Ein Schlag lässt sie losdrehen, dann rasten sie nacheinander
ein. Sind die ersten zwei gleich, dreht die dritte zur Spannung länger. Je fester der Schlag, desto höher der Einsatz
(Klaps 1 Münze bis Volltreffer `max_einsatz`, Standard 5). Die Münzen gehören dem ganzen Automaten, es gibt
`start_muenzen` (Standard 100) zu Beginn und nach jeder Pleite. Slot-Drehs zählen nicht für die Bestenliste.

| Gewinnlinie | Auszahlung (× Einsatz) |
| --- | --- |
| 7 7 7 (Jackpot, etwa 1 zu 1300) | 100 |
| BAR BAR BAR | 40 |
| Stern × 3 | 20 |
| Glocke × 3 | 12 |
| Zitrone × 3 | 6 |
| Kirsche × 3 | 5 |
| zwei Kirschen irgendwo | 2 |
| zwei gleiche nebeneinander | 1 (Einsatz zurück) |

Auf Dauer zahlt der Automat etwa 92 % zurück, bei etwa 40 % der Drehs gibt es etwas. Modus, Münzen und Walzenstellung
stehen in `data/slot.json` und überstehen einen Neustart. Einstellungen unter `[slot]` in `config.toml`.

Ausprobieren vom PC aus:

```bash
mosquitto_sub -h 10.0.0.98 -u mqtt-module -P '…' -t 'ted/boxautomat/#' -v
mosquitto_pub -h 10.0.0.98 -u mqtt-module -P '…' -t ted/boxautomat/cmd -m scoreboard_an
mosquitto_pub -h 10.0.0.98 -u mqtt-module -P '…' -t ted/boxautomat/cmd -m highscores_reset
mosquitto_pub -h 10.0.0.98 -u mqtt-module -P '…' -t ted/boxautomat/cmd -m '{"aktion": "name", "name": "Olli"}'
mosquitto_pub -h 10.0.0.98 -u mqtt-module -P '…' -t ted/boxautomat/cmd -m slot_an
```

## 6. Fehlersuche

| Problem | Lösung |
|---|---|
| „KEIN USB“ blinkt unten rechts | USB-Kabel prüfen, `ls /dev/ttyUSB* /dev/ttyACM*`, Gruppe `dialout`, brltty entfernen |
| „KEIN SENSOR“ / „SENSOR NICHT ERKANNT“ | Kabel zum H3LIS331 prüfen: VIN→3V3, GND→GND, SDA→D4, SCL→D5. Die Firmware sucht alle 2 s neu |
| `ERR H3LIS331 nicht gefunden: SDA=… SCL=…` im Log | Ab Firmware 4.1 misst der ESP32 die beiden Leitungen: `0` = Leitung ab oder Sensor ohne Strom, `1` = liegt an. Der Bildschirm zeigt die Ursache im Klartext. Bei langen Kabeln wählt die Firmware selbst einen langsameren I2C-Takt (`i2c_khz` in der Antwort auf `?`) |
| `ERR H3LIS331 nicht gefunden` im Log | SDA an D4, SCL an D5? Vertauscht? 3V3/GND? Bei anderem Board die GPIO-Nummern `I2C_SDA`/`I2C_SCL` im Sketch anpassen |
| Im Seriellen Monitor kommt nichts | „USB CDC On Boot: Enabled“ einstellen und neu hochladen |
| Schalter zeigt immer `S1` | der Pin ist dauerhaft mit GND verbunden: Schalterbeine prüfen (mittleres Bein an den Pin) |
| Fenster auf falschem Bildschirm | `display_index` in `config.toml` ändern |
| Video ruckelt | `fps = 30` setzen oder das Video auf Bildschirmauflösung herunterrechnen |
| Bildschirm geht nach Minuten aus | wird von `run_boxautomat.sh` über `xset` abgeschaltet; zusätzlich in den Ubuntu-Einstellungen „Bildschirm ausschalten: Nie“ wählen |

## Entwicklung

```bash
.venv/bin/pip install pytest
SDL_VIDEODRIVER=dummy .venv/bin/python -m pytest
```

Die Tests prüfen das Protokoll, den Zustandsautomaten, die Highscores und die USB-Verbindung
(mit einem simulierten Arduino). Außerdem starten sie die komplette App ohne Bildschirm.

### Serielles Protokoll

| Richtung | Zeile | Bedeutung |
|---|---|---|
| Arduino → PC | `READY <version>` | gestartet |
| | `CFG <trigger_mg> <max_wucht> <eeprom\|default> <range_g>` | aktive Einstellung (`max_wucht`: Wucht in g·ms für 999) |
| | `H <score> <peak_mg> <clip> <wucht>` | Schlag (`clip` 1 = Spitze am Anschlag, Wucht in g·ms) |
| | `CAL BEGIN/STATE/REST/HIT/REJECT/LIVE/INFO/DONE/ABORT …` | Kalibrierung (Details oben im Sketch) |
| | `S1` / `S0` | Scoreboard-Schalter an/aus (wird alle 2 s wiederholt) |
| | `ERR …` / `INFO …` | Meldungen (landen im Log) |
| | `<zahl>` | altes Format: nur Score, wird weiterhin verstanden |
| PC → Arduino | `?` `c` `k` `x` `r` `t` | siehe oben |

## Lizenzen

Schrift DSEG7 © keshikan, SIL Open Font License 1.1 (`assets/fonts/DSEG7-LICENSE.txt`).
Schrift „ArcadeClassic“ von Jakob Fischer (Freeware).
