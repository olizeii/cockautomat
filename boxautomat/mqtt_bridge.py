"""MQTT-Brücke zu Ted (Home Assistant / Ted-Core).

Meldet gewertete Schläge und nimmt Befehle an. Alles läuft im Hintergrund-Thread von paho-mqtt;
die App fragt Befehle pro Frame mit poll() ab. Fällt der Broker aus, fehlt paho-mqtt oder ist die
Brücke abgeschaltet, läuft der Boxautomat ganz normal weiter.

Topics (Präfix einstellbar, Standard "ted/boxautomat"):
    <präfix>/status   "online" / "offline" (retained, Last Will)
    <präfix>/hit      {"punkte": 640, "rang": 2, "rekord": false, "wucht": 1234, "peak_mg": 8800, "zeit": "...",
                       "id": "1765560000-1", "name_gesucht": true}
    <präfix>/state    {"zustand": "idle", "bildschirm": true} (retained)
    <präfix>/highscores {"monat": "2026-12", "eintraege": [{"platz": 1, "punkte": 640, "name": "OLLI", ...}]}
                      (retained, nach jeder Änderung)
    <präfix>/cmd      scoreboard_an | scoreboard_aus | scoreboard | bildschirm_an | bildschirm_aus |
                      kalibrieren | kalibrieren_abbrechen | highscores_reset | highscores
                      (als Text oder als JSON {"aktion": "..."}),
                      Name eintragen: {"aktion": "name", "name": "Olli", "id": "..."} (ohne id: letzter Schlag)
"""
from __future__ import annotations

import json
import logging
import queue
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .config import MqttConfig

log = logging.getLogger(__name__)

COMMANDS = ("scoreboard_an", "scoreboard_aus", "scoreboard", "bildschirm_an", "bildschirm_aus",
            "kalibrieren", "kalibrieren_abbrechen", "highscores_reset", "highscores", "name",
            "slot_an", "slot_aus", "slot", "muenzen_auffuellen")
ALIASES = {"reset": "highscores_reset", "bestenliste_leeren": "highscores_reset",
           "highscore_reset": "highscores_reset",
           "slotmaschine": "slot_an", "modus_slot": "slot_an", "boxen": "slot_aus",
           "modus_boxen": "slot_aus", "modus": "slot", "auffuellen": "muenzen_auffuellen"}


@dataclass(frozen=True)
class Befehl:
    """Ein Befehl von Ted. Nur "name" nutzt name und id."""
    aktion: str
    name: str = ""
    id: str = ""


def parse_command(payload: bytes | str) -> Befehl | None:
    """Liest einen Befehl aus Text oder JSON. Unbekanntes ergibt None."""
    if isinstance(payload, bytes):
        try:
            payload = payload.decode("utf-8")
        except UnicodeDecodeError:
            return None
    text = payload.strip()
    data: dict = {}
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        text = str(data.get("aktion", ""))
    text = text.strip().lower().replace(" ", "_").replace("-", "_")
    text = ALIASES.get(text, text)
    if text not in COMMANDS:
        return None
    if text == "name":
        name = str(data.get("name") or "").strip()
        if not name:
            return None
        return Befehl("name", name=name[:40], id=str(data.get("id") or ""))
    return Befehl(text)


def hit_payload(score: int, rank: int | None, is_record: bool, wucht: int | None = None,
                peak_mg: int | None = None, now: datetime | None = None,
                entry_id: str | None = None, name_gesucht: bool = False) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    return {"punkte": int(score), "rang": rank, "rekord": bool(is_record), "wucht": wucht,
            "peak_mg": peak_mg, "zeit": now.isoformat(timespec="seconds"),
            "id": entry_id, "name_gesucht": bool(name_gesucht)}


class NullBridge:
    """Ersatz, wenn MQTT aus ist: macht nichts."""

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def poll(self) -> list[Befehl]:
        return []

    def publish_hit(self, score: int, rank: int | None, is_record: bool,
                    wucht: int | None = None, peak_mg: int | None = None,
                    entry_id: str | None = None, name_gesucht: bool = False) -> None:
        pass

    def publish_state(self, state: str, screen_on: bool, **mehr: Any) -> None:
        pass

    def publish_highscores(self, liste: dict[str, Any]) -> None:
        pass

    def publish_slot(self, dreh: dict[str, Any]) -> None:
        pass


class MqttBridge(NullBridge):
    def __init__(self, cfg: MqttConfig, client: Any = None):
        self.cfg = cfg
        self.prefix = cfg.topic_prefix.strip("/")
        self._client = client          # in Tests ein Fake, sonst legt start() einen paho-Client an
        self._commands: queue.Queue[Befehl] = queue.Queue()
        self._last_state: dict[str, Any] | None = None
        self._last_highscores: str | None = None

    def topic(self, name: str) -> str:
        return f"{self.prefix}/{name}"

    # -- Lebenszyklus ----------------------------------------------------------
    def start(self) -> None:
        try:
            if self._client is None:
                import paho.mqtt.client as mqtt
                self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                           client_id=f"boxautomat-{socket.gethostname()}")
            c = self._client
            if self.cfg.username:
                c.username_pw_set(self.cfg.username, self.cfg.password or None)
            c.will_set(self.topic("status"), "offline", qos=1, retain=True)
            c.on_connect = self._on_connect
            c.on_disconnect = self._on_disconnect
            c.on_message = self._on_message
            c.reconnect_delay_set(min_delay=2, max_delay=60)
            c.connect_async(self.cfg.host, self.cfg.port, keepalive=30)
            c.loop_start()
            log.info("MQTT: verbinde mit %s:%d (%s)", self.cfg.host, self.cfg.port, self.prefix)
        except Exception as e:          # MQTT darf den Automaten nie aufhalten
            log.warning("MQTT nicht verfügbar: %s", e)
            self._client = None

    def stop(self) -> None:
        c, self._client = self._client, None
        if c is None:
            return
        try:
            c.publish(self.topic("status"), "offline", qos=1, retain=True)
            c.disconnect()
            c.loop_stop()
        except Exception as e:
            log.debug("MQTT beim Beenden: %s", e)

    # -- Callbacks (laufen im paho-Thread) ---------------------------------------
    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        if getattr(reason_code, "is_failure", False):
            log.warning("MQTT: Anmeldung abgelehnt (%s)", reason_code)
            return
        log.info("MQTT verbunden")
        client.subscribe(self.topic("cmd"), qos=1)
        client.publish(self.topic("status"), "online", qos=1, retain=True)
        if self._last_state is not None:        # nach Neuverbindung den Stand wieder melden
            self._send_state(self._last_state)
        if self._last_highscores is not None:
            self._publish("highscores", self._last_highscores, retain=True)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None) -> None:
        log.info("MQTT getrennt (%s) – verbinde neu", reason_code)

    def _on_message(self, client, userdata, msg) -> None:
        command = parse_command(msg.payload)
        if command is None:
            log.warning("MQTT: unbekannter Befehl %r", msg.payload[:80])
        else:
            self._commands.put(command)

    # -- von der App benutzt -----------------------------------------------------
    def poll(self) -> list[Befehl]:
        commands = []
        while True:
            try:
                commands.append(self._commands.get_nowait())
            except queue.Empty:
                return commands

    def publish_hit(self, score: int, rank: int | None, is_record: bool,
                    wucht: int | None = None, peak_mg: int | None = None,
                    entry_id: str | None = None, name_gesucht: bool = False) -> None:
        self._publish("hit", json.dumps(hit_payload(score, rank, is_record, wucht, peak_mg,
                                                    entry_id=entry_id, name_gesucht=name_gesucht)))

    def publish_highscores(self, liste: dict[str, Any]) -> None:
        """Bestenliste mit Namen für Ted (retained, wird nach Neuverbindung wiederholt)."""
        self._last_highscores = json.dumps(liste, ensure_ascii=False)
        self._publish("highscores", self._last_highscores, retain=True)

    def publish_slot(self, dreh: dict[str, Any]) -> None:
        """Ergebnis eines Slot-Drehs (wie hit, nur im Slot-Modus)."""
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._publish("slot", json.dumps({**dreh, "zeit": now}, ensure_ascii=False))

    def publish_state(self, state: str, screen_on: bool, **mehr: Any) -> None:
        """Meldet den Stand, wenn er sich geändert hat. mehr: z. B. sensor="ok", bag="unten"."""
        stand = {"zustand": state, "bildschirm": screen_on, **mehr}
        if stand == self._last_state:
            return
        self._last_state = stand
        self._send_state(stand)

    def _send_state(self, stand: dict[str, Any]) -> None:
        self._publish("state", json.dumps(stand), retain=True)

    def _publish(self, name: str, payload: str, retain: bool = False) -> None:
        if self._client is None:
            return
        try:
            self._client.publish(self.topic(name), payload, qos=0, retain=retain)
        except Exception as e:
            log.debug("MQTT publish fehlgeschlagen: %s", e)


def make_bridge(cfg: MqttConfig) -> NullBridge:
    if not cfg.enabled:
        return NullBridge()
    try:
        import paho.mqtt.client  # noqa: F401
    except ImportError:
        log.warning("MQTT ist eingeschaltet, aber paho-mqtt fehlt (./install.sh erneut ausführen)")
        return NullBridge()
    return MqttBridge(cfg)
