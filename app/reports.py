"""Auswertungslogik: Buchungen auf lokale Tage verteilen, Soll/Ist/Pausen rechnen,
Gleitzeit-, Überstunden- und Urlaubskonto führen.

Buchungen über Mitternacht (z. B. 24-h-Dienste auf der Wache) werden an der
lokalen Mitternacht aufgeteilt, damit jeder Tag seine echten Stunden bekommt.

Konten-Modell (übernommen aus rinkelzz/gleitzeit):
- Jeder Tag landet im Gleitzeit-Konto. Ist er als „Ü“-Tag markiert, geht nur die Zeit über
  dem Tagessoll ins Überstunden-Konto (am Wochenende also alles); ein Minus bleibt Gleitzeit.
  Eine „Mehrarbeit-Entnahme“ belastet das Überstunden-Konto.
- Urlaub, Krank, Bildungsurlaub, Feiertag, Sonderurlaub: kein Soll (halber Tag: halbes Soll).
- Gleittag / Mehrarbeit-Entnahme: Soll bleibt, es wird nicht gearbeitet → Minus im jeweiligen Konto.
"""
import sqlite3
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from .db import get_setting
from .holidays import half_free_for_year, holidays_for_year
from .timeutil import (
    day_start_utc,
    daterange,
    fmt_duration,
    local_hhmm,
    now_utc,
    parse_utc,
    to_local,
    to_utc_str,
)

WEEKDAYS_DE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
ABSENCE_KINDS = {
    "urlaub": "Urlaub",
    "krank": "Krank",
    "bildungsurlaub": "Bildungsurlaub",
    "gleittag": "Gleittag",
    "mehrarbeit": "Mehrarbeit-Entnahme",
    "feiertag": "Feiertag",
    "sonstiges": "Sonderurlaub / frei",
    "berufsschule": "Berufsschule",
    "elternzeit": "Elternzeit",
    "kind_krank": "Kind krank",
    "schulung": "Schulung",
}
# Gesundheitsdaten: im Abwesenheitskalender für Kollegen ohne volle Rechte nur als „abwesend“
SICK_KINDS = {"krank", "kind_krank"}
# Arten, bei denen das Soll entfällt (bezahlt frei)
# Berufsschule: zählt als Arbeitszeit (Soll gilt als erfüllt); Elternzeit: kein Soll, kein Urlaubsverbrauch
# Kind krank: wie Krank (Soll entfällt, kein Urlaubsverbrauch)
ZERO_TARGET_KINDS = {"urlaub", "krank", "bildungsurlaub", "feiertag", "sonstiges", "berufsschule", "elternzeit", "kind_krank"}
# Schulung: Soll bleibt, das Tagessoll wird als Arbeitszeit gutgeschrieben (halber Tag: die Hälfte);
# zusätzlich gestempelte Zeit kommt oben drauf
CREDIT_KINDS = {"schulung"}
MIN_BREAK_S = 15 * 60  # nach ArbZG zählen nur Pausen ab 15 Minuten
BREAK_MODES = {"none": "kein Abzug", "arbzg": "nach ArbZG (6 h → 30 min, 9 h → 45 min)", "fixed": "fester Abzug pro Arbeitstag",
               "threshold": "ab einer Arbeitszeit", "actual": "nur tatsächliche Pausen (Hinweis statt Abzug)"}


def required_break_s(worked_s: float) -> int:
    if worked_s > 9 * 3600:
        return 45 * 60
    if worked_s > 6 * 3600:
        return 30 * 60
    return 0


FOREVER = "1970-01-01"
MAX_DAY_S = 10 * 3600     # § 3 ArbZG: höchstens 10 Stunden am Tag
MIN_REST_S = 11 * 3600    # § 5 ArbZG: mindestens 11 Stunden Ruhezeit
  # Verlaufseintrag „von Anfang an“


def _target(weekly_hours: float, workdays_csv: str, d: date, day_hours: Optional[List[float]] = None) -> float:
    if day_hours:  # Stunden je Wochentag festgelegt
        return float(day_hours[d.isoweekday() - 1]) * 3600
    workdays = [int(x) for x in (workdays_csv or "").split(",") if x]
    if not workdays or d.isoweekday() not in workdays:
        return 0.0
    return weekly_hours * 3600 / len(workdays)


def parse_day_hours(raw: Optional[str]) -> Optional[List[float]]:
    """'0,8.5,8.5,8.5,8.5,4,0' → [0.0, 8.5, …] (7 Werte Mo..So) oder None (gleichmäßig verteilen)."""
    if not raw:
        return None
    try:
        vals = [float(x) for x in raw.split(",")]
    except ValueError:
        return None
    return vals if len(vals) == 7 else None


def parse_day_breaks(raw: Optional[str]) -> List[Optional[Dict]]:
    """7 Einträge Mo..So: None = Standard aus den Einstellungen, sonst {"mode": none|arbzg|fixed, "minutes": n}."""
    out: List[Optional[Dict]] = [None] * 7
    parts = (raw or "").split(",")
    if len(parts) != 7:
        return out
    for i, p in enumerate(parts):
        p = p.strip()
        if p in ("none", "arbzg"):
            out[i] = {"mode": p, "minutes": 0}
        elif p == "actual":
            out[i] = {"mode": "actual", "minutes": 0}
        elif p == "threshold":  # Werte (ab … h, … min) kommen aus den Einstellungen
            out[i] = {"mode": "threshold", "minutes": None, "after_min": None}
        elif p.isdigit():
            out[i] = {"mode": "fixed", "minutes": max(0, min(120, int(p)))}
    return out


def _row_get(r, key):
    try:
        return r[key]
    except (IndexError, KeyError):
        return None


def daily_target_s(user: sqlite3.Row, d: date) -> float:
    """Tagessoll aus den aktuellen Werten des Nutzers (ohne Verlauf)."""
    return _target(user["weekly_hours"], user["workdays"], d)


def schedules(conn: sqlite3.Connection, user_id: int) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM work_schedules WHERE user_id = ? ORDER BY valid_from", (user_id,)
    ).fetchall()


def schedule_fn(conn: sqlite3.Connection, user: sqlite3.Row):
    """Liefert eine Funktion d → (Tagessoll in s, Pausenregel des Tages oder None = Standard),
    die den zum Datum gültigen Verlaufseintrag nutzt."""
    rows = [(date.fromisoformat(r["valid_from"]), r["weekly_hours"], r["workdays"],
             parse_day_hours(_row_get(r, "day_hours")), parse_day_breaks(_row_get(r, "day_breaks")))
            for r in schedules(conn, user["id"])]
    if not rows:
        return lambda d: (daily_target_s(user, d), None)

    def fn(d: date):
        current = None
        for row in rows:
            if row[0] <= d:
                current = row
            else:
                break
        if current is None:  # vor dem ersten Eintrag: der früheste gilt
            current = rows[0]
        _, hours, days, day_hours, day_breaks = current
        return _target(hours, days, d, day_hours), day_breaks[d.isoweekday() - 1]
    return fn


def target_fn(conn: sqlite3.Connection, user: sqlite3.Row):
    """Liefert eine Funktion d → Tagessoll, die den zum Datum gültigen Verlaufseintrag nutzt."""
    fn = schedule_fn(conn, user)
    return lambda d: fn(d)[0]


def schedule_on(conn: sqlite3.Connection, user_id: int, d: date) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM work_schedules WHERE user_id = ? AND valid_from <= ? ORDER BY valid_from DESC LIMIT 1",
        (user_id, d.isoformat()),
    ).fetchone()


def sync_current_schedule(conn: sqlite3.Connection, user_id: int) -> None:
    """users.weekly_hours/workdays spiegeln den heute gültigen Eintrag (für Anzeige und Rückfall)."""
    row = schedule_on(conn, user_id, to_local(now_utc()).date())
    if row is None:
        row = conn.execute("SELECT * FROM work_schedules WHERE user_id = ? ORDER BY valid_from LIMIT 1", (user_id,)).fetchone()
    if row is not None:
        conn.execute("UPDATE users SET weekly_hours = ?, workdays = ? WHERE id = ?",
                     (row["weekly_hours"], row["workdays"], user_id))


def tracking_start(user: sqlite3.Row) -> Optional[date]:
    value = user["tracking_start"] if "tracking_start" in user.keys() else None
    return date.fromisoformat(value) if value else None


def fetch_entries(conn: sqlite3.Connection, user_id: int, start: datetime, end: datetime) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM entries WHERE user_id = ? AND start_utc < ? "
        "AND (end_utc IS NULL OR end_utc > ? OR start_utc >= ?) ORDER BY start_utc",
        (user_id, to_utc_str(end), to_utc_str(start), to_utc_str(start)),
    ).fetchall()


def invalid_duration(entry: sqlite3.Row) -> bool:
    return entry["end_utc"] is not None and entry["end_utc"] <= entry["start_utc"]


def _short_rests(conn: sqlite3.Connection, user_id: int, rows: List[sqlite3.Row], d_from: date, d_to: date) -> Dict[date, float]:
    """Tage, an denen die Ruhezeit seit dem letzten Arbeitstag unter 11 Stunden lag (§ 5 ArbZG).

    Ruhezeit = Lücke zwischen dem Ende der letzten Buchung eines Arbeitstags und dem Beginn der
    ersten Buchung eines späteren Arbeitstags (Arbeitstag = Tag, an dem die Buchung beginnt).
    Unterbrechungen am selben Tag (Pause, zweiter Einsatz) zählen nicht als Ruhezeit.
    Ergebnis: Tag → kürzeste Ruhezeit in Sekunden."""
    out: Dict[date, float] = {}
    if not rows:
        return out
    prev = conn.execute(
        "SELECT start_utc, end_utc FROM entries WHERE user_id = ? AND end_utc > start_utc AND start_utc < ? "
        "ORDER BY end_utc DESC LIMIT 1", (user_id, rows[0]["start_utc"])).fetchone()
    last_end = parse_utc(prev["end_utc"]) if prev else None
    last_day = to_local(parse_utc(prev["start_utc"])).date() if prev else None
    for e in rows:
        start = parse_utc(e["start_utc"])
        day = to_local(start).date()
        if last_end is not None and last_day is not None and day != last_day:
            gap = (start - last_end).total_seconds()
            if 0 <= gap < MIN_REST_S and d_from <= day <= d_to:
                out[day] = min(out.get(day, gap), gap)
        if e["end_utc"] is None:
            break
        end = parse_utc(e["end_utc"])
        if last_end is None or end > last_end or day != last_day:
            last_end = end
        last_day = day
    return out


def break_rule(conn: sqlite3.Connection) -> Dict:
    mode = get_setting(conn, "break_mode")
    try:
        minutes = max(0, min(120, int(get_setting(conn, "break_minutes") or 0)))
    except ValueError:
        minutes = 30
    try:
        after = max(0, min(24 * 60, int(get_setting(conn, "break_after_min") or 360)))
    except ValueError:
        after = 360
    return {"mode": mode if mode in BREAK_MODES else "none", "minutes": minutes, "after_min": after}


def holidays_between(conn: sqlite3.Connection, d_from: date, d_to: date) -> Dict[date, str]:
    bundesland = get_setting(conn, "bundesland")
    free_days = get_setting(conn, "company_free_days")
    result: Dict[date, str] = {}
    for year in range(d_from.year, d_to.year + 1):
        result.update(holidays_for_year(year, bundesland, free_days, get_setting(conn, "regional_holidays") or "default"))
    return result


def half_free_between(conn: sqlite3.Connection, d_from: date, d_to: date,
                      holidays: Optional[Dict[date, str]] = None) -> Dict[date, str]:
    """Halbe Betriebsruhetage (z. B. 24./31.12.): halbes Soll. Fällt der Tag auf einen Feiertag, gilt der Feiertag."""
    raw = get_setting(conn, "company_free_days") or ""
    out: Dict[date, str] = {}
    for year in range(d_from.year, d_to.year + 1):
        for d, name in half_free_for_year(year, raw).items():
            if d_from <= d <= d_to and not (holidays and d in holidays):
                out[d] = name
    return out


def entitlement_for(conn: sqlite3.Connection, user: sqlite3.Row, year: int) -> float:
    """Urlaubsanspruch eines Jahres: abweichender Wert für das Jahr, sonst der Standard beim Mitarbeiter."""
    r = conn.execute("SELECT days FROM vacation_entitlements WHERE user_id = ? AND year = ?",
                     (user["id"], year)).fetchone()
    return float(r["days"]) if r else float(user["vacation_days_per_year"] or 0)


def _break_for_day(rule: Dict, gross: float, gaps: float, half_day: bool) -> float:
    if gross <= 0:
        return 0
    if rule["mode"] == "arbzg":
        need = required_break_s(gross)
    elif rule["mode"] == "fixed":
        need = rule["minutes"] * 60 * (0.5 if half_day else 1)
    elif rule["mode"] == "actual":
        need = 0  # nichts automatisch abziehen – fehlende Pause wird nur als Hinweis gemeldet
    elif rule["mode"] == "threshold":
        # erst wenn die Arbeitszeit die Schwelle übersteigt – dann die volle Pause
        need = rule["minutes"] * 60 if gross > rule["after_min"] * 60 else 0
    else:
        return 0
    return min(max(0, need - gaps), gross)


def compute_report(
    conn: sqlite3.Connection,
    user: sqlite3.Row,
    d_from: date,
    d_to: date,
    now: Optional[datetime] = None,
) -> Dict:
    now = now or now_utc()
    today = to_local(now).date()
    range_start = day_start_utc(d_from)
    range_end = day_start_utc(d_to + timedelta(days=1))
    rule = break_rule(conn)

    absences = {
        r["day"]: r
        for r in conn.execute(
            "SELECT * FROM absences WHERE user_id = ? AND day BETWEEN ? AND ?",
            (user["id"], d_from.isoformat(), d_to.isoformat()),
        )
    }
    flags = {
        r["day"]
        for r in conn.execute(
            "SELECT day FROM day_flags WHERE user_id = ? AND overtime = 1 AND day BETWEEN ? AND ?",
            (user["id"], d_from.isoformat(), d_to.isoformat()),
        )
    }
    holidays = holidays_between(conn, d_from, d_to)
    half_free = half_free_between(conn, d_from, d_to, holidays)
    t_start = tracking_start(user)
    day_schedule = schedule_fn(conn, user)
    from . import breaks as breaks_mod
    day_breaks = breaks_mod.load(conn, user["id"], d_from, d_to)

    # Intervalle je lokalem Tag sammeln
    per_day: Dict[date, List[tuple]] = {d: [] for d in daterange(d_from, d_to)}
    entries_per_day: Dict[date, List[int]] = {d: [] for d in daterange(d_from, d_to)}
    open_days = set()
    check_days = set()  # automatisch beendete Buchungen → „bitte prüfen“
    travel_per_day: Dict[date, int] = {}
    rows = fetch_entries(conn, user["id"], range_start, range_end)
    # Fehlerhafte Altbuchungen am Starttag anbieten, ohne Zeit, Wege oder Ruhezeiten zu ändern.
    invalid_ids = {}
    valid_rows = []
    for row in rows:
        if invalid_duration(row):
            day = to_local(parse_utc(row["start_utc"])).date()
            invalid_ids.setdefault(day, []).append(row["id"])
            entries_per_day[day].append(row["id"])
        else:
            valid_rows.append(row)
    warn_on = get_setting(conn, "arbzg_warnings") != "0"
    rest_short = _short_rests(conn, user["id"], valid_rows, d_from, d_to) if warn_on else {}
    for e in valid_rows:
        keys = e.keys()
        if "auto_closed" in keys and e["auto_closed"] and e["end_utc"]:
            check_days.add(to_local(parse_utc(e["start_utc"])).date())
            check_days.add(to_local(parse_utc(e["end_utc"]) - timedelta(seconds=1)).date())
        for col, ts in (("travel_in_min", e["start_utc"]), ("travel_out_min", e["end_utc"])):
            minutes = e[col] if col in keys else 0
            if minutes and ts:
                td = to_local(parse_utc(ts)).date()
                if d_from <= td <= d_to:
                    travel_per_day[td] = travel_per_day.get(td, 0) + int(minutes)
        start = max(parse_utc(e["start_utc"]), range_start)
        is_open = e["end_utc"] is None
        end = min(parse_utc(e["end_utc"]) if not is_open else now, range_end)
        if end <= start:
            continue
        d = to_local(start).date()
        while d <= d_to:
            seg_start = max(start, day_start_utc(d))
            seg_end = min(end, day_start_utc(d + timedelta(days=1)))
            if seg_end > seg_start:
                per_day[d].append((seg_start, seg_end))
                entries_per_day[d].append(e["id"])
                if is_open and seg_end == end:
                    open_days.add(d)
            if end <= day_start_utc(d + timedelta(days=1)):
                break
            d += timedelta(days=1)

    days = []
    tot = {"target": 0.0, "worked": 0.0, "break": 0.0, "gleitzeit": 0.0, "ueberstunden": 0.0, "vacation": 0.0,
           "warnings": 0, "overlaps": 0}
    for d in daterange(d_from, d_to):
        key = d.isoformat()
        intervals = sorted(per_day[d])
        # zwei Buchungen gleichzeitig = Erfassungsfehler (die Zeit zählt sonst doppelt)
        overlap = any(intervals[i + 1][0] < intervals[i][1] for i in range(len(intervals) - 1))
        if overlap:
            tot["overlaps"] += 1
        gross = sum((b - a).total_seconds() for a, b in intervals)
        gaps = sum(
            g
            for g in ((intervals[i + 1][0] - intervals[i][1]).total_seconds() for i in range(len(intervals) - 1))
            if g >= MIN_BREAK_S
        )
        ab = absences.get(key)
        kind = ab["kind"] if ab else None
        half = bool(ab["half_day"]) if ab else False
        holiday = holidays.get(d)
        regular, day_rule = day_schedule(d)
        hf = half_free.get(d)
        base = regular / 2 if hf else regular  # halber Betriebsruhetag: halbes Soll

        if day_rule and day_rule["mode"] == "threshold":
            day_rule = {**day_rule, "minutes": rule["minutes"], "after_min": rule["after_min"]}
        eff_rule = day_rule or rule
        items = day_breaks.get(key)
        if items:  # nachgetragene Pausen ersetzen für diesen Tag den Standardabzug
            deducted = breaks_mod.deduction(d, items, intervals)
        else:
            deducted = _break_for_day(eff_rule, gross, gaps, half and kind in ZERO_TARGET_KINDS)
        worked = gross - deducted
        taken = gaps + deducted  # ausgestempelte Pausen (ab 15 min) + abgezogene
        short_break = None
        if (items or eff_rule["mode"] == "actual") and gross:
            need = required_break_s(worked)
            if taken < need:
                short_break = (taken, need)

        if kind in ZERO_TARGET_KINDS:
            # die Abwesenheit deckt einen halben oder ganzen Tag des vollen Solls; was übrig bleibt, ist Soll
            target = max(0.0, base - (regular / 2 if half else regular))
            label = ABSENCE_KINDS[kind] + (" (½)" if half else "")
        elif kind:  # gleittag / mehrarbeit / schulung: Soll bleibt
            target = 0.0 if holiday else base
            label = ABSENCE_KINDS.get(kind, kind) + (" (½)" if half else "")
        elif holiday:
            kind, target, label = "feiertag", 0.0, holiday
        else:
            target, label = base, hf
        if hf and kind and kind != "feiertag":
            label = f"{label} · {hf}"

        before_start = t_start is not None and d < t_start
        counts = not before_start and d <= today
        credit = 0.0
        if kind in CREDIT_KINDS and not holiday and counts:
            credit = min(base, regular / 2 if half else regular)
        stamped = worked
        worked += credit
        if not counts:  # Zukunft und Zeit vor Erfassungsbeginn zählen nicht
            target = 0.0
        diff = worked - target if (counts or worked) else 0.0
        if before_start:
            diff = 0.0  # vor Erfassungsbeginn fließt nichts in die Konten
        # Kontenzuordnung:
        # - Mehrarbeit-Entnahme: ganzer Tagessaldo aufs Überstunden-Konto
        # - „Ü“-Tag: nur die Zeit ÜBER dem Tagessoll aufs Überstunden-Konto, ein Minus bleibt Gleitzeit
        # - sonst: alles Gleitzeit
        if kind == "mehrarbeit":
            part_gz, part_ue = 0.0, diff
        elif key in flags:
            part_gz, part_ue = min(diff, 0.0), max(diff, 0.0)
        else:
            part_gz, part_ue = diff, 0.0
        account = "ueberstunden" if part_ue else "gleitzeit"

        vac = 0.0
        if kind == "urlaub" and regular > 0 and not holiday and not before_start:
            vac = 0.5 if half else 1.0

        tot["target"] += target
        tot["worked"] += worked
        tot["break"] += deducted
        tot["gleitzeit"] += part_gz
        tot["ueberstunden"] += part_ue
        tot["vacation"] += vac if d <= today else 0
        warnings = []
        if warn_on and not before_start:
            if stamped > MAX_DAY_S:  # gutgeschriebene Schulungszeit zählt hier nicht mit
                warnings.append({"code": "max10", "text": f"über 10 h ({fmt_duration(stamped)} h)"})
            if short_break:
                warnings.append({"code": "pause", "text": f"Pause zu kurz: {int(short_break[0] // 60)} statt "
                                                          f"{int(short_break[1] // 60)} min"})
            if d in rest_short:
                warnings.append({"code": "rest11", "text": f"Ruhezeit nur {fmt_duration(rest_short[d])} h"})
        tot["warnings"] += len(warnings)
        next_midnight = day_start_utc(d + timedelta(days=1))
        blocks = [
            {
                "in": local_hhmm(a),
                # letzter Block noch offen → None; Schicht über Mitternacht → 24:00 statt 00:00
                "out": None if (d in open_days and i == len(intervals) - 1)
                else "24:00" if b == next_midnight else local_hhmm(b),
            }
            for i, (a, b) in enumerate(intervals)
        ]
        days.append(
            {
                "date": key,
                "weekday": WEEKDAYS_DE[d.weekday()],
                "first_in": local_hhmm(intervals[0][0]) if intervals else None,
                "last_out": (
                    None if d in open_days
                    # Schicht geht über Mitternacht weiter → 24:00 statt 00:00
                    else "24:00" if intervals[-1][1] == day_start_utc(d + timedelta(days=1))
                    else local_hhmm(intervals[-1][1])
                ) if intervals else None,
                "running": d in open_days,
                "needs_check": d in check_days,
                "overlap": overlap,
                "warnings": warnings,
                "segments": len(intervals),
                "blocks": blocks,
                "invalid_entry_ids": invalid_ids.get(d, []),
                "entry_ids": sorted(set(entries_per_day[d])),
                "absence": kind,
                "absence_id": ab["id"] if ab else None,
                "half_day": half,
                "absence_label": label,
                "holiday": holiday,
                "half_free": hf,
                "workday": regular > 0,
                "before_start": before_start,
                "overtime_day": key in flags,
                "account": account,
                "diff_gleitzeit_s": int(part_gz),
                "diff_ueberstunden_s": int(part_ue),
                "vacation_days": vac,
                "travel_min": travel_per_day.get(d, 0),
                "target_s": int(target),
                "worked_s": int(worked),
                "credit_s": int(credit),
                "break_deducted_s": int(deducted),
                "break_taken_s": int(taken),
                "breaks": [breaks_mod.item_out(x) for x in items] if items else None,
                "diff_s": int(diff),
                "target": fmt_duration(target),
                "worked": fmt_duration(worked),
                "diff": fmt_duration(diff),
            }
        )

    diff_total = tot["gleitzeit"] + tot["ueberstunden"]
    return {
        "user": {"id": user["id"], "username": user["username"], "display_name": user["display_name"]},
        "from": d_from.isoformat(),
        "to": d_to.isoformat(),
        "break_rule": rule,
        "days": days,
        "totals": {
            "target_s": int(tot["target"]),
            "worked_s": int(tot["worked"]),
            "break_deducted_s": int(tot["break"]),
            "diff_s": int(diff_total),
            "gleitzeit_s": int(tot["gleitzeit"]),
            "ueberstunden_s": int(tot["ueberstunden"]),
            "target": fmt_duration(tot["target"]),
            "worked": fmt_duration(tot["worked"]),
            "diff": fmt_duration(diff_total),
            "gleitzeit": fmt_duration(tot["gleitzeit"]),
            "ueberstunden": fmt_duration(tot["ueberstunden"]),
            "vacation_days": tot["vacation"],
            "warnings": tot["warnings"],
            "overlaps": tot["overlaps"],
            "absence_days": {
                k: sum(
                    (0.5 if x["half_day"] else 1)
                    for x in days
                    if x["absence"] == k and x["workday"] and not x["before_start"]
                    and (k == "feiertag" or not x["holiday"])
                )
                for k in ABSENCE_KINDS
            },
        },
    }


def balance_at(conn: sqlite3.Connection, user: sqlite3.Row, d: date) -> Dict[str, int]:
    """Kontostände (inkl. Übertrag) am Ende des Tages d. Zukunft zählt nicht.

    Gerechnet wird ab dem letzten Monatsabschluss bis d (dessen Snapshot ist fest), ohne
    Abschluss ab Erfassungsbeginn mit Übertrag."""
    row = conn.execute(
        "SELECT * FROM month_closings WHERE user_id = ? AND month <= ? ORDER BY month DESC LIMIT 1",
        (user["id"], f"{d.year}-{d.month:02d}")).fetchone()
    if row:
        y, m = int(row["month"][:4]), int(row["month"][5:7])
        snap_end = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
        if snap_end > d:  # d liegt mitten im abgeschlossenen Monat → einen Monat früher ansetzen
            row = conn.execute(
                "SELECT * FROM month_closings WHERE user_id = ? AND month < ? ORDER BY month DESC LIMIT 1",
                (user["id"], row["month"])).fetchone()
    if row:
        y, m = int(row["month"][:4]), int(row["month"][5:7])
        start = date(y + (m == 12), m % 12 + 1, 1)
        g, u = int(row["gleitzeit_s"]), int(row["ueberstunden_s"])
    else:
        start = tracking_start(user)
        g = int(user["carryover_minutes"] or 0) * 60
        u = int(user["carryover_overtime_minutes"] or 0) * 60
    end = min(d, to_local(now_utc()).date())
    if start and start <= end:
        t = compute_report(conn, user, start, end)["totals"]
        g += t["gleitzeit_s"]
        u += t["ueberstunden_s"]
    return {"gleitzeit_s": g, "ueberstunden_s": u}


def account_balance(conn: sqlite3.Connection, user: sqlite3.Row) -> Dict:
    """Kontostände vom Erfassungsbeginn (bzw. letzten Monatsabschluss) bis heute, inklusive Überträge."""
    today = to_local(now_utc()).date()
    start = tracking_start(user) or today
    carry_g = int(user["carryover_minutes"] or 0) * 60
    carry_u = int(user["carryover_overtime_minutes"] or 0) * 60
    bal = balance_at(conn, user, today)
    gleitzeit, ueberstunden = bal["gleitzeit_s"], bal["ueberstunden_s"]
    return {
        "since": start.isoformat(),
        "carryover_s": carry_g,
        "carryover": fmt_duration(carry_g),
        "carryover_overtime_s": carry_u,
        "gleitzeit_s": gleitzeit,
        "gleitzeit": fmt_duration(gleitzeit),
        "ueberstunden_s": ueberstunden,
        "ueberstunden": fmt_duration(ueberstunden),
        # Abwärtskompatibel: balance = Summe beider Konten
        "balance_s": gleitzeit + ueberstunden,
        "balance": fmt_duration(gleitzeit + ueberstunden),
    }


def vacation_account(conn: sqlite3.Connection, user: sqlite3.Row, year: int) -> Optional[Dict]:
    """Urlaubskonto eines Jahres. Resturlaub wird automatisch ins Folgejahr übertragen."""
    today = to_local(now_utc()).date()
    start = tracking_start(user) or today
    if year < start.year:
        return None
    rows = conn.execute(
        "SELECT day, half_day FROM absences WHERE user_id = ? AND kind = 'urlaub' AND day >= ? AND day <= ?",
        (user["id"], start.isoformat(), f"{year}-12-31"),
    ).fetchall()
    holidays = holidays_between(conn, date(start.year, 1, 1), date(year, 12, 31))
    day_target = target_fn(conn, user)
    taken_by_year: Dict[int, List[float]] = {}
    for r in rows:
        d = date.fromisoformat(r["day"])
        if day_target(d) <= 0 or d in holidays:
            continue
        past, future = taken_by_year.setdefault(d.year, [0.0, 0.0])
        val = 0.5 if r["half_day"] else 1.0
        if d <= today:
            taken_by_year[d.year][0] += val
        else:
            taken_by_year[d.year][1] += val

    carry = float(user["carryover_vacation"] or 0)
    for y in range(start.year, year + 1):
        entitlement = entitlement_for(conn, user, y)
        taken, planned = taken_by_year.get(y, [0.0, 0.0])
        remaining = entitlement + carry - taken - planned
        if y == year:
            return {
                "year": year,
                "entitlement": entitlement,
                "carryover": carry,
                "taken": taken,
                "planned": planned,
                "remaining": remaining,
            }
        carry = remaining
    return None
