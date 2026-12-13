"""Slotmaschine: Auszahlung, Einsatz, Münzen, Walzen-Animation und Umschalten über Ted."""
import itertools
import json
import os
import random

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from boxautomat.app import run  # noqa: E402
from boxautomat.config import Config, GameConfig  # noqa: E402
from boxautomat.game import Game, State  # noqa: E402
from boxautomat.highscores import Highscores  # noqa: E402
from boxautomat.mqtt_bridge import Befehl, MqttBridge, parse_command  # noqa: E402
from boxautomat.config import MqttConfig  # noqa: E402
from boxautomat.slot import (GEWICHTE, STOPS, WALZEN, Slot, auszahlung, einsatz_aus_schlag,  # noqa: E402
                             walzen_position)

from test_mqtt_bridge import FakeClient, Recorder  # noqa: E402


def test_auszahlung():
    assert auszahlung(("SIEBEN", "SIEBEN", "SIEBEN")) == (100, "JACKPOT")
    assert auszahlung(("BAR", "BAR", "BAR")) == (40, "DREI GLEICHE")
    assert auszahlung(("KIRSCHE", "BAR", "KIRSCHE")) == (2, "ZWEI KIRSCHEN")
    assert auszahlung(("STERN", "GLOCKE", "GLOCKE")) == (1, "EINSATZ ZURUECK")
    assert auszahlung(("GLOCKE", "STERN", "GLOCKE")) == (0, "")


def test_walzen_und_rueckfluss():
    for band in WALZEN:
        assert {s: band.count(s) for s in GEWICHTE} == GEWICHTE
    assert WALZEN[0] != WALZEN[1]
    # Rückfluss über alle Kombinationen: der Automat gewinnt auf Dauer knapp
    n = [len(w) for w in WALZEN]
    rtp = sum(auszahlung((WALZEN[0][a], WALZEN[1][b], WALZEN[2][c]))[0]
              for a, b, c in itertools.product(*map(range, n))) / (n[0] * n[1] * n[2])
    assert 0.85 < rtp < 1.0


def test_einsatz_aus_schlag():
    assert einsatz_aus_schlag(1, 999, 5) == 1
    assert einsatz_aus_schlag(500, 999, 5) == 3
    assert einsatz_aus_schlag(999, 999, 5) == 5
    assert einsatz_aus_schlag(5000, 999, 5) == 5


def test_muenzen_pleite_und_speichern(tmp_path):
    path = tmp_path / "slot.json"
    slot = Slot(path, start_muenzen=3, max_einsatz=5, rng=random.Random(4))
    assert slot.modus == "boxen" and not slot.aktiv
    assert slot.set_modus("slot") and not slot.set_modus("slot")
    d = slot.drehen(999, 999)
    assert d.einsatz == 3                       # nicht mehr setzen, als da ist
    assert d.muenzen == 3 - 3 + d.gewinn == slot.muenzen
    assert d.symbole == tuple(w[i] for w, i in zip(WALZEN, d.stops))
    slot.muenzen = 0
    d2 = slot.drehen(10, 999)
    assert d2.aufgefuellt and d2.einsatz == 1 and d2.starts == d.stops
    again = Slot(path, start_muenzen=50)
    assert again.modus == "slot" and again.muenzen == slot.muenzen and again.drehs == 2
    assert again.positionen == list(d2.stops)
    path.write_text("kaputt", encoding="utf-8")
    assert Slot(path, start_muenzen=50).muenzen == 50


def test_spannung_wenn_zwei_gleich(tmp_path):
    for seed in range(200):
        d = Slot(tmp_path / f"{seed}.json", rng=random.Random(seed)).drehen(500, 999)
        if d.symbole[0] == d.symbole[1]:
            assert d.stop_zeiten[2] > STOPS[2]
        else:
            assert d.stop_zeiten == STOPS


def test_walzen_bleiben_auf_dem_ergebnis_stehen(tmp_path):
    d = Slot(tmp_path / "s.json", rng=random.Random(7)).drehen(700, 999)
    for i in range(3):
        start, stopped = walzen_position(d, i, 0.0)
        assert start == d.starts[i] and not stopped
        mitte, _ = walzen_position(d, i, d.stop_zeiten[i] / 2)
        ende, stopped = walzen_position(d, i, d.dauer + 1)
        assert stopped and start < mitte < ende
        assert round(ende) % len(WALZEN[i]) == d.stops[i]
        # nach dem Einrasten bewegt sich nichts mehr
        assert walzen_position(d, i, d.dauer + 5)[0] == ende


def test_game_im_slot_modus(tmp_path):
    hs = Highscores(tmp_path / "hs.json", 10)
    slot = Slot(tmp_path / "slot.json", rng=random.Random(1))
    g = Game(GameConfig(count_up_time=1.0, result_hold_time=5.0, min_hit_interval=0.0), hs, slot)
    g.on_hit(500, 0.0)                          # Boxen: kommt in die Bestenliste
    assert g.dreh is None and g.rank == 1
    g.update(1.0)                               # Ergebnis steht, nächster Schlag geht
    slot.set_modus("slot")
    assert g.on_hit(800, 10.0)
    assert g.dreh is not None and g.rank is None and g.entry_id is None
    assert len(hs.entries) == 1                 # Slot-Drehs zählen nicht
    g.update(10.0 + g.dreh.dauer - 0.01)
    assert g.state == State.COUNTING            # dreht noch
    g.update(10.0 + g.dreh.dauer)
    assert g.state == State.RESULT


def test_befehle_und_meldung():
    assert parse_command("slot_an") == Befehl("slot_an")
    assert parse_command("Slotmaschine") == Befehl("slot_an")
    assert parse_command('{"aktion": "boxen"}') == Befehl("slot_aus")
    assert parse_command("modus") == Befehl("slot")
    assert parse_command("muenzen auffuellen") == Befehl("muenzen_auffuellen")
    client = FakeClient()
    bridge = MqttBridge(MqttConfig(enabled=True), client)
    bridge.start()
    bridge.publish_slot({"walzen": ["BAR", "BAR", "BAR"], "gewinn": 40})
    topic, payload, retain = client.published[-1]
    assert topic == "ted/boxautomat/slot" and not retain
    assert json.loads(payload)["gewinn"] == 40 and "zeit" in json.loads(payload)


class SlotRecorder(Recorder):
    def __init__(self):
        super().__init__()
        self.slots = []

    def publish_slot(self, dreh):
        self.slots.append(dreh)


def test_app_slot_umschalten(tmp_path):
    cfg = Config()
    cfg.display.mode = "windowed"
    cfg.display.width, cfg.display.height = 640, 480
    cfg.display.fps = 1000
    cfg.game.min_hit_interval = 0.0
    cfg.highscore_file = tmp_path / "hs.json"
    rec = SlotRecorder()
    run(cfg, use_serial=False, max_frames=120, bridge=rec, sim_hits=[(10, 900)],
        sim_commands=[(2, "slot_an"), (5, "muenzen_auffuellen"), (100, "boxen")])
    assert rec.hits == [] and len(rec.slots) == 1
    dreh = rec.slots[0]
    assert dreh["einsatz"] == 5 and dreh["muenzen"] == 100 - 5 + dreh["gewinn"]
    assert rec.mehr["modus"] == "boxen" and rec.mehr["muenzen"] == dreh["muenzen"]
    assert json.loads((tmp_path / "slot.json").read_text(encoding="utf-8"))["modus"] == "boxen"
    assert not (tmp_path / "hs.json").exists() or '"eintraege": []' in (tmp_path / "hs.json").read_text()


def test_slot_ui_eigenstaendig_und_fallback(tmp_path):
    """SlotUI zeichnet Idle, Drehen und Gewinn vollständig selbst – auch ohne Grafikdateien."""
    import pygame
    from boxautomat.slot_ui import SlotUI

    pygame.display.init()
    pygame.font.init()
    try:
        screen = pygame.display.set_mode((640, 480))
        hs = Highscores(tmp_path / "hs.json", 10)
        slot = Slot(tmp_path / "slot.json", start_modus="slot", rng=random.Random(3))
        game = Game(GameConfig(min_hit_interval=0.0), hs, slot)

        # Mit echten Assets & mit fehlendem Asset-Ordner (Rückfall-Grafik) testen
        for assets_dir in (None, tmp_path / "nicht_da"):
            ui = SlotUI((640, 480), assets_dir)
            screen.fill((0, 255, 0))
            ui.draw(screen, slot, game, 1.0)
            # Hintergrund wird komplett überzeichnet (kein Grün/Boxautomat-Hintergrund mehr sichtbar)
            assert screen.get_at((10, 10))[:3] != (0, 255, 0)
            assert game.on_hit(900, 2.0)
            ui.draw(screen, slot, game, 2.5)
            game.update(2.0 + game.dreh.dauer + 0.1)
            assert game.state == State.RESULT
            ui.draw(screen, slot, game, 2.0 + game.dreh.dauer + 0.5)
            game.update(2.0 + game.dreh.dauer + 10.0)
            assert game.state == State.IDLE
    finally:
        pygame.quit()
