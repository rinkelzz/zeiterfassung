"""Pausen je Tag nachtragen: Admins direkt, Mitarbeiter je nach Einstellung direkt (protokolliert),
mit Freigabe (Korrekturantrag der Art „Pausen“) oder gar nicht."""
import sqlite3
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .. import breaks
from ..closing import ensure_open
from ..db import audit, get_db, get_setting
from ..security import current_user
from ..timeutil import now_utc_str, today_local
from .entries import resolve_user_id
from .requests import _load, _mail, request_out

router = APIRouter(prefix="/api/v1/breaks", tags=["Pausen"])


class BreakItem(BaseModel):
    start: Optional[str] = Field(None, description="HH:MM (mit end) – oder nur minutes")
    end: Optional[str] = None
    minutes: Optional[int] = Field(None, ge=0, le=600)


class DayBreaksIn(BaseModel):
    user_id: Optional[int] = None
    day: date
    breaks: Optional[List[BreakItem]] = Field(None, description="null = zurück zum Standardabzug; [] nicht erlaubt – "
                                                                "für „keine Pause“ einen Eintrag mit minutes = 0")
    reason: Optional[str] = Field(None, max_length=300)


def _current(conn, uid: int, day: str):
    return [dict(r) for r in conn.execute(
        "SELECT start_min, end_min, minutes FROM day_breaks WHERE user_id = ? AND day = ? "
        "ORDER BY start_min IS NULL, start_min, id", (uid, day))]


def _pending(conn, uid: int, day: str):
    return conn.execute("SELECT id FROM correction_requests WHERE user_id = ? AND kind = 'breaks' AND status = 'offen' "
                        "AND break_day = ?", (uid, day)).fetchone()


@router.get("")
def get_day_breaks(day: date, user_id: Optional[int] = Query(None), user=Depends(current_user),
                   conn: sqlite3.Connection = Depends(get_db)):
    uid = resolve_user_id(user, user_id)
    cur = _current(conn, uid, day.isoformat())
    p = _pending(conn, uid, day.isoformat())
    return {"day": day.isoformat(), "breaks": [breaks.item_out(x) for x in cur] if cur else None,
            "text": breaks.text(cur), "pending": request_out(_load(conn, p["id"])) if p else None,
            "self_service": get_setting(conn, "break_self_service") or "approval"}


@router.put("")
def set_day_breaks(data: DayBreaksIn, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    uid = resolve_user_id(user, data.user_id)
    day = data.day.isoformat()
    if data.day > today_local():
        raise HTTPException(400, "Pausen lassen sich nur für heute und vergangene Tage nachtragen")
    ensure_open(conn, uid, [data.day])
    if data.breaks is not None and not data.breaks:
        raise HTTPException(400, "Keine Pause eingetragen – für „keine Pause“ bitte 0 Minuten angeben")
    try:
        new = breaks.normalize([b.model_dump() if hasattr(b, "model_dump") else b.dict() for b in data.breaks]) if data.breaks is not None else None
    except ValueError as e:
        raise HTTPException(400, str(e))
    old = _current(conn, uid, day)
    who = conn.execute("SELECT display_name FROM users WHERE id = ?", (uid,)).fetchone()
    mode = get_setting(conn, "break_self_service") or "approval"
    if user["is_admin"] or mode == "direct":
        if not user["is_admin"] and uid != user["id"]:
            raise HTTPException(403, "Nur eigene Pausen")
        breaks.replace(conn, uid, day, new, user["id"])
        audit(conn, user["id"], "breaks_set", f"user:{uid}", f"{day}: {breaks.text(old)} → {breaks.text(new or [])}")
        return {"status": "saved", "text": breaks.text(new or [])}
    if mode == "off":
        raise HTTPException(403, "Pausen tragen bei euch nur Administratoren nach – bitte dort melden")
    # mit Freigabe: Korrekturantrag der Art „Pausen“
    if _pending(conn, uid, day):
        raise HTTPException(409, "Für diesen Tag gibt es schon einen offenen Pausen-Antrag")
    reason = (data.reason or "").strip() or "Pausen nachgetragen"
    if len(reason) < 3:
        raise HTTPException(400, "Bitte kurz begründen")
    cur = conn.execute(
        "INSERT INTO correction_requests(user_id, kind, reason, created_at, break_day, payload) "
        "VALUES (?, 'breaks', ?, ?, ?, ?)",
        (uid, reason, now_utc_str(), day, breaks.to_json({"old": old, "new": new})))
    req = _load(conn, cur.lastrowid)
    audit(conn, user["id"], "request_created", f"request:{req['id']}", f"breaks {day}: {reason}")
    out = request_out(req)
    admins = [r["email"] for r in conn.execute(
        "SELECT email FROM users WHERE is_admin = 1 AND active = 1 AND id != ? AND email IS NOT NULL", (uid,))]
    _mail(conn, admins, f"Zeiterfassung: Pausen-Antrag von {who['display_name']}",
          "\n".join([f"{who['display_name']} hat Pausen für den {data.day:%d.%m.%Y} nachgetragen.", "",
                     f"Bisher:     {out['old_text']}", f"Beantragt:  {out['new_text']}", f"Begründung: {reason}", "",
                     "Genehmigen oder ablehnen unter Verwaltung → Anträge."]))
    return {"status": "requested", "request": out}
