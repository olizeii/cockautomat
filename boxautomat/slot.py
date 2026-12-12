"""Slotmaschine: drei Walzen, jeder Schlag ist ein Dreh. Ohne Grafik, damit es testbar ist.

Je fester der Schlag, desto höher der Einsatz (1 bis max_einsatz Münzen). Die Münzen
gehören dem ganzen Automaten. Sind sie weg, füllt der nächste Schlag wieder auf.
Modus, Münzen und bester Gewinn liegen in data/slot.json und überstehen einen Neustart.

Auszahlung (Vielfaches vom Einsatz), Rückfluss etwa 92 %, Treffer bei etwa 40 % der Drehs:
    7 7 7 = 100 (1 zu 1331)  BAR = 40  STERN = 20  GLOCKE = 12  ZITRONE = 6  KIRSCHE = 5
    zwei Kirschen irgendwo = 2, sonst zwei gleiche nebeneinander = 1 (Einsatz zurück)
"""
from __future__ import annotations

import json
import logging
import math
import os
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

MODI = ("boxen", "slot")

# Symbol: wie oft es auf jeder Walze steht
GEWICHTE = {"KIRSCHE": 6, "ZITRONE": 5, "GLOCKE": 4, "STERN": 3, "BAR": 2, "SIEBEN": 2}
SYMBOLE = tuple(GEWICHTE)
DREIER = {"SIEBEN": 100, "BAR": 40, "STERN": 20, "GLOCKE": 12, "ZITRONE": 6, "KIRSCHE": 5}

# Wann die Walzen nach dem Schlag stehen bleiben (Sekunden). Zack, zack, zack.
STOPS = (1.0, 1.6, 2.2)
SPANNUNG = 1.1          # so viel länger dreht die letzte Walze, wenn die ersten zwei gleich sind
NACHFEDERN = 0.35       # so lange federt eine Walze nach dem Stopp nach


def _walze(seed: int) -> tuple[str, ...]:
    """Feste Reihenfolge der Symbole auf einer Walze (jede Walze anders gemischt)."""
    band = [s for s, n in GEWICHTE.items() for _ in range(n)]
    random.Random(seed).shuffle(band)
    return tuple(band)


WALZEN = tuple(_walze(1977 + i) for i in range(3))


def auszahlung(symbole: tuple[str, str, str]) -> tuple[int, str]:
    """Vielfaches des Einsatzes und Art des Gewinns ("" = nichts)."""
    a, b, c = symbole
    if a == b == c:
        return DREIER[a], "JACKPOT" if a == "SIEBEN" else "DREI GLEICHE"
    if symbole.count("KIRSCHE") == 2:
        return 2, "ZWEI KIRSCHEN"
    if a == b or b == c:
        return 1, "EINSATZ ZURUECK"
    return 0, ""


def einsatz_aus_schlag(score: int, max_score: int, max_einsatz: int) -> int:
    """Schlagkraft -> Einsatz: 1 Münze für einen Klaps, max_einsatz für einen Volltreffer."""
    frac = min(max(score / max(max_score, 1), 0.0), 1.0)
    return min(max_einsatz, 1 + int(frac * max_einsatz))


@dataclass(frozen=True)
class Dreh:
    starts: tuple[int, int, int]        # Position jeder Walze vor dem Dreh
    stops: tuple[int, int, int]         # Position danach (Index ins Band)
    symbole: tuple[str, str, str]       # was auf der Gewinnlinie steht
    stop_zeiten: tuple[float, float, float]
    einsatz: int
    faktor: int
    art: str                            # "JACKPOT", "DREI GLEICHE", ... oder ""
    gewinn: int
    muenzen: int                        # Stand nach dem Dreh
    aufgefuellt: bool                   # vorher pleite, frisch aufgefüllt
    schlag: int                         # Punkte des Schlags (bestimmen den Einsatz)

    @property
    def dauer(self) -> float:
        return self.stop_zeiten[-1] + NACHFEDERN

    def as_dict(self) -> dict[str, Any]:
        """Für Ted (MQTT ted/boxautomat/slot)."""
        return {"walzen": list(self.symbole), "einsatz": self.einsatz, "faktor": self.faktor,
                "art": self.art.lower().replace(" ", "_"), "gewinn": self.gewinn,
                "muenzen": self.muenzen, "jackpot": self.art == "JACKPOT",
                "aufgefuellt": self.aufgefuellt, "schlag": self.schlag}


class Slot:
    def __init__(self, path: Path, start_muenzen: int = 100, max_einsatz: int = 5,
                 start_modus: str = "boxen", rng: random.Random | None = None):
        self.path = Path(path)
        self.start_muenzen = max(1, start_muenzen)
        self.max_einsatz = max(1, max_einsatz)
        self.rng = rng or random.Random()
        self.modus = start_modus if start_modus in MODI else "boxen"
        self.muenzen = self.start_muenzen
        self.bester_gewinn = 0
        self.drehs = 0
        self.positionen = [0, 0, 0]
        self._load()

    # -- Speichern ------------------------------------------------------------
    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError) as e:
            log.warning("Slot-Stand %s unlesbar (%s) – fange neu an", self.path, e)
            return
        if not isinstance(data, dict):
            return
        if data.get("modus") in MODI:
            self.modus = data["modus"]
        for key in ("muenzen", "bester_gewinn", "drehs"):
            if isinstance(data.get(key), int) and data[key] >= 0:
                setattr(self, key, data[key])
        pos = data.get("positionen")
        if isinstance(pos, list) and len(pos) == 3 and all(isinstance(p, int) for p in pos):
            self.positionen = [p % len(w) for p, w in zip(pos, WALZEN)]

    def _save(self) -> None:
        data = {"modus": self.modus, "muenzen": self.muenzen, "bester_gewinn": self.bester_gewinn,
                "drehs": self.drehs, "positionen": self.positionen}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as e:
            log.error("Slot-Stand nicht gespeichert: %s", e)

    # -- Bedienung ------------------------------------------------------------
    @property
    def aktiv(self) -> bool:
        return self.modus == "slot"

    def set_modus(self, modus: str) -> bool:
        """Gibt True zurück, wenn sich der Modus geändert hat."""
        if modus not in MODI or modus == self.modus:
            return False
        self.modus = modus
        self._save()
        log.info("Modus: %s", modus)
        return True

    def auffuellen(self) -> None:
        self.muenzen = self.start_muenzen
        self._save()

    def drehen(self, score: int, max_score: int) -> Dreh:
        aufgefuellt = self.muenzen <= 0
        if aufgefuellt:
            self.muenzen = self.start_muenzen
        einsatz = min(einsatz_aus_schlag(score, max_score, self.max_einsatz), self.muenzen)
        starts = tuple(self.positionen)
        stops = tuple(self.rng.randrange(len(w)) for w in WALZEN)
        symbole = tuple(w[i] for w, i in zip(WALZEN, stops))
        faktor, art = auszahlung(symbole)
        gewinn = faktor * einsatz
        self.muenzen += gewinn - einsatz
        self.bester_gewinn = max(self.bester_gewinn, gewinn)
        self.drehs += 1
        self.positionen = list(stops)
        zeiten = STOPS[:2] + (STOPS[2] + (SPANNUNG if symbole[0] == symbole[1] else 0.0),)
        self._save()
        return Dreh(starts, stops, symbole, zeiten, einsatz, faktor, art, gewinn,
                    self.muenzen, aufgefuellt, int(score))

    def as_dict(self) -> dict[str, Any]:
        return {"modus": self.modus, "muenzen": self.muenzen, "bester_gewinn": self.bester_gewinn,
                "drehs": self.drehs}


def walzen_position(dreh: Dreh, walze: int, t: float) -> tuple[float, bool]:
    """Wo Walze `walze` t Sekunden nach dem Schlag steht (Bruchteil eines Feldes) und ob sie steht.

    Die Walze springt sofort auf volle Geschwindigkeit (der Schlag!) und bremst dann
    gleichmäßig ab, wie ein Glücksrad. Nach dem Stopp federt sie kurz nach.
    """
    n = len(WALZEN[walze])
    start, ziel, ende = dreh.starts[walze], dreh.stops[walze], dreh.stop_zeiten[walze]
    runden = max(2, round(4 * ende))          # etwa gleiche Drehzahl für alle Walzen
    strecke = runden * n + (ziel - start) % n
    if t < ende:
        x = max(t, 0.0) / ende
        return start + strecke * (1 - (1 - x) ** 3), False
    nach = t - ende
    feder = 0.0
    if nach < NACHFEDERN:
        k = nach / NACHFEDERN
        feder = 0.18 * (1 - k) * math.sin(k * math.tau)
    return start + strecke + feder, True
