"""MQTT-Brücke ohne Broker: Befehle lesen, Nachrichten bauen, App mit Befehlen fahren."""
import json
import os
from datetime import datetime, timezone
from types import SimpleNamespace

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from boxautomat.app import run  # noqa: E402
from boxautomat.config import Config, MqttConfig, load_config  # noqa: E402
from boxautomat.mqtt_bridge import Befehl, MqttBridge, NullBridge, hit_payload, make_bridge, parse_command  # noqa: E402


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
    assert parse_command(b"scoreboard_an") == Befehl("scoreboard_an")
    assert parse_command("  Bildschirm aus\n") == Befehl("bildschirm_aus")
    assert parse_command(b'{"aktion": "scoreboard"}') == Befehl("scoreboard")
    assert parse_command(b"reset") == Befehl("highscores_reset")
    assert parse_command('{"aktion": "name", "name": "Jürgen", "id": "17-1"}') == Befehl("name", "Jürgen", "17-1")
    assert parse_command('{"aktion": "name"}') is None          # Name fehlt
    for unsinn in (b"", b"rm -rf", b"{kaputt", b'["scoreboard"]', b"\xff\xfe", b"name"):
        assert parse_command(unsinn) is None


def test_hit_payload():
    zeit = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)
    assert hit_payload(640, 2, False, 1234, 8800, zeit) == {
        "punkte": 640, "rang": 2, "rekord": False, "wucht": 1234, "peak_mg": 8800,
        "zeit": "2026-12-06T18:00:00+00:00", "id": None, "name_gesucht": False}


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
    assert bridge.poll() == [Befehl("scoreboard_an")] and bridge.poll() == []

    bridge.publish_highscores({"monat": "2026-12", "eintraege": [{"platz": 1, "punkte": 640, "name": "JÜRGEN"}]})
    topic, payload, retain = client.published[-1]
    assert topic == "ted/boxautomat/highscores" and retain and "JÜRGEN" in payload
    bridge._on_connect(client, None, None, SimpleNamespace(is_failure=False))   # nach Neuverbindung wieder da
    assert client.published[-1][0] == "ted/boxautomat/highscores"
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
        self.hits, self.states, self.listen = [], [], []

    def publish_hit(self, score, rank, is_record, wucht=None, peak_mg=None, entry_id=None, name_gesucht=False):
        self.hits.append((score, rank, is_record))
        self.name_gesucht = name_gesucht

    def publish_highscores(self, liste):
        self.listen.append(liste)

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
    assert parse_command("kalibrieren") == Befehl("kalibrieren")
    assert parse_command('{"aktion": "Kalibrieren abbrechen"}') == Befehl("kalibrieren_abbrechen")


def test_app_name_und_reset(tmp_path):
    """Schlag → Ted fragt nach dem Namen → Name kommt → Reset leert die Liste, die alte landet im Archiv."""
    cfg = Config()
    cfg.display.mode = "windowed"
    cfg.display.width, cfg.display.height = 640, 480
    cfg.display.fps = 1000
    cfg.mqtt.enabled = True                 # damit "TED FRAGT WER DU BIST" gezeichnet wird
    cfg.game.count_up_time = 0.05
    cfg.game.result_hold_time = 0.05
    cfg.game.min_hit_interval = 0.0
    cfg.highscore_file = tmp_path / "hs.json"
    rec = Recorder()
    run(cfg, use_serial=False, max_frames=300, bridge=rec, sim_hits=[(5, 640)],
        sim_commands=[(60, Befehl("name", "Jürgen")), (150, "highscores"), (200, "reset")])
    assert rec.hits == [(640, 1, True)] and rec.name_gesucht is True
    mit_name = [liste for liste in rec.listen if liste["eintraege"]]
    assert mit_name[-1]["eintraege"][0]["name"] == "JUERGEN"
    assert rec.listen[-1]["eintraege"] == []
    archiv = list((tmp_path / "highscore_archiv").glob("*.json"))
    assert len(archiv) == 1 and "JUERGEN" in archiv[0].read_text(encoding="utf-8")
