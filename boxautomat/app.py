"""Hauptprogramm: Fenster öffnen, Events verarbeiten, Szenen zeichnen."""
from __future__ import annotations

import argparse
import logging
import os
import random
import shlex
import subprocess
import sys
import time
from datetime import date
from logging.handlers import RotatingFileHandler

from .calibration import Calibration, demo_events
from .config import Config, load_config
from .game import Game, State
from .highscores import Highscores
from .mqtt_bridge import Befehl, parse_command
from .slot import Slot
from .protocol import (CalAbort, CalBegin, CalDone, CalHit, CalReject, CalRest, Connection,
                       DeviceMessage, DeviceReady, Hit, SensorConfig, SwitchState, sensor_hint, sensor_status)

log = logging.getLogger("boxautomat")

WINDOW_TITLE = "Boxautomat Retro Display"


def setup_logging(cfg: Config, debug: bool) -> None:
    cfg.log_file.parent.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(cfg.log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    ]
    # Nur auf die Konsole schreiben, wenn es eine gibt (Start per .desktop hat keine!)
    if sys.stderr is not None and sys.stderr.isatty():
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        handlers=handlers,
    )

    def excepthook(exc_type, exc, tb):
        log.critical("Unbehandelter Fehler", exc_info=(exc_type, exc, tb))
    sys.excepthook = excepthook


def open_window(cfg: Config):
    import pygame

    d = cfg.display
    pygame.display.init()
    num = pygame.display.get_num_displays()
    idx = d.display_index if 0 <= d.display_index < num else 0
    if idx != d.display_index:
        log.warning("Bildschirm %d nicht gefunden (%d vorhanden) – nutze %d",
                    d.display_index, num, idx)
    desktop = pygame.display.get_desktop_sizes()
    w = d.width or desktop[idx][0]
    h = d.height or desktop[idx][1]

    if d.mode == "fullscreen":
        flags = pygame.FULLSCREEN
    elif d.mode == "borderless":
        flags = pygame.NOFRAME
        # Fenster auf den gewünschten Bildschirm schieben (Bildschirme nebeneinander)
        x = sum(s[0] for s in desktop[:idx])
        os.environ["SDL_VIDEO_WINDOW_POS"] = f"{x},0"
        pygame.display.quit()
        pygame.display.init()
    else:
        flags = 0
        w, h = d.width or 1280, d.height or 720

    screen = pygame.display.set_mode((w, h), flags, display=idx)
    pygame.display.set_caption(WINDOW_TITLE)
    if d.hide_mouse and d.mode != "windowed":
        pygame.mouse.set_visible(False)
    log.info("Fenster %dx%d auf Bildschirm %d (%s)", *screen.get_size(), idx, d.mode)
    return screen


def run_screen_command(command: str) -> None:
    """Startet den optionalen Befehl zum Ein-/Ausschalten des Monitors, ohne darauf zu warten."""
    if not command:
        return
    try:
        subprocess.Popen(shlex.split(command), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError) as e:
        log.warning("Bildschirm-Befehl %r fehlgeschlagen: %s", command, e)


def wants_name(cfg: Config, game: Game) -> bool:
    """Soll Ted nach dem Namen fragen? Nur für einen frischen Eintrag in der Bestenliste."""
    mode = cfg.game.ask_name
    if not game.entry_id or mode == "nie":
        return False
    return game.is_record if mode == "rekord" else game.rank is not None


def run(cfg: Config, use_serial: bool = True, max_frames: int | None = None,
        sim_hits: list[tuple[int, int]] | None = None, sim_calibration: bool = False,
        sim_events: list | None = None, bridge=None,
        sim_commands: list[tuple[int, str]] | None = None) -> None:
    """Startet die App. max_frames/sim_*/bridge sind für automatische Tests."""
    import pygame

    from .mqtt_bridge import make_bridge

    from .serial_link import NullLink, SerialLink
    from .slot_ui import SlotUI
    from .ui import BG, Renderer
    from .video import OverlayPlayer, VideoPlayer

    pygame.font.init()      # kein pygame.init(): Audio wird nicht gebraucht
    screen = open_window(cfg)
    size = screen.get_size()
    clock = pygame.time.Clock()

    highscores = Highscores(cfg.highscore_file, cfg.game.highscore_count)
    if cfg.game.monthly_reset and highscores.new_month():
        highscores.reset()
    slot = Slot(cfg.slot_file or cfg.highscore_file.with_name("slot.json"),
                cfg.slot.start_muenzen, cfg.slot.max_einsatz, cfg.slot.start_modus)
    game = Game(cfg.game, highscores, slot)
    name_asked: str | None = None       # Eintrag, für den Ted gerade nach dem Namen fragt
    next_month_check = time.monotonic() + 60
    a = cfg.assets
    fit = cfg.display.video_fit
    video = VideoPlayer(a.path(a.idle_video), size, fit)
    overlay = OverlayPlayer(a.path(a.ready_overlay_video), size, a.overlay_chroma_tolerance, fit)
    renderer = Renderer(size, a.path(a.font_digital), a.path(a.font_arcade), cfg.game.max_score,
                        crt=cfg.display.crt_effect)
    slot_ui = SlotUI(size, a.path("slot"))
    if slot.aktiv:
        video.paused = True

    link = (SerialLink(cfg.serial.port, cfg.serial.baudrate, cfg.serial.reconnect_interval)
            if use_serial else NullLink())
    link.start()
    bridge = bridge or make_bridge(cfg.mqtt)
    bridge.start()
    bridge.publish_highscores(highscores.as_dict())

    def on_accepted(wucht=None, peak_mg=None) -> None:
        nonlocal name_asked
        if game.dreh is not None:
            name_asked = None
            bridge.publish_slot(game.dreh.as_dict())
            log.info("Slot: %s, Einsatz %d, Gewinn %d, Münzen %d", " ".join(game.dreh.symbole),
                     game.dreh.einsatz, game.dreh.gewinn, game.dreh.muenzen)
            return
        ask = wants_name(cfg, game)
        name_asked = game.entry_id if ask else None
        bridge.publish_hit(game.score, game.rank, game.is_record, wucht, peak_mg,
                           entry_id=game.entry_id, name_gesucht=ask)
        if game.rank is not None:
            bridge.publish_highscores(highscores.as_dict())

    def reset_highscores() -> None:
        nonlocal name_asked
        highscores.reset()
        game.entry_id, game.rank, name_asked = None, None, None
        bridge.publish_highscores(highscores.as_dict())
    screen_on = True
    sim_commands = sorted(sim_commands or [])
    connected = False
    sensor_ok: bool | None = None       # None = noch keine Meldung von der Firmware
    sensor_since = 0.0                  # seit wann der Sensor erkannt ist (für "SENSOR OK")
    last_err = ""
    hint = ""                           # Leitungsdiagnose der Firmware für den Bildschirm
    sim_events = list(sim_events or [])
    sim_hits = sorted(sim_hits or [])
    cal = Calibration()
    demo: list = demo_events(time.monotonic()) if sim_calibration else []

    frame = 0
    running = True
    prev_state = game.state
    try:
        while running:
            dt = clock.tick(cfg.display.fps) / 1000.0
            now = time.monotonic()

            # ---- Eingaben -----------------------------------------------------
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key in (pygame.K_ESCAPE, pygame.K_q):
                        running = False
                    elif event.key == pygame.K_SPACE:      # Test-Schlag ohne Arduino
                        game.on_hit(random.randint(100, cfg.game.max_score), now)
                    elif pygame.K_1 <= event.key <= pygame.K_9:
                        game.on_hit((event.key - pygame.K_0) * 111, now)
                    elif event.key == pygame.K_s:          # Slotmaschine an / aus
                        slot.set_modus("boxen" if slot.aktiv else "slot")
                    elif event.key == pygame.K_TAB:        # Scoreboard umschalten
                        game.on_switch(not game.scoreboard_switch, now)
                    elif event.key == pygame.K_k:          # Kalibrierung starten / abbrechen
                        if use_serial:
                            link.send("x" if cal.active else "k")
                        elif cal.active:                   # ohne Arduino: Demo-Ablauf
                            demo.clear()
                            cal.apply(CalAbort(), now)
                        else:
                            demo = demo_events(now)

            events = link.poll()
            if sim_events and frame >= sim_events[0][0]:
                events.append(sim_events.pop(0)[1])
            while demo and demo[0][0] <= now:
                events.append(demo.pop(0)[1])
            for ev in events:
                if cal.apply(ev, now):
                    if isinstance(ev, (CalBegin, CalRest, CalHit, CalReject, CalDone, CalAbort)):
                        log.info("Kalibrierung: %s", ev)
                    continue
                if isinstance(ev, Hit):
                    if cal.visible(now):       # Schlag beendet die Ergebnisanzeige
                        cal.dismiss()
                    accepted = game.on_hit(ev.score, now)
                    if accepted:
                        on_accepted(ev.wucht, ev.peak_mg)
                    log.info("Schlag: %d Punkte (Wucht %s, Peak %s mg%s)%s", ev.score, ev.wucht,
                             ev.peak_mg, ", übersteuert" if ev.clipped else "",
                             "" if accepted else " – ignoriert")
                elif isinstance(ev, SensorConfig):
                    log.info("Sensor: Schwelle %.2f g, 999 Punkte bei Wucht %d (%s)",
                             ev.trigger_mg / 1000, ev.max_wucht, ev.source)
                elif isinstance(ev, DeviceReady):
                    cal.firmware = ev.version
                elif isinstance(ev, SwitchState):
                    game.on_switch(ev.on, now)
                elif isinstance(ev, Connection):
                    connected = ev.connected
                    sensor_ok, last_err = None, ""
                    if connected:   # ESP32 mit nativem USB startet beim Verbinden nicht neu
                        link.send("?")
                elif isinstance(ev, DeviceMessage):
                    status = sensor_status(ev)
                    if status is not None and status != sensor_ok:
                        sensor_ok, sensor_since = status, now
                        log.info("Sensor erkannt" if status else "Sensor NICHT erkannt")
                    if ev.level != "ERR":
                        last_err = ""
                        log.info("Arduino: %s", ev.text)
                    elif ev.text != last_err:      # dieselbe Fehlerzeile nicht alle 2 s ins Log
                        last_err = ev.text
                        if status is False:
                            hint = sensor_hint(ev.text)
                        log.error("Arduino: %s", ev.text)

            while sim_hits and frame >= sim_hits[0][0]:
                if game.on_hit(sim_hits.pop(0)[1], now):
                    on_accepted()

            # ---- Befehle von Ted (MQTT) ---------------------------------------
            commands = bridge.poll()
            while sim_commands and frame >= sim_commands[0][0]:
                commands.append(sim_commands.pop(0)[1])
            want_screen = screen_on
            for befehl in commands:
                if isinstance(befehl, str):         # Tests geben Befehle als Text
                    befehl = parse_command(befehl) or Befehl(befehl)
                command = befehl.aktion
                log.info("MQTT-Befehl: %s", befehl)
                if command == "scoreboard_an":
                    game.on_switch(True, now)
                elif command == "scoreboard_aus":
                    game.on_switch(False, now)
                elif command == "scoreboard":
                    game.on_switch(game.state != State.SCOREBOARD, now)
                elif command == "bildschirm_an":
                    want_screen = True
                elif command == "bildschirm_aus":
                    want_screen = False
                elif command == "kalibrieren":
                    if not cal.active:
                        link.send("k")
                elif command == "kalibrieren_abbrechen":
                    if cal.active:
                        link.send("x")
                elif command == "highscores_reset":
                    reset_highscores()
                elif command in ("slot_an", "slot_aus", "slot"):
                    an = {"slot_an": True, "slot_aus": False}.get(command, not slot.aktiv)
                    slot.set_modus("slot" if an else "boxen")
                elif command == "muenzen_auffuellen":
                    slot.auffuellen()
                elif command == "highscores":
                    bridge.publish_highscores(highscores.as_dict())
                elif command == "name":
                    entry_id = befehl.id or name_asked or game.entry_id
                    if highscores.set_name(entry_id, befehl.name):
                        log.info("Name für Platz %s: %s", highscores.rank_of(entry_id),
                                 highscores.entry(entry_id)["name"])
                        if entry_id == name_asked:
                            name_asked = None
                        bridge.publish_highscores(highscores.as_dict())
                    else:
                        log.warning("Name %r: Eintrag %r nicht in der Bestenliste", befehl.name, entry_id)
            if game.state == State.COUNTING and not screen_on:
                want_screen = True      # wer zuschlägt, will sein Ergebnis sehen
            if want_screen != screen_on:
                screen_on = want_screen
                run_screen_command(cfg.mqtt.screen_on_command if screen_on else cfg.mqtt.screen_off_command)

            game.update(now)

            # ---- Monatswechsel: nur im Leerlauf, damit kein Ergebnis verschwindet ----
            if now >= next_month_check:
                next_month_check = now + 60
                if (cfg.game.monthly_reset and game.state == State.IDLE
                        and highscores.new_month(date.today())):
                    reset_highscores()

            # ---- Zustandswechsel ---------------------------------------------
            if game.state != prev_state:
                if game.state == State.COUNTING:
                    video.paused = True
                    overlay.finished = True
                    if prev_state == State.IDLE and game.dreh is None:   # bei Schlag während Ergebnis: Standbild behalten
                        # nur das Videobild einfrieren, ohne HUD-Texte (nicht im Slot-Modus)
                        screen.fill(BG)
                        video.draw(screen)
                        renderer.freeze(screen, cfg.game.result_background == "black")
                elif game.state == State.IDLE:
                    if not slot.aktiv:
                        video.paused = False
                        if game.just_returned_to_idle and cfg.game.play_ready_overlay:
                            overlay.start()
                    game.just_returned_to_idle = False
                log.debug("Zustand %s -> %s", prev_state.name, game.state.name)
                prev_state = game.state

            # ---- Zeichnen ----------------------------------------------------
            if screen.get_size() != size:
                # Der Fenstermanager (z. B. GNOME) passt das Vollbild manchmal erst nach dem
                # Start an – dann alles auf die neue Größe umstellen
                size = screen.get_size()
                log.info("Fenstergröße geändert: %dx%d", *size)
                video.target_size = overlay.target_size = size
                renderer = Renderer(size, a.path(a.font_digital), a.path(a.font_arcade),
                                    cfg.game.max_score, crt=cfg.display.crt_effect)
                slot_ui = SlotUI(size, a.path("slot"))

            bridge.publish_state(
                game.state.name.lower(), screen_on,
                sensor=("kein_usb" if use_serial and not connected else
                        "unbekannt" if sensor_ok is None else "ok" if sensor_ok else "fehlt"),
                hinweis=hint if connected and sensor_ok is False else "",
                bag={True: "unten", False: "oben"}.get(cal.bag_down, "unbekannt"),
                kalibrierung=cal.active, modus=slot.modus, muenzen=slot.muenzen)

            if not screen_on:
                screen.fill((0, 0, 0))
                pygame.display.flip()
                frame += 1
                if max_frames is not None and frame >= max_frames:
                    running = False
                continue

            in_slot_scene = False
            if cal.visible(now):
                renderer.draw_calibration(screen, cal, now, link.connected_port)
            elif game.state == State.SCOREBOARD:
                renderer.draw_scoreboard(screen, highscores, now, game.state_since,
                                         highlight=game.rank if game.score else None)
            elif (game.state in (State.COUNTING, State.RESULT) and game.dreh is not None) or (
                    game.state == State.IDLE and slot.aktiv):
                in_slot_scene = True
                video.paused = True
                overlay.finished = True
                slot_ui.draw(
                    screen, slot, game, now,
                    connected=connected or not use_serial,
                    bag_up=connected and cal.bag_down is False,
                    sensor_missing=connected and sensor_ok is False,
                    sensor_hint=hint,
                    sensor_found=connected and sensor_ok is True and now - sensor_since < 30.0,
                )
            elif game.state == State.IDLE:
                video.paused = False
                video.update(dt)
                overlay.update(dt)
                if fit == "contain":
                    screen.fill(BG)
                video.draw(screen)
                overlay.draw(screen)
                renderer.draw_idle_hud(screen, video.rect, highscores,
                                       connected or not use_serial, now,
                                       bag_up=connected and cal.bag_down is False,
                                       sensor_missing=connected and sensor_ok is False,
                                       sensor_hint=hint,
                                       sensor_found=connected and sensor_ok is True
                                       and now - sensor_since < 30.0)
            else:
                entry = highscores.entry(game.entry_id)
                if entry and entry["name"]:
                    name_line = entry["name"]
                elif name_asked and name_asked == game.entry_id and cfg.mqtt.enabled:
                    name_line = "TED FRAGT WER DU BIST"
                else:
                    name_line = ""
                renderer.draw_result(screen, game, highscores.best, now, name_line)

            if not in_slot_scene:
                renderer.post(screen)
            pygame.display.flip()
            frame += 1
            if max_frames is not None and frame >= max_frames:
                running = False
    finally:
        bridge.stop()
        link.stop()
        video.close()
        overlay.close()
        pygame.quit()
        log.info("Beendet")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="boxautomat", description="Boxautomat – Punch Machine GUI")
    p.add_argument("--config", help="Pfad zur config.toml")
    p.add_argument("--windowed", action="store_true", help="im Fenster statt Vollbild starten")
    p.add_argument("--display", type=int, help="Bildschirm-Nummer (0 = Haupt, 1 = Zweit)")
    p.add_argument("--port", help="serieller Port, z.B. /dev/ttyUSB0 (Standard: auto)")
    p.add_argument("--no-serial", action="store_true", help="ohne Arduino starten (Leertaste = Schlag)")
    p.add_argument("--debug", action="store_true", help="ausführliches Log inkl. aller Arduino-Zeilen")
    args = p.parse_args(argv)

    from pathlib import Path
    cfg = load_config(Path(args.config) if args.config else None)
    if args.windowed:
        cfg.display.mode = "windowed"
    if args.display is not None:
        cfg.display.display_index = args.display
    if args.port:
        cfg.serial.port = args.port

    setup_logging(cfg, args.debug)
    log.info("Boxautomat startet")
    run(cfg, use_serial=not args.no_serial)
