"""Halbe Betriebsruhetage (z. B. 24. und 31.12.): die andere Hälfte automatisch als halben Urlaubstag buchen.

Gebucht wird für alle aktiven Mitarbeiter, die an dem Tag Soll hätten – nur für heute und kommende Tage
(aktuelles und nächstes Jahr), nie in abgeschlossenen Monaten und nie über eine vorhandene Abwesenheit.
Was einmal gebucht wurde, merkt sich die Tabelle auto_absences: Löscht der Admin den Eintrag bei einem
Mitarbeiter (weil er an dem Tag arbeitet), wird er nicht wieder angelegt.
"""
import sqlite3
from datetime import date
from typing import Optional

from .closing import closed_until
from .db import audit, get_setting
from .holidays import half_free_for_year
from .reports import holidays_between, target_fn, tracking_start
from .timeutil import now_utc_str, today_local

NOTE = "automatisch: halber Betriebsruhetag"


def ensure_half_free_vacation(conn: sqlite3.Connection, today: Optional[date] = None) -> int:
    if get_setting(conn, "half_free_vacation") == "0":
        return 0
    raw = get_setting(conn, "company_free_days") or ""
    today = today or today_local()
    days = []
    for y in (today.year, today.year + 1):
        days += [d for d in half_free_for_year(y, raw) if d >= today]
    if not days:
        return 0
    holidays = holidays_between(conn, min(days), max(days))
    days = [d for d in sorted(days) if d not in holidays]
    count = 0
    for u in conn.execute("SELECT * FROM users WHERE active = 1").fetchall():
        start = tracking_start(u)
        target = target_fn(conn, u)
        closed = closed_until(conn, u["id"])
        for d in days:
            iso = d.isoformat()
            if (start and d < start) or (closed and d <= closed) or target(d) <= 0:
                continue
            if conn.execute("SELECT 1 FROM auto_absences WHERE user_id = ? AND day = ?", (u["id"], iso)).fetchone():
                continue
            if conn.execute("SELECT 1 FROM absences WHERE user_id = ? AND day = ?", (u["id"], iso)).fetchone():
                continue  # schon etwas eingetragen (z. B. ganzer Urlaub) – nicht überschreiben
            conn.execute("INSERT INTO absences(user_id, day, kind, half_day, note) VALUES (?, ?, 'urlaub', 1, ?)",
                         (u["id"], iso, NOTE))
            conn.execute("INSERT INTO auto_absences(user_id, day, created_at) VALUES (?, ?, ?)",
                         (u["id"], iso, now_utc_str()))
            audit(conn, None, "absence_auto", f"user:{u['id']}", f"{iso}: Urlaub (½) – {NOTE}")
            count += 1
    return count
