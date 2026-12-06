"""Startet die komplette App ohne Bildschirm (SDL dummy) und simuliert Schläge."""
import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from boxautomat.app import run  # noqa: E402
from boxautomat.config import Config  # noqa: E402


def test_app_runs_headless(tmp_path):
    cfg = Config()
    cfg.display.mode = "windowed"
    cfg.display.width, cfg.display.height = 640, 480
    cfg.display.fps = 1000
    cfg.game.count_up_time = 0.05
    cfg.game.result_hold_time = 0.05
    cfg.highscore_file = tmp_path / "hs.json"
    run(cfg, use_serial=False, max_frames=300, sim_hits=[(5, 640), (150, 120)])
    assert (tmp_path / "hs.json").exists()


def test_app_runs_calibration_demo_headless(tmp_path):
    cfg = Config()
    cfg.display.mode = "windowed"
    cfg.display.width, cfg.display.height = 640, 480
    cfg.display.fps = 1000
    cfg.highscore_file = tmp_path / "hs.json"
    run(cfg, use_serial=False, max_frames=200, sim_calibration=True)


def test_app_zeigt_sensorstatus_headless(tmp_path, caplog):
    """Sensor fehlt, dann wieder da: beide Anzeigen werden gezeichnet, das Log meldet nur den Wechsel."""
    import logging

    from boxautomat.protocol import Connection, DeviceMessage
    cfg = Config()
    cfg.display.mode = "windowed"
    cfg.display.width, cfg.display.height = 640, 480
    cfg.display.fps = 1000
    cfg.highscore_file = tmp_path / "hs.json"
    fehlt = DeviceMessage("ERR", "H3LIS331 nicht gefunden")
    ereignisse = [(1, Connection(True, "/dev/ttyACM0")), (5, fehlt), (20, fehlt), (40, fehlt),
                  (80, DeviceMessage("INFO", "H3LIS331 an Adresse 0x18"))]
    with caplog.at_level(logging.INFO, logger="boxautomat"):
        run(cfg, use_serial=False, max_frames=150, sim_events=ereignisse)
    texte = [r.getMessage() for r in caplog.records]
    assert texte.count("Sensor NICHT erkannt") == 1
    assert texte.count("Arduino: H3LIS331 nicht gefunden") == 1
    assert texte.count("Sensor erkannt") == 1
