"""Eigenständige, realistische Casino-Vollbild-Oberfläche für die Slotmaschine „Lucky Punch“.

Wird im Slot-Modus vollständig anstelle des Boxautomat-Videos, des verpixelten Standbilds
und des CRT-Overlays gerendert. Alle großen Flächen (Hintergrund, Mahagoni-/Messing-Gehäuse,
Walzen-Schattierung, Symbole mit Bewegungsunschärfe, supersampled SPIN-Medaillon) werden pro
Fenstergröße einmalig vorberechnet, sodass auch auf schwächeren Laptops flüssige 60 fps laufen.
"""
from __future__ import annotations

import logging
import math
import random
from pathlib import Path

import numpy as np
import pygame

from .game import Game, State
from .slot import DREIER, WALZEN, Dreh, Slot, walzen_position

log = logging.getLogger(__name__)

# Datei-Zuordnung der 3D-Symbole unter assets/slot/
SYMBOL_FILES = {
    "SIEBEN": "sym_sieben.png",
    "BAR": "sym_bar.png",
    "STERN": "sym_stern.png",
    "GLOCKE": "sym_glocke.png",
    "ZITRONE": "sym_zitrone.png",
    "KIRSCHE": "sym_kirsche.png",
}

# Reihenfolge für die kompakte Auszahlungstafel oben am Gehäuse
PAYTABLE_ORDER = ("SIEBEN", "BAR", "STERN", "GLOCKE", "ZITRONE", "KIRSCHE")

# Gold- und Metall-Farbverläufe für geprägte Schriften
GOLD_BRIGHT = ((255, 252, 218), (255, 214, 96), (220, 148, 34), (148, 88, 16))
GOLD_WARM = ((255, 244, 192), (246, 194, 74), (194, 126, 26))
IVORY_GOLD = ((255, 252, 236), (246, 224, 168), (204, 164, 88))
RUBY_FIRE = ((255, 246, 180), (255, 174, 46), (235, 58, 22), (148, 18, 12))
EMERALD_WIN = ((235, 255, 210), (122, 242, 118), (34, 164, 68))
SILVER_METAL = ((255, 255, 255), (214, 224, 238), (138, 152, 174))

WIN_TITLES = {
    "JACKPOT": ("JACKPOT!", RUBY_FIRE),
    "DREI GLEICHE": ("DREI GLEICHE!", GOLD_BRIGHT),
    "ZWEI KIRSCHEN": ("ZWEI KIRSCHEN!", EMERALD_WIN),
    "EINSATZ ZURUECK": ("EINSATZ ZURÜCK", SILVER_METAL),
}

INK_DARK = (20, 10, 6)
BRASS_LIGHT = (248, 212, 118)
BRASS_MID = (198, 144, 52)
BRASS_DARK = (92, 56, 16)


def _ease_out(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 1.0 - (1.0 - t) ** 3


def _ease_out_back(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * (t - 1.0) ** 3 + c1 * (t - 1.0) ** 2


def _pick_font(candidates: tuple[str, ...], size: int, bold: bool = True) -> pygame.font.Font:
    available = set(pygame.font.get_fonts())
    for name in candidates:
        key = name.lower().replace(" ", "")
        if key in available:
            return pygame.font.SysFont(name, max(size, 8), bold=bold)
    return pygame.font.SysFont(None, max(size, 8), bold=bold)


def _load_image(path: Path) -> pygame.Surface | None:
    if not path.is_file():
        return None
    try:
        surf = pygame.image.load(str(path))
        return surf.convert_alpha() if path.suffix.lower() == ".png" else surf.convert()
    except (pygame.error, OSError) as e:
        log.warning("Slot-Grafik %s nicht ladbar: %s", path, e)
        return None


def _cover_scale(src: pygame.Surface, target: tuple[int, int], anchor_y: float = 0.65) -> pygame.Surface:
    """Skaliert ein Bild flächenfüllend (cover) ohne Verzerrung."""
    tw, th = target
    sw, sh = src.get_size()
    scale = max(tw / max(sw, 1), th / max(sh, 1))
    nw, nh = max(tw, int(round(sw * scale))), max(th, int(round(sh * scale)))
    scaled = pygame.transform.smoothscale(src, (nw, nh))
    out = pygame.Surface((tw, th)).convert()
    ox = (nw - tw) // 2
    oy = max(0, min(nh - th, int(round((nh - th) * anchor_y))))
    out.blit(scaled, (0, 0), pygame.Rect(ox, oy, tw, th))
    return out


def _make_wood_texture(w: int, h: int, horizontal: bool = True) -> pygame.Surface:
    """Erzeugt eine realistische dunkle Mahagoni-Holzmaserung mit warmem Glanz."""
    w, h = max(2, w), max(2, h)
    xs = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    ys = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    if horizontal:
        grain_coord = ys * 26.0 + np.sin(xs * 9.0 + ys * 5.0) * 1.4 + np.sin(xs * 23.0) * 0.4
        sheen = 1.0 - 0.38 * np.abs(ys - 0.32) ** 1.3
    else:
        grain_coord = xs * 22.0 + np.sin(ys * 8.0 + xs * 4.5) * 1.3 + np.sin(ys * 19.0) * 0.4
        sheen = 1.0 - 0.42 * np.abs(xs - 0.36) ** 1.4
    wave = 0.5 + 0.5 * np.sin(grain_coord * math.pi)
    fine = 0.5 + 0.5 * np.sin(grain_coord * 3.7 * math.pi + 1.1)
    v = (0.72 * wave + 0.28 * fine) * sheen
    r = np.clip(34 + v * 54, 0, 255).astype(np.uint8)
    g = np.clip(16 + v * 28, 0, 255).astype(np.uint8)
    b = np.clip(8 + v * 14, 0, 255).astype(np.uint8)
    rgb = np.stack([r, g, b], axis=-1)
    return pygame.surfarray.make_surface(np.transpose(rgb, (1, 0, 2))).convert()


def _make_brass_gradient(w: int, h: int, vertical: bool = True) -> pygame.Surface:
    """Erzeugt eine gebürstete Messing-/Gold-Metallfläche mit realistischem Lichtreflex."""
    w, h = max(2, w), max(2, h)
    stops = np.array([
        [92, 54, 14],
        [188, 134, 42],
        [255, 232, 142],
        [218, 162, 58],
        [136, 84, 22],
        [192, 138, 46],
        [76, 44, 10],
    ], dtype=np.float32)
    pos = np.array([0.0, 0.16, 0.32, 0.52, 0.74, 0.88, 1.0], dtype=np.float32)
    n = h if vertical else w
    t = np.linspace(0.0, 1.0, n, dtype=np.float32)
    ch = [np.interp(t, pos, stops[:, c]) for c in range(3)]
    line = np.stack(ch, axis=-1)
    if vertical:
        arr = np.broadcast_to(line[:, None, :], (h, w, 3)).copy()
        brush = (np.sin(np.linspace(0, 75, h, dtype=np.float32)) * 5.0)[:, None, None]
    else:
        arr = np.broadcast_to(line[None, :, :], (h, w, 3)).copy()
        brush = (np.sin(np.linspace(0, 75, w, dtype=np.float32)) * 5.0)[None, :, None]
    arr = np.clip(arr + brush, 0, 255).astype(np.uint8)
    return pygame.surfarray.make_surface(np.transpose(arr, (1, 0, 2))).convert()


def _make_additive_glow(w: int, h: int, color: tuple[int, int, int], power: float = 2.4,
                        intensity: float = 1.0) -> pygame.Surface:
    """Weicher kreisrunder/elliptischer Lichtschein auf Schwarz für BLEND_RGB_ADD (keine Kanten!)."""
    w, h = max(4, w), max(4, h)
    xs = np.linspace(-1.0, 1.0, w, dtype=np.float32)[:, None]
    ys = np.linspace(-1.0, 1.0, h, dtype=np.float32)[None, :]
    r = np.sqrt(xs * xs + ys * ys)
    falloff = (np.clip(1.0 - r, 0.0, 1.0) ** power) * intensity
    rgb = np.empty((w, h, 3), dtype=np.uint8)
    rgb[:, :, 0] = np.clip(color[0] * falloff, 0, 255).astype(np.uint8)
    rgb[:, :, 1] = np.clip(color[1] * falloff, 0, 255).astype(np.uint8)
    rgb[:, :, 2] = np.clip(color[2] * falloff, 0, 255).astype(np.uint8)
    return pygame.surfarray.make_surface(rgb).convert()


def _rounded_mask(w: int, h: int, radius: int) -> pygame.Surface:
    mask = pygame.Surface((w, h), pygame.SRCALPHA)
    pygame.draw.rect(mask, (255, 255, 255, 255), (0, 0, w, h), border_radius=max(0, radius))
    return mask


def _blit_rounded(target: pygame.Surface, texture: pygame.Surface, rect: pygame.Rect,
                  radius: int) -> None:
    tmp = pygame.Surface(rect.size, pygame.SRCALPHA)
    tmp.blit(texture, (0, 0))
    tmp.blit(_rounded_mask(rect.width, rect.height, radius), (0, 0),
             special_flags=pygame.BLEND_RGBA_MULT)
    target.blit(tmp, rect.topleft)


def _draw_rivet(surf: pygame.Surface, cx: float, cy: float, r: float) -> None:
    ix, iy, ir = int(round(cx)), int(round(cy)), max(2, int(round(r)))
    pygame.draw.circle(surf, (38, 20, 8), (ix + 1, iy + 1), ir + 1)
    pygame.draw.circle(surf, (132, 86, 26), (ix, iy), ir)
    pygame.draw.circle(surf, (218, 168, 68), (ix, iy), max(1, int(ir * 0.78)))
    pygame.draw.circle(surf, (255, 244, 192), (ix - max(1, ir // 3), iy - max(1, ir // 3)),
                       max(1, int(ir * 0.32)))


class SlotUI:
    """Realistische Casino-Slotmaschine „Lucky Punch“ im Vollbild."""

    def __init__(self, size: tuple[int, int], assets_dir: Path | None = None):
        self.w, self.h = size
        self.u = self.h / 100.0
        self.assets_dir = assets_dir or (Path(__file__).resolve().parent.parent / "assets" / "slot")

        # Schriften (klassische Serif für Casino-Marquee & Banner, klare Sans für Zahlen/HUD)
        serif = ("georgia", "liberationserif", "dejavuserif", "cambria", "bookantiqua", "serif")
        sans = ("bahnschrift", "dejavusans", "liberationsans", "trebuchetms", "arial", "sans")
        u = self.u
        self.f_marquee = _pick_font(serif, int(5.1 * u), bold=True)
        self.f_banner = _pick_font(serif, int(6.6 * u), bold=True)
        self.f_banner_big = _pick_font(serif, int(8.2 * u), bold=True)
        self.f_sub = _pick_font(sans, int(2.2 * u), bold=True)
        self.f_label = _pick_font(sans, int(1.65 * u), bold=True)
        self.f_value = _pick_font(sans, int(4.0 * u), bold=True)
        self.f_pay = _pick_font(sans, int(1.8 * u), bold=True)
        self.f_spin = _pick_font(serif, int(2.6 * u), bold=True)
        self.f_spin_sub = _pick_font(sans, int(1.22 * u), bold=True)
        self.f_status = _pick_font(sans, int(1.8 * u), bold=True)

        # Rohgrafiken laden
        self._raw_bg = _load_image(self.assets_dir / "bg.jpg")
        self._raw_crest = _load_image(self.assets_dir / "crest.png")
        self._raw_coin = _load_image(self.assets_dir / "coin.png")
        self._raw_symbols: dict[str, pygame.Surface | None] = {
            name: _load_image(self.assets_dir / fname) for name, fname in SYMBOL_FILES.items()
        }

        # Caches
        self._text_cache: dict = {}
        self._grad_cache: dict = {}
        self._sym_cache: dict = {}
        self._coin_frames: list[pygame.Surface] = []
        self._flash = pygame.Surface((self.w, self.h))
        self._flash.fill((255, 224, 138))

        # Layout & vorab gerenderte Ebenen aufbauen
        self._build_layout()
        self._build_glows()
        self._bg_surf = self._build_background()
        self._cabinet_surf = self._build_cabinet()
        self._reel_bg_surf = self._build_reel_backdrop()
        self._reel_shade_surf = self._build_reel_shade()
        self._reel_glass_surf = self._build_reel_glass()
        self._spin_discs = self._build_spin_discs()
        self._mini_coin = self._build_mini_coin()
        self._build_coin_frames()

        # Partikel & Animationszustand
        self._last_now: float | None = None
        self._slot_id: Dreh | None = None
        self._stopped_reels: set[int] = set()
        self._bang_at: float = -10.0
        self._hit_at: float = -10.0
        self._win_burst_done: bool = False
        self._sparks: list[list] = []
        self._coins: list[list] = []
        self._coin_acc: float = 0.0
        self._dust: list[list] = [
            [random.uniform(0, self.w), random.uniform(0, self.h * 0.85),
             random.uniform(-1.5, 1.5) * u, random.uniform(-2.4, -0.6) * u,
             random.uniform(0.4, 1.0), random.uniform(0, math.tau)]
            for _ in range(28)
        ]

    # -- Geometrie & Vorberechnung -------------------------------------------
    def _build_layout(self) -> None:
        w, h, u = self.w, self.h, self.u
        cx = w / 2.0

        # Gehäuse passt sauber in die offene Bühnenmitte (funktioniert auf 16:9, 16:10 und 5:4)
        cab_w = int(min(w * 0.62, h * 0.96))
        cab_x = int(cx - cab_w / 2)

        # Vertikale Schichtung: Crest -> Marquee -> Paytable -> Walzen -> Konsole auf Holzboden
        marquee_y = int(h * 0.125)
        marquee_h = int(h * 0.092)
        pay_y = marquee_y + marquee_h + int(0.4 * u)
        pay_h = int(h * 0.052)

        pillar_w = max(14, int(cab_w * 0.056))
        div_w = max(6, int(cab_w * 0.015))
        win_x = cab_x + pillar_w
        win_w = cab_w - 2 * pillar_w
        reel_y = pay_y + pay_h + int(0.8 * u)
        reel_h = int(h * 0.448)

        reel_w = (win_w - 2 * div_w) // 3
        used_w = 3 * reel_w + 2 * div_w
        win_x += (win_w - used_w) // 2
        win_w = used_w

        console_y = reel_y + reel_h + int(1.2 * u)
        console_h = int(h * 0.134)
        console_pad_x = int(cab_w * 0.028)

        self.cx = cx
        self.cab_rect = pygame.Rect(cab_x, marquee_y, cab_w, (console_y + console_h) - marquee_y)
        self.marquee_rect = pygame.Rect(cab_x + int(cab_w * 0.05), marquee_y,
                                        int(cab_w * 0.90), marquee_h)
        self.pay_rect = pygame.Rect(win_x, pay_y, win_w, pay_h)
        self.window_rect = pygame.Rect(win_x, reel_y, win_w, reel_h)
        self.pillar_w = pillar_w
        self.div_w = div_w
        self.reel_rects = [
            pygame.Rect(win_x + i * (reel_w + div_w), reel_y, reel_w, reel_h)
            for i in range(3)
        ]
        self.cell = max(24, int(reel_h / 2.86))
        self.sym_size = max(20, int(min(self.cell * 0.88, reel_w * 0.84)))
        self.payline_y = reel_y + reel_h // 2

        self.console_rect = pygame.Rect(
            cab_x - console_pad_x, console_y, cab_w + 2 * console_pad_x, console_h
        )
        # Großer runder goldener SPIN/HAUEN-Knopf rechts auf der Konsole
        self.spin_r = int(console_h * 0.59)
        self.spin_center = (
            self.console_rect.right - int(self.spin_r * 1.12),
            self.console_rect.centery,
        )

        # Drei versenkte Anzeigefelder (MÜNZEN, EINSATZ, GEWINN) links vom SPIN-Knopf
        inner_left = self.console_rect.left + int(2.6 * u)
        inner_right = self.spin_center[0] - self.spin_r - int(2.0 * u)
        avail_w = max(120, inner_right - inner_left)
        gap_b = max(6, int(1.3 * u))
        box_w = (avail_w - 2 * gap_b) // 3
        box_h = int(console_h * 0.74)
        box_y = self.console_rect.centery - box_h // 2
        self.hud_boxes = [
            pygame.Rect(inner_left + i * (box_w + gap_b), box_y, box_w, box_h)
            for i in range(3)
        ]

        # Glühbirnen entlang des Rahmens (oben links/rechts vom Wappen + an den Seitensäulen)
        self.bulbs: list[tuple[float, float]] = []
        crest_clear = self.marquee_rect.width * 0.25
        top_n = 14
        for i in range(top_n):
            bx = self.marquee_rect.left + (i + 0.5) * self.marquee_rect.width / top_n
            if abs(bx - self.cx) > crest_clear:
                self.bulbs.append((bx, self.marquee_rect.top + 0.55 * u))
        side_n = 7
        for i in range(side_n):
            by = self.window_rect.top + (i + 0.5) * self.window_rect.height / side_n
            self.bulbs.append((self.window_rect.left - pillar_w * 0.5, by))
        for i in range(side_n - 1, -1, -1):
            by = self.window_rect.top + (i + 0.5) * self.window_rect.height / side_n
            self.bulbs.append((self.window_rect.right + pillar_w * 0.5, by))

    def _build_glows(self) -> None:
        """Kreisrunde additive Lichthöfe auf Schwarz (verhindert jegliche Quadrat-Kanten!)."""
        u = self.u
        # Glühbirnen in 4 Helligkeitsstufen
        bd = max(14, int(3.8 * u))
        self._bulb_glows = [
            _make_additive_glow(bd, bd, (255, 206, 98), power=2.5, intensity=k)
            for k in (0.28, 0.52, 0.78, 1.0)
        ]
        # Goldstaub-Funkeln
        dd = max(10, int(1.9 * u))
        self._dust_glows = [
            _make_additive_glow(dd, dd, (255, 224, 136), power=2.4, intensity=k)
            for k in (0.35, 0.70)
        ]
        # Pulsierender Schein hinter dem SPIN-Medaillon
        sd = max(40, int(self.spin_r * 3.1))
        self._spin_glows = [
            _make_additive_glow(sd, sd, (255, 192, 64), power=2.6, intensity=k)
            for k in (0.32, 0.46, 0.62)
        ]
        # Warmer Gold-Heiligenschein hinter gewinnenden Symbolen
        wd = max(40, int(self.sym_size * 1.65))
        self._sym_win_glows = [
            _make_additive_glow(wd, wd, (255, 198, 66), power=2.3, intensity=k)
            for k in (0.48, 0.68, 0.88)
        ]
        # Großer atmosphärischer Bühnen-Lichthof hinter dem Gehäuse bei Gewinn/Jackpot
        cw = int(self.cab_rect.width * 1.45)
        ch = int(self.cab_rect.height * 1.32)
        self._stage_win_glow = _make_additive_glow(cw, ch, (255, 186, 54), power=2.6, intensity=0.38)
        self._stage_jp_glow = _make_additive_glow(cw, ch, (255, 198, 68), power=2.3, intensity=0.62)

    def _build_spin_discs(self) -> dict[str, pygame.Surface]:
        """2x-supersampled, butterweiche 3D-Metall-Medaillons für den SPIN/HAUEN-Knopf."""
        r = self.spin_r
        pad = max(6, int(0.9 * self.u))
        d = 2 * (r + pad)
        s2 = d * 2
        cx2 = cy2 = s2 // 2
        r2 = r * 2
        u2 = self.u * 2

        palettes = {
            "ready": ((214, 146, 28), (255, 242, 174)),
            "ready_hi": ((236, 168, 40), (255, 248, 196)),
            "spin": ((132, 80, 18), (242, 198, 86)),
            "bag": ((34, 92, 130), (132, 214, 248)),
            "err": ((152, 28, 22), (244, 98, 72)),
        }
        out: dict[str, pygame.Surface] = {}
        for key, (inner_col, rim_col) in palettes.items():
            hi = pygame.Surface((s2, s2), pygame.SRCALPHA)
            # Weicher Schlagschatten
            pygame.draw.circle(hi, (16, 8, 3, 195), (cx2 + 4, cy2 + 6), r2 + 6)
            # Äußerer dunkler Messingring
            pygame.draw.circle(hi, (88, 50, 14), (cx2, cy2), r2 + 3)
            # Gebürsteter Goldring (konzentrisch abgestuft für 3D-Rundung)
            pygame.draw.circle(hi, (218, 162, 54), (cx2, cy2), r2)
            pygame.draw.circle(hi, (255, 236, 148), (cx2, cy2), int(r2 * 0.94), max(3, int(0.32 * u2)))
            pygame.draw.circle(hi, (120, 72, 18), (cx2, cy2), int(r2 * 0.87))
            # Innen-Medaillon
            ir2 = int(r2 * 0.82)
            pygame.draw.circle(hi, inner_col, (cx2, cy2), ir2)
            # Sanfte innere Tiefenschattierung unten
            pygame.draw.circle(hi, (max(0, inner_col[0] - 48), max(0, inner_col[1] - 36),
                                    max(0, inner_col[2] - 18)), (cx2, cy2), ir2, max(4, int(0.45 * u2)))
            pygame.draw.circle(hi, rim_col, (cx2, cy2), ir2, max(3, int(0.24 * u2)))
            # Glanzkuppel oben
            shine = pygame.Surface((s2, s2), pygame.SRCALPHA)
            pygame.draw.ellipse(shine, (255, 252, 226, 72),
                                (cx2 - int(ir2 * 0.72), cy2 - int(ir2 * 0.86),
                                 int(ir2 * 1.44), int(ir2 * 0.70)))
            hi.blit(shine, (0, 0))
            out[key] = pygame.transform.smoothscale(hi, (d, d))
        return out

    def _build_mini_coin(self) -> pygame.Surface | None:
        if self._raw_coin is None:
            return None
        s = max(14, int(2.7 * self.u))
        return pygame.transform.smoothscale(self._raw_coin, (s, s))

    def _build_background(self) -> pygame.Surface:
        if self._raw_bg is not None:
            bg = _cover_scale(self._raw_bg, (self.w, self.h), anchor_y=0.65)
        else:
            bg = pygame.Surface((self.w, self.h)).convert()
            ys = np.linspace(0, 1, self.h, dtype=np.float32)[:, None]
            r = np.clip(48 * (1 - ys) + 22 * ys, 0, 255).astype(np.uint8)
            g = np.clip(26 * (1 - ys) + 12 * ys, 0, 255).astype(np.uint8)
            b = np.clip(14 * (1 - ys) + 8 * ys, 0, 255).astype(np.uint8)
            arr = np.broadcast_to(np.stack([r, g, b], axis=-1), (self.h, self.w, 3))
            pygame.surfarray.blit_array(bg, np.transpose(arr, (1, 0, 2)))

        # Weicher Bodenschatten unter dem Gehäuse, damit es schwer auf dem Holzboden steht
        shadow = pygame.Surface((self.w, self.h), pygame.SRCALPHA)
        sr = pygame.Rect(
            self.console_rect.left - int(3.5 * self.u),
            self.console_rect.bottom - int(1.4 * self.u),
            self.console_rect.width + int(7.0 * self.u),
            int(5.4 * self.u),
        )
        for step in range(4):
            infl = sr.inflate(step * int(1.8 * self.u), step * int(1.0 * self.u))
            pygame.draw.ellipse(shadow, (8, 4, 2, 64 - step * 13), infl)
        # Weicher gefederter Tiefenschatten direkt hinter dem Gehäuse (ohne harte Kante)
        for step in range(5):
            infl = self.cab_rect.inflate(step * int(1.4 * self.u), step * int(1.4 * self.u))
            pygame.draw.rect(shadow, (10, 5, 3, 24 - step * 4), infl,
                             border_radius=int((2.2 + step * 0.7) * self.u))
        bg.blit(shadow, (0, 0))
        return bg

    def _build_cabinet(self) -> pygame.Surface:
        """Rendert das komplette Mahagoni- & Messing-Gehäuse inklusive Wappen, Marquee & Konsole."""
        surf = pygame.Surface((self.w, self.h), pygame.SRCALPHA)
        u = self.u
        bw = max(2, int(0.32 * u))

        # 1. Äußerer Holzkörper (Säulen + Rahmen hinter Walzen)
        body = pygame.Rect(
            self.cab_rect.left,
            self.pay_rect.top - int(1.2 * u),
            self.cab_rect.width,
            self.console_rect.top - (self.pay_rect.top - int(1.2 * u)) + int(1.6 * u),
        )
        brass_outer = _make_brass_gradient(body.width, body.height, vertical=False)
        _blit_rounded(surf, brass_outer, body.inflate(int(1.2 * u), int(1.2 * u)), int(1.8 * u))
        wood_body = _make_wood_texture(body.width, body.height, horizontal=False)
        _blit_rounded(surf, wood_body, body, int(1.4 * u))

        # Seitliche Holz-Säulen mit vertikalem Lichtglanz & Messingringen
        for side_x in (self.cab_rect.left, self.window_rect.right):
            pr = pygame.Rect(side_x, self.window_rect.top - int(0.6 * u),
                             self.pillar_w, self.window_rect.height + int(1.2 * u))
            p_wood = _make_wood_texture(pr.width, pr.height, horizontal=False)
            _blit_rounded(surf, p_wood, pr, int(0.8 * u))
            pygame.draw.rect(surf, BRASS_DARK, pr, width=max(1, bw // 2), border_radius=int(0.8 * u))
            for band_y in (pr.top + int(0.8 * u), pr.bottom - int(1.6 * u)):
                br = pygame.Rect(pr.left - 2, band_y, pr.width + 4, max(4, int(1.0 * u)))
                _blit_rounded(surf, _make_brass_gradient(br.width, br.height, vertical=True), br, 3)

        # 2. Auszahlungs-Leiste (Paytable-Rahmen mit echten 3D-Mini-Symbolen)
        pr = self.pay_rect
        pygame.draw.rect(surf, (18, 9, 5), pr, border_radius=int(0.7 * u))
        pygame.draw.rect(surf, BRASS_MID, pr, width=max(1, int(0.22 * u)), border_radius=int(0.7 * u))
        item_w = pr.width / len(PAYTABLE_ORDER)
        mini_s = max(16, int(pr.height * 0.78))
        for idx, name in enumerate(PAYTABLE_ORDER):
            ix = pr.left + idx * item_w
            if idx > 0:
                pygame.draw.line(surf, (92, 58, 22), (int(ix), pr.top + 5),
                                 (int(ix), pr.bottom - 5), 1)
            icon = self._symbol_surface(name, mini_s, blur=False)
            mult = self._gold_text(self.f_pay, f"{DREIER[name]}×", GOLD_WARM,
                                   outline=max(1, int(0.16 * u)), shadow_dy=1)
            pair_w = mini_s + int(0.45 * u) + mult.get_width()
            sx = ix + (item_w - pair_w) / 2
            surf.blit(icon, (int(sx), int(pr.centery - mini_s / 2)))
            surf.blit(mult, (int(sx + mini_s + 0.45 * u), int(pr.centery - mult.get_height() / 2)))

        # 3. Oberes Marquee-Schild („LUCKY PUNCH“)
        mr = self.marquee_rect
        _blit_rounded(surf, _make_brass_gradient(mr.width + int(1.6 * u), mr.height + int(1.6 * u), True),
                      mr.inflate(int(1.6 * u), int(1.6 * u)), int(1.8 * u))
        _blit_rounded(surf, _make_wood_texture(mr.width, mr.height, horizontal=True), mr, int(1.3 * u))
        inner_m = mr.inflate(-int(1.6 * u), -int(1.6 * u))
        pygame.draw.rect(surf, (22, 10, 6), inner_m, border_radius=int(0.9 * u))
        pygame.draw.rect(surf, BRASS_LIGHT, inner_m, width=max(1, int(0.18 * u)), border_radius=int(0.9 * u))

        # Dekorative Messing-Zierlinien links & rechts neben dem Titel
        title = self._gold_text(self.f_marquee, "LUCKY PUNCH", GOLD_BRIGHT,
                                outline=max(2, int(0.34 * u)), shadow_dy=max(2, int(0.30 * u)))
        tr = title.get_rect(center=(mr.centerx, mr.centery + int(0.35 * u)))
        surf.blit(title, tr)
        for sx0, sx1 in ((inner_m.left + int(2.4 * u), tr.left - int(2.2 * u)),
                         (tr.right + int(2.2 * u), inner_m.right - int(2.4 * u))):
            if sx1 - sx0 > int(2.5 * u):
                pygame.draw.line(surf, BRASS_MID, (sx0, mr.centery), (sx1, mr.centery), max(1, int(0.22 * u)))
                mid_d = (sx0 + sx1) // 2
                ds = max(3, int(0.55 * u))
                pygame.draw.polygon(surf, BRASS_LIGHT, [
                    (mid_d, mr.centery - ds), (mid_d + ds, mr.centery),
                    (mid_d, mr.centery + ds), (mid_d - ds, mr.centery),
                ])

        # 4. Boxhandschuh-Wappen stolz über dem Marquee (ohne Überdeckung durch Glühbirnen!)
        if self._raw_crest is not None:
            cw = int(mr.width * 0.50)
            ch = max(10, int(round(self._raw_crest.get_height() * cw / max(self._raw_crest.get_width(), 1))))
            max_ch = int(self.h * 0.145)
            if ch > max_ch:
                cw = int(round(cw * max_ch / ch))
                ch = max_ch
            crest = pygame.transform.smoothscale(self._raw_crest, (cw, ch))
            surf.blit(crest, crest.get_rect(midbottom=(int(self.cx), mr.top + int(1.9 * u))))

        # 5. Walzenfenster-Rahmen & Messing-Trennstege (Inneres transparent für Live-Walzen)
        wr = self.window_rect
        frame_outer = wr.inflate(int(1.4 * u), int(1.4 * u))
        _blit_rounded(surf, _make_brass_gradient(frame_outer.width, frame_outer.height, True),
                      frame_outer, int(1.0 * u))
        pygame.draw.rect(surf, (0, 0, 0, 0), wr)
        pygame.draw.rect(surf, (16, 8, 4, 255), wr.inflate(4, 4), width=max(2, int(0.25 * u)))

        for i in range(2):
            dx = self.reel_rects[i].right
            dr = pygame.Rect(dx, wr.top, self.div_w, wr.height)
            surf.blit(_make_brass_gradient(dr.width, dr.height, vertical=False), dr.topleft)
            pygame.draw.line(surf, (32, 16, 6), (dr.left, dr.top), (dr.left, dr.bottom), 1)
            pygame.draw.line(surf, (32, 16, 6), (dr.right - 1, dr.top), (dr.right - 1, dr.bottom), 1)

        # 6. Messing-Pfeile für die Gewinnlinie links & rechts
        py = self.payline_y
        aw, ah = int(2.6 * u), int(1.7 * u)
        for side, tip_x in ((-1, wr.left + int(0.5 * u)), (1, wr.right - int(0.5 * u))):
            base_x = tip_x + side * aw
            pts = [(tip_x, py), (base_x, py - ah), (base_x + side * int(0.6 * u), py),
                   (base_x, py + ah)]
            pygame.draw.polygon(surf, (34, 14, 6), [(x, y + 2) for x, y in pts])
            pygame.draw.polygon(surf, (238, 178, 56), pts)
            pygame.draw.polygon(surf, (255, 242, 180), pts, max(1, int(0.2 * u)))
            gem_x = int(tip_x + side * aw * 0.65)
            pygame.draw.circle(surf, (195, 24, 28), (gem_x, py), max(2, int(0.55 * u)))
            pygame.draw.circle(surf, (255, 160, 140), (gem_x - 1, py - 1), max(1, int(0.22 * u)))

        # 7. Untere Mahagoni- & Messing-Bedienkonsole
        cr = self.console_rect
        plinth = pygame.Rect(cr.left - int(1.2 * u), cr.bottom - int(1.3 * u),
                             cr.width + int(2.4 * u), int(2.3 * u))
        _blit_rounded(surf, _make_brass_gradient(plinth.width, plinth.height, True), plinth, int(0.7 * u))
        _blit_rounded(surf, _make_brass_gradient(cr.width + int(1.2 * u), cr.height + int(1.2 * u), True),
                      cr.inflate(int(1.2 * u), int(1.2 * u)), int(1.6 * u))
        _blit_rounded(surf, _make_wood_texture(cr.width, cr.height, horizontal=True), cr, int(1.2 * u))
        pygame.draw.line(surf, BRASS_LIGHT, (cr.left + int(1.5 * u), cr.top + 2),
                         (cr.right - int(1.5 * u), cr.top + 2), max(1, int(0.18 * u)))

        # Nieten an den Ecken
        rv = max(2.2, 0.48 * u)
        for rx, ry in (
            (cr.left + 1.3 * u, cr.top + 1.3 * u),
            (cr.left + 1.3 * u, cr.bottom - 1.3 * u),
            (cr.right - 1.3 * u, cr.top + 1.3 * u),
            (cr.right - 1.3 * u, cr.bottom - 1.3 * u),
            (mr.left + 1.2 * u, mr.bottom - 1.1 * u),
            (mr.right - 1.2 * u, mr.bottom - 1.1 * u),
        ):
            _draw_rivet(surf, rx, ry, rv)

        # Versenkte Metallrahmen für MÜNZEN, EINSATZ, GEWINN
        for rect in self.hud_boxes:
            _blit_rounded(surf, _make_brass_gradient(rect.width + 6, rect.height + 6, True),
                          rect.inflate(6, 6), int(0.95 * u))
            pygame.draw.rect(surf, (15, 8, 5), rect, border_radius=int(0.75 * u))
            pygame.draw.rect(surf, (46, 26, 12), rect, width=1, border_radius=int(0.75 * u))
            glare = pygame.Rect(rect.left + 3, rect.top + 2, rect.width - 6, max(2, rect.height // 5))
            gs = pygame.Surface(glare.size, pygame.SRCALPHA)
            pygame.draw.rect(gs, (255, 240, 200, 18), (0, 0, *glare.size), border_radius=int(0.5 * u))
            surf.blit(gs, glare.topleft)

        return surf

    def _build_reel_backdrop(self) -> pygame.Surface:
        """Dunkler, edler Samt-/Espresso-Hintergrund hinter den 3D-Symbolen."""
        w, h = self.window_rect.size
        surf = pygame.Surface((w, h)).convert()
        xs = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
        ys = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
        center_glow = np.clip(1.0 - (ys * ys * 0.72 + xs * xs * 0.12), 0.0, 1.0)
        stripe = 0.94 + 0.06 * np.sin(np.linspace(0, 60, w, dtype=np.float32))[None, :]
        r = np.clip((18 + 38 * center_glow) * stripe, 0, 255).astype(np.uint8)
        g = np.clip((10 + 22 * center_glow) * stripe, 0, 255).astype(np.uint8)
        b = np.clip((7 + 13 * center_glow) * stripe, 0, 255).astype(np.uint8)
        rgb = np.stack([r, g, b], axis=-1)
        pygame.surfarray.blit_array(surf, np.transpose(rgb, (1, 0, 2)))
        return surf

    def _build_reel_shade(self) -> pygame.Surface:
        """Zylindrische Walzen-Schattierung oben und unten für echte 3D-Trommeltiefe."""
        w, h = self.reel_rects[0].size
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        ys = np.linspace(-1.0, 1.0, h, dtype=np.float32)
        a_v = np.clip(np.abs(ys) ** 2.6 * 228, 0, 235)
        xs = np.linspace(-1.0, 1.0, w, dtype=np.float32)
        a_h = np.clip((np.abs(xs) - 0.72) / 0.28, 0.0, 1.0) ** 1.6 * 120
        alpha = np.maximum(a_v[None, :], a_h[:, None]).astype(np.uint8)
        rgb = pygame.surfarray.pixels3d(surf)
        rgb[:, :, 0] = 10
        rgb[:, :, 1] = 5
        rgb[:, :, 2] = 3
        del rgb
        pa = pygame.surfarray.pixels_alpha(surf)
        pa[:] = alpha
        del pa
        return surf

    def _build_reel_glass(self) -> pygame.Surface:
        """Feiner diagonaler Glasreflex über dem Walzenfenster."""
        w, h = self.window_rect.size
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        pts = [(0, 0), (int(w * 0.42), 0), (int(w * 0.16), int(h * 0.36)), (0, int(h * 0.36))]
        pygame.draw.polygon(surf, (255, 248, 224, 15), pts)
        pygame.draw.line(surf, (255, 244, 210, 32), (0, 1), (w, 1), 2)
        return surf

    def _build_coin_frames(self) -> None:
        """Vorberechnete Drehphasen der 3D-Goldmünze für den Gewinn-Münzregen."""
        size = max(18, int(3.5 * self.u))
        base = self._raw_coin
        if base is not None:
            base = pygame.transform.smoothscale(base, (size, size))
        else:
            base = pygame.Surface((size, size), pygame.SRCALPHA)
            pygame.draw.circle(base, (246, 194, 52), (size // 2, size // 2), size // 2 - 1)
            pygame.draw.circle(base, (255, 240, 160), (size // 2, size // 2), size // 2 - 3, 2)
        self._coin_frames = []
        steps = 12
        for i in range(steps):
            ang = i / steps * math.pi
            scale_x = max(0.18, abs(math.cos(ang)))
            nw = max(3, int(round(size * scale_x)))
            self._coin_frames.append(pygame.transform.smoothscale(base, (nw, size)))

    # -- Text & Symbole (gecached) -------------------------------------------
    def _gradient_surf(self, size: tuple[int, int], stops) -> pygame.Surface:
        key = (size, stops)
        g = self._grad_cache.get(key)
        if g is not None:
            return g
        w, h = max(1, size[0]), max(1, size[1])
        col = pygame.Surface((1, h), pygame.SRCALPHA)
        n = len(stops) - 1
        for y in range(h):
            t = y / max(h - 1, 1) * n
            i = min(int(t), n - 1)
            f = t - i
            a, b = stops[i], stops[i + 1]
            col.set_at((0, y), (*(int(a[k] + (b[k] - a[k]) * f) for k in range(3)), 255))
        g = self._grad_cache[key] = pygame.transform.scale(col, (w, h))
        return g

    def _gold_text(self, font: pygame.font.Font, text: str, gradient=None, color=(255, 242, 200),
                   outline: int = 2, shadow_dy: int = 2) -> pygame.Surface:
        key = (id(font), text, gradient, color, outline, shadow_dy)
        cached = self._text_cache.get(key)
        if cached is not None:
            return cached
        if len(self._text_cache) > 500:
            self._text_cache.clear()
        base = font.render(text, True, (255, 255, 255) if gradient else color).convert_alpha()
        if gradient:
            base.blit(self._gradient_surf(base.get_size(), gradient), (0, 0),
                      special_flags=pygame.BLEND_RGBA_MULT)
        if outline <= 0 and shadow_dy <= 0:
            self._text_cache[key] = base
            return base
        bw, bh = base.get_size()
        o = max(0, outline)
        out = pygame.Surface((bw + 2 * o + 2, bh + 2 * o + shadow_dy + 2), pygame.SRCALPHA)
        ink = font.render(text, True, INK_DARK).convert_alpha()
        if shadow_dy > 0:
            sh = ink.copy()
            sh.set_alpha(190)
            out.blit(sh, (o + 1, o + shadow_dy + 1))
        if o > 0:
            step = max(1, o // 2)
            for dx in range(-o, o + 1, step):
                for dy in range(-o, o + 1, step):
                    if dx * dx + dy * dy <= o * o + 1:
                        out.blit(ink, (o + dx, o + dy))
        out.blit(base, (o, o))
        self._text_cache[key] = out
        return out

    def _symbol_surface(self, name: str, size: int, blur: bool = False) -> pygame.Surface:
        key = (name, size, blur)
        cached = self._sym_cache.get(key)
        if cached is not None:
            return cached
        if blur:
            sharp = self._symbol_surface(name, size, blur=False)
            squashed = pygame.transform.smoothscale(sharp, (size, max(3, size // 6)))
            surf = pygame.transform.smoothscale(squashed, (size, size))
        else:
            raw = self._raw_symbols.get(name)
            if raw is not None:
                surf = pygame.transform.smoothscale(raw, (size, size))
            else:
                surf = self._fallback_symbol(name, size)
        self._sym_cache[key] = surf
        return surf

    def _fallback_symbol(self, name: str, s: int) -> pygame.Surface:
        surf = pygame.Surface((s, s), pygame.SRCALPHA)
        col = {"SIEBEN": (220, 35, 35), "BAR": (230, 178, 52), "STERN": (60, 190, 255),
               "GLOCKE": (245, 196, 48), "ZITRONE": (250, 224, 52), "KIRSCHE": (215, 25, 45)}.get(name, (240, 200, 80))
        pygame.draw.circle(surf, col, (s // 2, s // 2), int(s * 0.4))
        pygame.draw.circle(surf, BRASS_LIGHT, (s // 2, s // 2), int(s * 0.4), max(2, s // 24))
        lbl = self._gold_text(self.f_label, name[:3], IVORY_GOLD, outline=1, shadow_dy=1)
        surf.blit(lbl, lbl.get_rect(center=(s // 2, s // 2)))
        return surf

    # -- Partikel & Physik ---------------------------------------------------
    def _tick(self, now: float) -> float:
        dt = 0.0 if self._last_now is None else min(0.05, max(0.0, now - self._last_now))
        self._last_now = now
        u = self.u

        for d in self._dust:
            d[0] += d[2] * dt + math.sin(now * 0.9 + d[5]) * 0.6 * u * dt
            d[1] += d[3] * dt
            if d[1] < -2 * u:
                d[1] = self.h * 0.86
                d[0] = random.uniform(0, self.w)
            elif d[0] < -2 * u:
                d[0] = self.w + u
            elif d[0] > self.w + 2 * u:
                d[0] = -u

        alive_s = []
        for p in self._sparks:
            p[4] += dt
            if p[4] < p[5]:
                p[0] += p[2] * dt
                p[1] += p[3] * dt
                p[3] += p[8] * dt
                alive_s.append(p)
        self._sparks = alive_s

        alive_c = []
        for c in self._coins:
            c[4] += dt
            if c[4] < c[5] and c[1] < self.h + 8 * u:
                c[0] += c[2] * dt
                c[1] += c[3] * dt
                c[3] += 76 * u * dt
                c[6] += c[7] * dt
                alive_c.append(c)
        self._coins = alive_c
        return dt

    def _burst_sparks(self, cx: float, cy: float, count: int, speed: float,
                      colors=((255, 240, 165), (255, 196, 62), (255, 130, 32), (255, 255, 255))) -> None:
        u = self.u
        for _ in range(count):
            a = random.uniform(0, math.tau)
            v = random.uniform(0.25, 1.0) * speed
            self._sparks.append([
                cx, cy, math.cos(a) * v, math.sin(a) * v - speed * 0.22,
                0.0, random.uniform(0.45, 1.05), random.choice(colors),
                max(2, int(random.uniform(0.35, 0.85) * u)), 62 * u,
            ])

    def _spawn_coins(self, count: int, origin_x: float, origin_y: float, spread_x: float,
                     up_speed: float) -> None:
        for _ in range(count):
            self._coins.append([
                origin_x + random.uniform(-spread_x, spread_x),
                origin_y + random.uniform(-2 * self.u, 2 * self.u),
                random.uniform(-26, 26) * self.u,
                -random.uniform(0.55, 1.15) * up_speed,
                0.0, random.uniform(1.8, 3.2),
                random.uniform(0, math.tau), random.uniform(7.0, 14.0),
            ])

    @staticmethod
    def _winning_reels(symbole: tuple[str, str, str]) -> set[int]:
        a, b, c = symbole
        if a == b == c:
            return {0, 1, 2}
        if symbole.count("KIRSCHE") == 2:
            return {i for i, x in enumerate(symbole) if x == "KIRSCHE"}
        if a == b:
            return {0, 1}
        if b == c:
            return {1, 2}
        return set()

    # -- Haupt-Render-Methode ------------------------------------------------
    def draw(self, screen: pygame.Surface, slot: Slot, game: Game, now: float,
             connected: bool = True, bag_up: bool = False, sensor_missing: bool = False,
             sensor_hint: str = "", sensor_found: bool = False) -> None:
        """Zeichnet die gesamte realistische Slotmaschine (Idle, Drehen & Gewinn)."""
        u = self.u
        dt = self._tick(now)

        dreh: Dreh | None = game.dreh
        spinning = game.state == State.COUNTING and dreh is not None
        showing_result = game.state == State.RESULT and dreh is not None
        active_spin = spinning or showing_result

        if active_spin and dreh is not self._slot_id:
            self._slot_id = dreh
            self._stopped_reels = set()
            self._bang_at = -10.0
            self._hit_at = now
            self._win_burst_done = False
            self._burst_sparks(self.cx, self.payline_y, 44, 72 * u)
            self._burst_sparks(*self.spin_center, 18, 42 * u)

        t_spin = 0.0
        all_stopped = not spinning
        if active_spin and dreh is not None:
            t_spin = (now - game.state_since) if spinning else (dreh.dauer + (now - game.state_since))
            all_stopped = t_spin >= dreh.stop_zeiten[-1]

        win = bool(active_spin and dreh is not None and all_stopped and dreh.gewinn > 0)
        jackpot = bool(win and dreh is not None and dreh.art == "JACKPOT")

        if win and not self._win_burst_done and dreh is not None:
            self._win_burst_done = True
            n_coins = 38 if jackpot else (22 if dreh.faktor >= 6 else 10)
            self._spawn_coins(n_coins, self.cx, self.payline_y, self.window_rect.width * 0.34, 58 * u)
            self._burst_sparks(self.cx, self.payline_y, 65 if jackpot else 35, 92 * u)

        if win and dreh is not None and (jackpot or dreh.faktor >= 10):
            rate = 26.0 if jackpot else 12.0
            self._coin_acc += dt * rate
            while self._coin_acc >= 1.0:
                self._coin_acc -= 1.0
                self._coins.append([
                    random.uniform(self.cab_rect.left - 8 * u, self.cab_rect.right + 8 * u),
                    -4 * u, random.uniform(-6, 6) * u, random.uniform(8, 22) * u,
                    0.0, 3.6, random.uniform(0, math.tau), random.uniform(6.0, 12.0),
                ])

        # 1. Hintergrundszene (kein Boxautomat-Video mehr!)
        screen.blit(self._bg_surf, (0, 0))
        self._draw_ambient_lights(screen, now, jackpot=jackpot, win=win)

        # Sanfter Einschlag- / Einrast-Wackler für das Gehäuse
        shake_x, shake_y = 0, 0
        since_hit = now - self._hit_at
        if active_spin and since_hit < 0.20:
            amp = 1.05 * u * (1.0 - since_hit / 0.20) ** 1.5
            shake_x = int(math.sin(now * 92.0) * amp)
            shake_y = int(math.cos(now * 78.0) * amp)
        since_bang = now - self._bang_at
        if since_bang < 0.16:
            amp = 0.9 * u * (1.0 - since_bang / 0.16)
            shake_y += int(math.sin(now * 110.0) * amp)

        # 2. Walzen-Hintergrund + dezente/goldene Gewinnlinie HINTER den Symbolen
        win_reels = self._winning_reels(dreh.symbole) if (win and dreh is not None) else set()
        screen.blit(self._reel_bg_surf, (self.window_rect.left + shake_x, self.window_rect.top + shake_y))
        self._draw_payline(screen, now, win=win, jackpot=jackpot, shake_x=shake_x, shake_y=shake_y)

        # 3. Die 3 Walzen mit echten 3D-Symbolen & Trommel-Schattierung
        suspense_active = False
        for i in range(3):
            if active_spin and dreh is not None:
                pos, stopped = walzen_position(dreh, i, t_spin)
                if stopped and i not in self._stopped_reels:
                    self._stopped_reels.add(i)
                    self._bang_at = now
                    rc = self.reel_rects[i]
                    self._burst_sparks(rc.centerx, self.payline_y, 20, 48 * u)
                prev, _ = walzen_position(dreh, i, t_spin - 1.0 / 60.0)
                fast = abs(pos - prev) * 60.0 > 8.5
                suspense = (i == 2 and not stopped and dreh.symbole[0] == dreh.symbole[1]
                            and t_spin > dreh.stop_zeiten[1])
                if suspense:
                    suspense_active = True
            else:
                pos = float(slot.positionen[i])
                fast = False
                suspense = False

            rect = self.reel_rects[i].move(shake_x, shake_y)
            self._draw_reel(screen, rect, i, pos, fast, now,
                            highlight=(i in win_reels), suspense=suspense)

        # Glasglanz über dem Walzenfenster
        screen.blit(self._reel_glass_surf, (self.window_rect.left + shake_x, self.window_rect.top + shake_y))

        # 4. Gehäuse-Rahmen, Marquee, Wappen, Paytable & Konsole
        screen.blit(self._cabinet_surf, (shake_x, shake_y))

        # 5. Warme Glühbirnen-Lauflichter rund ums Gehäuse
        self._draw_marquee_bulbs(screen, now, spinning=spinning, suspense=suspense_active,
                                 win=win, jackpot=jackpot, shake_x=shake_x, shake_y=shake_y)

        # 6. Werte in der unteren Konsole (MÜNZEN, EINSATZ, GEWINN) + runder SPIN/HAUEN-Knopf
        self._draw_console_hud(screen, slot, dreh, active_spin, all_stopped, t_spin, now,
                               bag_up=bag_up, sensor_missing=sensor_missing,
                               shake_x=shake_x, shake_y=shake_y)

        # 7. Gewinn-Banner / Hinweise
        self._draw_banners(screen, game, dreh, active_spin, all_stopped, t_spin, now,
                           bag_up=bag_up, sensor_missing=sensor_missing, sensor_hint=sensor_hint,
                           shake_x=shake_x, shake_y=shake_y)

        # 8. Dezenter Hardware-Status oben rechts (falls USB/Sensor-Meldung aktiv)
        self._draw_status_pill(screen, now, connected=connected, sensor_missing=sensor_missing,
                               sensor_found=sensor_found, bag_up=bag_up)

        # 9. Partikel: Funken & 3D-Goldmünzen
        self._draw_particles(screen)

        # 10. Kurzer warmer Gold-Blitz beim Schlag
        if spinning and since_hit < 0.14:
            self._flash.set_alpha(int(135 * (1.0 - since_hit / 0.14)))
            screen.blit(self._flash, (0, 0))

    # -- Teil-Renderer -------------------------------------------------------
    def _draw_ambient_lights(self, screen: pygame.Surface, now: float,
                             jackpot: bool, win: bool) -> None:
        """Schwebende goldene Staubpartikel & weicher Bühnen-Lichthof bei Gewinn."""
        if win:
            g = self._stage_jp_glow if jackpot else self._stage_win_glow
            screen.blit(g, g.get_rect(center=self.window_rect.center),
                        special_flags=pygame.BLEND_RGB_ADD)

        for x, y, _vx, _vy, size_k, phase in self._dust:
            twinkle = 0.5 + 0.5 * math.sin(now * 2.2 + phase)
            r = max(1, int(size_k * self.u * 0.24))
            g = self._dust_glows[1 if twinkle > 0.55 else 0]
            screen.blit(g, g.get_rect(center=(int(x), int(y))), special_flags=pygame.BLEND_RGB_ADD)
            pygame.draw.circle(screen, (255, 236, 172), (int(x), int(y)), r)

    def _draw_reel(self, screen: pygame.Surface, rect: pygame.Rect, walze: int, pos: float,
                   fast: bool, now: float, highlight: bool, suspense: bool) -> None:
        band = WALZEN[walze]
        n = len(band)
        old_clip = screen.get_clip()
        screen.set_clip(rect)

        if suspense:
            pulse = 0.55 + 0.45 * math.sin(now * 16.0)
            ov = pygame.Surface(rect.size, pygame.SRCALPHA)
            ov.fill((255, 160, 24, int(52 * pulse)))
            screen.blit(ov, rect.topleft)

        base = math.floor(pos)
        for j in range(base - 2, base + 3):
            offset_cells = pos - j
            y = rect.centery + offset_cells * self.cell
            if y < rect.top - self.cell or y > rect.bottom + self.cell:
                continue
            sym_name = band[j % n]
            is_center = highlight and abs(offset_cells) < 0.25

            # Weicher runder Gold-Heiligenschein hinter dem gewinnenden Symbol
            if is_center:
                idx = int((0.5 + 0.5 * math.sin(now * 7.5)) * (len(self._sym_win_glows) - 0.01))
                glow = self._sym_win_glows[idx]
                screen.blit(glow, glow.get_rect(center=(rect.centerx, int(y))),
                            special_flags=pygame.BLEND_RGB_ADD)

            sym = self._symbol_surface(sym_name, self.sym_size, blur=fast)

            dist_frac = abs(offset_cells) / 1.45
            if is_center:
                scale = 1.0 + 0.08 * (0.5 + 0.5 * math.sin(now * 7.5))
                sym = pygame.transform.smoothscale(
                    sym, (int(sym.get_width() * scale), int(sym.get_height() * scale))
                )
            elif not fast and dist_frac > 0.35:
                vy = max(0.76, 1.0 - 0.16 * min(dist_frac, 1.1))
                vx = max(0.90, 1.0 - 0.07 * min(dist_frac, 1.1))
                sym = pygame.transform.smoothscale(
                    sym, (max(8, int(sym.get_width() * vx)), max(8, int(sym.get_height() * vy)))
                )

            screen.blit(sym, sym.get_rect(center=(rect.centerx, int(y))))

            if not fast:
                ly = int(y + self.cell / 2)
                pygame.draw.line(screen, (64, 40, 22), (rect.left + 8, ly), (rect.right - 8, ly), 1)

        # Zylindrische 3D-Trommel-Schattierung oben/unten
        screen.blit(self._reel_shade_surf, rect.topleft)

        # Leuchtender Doppel-Goldrahmen um gewinnendes Symbol bzw. spannende 3. Walze
        if highlight:
            cell_r = pygame.Rect(0, 0, rect.width - int(1.0 * self.u), int(self.cell * 0.96))
            cell_r.center = rect.center
            pulse = 0.65 + 0.35 * math.sin(now * 10.0)
            col = (255, int(204 + 46 * pulse), int(68 + 86 * pulse))
            pygame.draw.rect(screen, col, cell_r, width=max(3, int(0.45 * self.u)),
                             border_radius=int(1.0 * self.u))
            pygame.draw.rect(screen, (255, 250, 215), cell_r.inflate(-5, -5),
                             width=max(1, int(0.16 * self.u)), border_radius=int(0.8 * self.u))
        elif suspense:
            pulse = 0.5 + 0.5 * math.sin(now * 16.0)
            col = (255, int(165 + 75 * pulse), 40)
            pygame.draw.rect(screen, col, rect.inflate(-4, -4), width=max(3, int(0.45 * self.u)),
                             border_radius=int(0.5 * self.u))

        screen.set_clip(old_clip)

    def _draw_payline(self, screen: pygame.Surface, now: float, win: bool, jackpot: bool,
                      shake_x: int, shake_y: int) -> None:
        """Gewinnlinie liegt hinter den Symbolen, damit 7-7-7 und BAR kristallklar bleiben."""
        wr = self.window_rect.move(shake_x, shake_y)
        py = self.payline_y + shake_y
        if win:
            pulse = 0.72 + 0.28 * math.sin(now * (12.0 if jackpot else 8.0))
            beam_h = max(8, int(2.6 * self.u))
            beam = pygame.Surface((wr.width, beam_h), pygame.SRCALPHA)
            pygame.draw.rect(beam, (255, 186, 42, int(72 * pulse)), (0, 0, wr.width, beam_h))
            core_h = max(3, int(0.55 * self.u))
            pygame.draw.rect(beam, (255, 236, 154, int(185 * pulse)),
                             (0, (beam_h - core_h) // 2, wr.width, core_h))
            screen.blit(beam, (wr.left, py - beam_h // 2))
        else:
            line = pygame.Surface((wr.width, 2), pygame.SRCALPHA)
            line.fill((255, 210, 96, 42))
            screen.blit(line, (wr.left, py - 1))

    def _draw_marquee_bulbs(self, screen: pygame.Surface, now: float, spinning: bool,
                            suspense: bool, win: bool, jackpot: bool,
                            shake_x: int, shake_y: int) -> None:
        r_bulb = max(2, int(0.42 * self.u))
        speed = 14.0 if (jackpot or suspense) else (9.0 if (spinning or win) else 2.8)
        phase = now * speed
        n_glow = len(self._bulb_glows)
        for idx, (bx, by) in enumerate(self.bulbs):
            px, py = int(bx + shake_x), int(by + shake_y)
            if jackpot:
                lit = 0.5 + 0.5 * math.sin(phase + idx * 0.9)
            elif win:
                lit = 1.0 if (idx + int(phase)) % 2 == 0 else 0.35
            elif spinning or suspense:
                lit = 0.25 + 0.75 * max(0.0, math.sin(phase - idx * 0.55))
            else:
                lit = 0.42 + 0.58 * (0.5 + 0.5 * math.sin(phase - idx * 0.42))

            # Weicher runder Lichtschein zuerst
            g_idx = min(n_glow - 1, max(0, int(lit * n_glow)))
            glow = self._bulb_glows[g_idx]
            screen.blit(glow, glow.get_rect(center=(px, py)), special_flags=pygame.BLEND_RGB_ADD)

            # Glühbirnen-Fassung & warme Glaskugel
            pygame.draw.circle(screen, (62, 36, 12), (px, py), r_bulb + 1)
            col = (int(165 + 90 * lit), int(112 + 132 * lit), int(44 + 156 * lit))
            pygame.draw.circle(screen, col, (px, py), r_bulb)
            if lit > 0.6:
                pygame.draw.circle(screen, (255, 252, 230), (px, py), max(1, r_bulb // 2))

    def _draw_console_hud(self, screen: pygame.Surface, slot: Slot, dreh: Dreh | None,
                          active_spin: bool, all_stopped: bool, t_spin: float, now: float,
                          bag_up: bool, sensor_missing: bool,
                          shake_x: int, shake_y: int) -> None:
        u = self.u

        if active_spin and dreh is not None:
            base_coins = dreh.muenzen - dreh.gewinn
            if all_stopped:
                k = _ease_out((t_spin - dreh.stop_zeiten[-1]) / 0.85)
                coins_val = int(round(base_coins + dreh.gewinn * k))
                win_val = int(round(dreh.gewinn * k))
            else:
                coins_val = base_coins
                win_val = 0
            bet_val = dreh.einsatz
            bet_text = str(bet_val)
            win_text = str(win_val)
        else:
            coins_val = slot.muenzen
            bet_val = dreh.einsatz if dreh is not None else 0
            bet_text = f"1–{slot.max_einsatz}" if bet_val == 0 else str(bet_val)
            win_val = dreh.gewinn if (dreh is not None and dreh.gewinn > 0) else 0
            win_text = str(win_val) if win_val else "0"

        entries = (
            ("MÜNZEN", str(coins_val), GOLD_BRIGHT),
            ("EINSATZ", bet_text, IVORY_GOLD),
            ("GEWINN", win_text, EMERALD_WIN if (active_spin and all_stopped and dreh and dreh.gewinn > 0) else GOLD_WARM),
        )

        for idx, (label, val_str, grad) in enumerate(entries):
            box = self.hud_boxes[idx].move(shake_x, shake_y)
            lbl = self._gold_text(self.f_label, label, IVORY_GOLD, outline=1, shadow_dy=1)
            screen.blit(lbl, lbl.get_rect(midtop=(box.centerx, box.top + int(0.62 * u))))

            val_y = box.centery + int(1.0 * u)
            if idx == 1:
                val_y = box.centery + int(0.32 * u)
                pips = max(1, slot.max_einsatz)
                pip_gap = min(2.0 * u, (box.width - 3 * u) / pips)
                px0 = box.centerx - (pips - 1) * pip_gap / 2
                py_pip = box.bottom - int(1.05 * u)
                pr = max(2, int(0.42 * u))
                for p in range(pips):
                    lit_pip = (p < bet_val) if bet_val > 0 else False
                    px = int(px0 + p * pip_gap)
                    pygame.draw.circle(screen, (52, 32, 16), (px, py_pip), pr + 1)
                    if lit_pip:
                        c_pip = (255, 206, 62) if p < pips - 1 else (255, 86, 42)
                        pygame.draw.circle(screen, c_pip, (px, py_pip), pr)
                        pygame.draw.circle(screen, (255, 248, 210), (px - 1, py_pip - 1), max(1, pr // 2))
                    else:
                        pygame.draw.circle(screen, (76, 52, 28), (px, py_pip), pr)

            val_surf = self._gold_text(self.f_value, val_str, grad, outline=2, shadow_dy=2)
            max_vw = box.width - int(2.2 * u)
            if idx == 0 and self._mini_coin is not None:
                max_vw -= self._mini_coin.get_width() + int(0.8 * u)
            if val_surf.get_width() > max_vw:
                k = max_vw / max(val_surf.get_width(), 1)
                val_surf = pygame.transform.smoothscale(
                    val_surf, (max(8, int(max_vw)), max(10, int(val_surf.get_height() * k)))
                )
            if idx == 0 and self._mini_coin is not None:
                gap_c = int(0.65 * u)
                total_w = self._mini_coin.get_width() + gap_c + val_surf.get_width()
                sx = int(box.centerx - total_w / 2)
                screen.blit(self._mini_coin, self._mini_coin.get_rect(midleft=(sx, val_y)))
                screen.blit(val_surf, val_surf.get_rect(midleft=(sx + self._mini_coin.get_width() + gap_c, val_y)))
            else:
                screen.blit(val_surf, val_surf.get_rect(center=(box.centerx, val_y)))

        self._draw_spin_medallion(screen, now, active_spin=active_spin, all_stopped=all_stopped,
                                  dreh=dreh, bag_up=bag_up, sensor_missing=sensor_missing,
                                  shake_x=shake_x, shake_y=shake_y)

    def _draw_spin_medallion(self, screen: pygame.Surface, now: float, active_spin: bool,
                             all_stopped: bool, dreh: Dreh | None, bag_up: bool,
                             sensor_missing: bool, shake_x: int, shake_y: int) -> None:
        cx, cy = self.spin_center[0] + shake_x, self.spin_center[1] + shake_y
        r = self.spin_r
        u = self.u
        ready = (not active_spin or all_stopped) and not bag_up and not sensor_missing

        # Weicher runder pulsierender Lichthof im Bereit-Zustand
        if ready:
            idx = int((0.5 + 0.5 * math.sin(now * 3.6)) * (len(self._spin_glows) - 0.01))
            g = self._spin_glows[idx]
            screen.blit(g, g.get_rect(center=(cx, cy)), special_flags=pygame.BLEND_RGB_ADD)

        if sensor_missing:
            disc = self._spin_discs["err"]
        elif bag_up:
            disc = self._spin_discs["bag"]
        elif active_spin and not all_stopped:
            disc = self._spin_discs["spin"]
        else:
            disc = self._spin_discs["ready_hi" if math.sin(now * 3.6) > 0.25 else "ready"]
        screen.blit(disc, disc.get_rect(center=(cx, cy)))

        # Laufender Glanzpunkt am Goldrand beim Drehen
        if active_spin and not all_stopped:
            ang = now * 8.5
            gx = cx + math.cos(ang) * (r * 0.90)
            gy = cy + math.sin(ang) * (r * 0.90)
            glow = self._bulb_glows[-1]
            screen.blit(glow, glow.get_rect(center=(int(gx), int(gy))), special_flags=pygame.BLEND_RGB_ADD)
            pygame.draw.circle(screen, (255, 252, 224), (int(gx), int(gy)), max(3, int(0.45 * u)))

        if sensor_missing:
            top_t, sub_t = "KEIN", "SENSOR"
        elif bag_up:
            top_t, sub_t = "BAG", "RUNTER"
        elif active_spin and not all_stopped:
            top_t, sub_t = "DREHT", "VIEL GLÜCK"
        elif active_spin and all_stopped and dreh is not None and dreh.gewinn > 0:
            top_t, sub_t = f"+{dreh.gewinn}", "HAUEN!"
        else:
            top_t, sub_t = "HAUEN!", "ZUM DREHEN"

        ir = int(r * 0.80)
        main_s = self._gold_text(self.f_spin, top_t, IVORY_GOLD if not sensor_missing else None,
                                 color=(255, 238, 220), outline=2, shadow_dy=2)
        if main_s.get_width() > ir * 1.72:
            k = (ir * 1.72) / main_s.get_width()
            main_s = pygame.transform.smoothscale(main_s, (int(ir * 1.72), max(8, int(main_s.get_height() * k))))
        sub_s = self._gold_text(self.f_spin_sub, sub_t, GOLD_WARM, outline=1, shadow_dy=1)
        screen.blit(main_s, main_s.get_rect(center=(cx, cy - int(0.85 * u))))
        screen.blit(sub_s, sub_s.get_rect(center=(cx, cy + int(1.85 * u))))

    def _draw_banners(self, screen: pygame.Surface, game: Game, dreh: Dreh | None,
                      active_spin: bool, all_stopped: bool, t_spin: float, now: float,
                      bag_up: bool, sensor_missing: bool, sensor_hint: str,
                      shake_x: int, shake_y: int) -> None:
        u = self.u
        cx = int(self.cx + shake_x)

        if active_spin and dreh is not None and dreh.aufgefuellt and t_spin < dreh.dauer + 2.6:
            self._draw_ribbon(screen, cx, self.window_rect.top + int(3.2 * u) + shake_y,
                              "PLEITE – NEUE MÜNZEN AUFGEFÜLLT!", GOLD_WARM, small=True)

        if not active_spin:
            if sensor_missing:
                msg = sensor_hint or "SENSOR NICHT ERKANNT – KABEL PRÜFEN"
                self._draw_ribbon(screen, cx, self.window_rect.bottom - int(3.6 * u),
                                  msg, RUBY_FIRE, small=True)
            elif bag_up:
                self._draw_ribbon(screen, cx, self.window_rect.bottom - int(3.6 * u),
                                  "SACK RUNTERLASSEN ZUM SPIELEN", SILVER_METAL, small=True)
            else:
                alpha = int(175 + 65 * (0.5 + 0.5 * math.sin(now * 2.6)))
                self._draw_ribbon(screen, cx, self.window_rect.bottom - int(3.3 * u),
                                  "SCHLAG AUF DEN SACK – STÄRKER = HÖHERER EINSATZ",
                                  IVORY_GOLD, small=True, alpha=alpha)
            return

        if not all_stopped or dreh is None:
            return

        since = max(0.0, t_spin - dreh.stop_zeiten[-1])
        banner_y = self.window_rect.bottom - int(5.4 * u) + shake_y

        if dreh.gewinn > 0:
            title_txt, grad = WIN_TITLES.get(dreh.art, (dreh.art or "GEWINN!", GOLD_BRIGHT))
            is_jackpot = dreh.art == "JACKPOT"
            font = self.f_banner_big if is_jackpot else self.f_banner
            txt = self._gold_text(font, title_txt, grad, outline=max(3, int(0.45 * u)),
                                  shadow_dy=max(3, int(0.35 * u)))
            pop = _ease_out_back(since / 0.38)
            pulse = 1.0 + (0.045 if is_jackpot else 0.025) * math.sin(now * (8.0 if is_jackpot else 5.0))
            scale = max(0.2, pop * pulse)
            tw = max(10, int(txt.get_width() * scale))
            th = max(10, int(txt.get_height() * scale))
            txt_s = pygame.transform.smoothscale(txt, (tw, th))

            pad_x, pad_y = int(4.6 * u * scale), int(1.3 * u * scale)
            pill = pygame.Rect(0, 0, tw + 2 * pad_x, th + 2 * pad_y)
            pill.center = (cx, banner_y)
            band = pygame.Surface(pill.size, pygame.SRCALPHA)
            pygame.draw.rect(band, (24, 10, 5, 232), (0, 0, *pill.size), border_radius=int(1.4 * u))
            pygame.draw.rect(band, (238, 182, 62, 255), (0, 0, *pill.size),
                             width=max(2, int(0.36 * u)), border_radius=int(1.4 * u))
            pygame.draw.rect(band, (255, 246, 200, 215),
                             pygame.Rect(5, 5, pill.width - 10, pill.height - 10),
                             width=1, border_radius=int(1.0 * u))
            rv = max(2.2, 0.42 * u)
            for rx, ry in ((1.4 * u, 1.4 * u), (pill.width - 1.4 * u, 1.4 * u),
                           (1.4 * u, pill.height - 1.4 * u), (pill.width - 1.4 * u, pill.height - 1.4 * u)):
                _draw_rivet(band, rx, ry, rv)
            screen.blit(band, pill.topleft)
            screen.blit(txt_s, txt_s.get_rect(center=pill.center))
        else:
            self._draw_ribbon(screen, cx, self.window_rect.bottom - int(3.3 * u) + shake_y,
                              "KEIN TREFFER – NOCHMAL HAUEN!", SILVER_METAL, small=True)

        if game.state == State.RESULT:
            left = 1.0 - game.progress(now)
            bar_w = int(self.console_rect.width * 0.72 * left)
            if bar_w > 2:
                bar_y = self.console_rect.bottom + int(1.2 * u)
                pygame.draw.rect(screen, (230, 174, 58),
                                 (int(cx - bar_w / 2), bar_y, bar_w, max(2, int(0.32 * u))),
                                 border_radius=2)

    def _draw_ribbon(self, screen: pygame.Surface, cx: int, cy: int, text: str,
                     gradient, small: bool = True, alpha: int = 235) -> None:
        u = self.u
        font = self.f_sub if small else self.f_marquee
        txt = self._gold_text(font, text, gradient, outline=max(1, int(0.2 * u)), shadow_dy=1)
        pad_x, pad_y = int(2.6 * u), int(0.8 * u)
        rw = min(self.window_rect.width - int(2 * u), txt.get_width() + 2 * pad_x)
        if txt.get_width() > rw - 2 * pad_x:
            k = (rw - 2 * pad_x) / max(txt.get_width(), 1)
            txt = pygame.transform.smoothscale(txt, (max(8, int(txt.get_width() * k)),
                                                     max(8, int(txt.get_height() * k))))
        rh = txt.get_height() + 2 * pad_y
        surf = pygame.Surface((rw, rh), pygame.SRCALPHA)
        pygame.draw.rect(surf, (20, 10, 6, min(218, alpha)), (0, 0, rw, rh), border_radius=int(0.9 * u))
        pygame.draw.rect(surf, (212, 158, 56, alpha), (0, 0, rw, rh),
                         width=max(1, int(0.18 * u)), border_radius=int(0.9 * u))
        surf.blit(txt, txt.get_rect(center=(rw // 2, rh // 2)))
        screen.blit(surf, surf.get_rect(center=(cx, cy)))

    def _draw_status_pill(self, screen: pygame.Surface, now: float, connected: bool,
                          sensor_missing: bool, sensor_found: bool, bag_up: bool) -> None:
        status = None
        if not connected:
            status = ("KEIN USB", (235, 62, 52))
        elif sensor_missing:
            status = ("KEIN SENSOR", (235, 62, 52))
        elif bag_up:
            status = ("BAG OBEN", (105, 210, 255))
        elif sensor_found:
            status = ("SENSOR OK", (84, 232, 118))
        if not status:
            return
        u = self.u
        label, col = status
        txt = self._gold_text(self.f_status, label, color=col, outline=1, shadow_dy=1)
        pw = txt.get_width() + int(4.4 * u)
        ph = txt.get_height() + int(1.3 * u)
        pill = pygame.Surface((pw, ph), pygame.SRCALPHA)
        pygame.draw.rect(pill, (20, 10, 6, 210), (0, 0, pw, ph), border_radius=int(0.8 * u))
        pygame.draw.rect(pill, (*col, 210), (0, 0, pw, ph), width=max(1, int(0.18 * u)),
                         border_radius=int(0.8 * u))
        if col[1] > 180 or int(now * 2) % 2 == 0:
            pygame.draw.circle(pill, col, (int(1.6 * u), ph // 2), max(3, int(0.55 * u)))
        pill.blit(txt, txt.get_rect(midleft=(int(2.8 * u), ph // 2)))
        screen.blit(pill, (self.w - pw - int(2.2 * u), int(2.0 * u)))

    def _draw_particles(self, screen: pygame.Surface) -> None:
        for x, y, _vx, _vy, age, life, col, size, _g in self._sparks:
            s = max(1, int(size * (1.0 - 0.65 * age / life)))
            pygame.draw.circle(screen, col, (int(x), int(y)), s)
        n = len(self._coin_frames)
        for x, y, _vx, _vy, _age, _life, phase, _omega in self._coins:
            frame = self._coin_frames[int(phase * 2.0) % n]
            screen.blit(frame, frame.get_rect(center=(int(x), int(y))))
