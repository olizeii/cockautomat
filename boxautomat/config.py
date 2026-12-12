"""Konfiguration: Standardwerte + optionale config.toml im Projektordner."""
from __future__ import annotations

import logging
import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

log = logging.getLogger(__name__)

PROJECT_DIR = Path(__file__).resolve().parent.parent
ASSETS_DIR = PROJECT_DIR / "assets"


@dataclass
class DisplayConfig:
    display_index: int = 1          # 0 = Hauptbildschirm, 1 = Zweitbildschirm
    mode: str = "fullscreen"        # "fullscreen" | "borderless" | "windowed"
    width: int = 0                  # 0 = Auflösung des Bildschirms übernehmen
    height: int = 0
    fps: int = 60
    hide_mouse: bool = True
    video_fit: str = "contain"      # "contain" = ganzes Video sichtbar | "cover" = Bildschirm füllen
    crt_effect: bool = True         # Scanlines + abgedunkelte Ecken


@dataclass
class SerialConfig:
    port: str = "auto"              # "auto" oder z.B. "/dev/ttyUSB0"
    baudrate: int = 115200
    reconnect_interval: float = 2.0


@dataclass
class GameConfig:
    count_up_time: float = 1.2      # Sekunden, in denen der Score hochzählt
    result_hold_time: float = 5.0   # Sekunden, die das Ergebnis stehen bleibt
    result_background: str = "frozen"  # "frozen" (gedimmtes Standbild) | "black"
    min_score: int = 1              # kleinere Werte werden ignoriert
    min_hit_interval: float = 3.0   # Sekunden nach einem Schlag, in denen weitere ignoriert werden
    max_score: int = 999
    play_ready_overlay: bool = True # nach dem Ergebnis "Ready"-Overlay über dem Loop
    highscore_count: int = 10
    monthly_reset: bool = True      # Bestenliste am Monatsersten leeren (alte kommt ins Archiv)
    ask_name: str = "top10"         # Ted fragt nach dem Namen: "top10" | "rekord" | "nie"


@dataclass
class SlotConfig:
    start_modus: str = "boxen"      # Modus beim allerersten Start: "boxen" | "slot" (danach gespeichert)
    start_muenzen: int = 100        # so viele Münzen gibt es zu Beginn und nach jeder Pleite
    max_einsatz: int = 5            # Einsatz für einen Volltreffer (ein Klaps setzt 1 Münze)


@dataclass
class AssetConfig:
    idle_video: str = "videos/idle_loop.mp4"
    ready_overlay_video: str = "videos/ready_overlay.mp4"
    overlay_chroma_tolerance: int = 40
    font_digital: str = "fonts/dseg7-classic-latin-400-normal.ttf"
    font_arcade: str = "fonts/ARCADECLASSIC.TTF"

    def path(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else ASSETS_DIR / p


@dataclass
class MqttConfig:
    enabled: bool = False           # Brücke zu Ted / Home Assistant (boxautomat/mqtt_bridge.py)
    host: str = "10.0.0.98"
    port: int = 1883
    username: str = ""
    password: str = ""              # oder Umgebungsvariable BOXAUTOMAT_MQTT_PASSWORD
    topic_prefix: str = "ted/boxautomat"
    screen_off_command: str = ""    # optional, z.B. "xset dpms force off" (sonst nur schwarzes Bild)
    screen_on_command: str = ""     # optional, z.B. "xset dpms force on"


@dataclass
class Config:
    display: DisplayConfig = field(default_factory=DisplayConfig)
    serial: SerialConfig = field(default_factory=SerialConfig)
    game: GameConfig = field(default_factory=GameConfig)
    assets: AssetConfig = field(default_factory=AssetConfig)
    mqtt: MqttConfig = field(default_factory=MqttConfig)
    slot: SlotConfig = field(default_factory=SlotConfig)
    highscore_file: Path = PROJECT_DIR / "data" / "highscore.json"
    slot_file: Path | None = None   # leer = slot.json neben der Bestenliste
    log_file: Path = PROJECT_DIR / "logs" / "boxautomat.log"


def _apply(section, values: dict, name: str) -> None:
    known = {f.name: f for f in fields(section)}
    for key, value in values.items():
        if key not in known:
            log.warning("Unbekannte Einstellung [%s] %s – ignoriert", name, key)
            continue
        current = getattr(section, key)
        try:
            setattr(section, key, type(current)(value))
        except (TypeError, ValueError):
            log.warning("Ungültiger Wert für [%s] %s: %r", name, key, value)


def load_config(path: Path | None = None) -> Config:
    cfg = Config()
    path = path or PROJECT_DIR / "config.toml"
    if not path.exists():
        return cfg
    with open(path, "rb") as f:
        data = tomllib.load(f)
    for name in ("display", "serial", "game", "assets", "mqtt", "slot"):
        if name in data:
            _apply(getattr(cfg, name), data[name], name)
    cfg.mqtt.password = os.environ.get("BOXAUTOMAT_MQTT_PASSWORD", cfg.mqtt.password)
    for key in ("highscore_file", "slot_file"):
        if key in data:
            p = Path(data[key])
            setattr(cfg, key, p if p.is_absolute() else PROJECT_DIR / p)
    return cfg
