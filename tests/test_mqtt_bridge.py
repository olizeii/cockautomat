"""MQTT-Brücke ohne Broker: Befehle lesen, Nachrichten bauen, App mit Befehlen fahren."""
import json
import os
from datetime import datetime, timezone
from types import SimpleNamespace

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from boxautomat.app import run  # noqa: E402
from boxautomat.config import Config, MqttConfig, load_config  # noqa: E402
from boxautomat.mqtt_bridge import MqttBridge, NullBridge, hit_payload, make_bridge, parse_command  # noqa: E402


class FakeClient:
    def __init__(self, fail=False):
        self.published, self.subscribed, self.will, self.login = [], [], None, None
        self.fail = fail

    def username_pw_set(self, user, password):
        self.login = (user, password)

    def will_set(self, topic, payload, qos=0, retain=False):
        self.will = (topic, payload, retain)

    def reconnect_delay_set(self, **kw):
        pass

    def connect_async(self, host, port, keepalive=60):
        if self.fail:
            raise OSError("kein Netz")
        self.server = (host, port)

    def loop_start(self):
        pass

    def loop_stop(self):
        pass

    def disconnect(self):
        pass

    def subscribe(self, topic, qos=0):
        self.subscribed.append(topic)

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload, retain))


def test_parse_command():
    assert parse_command(b"scoreboard_an") == "scoreboard_an"
    assert parse_command("  Bildschirm aus\n") == "bildschirm_aus"
    assert parse_command(b'{"aktion": "scoreboard"}') == "scoreboard"
    for unsinn in (b"", b"rm -rf", b"{kaputt", b'["scoreboard"]', b"\xff\xfe"):
        assert parse_command(unsinn) is None


def test_hit_payload():
    zeit = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)
    assert hit_payload(640, 2, False, 1234, 8800, zeit) == {
        "punkte": 640, "rang": 2, "rekord": False, "wucht": 1234, "peak_mg": 8800,
        "zeit": "2026-12-06T18:00:00+00:00"}


def test_bridge_meldet_und_empfaengt():
    client = FakeClient()
    bridge = MqttBridge(MqttConfig(enabled=True, username="mqtt-module", password="pw"), client)
    bridge.start()
    assert client.login == ("mqtt-module", "pw")
    assert client.will == ("ted/boxautomat/status", "offline", True)
    bridge.publish_state("idle", True)
    bridge._on_connect(client, None, None, SimpleNamespace(is_failure=False))
    assert client.subscribed == ["ted/boxautomat/cmd"]
    assert ("ted/boxautomat/status", "online", True) in client.published
    # Stand wird nach dem Verbinden erneut gemeldet, gleicher Stand danach nicht doppelt
    states = [p for p in client.published if p[0] == "ted/boxautomat/state"]
    assert len(states) == 2 and json.loads(states[0][1]) == {"zustand": "idle", "bildschirm": True}
    bridge.publish_state("idle", True)
    assert len([p for p in client.published if p[0] == "ted/boxautomat/state"]) == 2

    bridge.publish_hit(640, 2, False, 1234, 8800)
    topic, payload, retain = client.published[-1]
    assert topic == "ted/boxautomat/hit" and not retain and json.loads(payload)["punkte"] == 640

    bridge._on_message(client, None, SimpleNamespace(payload=b"scoreboard_an"))
    bridge._on_message(client, None, SimpleNamespace(payload=b"quatsch"))
    assert bridge.poll() == ["scoreboard_an"] and bridge.poll() == []
    bridge.stop()
    assert client.published[-1] == ("ted/boxautomat/status", "offline", True)


def test_ohne_broker_laeuft_alles_weiter():
    bridge = MqttBridge(MqttConfig(enabled=True), FakeClient(fail=True))
    bridge.start()                      # Verbindungsfehler darf nicht durchschlagen
    bridge.publish_hit(100, None, False)
    bridge.publish_state("idle", True)
    assert bridge.poll() == []
    bridge.stop()
    assert isinstance(make_bridge(MqttConfig(enabled=False)), NullBridge)


def test_config_mqtt(tmp_path, monkeypatch):
    pfad = tmp_path / "config.toml"
    pfad.write_text('[mqtt]\nenabled = true\nhost = "broker"\ntopic_prefix = "test/box"\n', encoding="utf-8")
    monkeypatch.setenv("BOXAUTOMAT_MQTT_PASSWORD", "geheim")
    cfg = load_config(pfad)
    assert (cfg.mqtt.enabled, cfg.mqtt.host, cfg.mqtt.topic_prefix, cfg.mqtt.password) == (True, "broker", "test/box", "geheim")
    assert Config().mqtt.enabled is False


class Recorder(NullBridge):
    def __init__(self):
        self.hits, self.states = [], []

    def publish_hit(self, score, rank, is_record, wucht=None, peak_mg=None):
        self.hits.append((score, rank, is_record))

    def publish_state(self, state, screen_on, **mehr):
        self.mehr = mehr
        if not self.states or self.states[-1] != (state, screen_on):
            self.states.append((state, screen_on))


def test_app_mit_befehlen(tmp_path):
    cfg = Config()
    cfg.display.mode = "windowed"
    cfg.display.width, cfg.display.height = 640, 480
    cfg.display.fps = 1000
    cfg.game.count_up_time = 0.05
    cfg.game.result_hold_time = 0.05
    cfg.game.min_hit_interval = 0.0
    cfg.highscore_file = tmp_path / "hs.json"
    rec = Recorder()
    run(cfg, use_serial=False, max_frames=400, bridge=rec, sim_hits=[(5, 640), (260, 300)],
        sim_commands=[(150, "scoreboard_an"), (170, "scoreboard_aus"), (200, "bildschirm_aus"),
                      (330, "bildschirm_aus"), (360, "bildschirm_an")])
    assert rec.hits == [(640, 1, True), (300, 2, False)]
    assert ("scoreboard", True) in rec.states
    assert ("idle", False) in rec.states            # Bildschirm aus
    assert ("counting", True) in rec.states[rec.states.index(("idle", False)):]   # Schlag weckt ihn
    assert rec.states[-1][1] is True


def test_stand_mit_sensor_und_kalibrierbefehl():
    client = FakeClient()
    bridge = MqttBridge(MqttConfig(enabled=True), client)
    bridge.start()
    bridge.publish_state("idle", True, sensor="fehlt", hinweis="SCL AN D5 KOMMT NICHT AM SENSOR AN", bag="unten",
                         kalibrierung=False)
    bridge.publish_state("idle", True, sensor="ok", hinweis="", bag="unten", kalibrierung=False)
    stand = [json.loads(p[1]) for p in client.published if p[0] == "ted/boxautomat/state"]
    assert [s["sensor"] for s in stand] == ["fehlt", "ok"] and stand[0]["hinweis"].startswith("SCL")
    assert parse_command("kalibrieren") == "kalibrieren"
    assert parse_command('{"aktion": "Kalibrieren abbrechen"}') == "kalibrieren_abbrechen"
