"""Nutzerverwaltung für Admins."""
import sqlite3
from datetime import date, timedelta
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from ..db import audit, get_db
from ..security import admin_user, hash_password
from ..reports import FOREVER, parse_day_hours, schedule_on, schedules, sync_current_schedule
from ..timeutil import now_utc_str, today_local
from .auth import TokenIn, issue_token_with_qr, list_tokens, user_out

router = APIRouter(prefix="/api/v1/users", tags=["Nutzerverwaltung (Admin)"])
WD = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def _check_workdays(v):
    if v is None:
        return v
    if not v or any(d < 1 or d > 7 for d in v):
        raise ValueError("Arbeitstage als ISO-Wochentage 1 (Mo) bis 7 (So)")
    return sorted(set(v))


def _check_manager(conn: sqlite3.Connection, user_id: int, manager_id: int) -> None:
    if manager_id == user_id:
        raise HTTPException(400, "Ein Mitarbeiter kann nicht sein eigener Vorgesetzter sein")
    if not conn.execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (manager_id,)).fetchone():
        raise HTTPException(400, "Vorgesetzter nicht gefunden oder deaktiviert")


def _check_email(v):
    from ..mailer import valid_email
    v = (v or "").strip()
    if v and not valid_email(v):
        raise ValueError("Ungültige E-Mail-Adresse")
    return v or None


class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9._-]+$")
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=8)
    is_admin: bool = False
    weekly_hours: float = Field(40, ge=0, le=80)
    workdays: List[int] = [1, 2, 3, 4, 5]
    tracking_start: Optional[date] = Field(None, description="Erfassungsbeginn, Standard: heute")
    carryover_minutes: int = Field(0, ge=-100000, le=100000, description="Übertrag Gleitzeit in Minuten")
    carryover_overtime_minutes: int = Field(0, ge=-100000, le=100000, description="Übertrag Überstunden in Minuten")
    vacation_days_per_year: float = Field(30, ge=0, le=60)
    carryover_vacation: float = Field(0, ge=-60, le=200, description="Resturlaub aus dem Vorjahr (Tage, ½ möglich)")
    email: Optional[str] = Field(None, max_length=200, description="für Monats-/Jahresberichte per Mail")
    report_mail: bool = True
    manager_id: Optional[int] = Field(None, description="Vorgesetzter (genehmigt Urlaubsanträge), z. B. Filialleiter")

    @field_validator("email")
    @classmethod
    def _em(cls, v):
        return _check_email(v)

    @field_validator("workdays")
    @classmethod
    def _wd(cls, v):
        return _check_workdays(v)


class UserUpdate(BaseModel):
    display_name: Optional[str] = Field(None, min_length=1, max_length=80)
    password: Optional[str] = Field(None, min_length=8)
    is_admin: Optional[bool] = None
    active: Optional[bool] = None
    weekly_hours: Optional[float] = Field(None, ge=0, le=80)
    workdays: Optional[List[int]] = None
    tracking_start: Optional[date] = None
    carryover_minutes: Optional[int] = Field(None, ge=-100000, le=100000)
    carryover_overtime_minutes: Optional[int] = Field(None, ge=-100000, le=100000)
    vacation_days_per_year: Optional[float] = Field(None, ge=0, le=60)
    carryover_vacation: Optional[float] = Field(None, ge=-60, le=200)
    email: Optional[str] = Field(None, max_length=200)
    report_mail: Optional[bool] = None
    manager_id: Optional[int] = Field(None, description="Vorgesetzter; null = keiner")
    calendar_access: Optional[int] = Field(None, ge=0, le=3, description="Abwesenheitskalender: 0 kein Zugriff, 1 nur „abwesend“, "
                                           "2 mit Art (Krank/Kind krank als „abwesend“), 3 alles")
    calendar_scope: Optional[str] = Field(None, pattern=r"^(branch|all)$", description="branch = eigene Filiale(n), all = alle")

    @field_validator("email")
    @classmethod
    def _em(cls, v):
        return _check_email(v)

    @field_validator("workdays")
    @classmethod
    def _wd(cls, v):
        return _check_workdays(v)


def _half(v: float) -> float:
    """Urlaubstage auf halbe Tage runden."""
    return round(v * 2) / 2


def _get_user(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Nutzer nicht gefunden")
    return row


def _active_admins(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM users WHERE is_admin = 1 AND active = 1").fetchone()[0]


@router.get("")
def list_users(include_inactive: bool = False, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    sql = "SELECT * FROM users" + ("" if include_inactive else " WHERE active = 1") + " ORDER BY active DESC, display_name"
    today = today_local()
    out = []
    for r in conn.execute(sql).fetchall():
        s = schedule_on(conn, r["id"], today)
        out.append({**user_out(r), "day_hours": parse_day_hours(s["day_hours"]) if s else None,
                    "vacation_years": vacation_years(conn, r["id"])})
    return out


@router.post("", status_code=201)
def create_user(data: UserCreate, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    try:
        cur = conn.execute(
            "INSERT INTO users(username, display_name, password_hash, is_admin, weekly_hours, workdays, created_at, "
            "tracking_start, carryover_minutes, carryover_overtime_minutes, vacation_days_per_year, carryover_vacation, "
            "email, report_mail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                data.username,
                data.display_name,
                hash_password(data.password),
                int(data.is_admin),
                data.weekly_hours,
                ",".join(str(d) for d in data.workdays),
                now_utc_str(),
                (data.tracking_start or today_local()).isoformat(),
                data.carryover_minutes,
                data.carryover_overtime_minutes,
                data.vacation_days_per_year,
                _half(data.carryover_vacation),
                data.email,
                int(data.report_mail),
            ),
        )
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Benutzername ist schon vergeben")
    if data.manager_id is not None:
        _check_manager(conn, cur.lastrowid, data.manager_id)
        conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (data.manager_id, cur.lastrowid))
    conn.execute(
        "INSERT INTO work_schedules(user_id, valid_from, weekly_hours, workdays, created_at) VALUES (?, ?, ?, ?, ?)",
        (cur.lastrowid, FOREVER, data.weekly_hours, ",".join(str(d) for d in data.workdays), now_utc_str()),
    )
    audit(conn, admin["id"], "user_created", f"user:{cur.lastrowid}", data.username)
    try:  # halbe Betriebsruhetage (24./31.12.) auch für neue Mitarbeiter buchen
        from ..auto_absences import ensure_half_free_vacation
        ensure_half_free_vacation(conn)
    except Exception:  # noqa: BLE001
        pass
    return user_out(_get_user(conn, cur.lastrowid))


@router.get("/{user_id}")
def get_user(user_id: int, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    return user_out(_get_user(conn, user_id))


@router.patch("/{user_id}")
def update_user(user_id: int, data: UserUpdate, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    user = _get_user(conn, user_id)
    changes = data.model_dump(exclude_unset=True)

    # Den letzten aktiven Admin nicht aussperren
    loses_admin = changes.get("is_admin") is False or changes.get("active") is False
    if loses_admin and user["is_admin"] and user["active"] and _active_admins(conn) <= 1:
        raise HTTPException(400, "Es muss mindestens ein aktiver Admin bleiben")

    # Übertrag und Erfassungsbeginn wirken auf alle Monate – nach einem Monatsabschluss gesperrt
    from ..closing import closed_until, month_label
    until = closed_until(conn, user_id)
    locked = [k for k in ("tracking_start", "carryover_minutes", "carryover_overtime_minutes") if k in changes
              and str(changes[k]) != str(user[k])]
    if until and locked:
        raise HTTPException(409, f"Übertrag und Erfassungsbeginn sind gesperrt, weil Monate bis "
                                 f"{month_label(until.isoformat()[:7])} abgeschlossen sind")

    # Wochenstunden/Arbeitstage ohne Datum ändern den heute gültigen Eintrag im Verlauf.
    # Für eine Änderung „ab Datum“ gibt es POST /users/{id}/schedules.
    if "weekly_hours" in changes or "workdays" in changes:
        cur_s = schedule_on(conn, user_id, today_local()) or conn.execute(
            "SELECT * FROM work_schedules WHERE user_id = ? ORDER BY valid_from LIMIT 1", (user_id,)).fetchone()
        hours = changes.get("weekly_hours", cur_s["weekly_hours"] if cur_s else user["weekly_hours"])
        days = ",".join(str(d) for d in changes["workdays"]) if "workdays" in changes else (
            cur_s["workdays"] if cur_s else user["workdays"])
        if cur_s and until and cur_s["valid_from"] <= until.isoformat():
            # Eintrag gilt auch für abgeschlossene Monate → neuen Eintrag ab dem ersten offenen Tag anlegen
            # gleichmäßig verteilen (Stunden je Tag entfallen), Pausen je Tag bleiben
            conn.execute("INSERT INTO work_schedules(user_id, valid_from, weekly_hours, workdays, day_breaks, created_at) "
                         "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(user_id, valid_from) DO UPDATE SET "
                         "weekly_hours = excluded.weekly_hours, workdays = excluded.workdays, day_hours = NULL",
                         (user_id, (until + timedelta(days=1)).isoformat(), hours, days, cur_s["day_breaks"], now_utc_str()))
        elif cur_s:
            conn.execute("UPDATE work_schedules SET weekly_hours = ?, workdays = ?, day_hours = NULL WHERE id = ?",
                         (hours, days, cur_s["id"]))
        else:
            conn.execute("INSERT INTO work_schedules(user_id, valid_from, weekly_hours, workdays, created_at) "
                         "VALUES (?, ?, ?, ?, ?)", (user_id, FOREVER, hours, days, now_utc_str()))

    fields, values = [], []
    if "manager_id" in changes and changes["manager_id"] is not None:
        _check_manager(conn, user_id, changes["manager_id"])
    for key, value in changes.items():
        if key == "password":
            fields.append("password_hash = ?")
            values.append(hash_password(value))
        elif key == "workdays":
            fields.append("workdays = ?")
            values.append(",".join(str(d) for d in value))
        elif key == "carryover_vacation":
            fields.append("carryover_vacation = ?")
            values.append(_half(value))
        elif key == "tracking_start":
            if value is None:
                raise HTTPException(400, "Erfassungsbeginn darf nicht leer sein")
            fields.append("tracking_start = ?")
            values.append(value.isoformat())
        elif key == "calendar_access":
            fields.append("calendar_access = ?")
            values.append(int(value or 0))
        elif key in ("is_admin", "active", "report_mail"):
            fields.append(f"{key} = ?")
            values.append(int(value))
        else:
            fields.append(f"{key} = ?")
            values.append(value)
    if fields:
        conn.execute(f"UPDATE users SET {', '.join(fields)} WHERE id = ?", (*values, user_id))
        if "password" in changes or changes.get("active") is False:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        audit(conn, admin["id"], "user_updated", f"user:{user_id}", ",".join(sorted(changes)))
    return user_out(_get_user(conn, user_id))


class VacationYearsIn(BaseModel):
    years: Dict[int, float] = Field(default_factory=dict, description="{Jahr: Urlaubstage} – abweichend vom Standard; "
                                                                      "fehlende Jahre gelten mit dem Standard")


def vacation_years(conn: sqlite3.Connection, user_id: int) -> Dict[str, float]:
    return {str(r["year"]): r["days"] for r in conn.execute(
        "SELECT year, days FROM vacation_entitlements WHERE user_id = ? ORDER BY year", (user_id,))}


@router.put("/{user_id}/vacation-years")
def set_vacation_years(user_id: int, data: VacationYearsIn, admin=Depends(admin_user),
                       conn: sqlite3.Connection = Depends(get_db)):
    """Urlaubsanspruch für einzelne Jahre abweichend vom Standard, z. B. bei Azubis – auch im Voraus."""
    _get_user(conn, user_id)
    for y, d in data.years.items():
        if not 1990 <= int(y) <= 2100:
            raise HTTPException(400, f"Jahr {y} ungültig")
        if not 0 <= d <= 60:
            raise HTTPException(400, f"Urlaubstage für {y}: 0 bis 60")
    old = vacation_years(conn, user_id)
    conn.execute("DELETE FROM vacation_entitlements WHERE user_id = ?", (user_id,))
    for y, d in sorted(data.years.items()):
        conn.execute("INSERT INTO vacation_entitlements(user_id, year, days) VALUES (?, ?, ?)", (user_id, int(y), _half(d)))
    new = vacation_years(conn, user_id)
    if new != old:
        audit(conn, admin["id"], "vacation_years", f"user:{user_id}", f"{old or '–'} → {new or '–'}")
    return {"years": new}


@router.delete("/{user_id}")
def deactivate_user(user_id: int, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    """Deaktiviert statt löscht – Arbeitszeitnachweise müssen erhalten bleiben."""
    return update_user(user_id, UserUpdate(active=False), admin, conn)


class PurgeIn(BaseModel):
    confirm: str = Field(..., description="Zur Sicherheit der Benutzername des Mitarbeiters")


@router.post("/{user_id}/purge")
def purge_user(user_id: int, data: PurgeIn, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    """Mitarbeiter endgültig löschen – mit allen Buchungen, Abwesenheiten, Anträgen und Abschlüssen.

    Vorher wird automatisch eine Datensicherung erstellt („vor-loeschen“), damit sich ein Versehen
    rückgängig machen lässt. Arbeitszeitnachweise unterliegen Aufbewahrungsfristen – für ausgeschiedene
    Mitarbeiter ist „Deaktivieren“ meist die bessere Wahl."""
    user = _get_user(conn, user_id)
    if data.confirm.strip() != user["username"]:
        raise HTTPException(400, f"Bitte zur Bestätigung genau den Benutzernamen „{user['username']}“ eingeben")
    if user_id == admin["id"]:
        raise HTTPException(400, "Du kannst dich nicht selbst löschen")
    if user["is_admin"] and user["active"] and _active_admins(conn) <= 1:
        raise HTTPException(400, "Der letzte aktive Admin kann nicht gelöscht werden")
    from .. import backup
    try:
        safety = backup.create("vor-loeschen", admin["id"])["name"]
    except (backup.BackupError, OSError, sqlite3.Error) as e:
        raise HTTPException(500, f"Sicherung vor dem Löschen fehlgeschlagen – nichts gelöscht: {e}")
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t} WHERE user_id = ?", (user_id,)).fetchone()[0]
              for t in ("entries", "absences")}
    conn.execute("BEGIN")
    try:
        conn.execute("UPDATE entries SET updated_by = NULL WHERE updated_by = ?", (user_id,))
        conn.execute("INSERT OR REPLACE INTO deleted_users(id, username, display_name, deleted_at, deleted_by) "
                     "VALUES (?, ?, ?, ?, ?)", (user_id, user["username"], user["display_name"], now_utc_str(), admin["id"]))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.execute("COMMIT")
    except sqlite3.Error:
        conn.execute("ROLLBACK")
        raise
    audit(conn, admin["id"], "user_purged", f"user:{user_id}",
          f"{user['display_name']} ({user['username']}): {counts['entries']} Buchungen, "
          f"{counts['absences']} Abwesenheiten gelöscht; Sicherung vorher: {safety}")
    return {"deleted": user["username"], "entries": counts["entries"], "absences": counts["absences"],
            "safety_backup": safety}


@router.get("/{user_id}/tokens")
def user_tokens(user_id: int, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    _get_user(conn, user_id)
    return list_tokens(conn, user_id)


@router.post("/{user_id}/tokens")
def create_user_token(user_id: int, data: TokenIn, request: Request, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    """Admin erstellt Token + QR-Code für einen Mitarbeiter."""
    user = _get_user(conn, user_id)
    return issue_token_with_qr(conn, user, data, admin["id"], request)


@router.delete("/{user_id}/tokens/{token_id}")
def delete_user_token(user_id: int, token_id: int, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    cur = conn.execute("DELETE FROM api_tokens WHERE id = ? AND user_id = ?", (token_id, user_id))
    if cur.rowcount == 0:
        raise HTTPException(404, "Token nicht gefunden")
    audit(conn, admin["id"], "token_deleted", f"user:{user_id}", str(token_id))
    return {"ok": True}


# --- Wochenarbeitszeit mit „gilt ab“ ------------------------------------------

BREAK_CHOICES = ("", "none", "arbzg", "threshold", "actual")


class ScheduleIn(BaseModel):
    valid_from: date = Field(description="gilt ab diesem Tag")
    weekly_hours: float = Field(0, ge=0, le=80, description="wird bei day_hours aus den Tagesstunden berechnet")
    workdays: List[int] = [1, 2, 3, 4, 5]
    day_hours: Optional[List[float]] = Field(
        None, description="Stunden je Wochentag Mo..So (7 Werte), z. B. [0, 8.5, 8.5, 8.5, 8.5, 4, 0]; "
                          "leer = Wochenstunden gleichmäßig auf die Arbeitstage verteilen")
    day_breaks: Optional[List[Optional[str]]] = Field(
        None, description="Pausenabzug je Wochentag Mo..So (7 Werte): leer = Standard aus den Einstellungen, "
                          "'none' = kein Abzug, 'arbzg' = nach ArbZG, 'threshold' = ab Arbeitszeit "
                          "(Werte aus den Einstellungen), Zahl = feste Minuten")

    @field_validator("workdays")
    @classmethod
    def _wd(cls, v):
        return _check_workdays(v)

    @field_validator("day_hours")
    @classmethod
    def _dh(cls, v):
        if v is None:
            return v
        if len(v) != 7 or any(h < 0 or h > 24 for h in v):
            raise ValueError("Stunden je Tag: 7 Werte (Mo bis So) zwischen 0 und 24")
        if not any(h > 0 for h in v):
            raise ValueError("Mindestens ein Tag braucht Stunden")
        return [round(float(h), 2) for h in v]

    @field_validator("day_breaks")
    @classmethod
    def _db(cls, v):
        if v is None:
            return v
        if len(v) != 7:
            raise ValueError("Pausen je Tag: 7 Werte (Mo bis So)")
        out = []
        for x in v:
            x = (x or "").strip().lower()
            if x not in BREAK_CHOICES and not (x.isdigit() and int(x) <= 120):
                raise ValueError("Pause je Tag: leer, none, arbzg, threshold, actual oder Minuten (0–120)")
            out.append(x)
        return out


def _fmt_h(h: float) -> str:
    return (f"{h:g}").replace(".", ",")


def _schedule_out(r: sqlite3.Row, current_id: Optional[int]) -> dict:
    day_hours = parse_day_hours(r["day_hours"])
    breaks_raw = (r["day_breaks"] or "").split(",")
    day_breaks = breaks_raw if len(breaks_raw) == 7 else [""] * 7
    workdays = [int(d) for d in r["workdays"].split(",") if d]
    per_day = day_hours or [round(r["weekly_hours"] / len(workdays), 2) if (i + 1) in workdays and workdays else 0
                            for i in range(7)]
    return {
        "id": r["id"],
        "valid_from": None if r["valid_from"] == FOREVER else r["valid_from"],
        "weekly_hours": r["weekly_hours"],
        "workdays": workdays,
        "day_hours": day_hours,          # None = gleichmäßig verteilt
        "per_day_hours": per_day,        # immer 7 Werte (zum Anzeigen)
        "day_breaks": day_breaks,
        "current": r["id"] == current_id,
    }


@router.get("/{user_id}/schedules")
def list_schedules(user_id: int, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    user = _get_user(conn, user_id)
    rows = schedules(conn, user_id)
    if not rows:  # z. B. automatisch angelegter DSM-Benutzer: Verlauf aus aktuellen Werten anlegen
        conn.execute("INSERT INTO work_schedules(user_id, valid_from, weekly_hours, workdays, created_at) VALUES (?, ?, ?, ?, ?)",
                     (user_id, FOREVER, user["weekly_hours"], user["workdays"], now_utc_str()))
        rows = schedules(conn, user_id)
    cur = schedule_on(conn, user_id, today_local())
    return [_schedule_out(r, cur["id"] if cur else rows[0]["id"]) for r in rows]


@router.post("/{user_id}/schedules", status_code=201)
def add_schedule(user_id: int, data: ScheduleIn, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    """Neue Wochenarbeitszeit ab einem Datum. Gleiches Datum = Eintrag ersetzen."""
    list_schedules(user_id, admin, conn)  # stellt sicher, dass es einen Anfangseintrag gibt
    from ..closing import ensure_open
    ensure_open(conn, user_id, [data.valid_from])
    hours, workdays, day_hours_raw = data.weekly_hours, data.workdays, None
    if data.day_hours:
        hours = round(sum(data.day_hours), 2)
        workdays = [i + 1 for i, h in enumerate(data.day_hours) if h > 0]
        day_hours_raw = ",".join(f"{h:g}" for h in data.day_hours)
    breaks_raw = ",".join(data.day_breaks) if data.day_breaks and any(data.day_breaks) else None
    days = ",".join(str(d) for d in workdays)
    conn.execute(
        "INSERT INTO work_schedules(user_id, valid_from, weekly_hours, workdays, day_hours, day_breaks, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(user_id, valid_from) DO UPDATE SET weekly_hours = excluded.weekly_hours, "
        "workdays = excluded.workdays, day_hours = excluded.day_hours, day_breaks = excluded.day_breaks",
        (user_id, data.valid_from.isoformat(), hours, days, day_hours_raw, breaks_raw, now_utc_str()),
    )
    sync_current_schedule(conn, user_id)
    detail = f"ab {data.valid_from}: {_fmt_h(hours)} h"
    if data.day_hours:
        detail += " (" + ", ".join(f"{WD[i]} {_fmt_h(h)}" for i, h in enumerate(data.day_hours) if h > 0) + ")"
    else:
        detail += f", Tage {days}"
    if breaks_raw:
        names = {"none": "keine Pause", "arbzg": "ArbZG"}
        detail += "; Pausen: " + ", ".join(f"{WD[i]} {names.get(b, b + ' min')}" for i, b in enumerate(data.day_breaks) if b)
    audit(conn, admin["id"], "schedule_set", f"user:{user_id}", detail)
    return list_schedules(user_id, admin, conn)


@router.delete("/{user_id}/schedules/{schedule_id}")
def delete_schedule(user_id: int, schedule_id: int, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM work_schedules WHERE id = ? AND user_id = ?", (schedule_id, user_id)).fetchone()
    if not row:
        raise HTTPException(404, "Eintrag nicht gefunden")
    if row["valid_from"] == FOREVER:
        raise HTTPException(400, "Der Anfangseintrag kann nicht gelöscht werden – bitte stattdessen ändern")
    from ..closing import ensure_open
    ensure_open(conn, user_id, [date.fromisoformat(row["valid_from"])])
    conn.execute("DELETE FROM work_schedules WHERE id = ?", (schedule_id,))
    sync_current_schedule(conn, user_id)
    audit(conn, admin["id"], "schedule_deleted", f"user:{user_id}", f"ab {row['valid_from']}: {row['weekly_hours']} h")
    return list_schedules(user_id, admin, conn)
