"""Highscore-Liste als JSON, mit Namen und Monat.

Dateiformat:
    {"monat": "2026-12", "eintraege": [{"id": "...", "score": 640, "date": "12.12.2026", "name": "OLLI"}]}
Die alte Form (nur die Liste der Einträge) wird weiterhin gelesen.

Beim Zurücksetzen (per Ted oder zum Monatswechsel) wird die alte Liste nach
<ordner>/highscore_archiv/<monat>.json verschoben, verloren geht also nichts.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
import unicodedata
from datetime import date
from pathlib import Path

log = logging.getLogger(__name__)

NAME_LEN = 10
_UMLAUTE = str.maketrans({"Ä": "AE", "Ö": "OE", "Ü": "UE", "ß": "SS"})


def clean_name(name: object) -> str:
    """Name so, wie ihn die Arcade-Schrift zeigen kann: A-Z, 0-9, Leerzeichen, höchstens 10 Zeichen."""
    text = unicodedata.normalize("NFC", str(name or "")).upper().translate(_UMLAUTE)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Z0-9 ]+", "", text)
    return " ".join(text.split())[:NAME_LEN].strip()


def month_of(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


class Highscores:
    def __init__(self, path: Path, size: int = 10, today: date | None = None):
        self.path = Path(path)
        self.size = size
        self._ids = 0
        self.last_id: str | None = None
        self.month, self.entries = self._load(today or date.today())

    def _load(self, today: date) -> tuple[str, list[dict]]:
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return month_of(today), []
        except (OSError, json.JSONDecodeError) as e:
            log.error("Highscores konnten nicht gelesen werden (%s) – starte leer", e)
            return month_of(today), []
        month = month_of(today)          # alte Datei ohne Monat: gilt als dieser Monat
        if isinstance(data, dict):
            if isinstance(data.get("monat"), str) and re.fullmatch(r"\d{4}-\d{2}", data["monat"]):
                month = data["monat"]
            data = data.get("eintraege", [])
        if not isinstance(data, list):
            return month, []
        entries = []
        for i, e in enumerate(data):
            if not (isinstance(e, dict) and isinstance(e.get("score"), (int, float)) and e["score"] > 0):
                continue
            entries.append({"id": str(e.get("id") or f"alt-{i}"), "score": int(e["score"]),
                            "date": str(e.get("date", "---")), "name": clean_name(e.get("name"))})
        return month, sorted(entries, key=lambda e: e["score"], reverse=True)[: self.size]

    @property
    def best(self) -> int:
        return self.entries[0]["score"] if self.entries else 0

    def rank_for(self, score: int) -> int | None:
        """Platz (1-basiert), den der Score bekäme, oder None wenn nicht in der Liste."""
        rank = 1 + sum(1 for e in self.entries if e["score"] >= score)
        return rank if rank <= self.size else None

    def add(self, score: int) -> int | None:
        """Trägt den Score ein, speichert und gibt den Platz zurück. Die id steht danach in last_id."""
        rank = self.rank_for(score)
        self.last_id = None
        if rank is None:
            return None
        self._ids += 1
        self.last_id = f"{int(time.time())}-{self._ids}"
        self.entries.insert(rank - 1, {"id": self.last_id, "score": int(score),
                                       "date": time.strftime("%d.%m.%Y"), "name": ""})
        self.entries = self.entries[: self.size]
        self._save()
        return rank

    def entry(self, entry_id: str | None) -> dict | None:
        return next((e for e in self.entries if entry_id and e["id"] == entry_id), None)

    def rank_of(self, entry_id: str | None) -> int | None:
        return next((i + 1 for i, e in enumerate(self.entries) if entry_id and e["id"] == entry_id), None)

    def set_name(self, entry_id: str | None, name: str) -> dict | None:
        """Gibt dem Eintrag einen Namen. Gibt den Eintrag zurück oder None (nicht gefunden / leerer Name)."""
        e = self.entry(entry_id)
        name = clean_name(name)
        if e is None or not name:
            return None
        e["name"] = name
        self._save()
        return e

    def reset(self, today: date | None = None) -> None:
        """Leert die Liste. Die alte kommt ins Archiv."""
        if self.entries:
            self._write(self.path.parent / "highscore_archiv" / f"{self.month}.json",
                        self._data(), keep_existing=True)
        self.entries = []
        self.month = month_of(today or date.today())
        self._save()
        log.info("Highscores zurückgesetzt (neuer Monat %s)", self.month)

    def new_month(self, today: date | None = None) -> bool:
        """True, wenn die Liste aus einem früheren Monat stammt."""
        return month_of(today or date.today()) != self.month

    def as_dict(self) -> dict:
        """Für Ted: Monat und die Liste mit Plätzen."""
        return {"monat": self.month,
                "eintraege": [{"platz": i + 1, "punkte": e["score"], "name": e["name"],
                               "datum": e["date"], "id": e["id"]} for i, e in enumerate(self.entries)]}

    def _data(self) -> dict:
        return {"monat": self.month, "eintraege": self.entries}

    def _save(self) -> None:
        self._write(self.path, self._data())

    def _write(self, path: Path, data: dict, keep_existing: bool = False) -> None:
        # atomar schreiben: Stromausfall darf die Datei nicht zerstören
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if keep_existing and path.exists():     # zweiter Reset im selben Monat: nichts überschreiben
                path = path.with_name(f"{path.stem}_{time.strftime('%Y%m%d-%H%M%S')}.json")
            fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError as e:
            log.error("Highscores konnten nicht gespeichert werden (%s): %s", path, e)
