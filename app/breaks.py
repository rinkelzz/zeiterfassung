"""Tatsächliche Pausen je Tag.

Ein Tag mit nachgetragenen Pausen ersetzt für genau diesen Tag den Standardabzug (ArbZG, fest, ab Arbeitszeit).
Eine Pause ist entweder eine Dauer („30 min“) oder ein Zeitraum („12:30–13:00“). Bei einem Zeitraum wird nur
der Teil abgezogen, der in gestempelte Arbeitszeit fällt – eine ausgestempelte Pause zählt nicht doppelt.
Ein Tag mit einem Eintrag „0 Minuten“ heißt: an diesem Tag ausdrücklich keine (weitere) Pause.
"""
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from .timeutil import day_start_utc, now_utc_str

MAX_BREAKS = 10
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _minute(value: str) -> int:
    m = _HHMM.match((value or "").strip())
    if not m:
        raise ValueError(f"Uhrzeit „{value}“ bitte als HH:MM angeben")
    return int(m.group(1)) * 60 + int(m.group(2))


def normalize(items: Sequence[dict]) -> List[Dict]:
    """Eingabe prüfen → [{start_min, end_min, minutes}]. Wirft ValueError mit verständlicher Meldung."""
    if len(items) > MAX_BREAKS:
        raise ValueError(f"Höchstens {MAX_BREAKS} Pausen pro Tag")
    out = []
    for it in items:
        start, end, minutes = it.get("start"), it.get("end"), it.get("minutes")
        if start or end:
            if not (start and end):
                raise ValueError("Bitte Beginn und Ende der Pause angeben – oder nur die Dauer")
            a, b = _minute(start), _minute(end)
            if b <= a:
                raise ValueError("Das Ende der Pause muss nach dem Beginn liegen")
            out.append({"start_min": a, "end_min": b, "minutes": b - a})
        else:
            try:
                n = int(minutes)
            except (TypeError, ValueError):
                raise ValueError("Bitte die Pausendauer in Minuten angeben")
            if not 0 <= n <= 600:
                raise ValueError("Pausendauer 0 bis 600 Minuten")
            out.append({"start_min": None, "end_min": None, "minutes": n})
    timed = sorted((x["start_min"], x["end_min"]) for x in out if x["start_min"] is not None)
    for (a1, b1), (a2, b2) in zip(timed, timed[1:]):
        if a2 < b1:
            raise ValueError("Pausen dürfen sich nicht überschneiden")
    return sorted(out, key=lambda x: (x["start_min"] is None, x["start_min"] or 0))


def hhmm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def item_out(x) -> Dict:
    start = x["start_min"]
    return {"start": hhmm(start) if start is not None else None,
            "end": hhmm(x["end_min"]) if start is not None else None,
            "minutes": x["minutes"]}


def text(items: Sequence) -> str:
    """„12:30–13:00, 15 min“ – für Anträge, Protokoll und Bericht."""
    if not items:
        return "Standard (keine nachgetragenen Pausen)"
    parts = []
    for x in items:
        x = dict(x)
        if x.get("start_min") is not None:
            parts.append(f"{hhmm(x['start_min'])}–{hhmm(x['end_min'])}")
        elif x["minutes"]:
            parts.append(f"{x['minutes']} min")
        else:
            parts.append("keine Pause")
    return ", ".join(parts)


def load(conn: sqlite3.Connection, user_id: int, d_from: date, d_to: date) -> Dict[str, List[sqlite3.Row]]:
    out: Dict[str, List[sqlite3.Row]] = {}
    for r in conn.execute("SELECT * FROM day_breaks WHERE user_id = ? AND day BETWEEN ? AND ? "
                          "ORDER BY day, start_min IS NULL, start_min, id",
                          (user_id, d_from.isoformat(), d_to.isoformat())):
        out.setdefault(r["day"], []).append(r)
    return out


def replace(conn: sqlite3.Connection, user_id: int, day: str, items: Optional[List[Dict]], actor_id: Optional[int]) -> None:
    """Pausen des Tages ersetzen; items=None → zurück zum Standard."""
    conn.execute("DELETE FROM day_breaks WHERE user_id = ? AND day = ?", (user_id, day))
    for x in items or []:
        conn.execute("INSERT INTO day_breaks(user_id, day, start_min, end_min, minutes, created_at, created_by) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (user_id, day, x["start_min"], x["end_min"], x["minutes"], now_utc_str(), actor_id))


def to_json(items: Optional[List[Dict]]) -> str:
    return json.dumps(items)


def from_json(raw: Optional[str]) -> Optional[List[Dict]]:
    return json.loads(raw) if raw else None


def deduction(d: date, items: Sequence, intervals: Sequence[Tuple[datetime, datetime]]) -> float:
    """Abzug in Sekunden: Zeiträume nur, soweit sie in gestempelte Zeit fallen; Dauern voll (höchstens bis zur
    gestempelten Zeit)."""
    base = day_start_utc(d)
    gross = sum((b - a).total_seconds() for a, b in intervals)
    total = 0.0
    for x in items:
        if x["start_min"] is not None:
            # Ortszeit → UTC über den Tagesbeginn (an Umstellungstagen auf die Minute genau genug)
            ps, pe = base + timedelta(minutes=x["start_min"]), base + timedelta(minutes=x["end_min"])
            for a, b in intervals:
                total += max(0.0, (min(b, pe) - max(a, ps)).total_seconds())
        else:
            total += x["minutes"] * 60
    return min(total, gross)
