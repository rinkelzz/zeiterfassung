"""Auswertungen, Konten, CSV-Export und App-Einstellungen."""
import csv
import io
import re
import sqlite3
from datetime import date
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .. import csvsafe, netcfg
from ..config import THEMES, settings as app_settings
from ..db import audit, company_workdays, get_db, get_setting
from ..mailer import FORMATS, TRANSPORTS, MailError, mail_ready, not_ready_message, send_mail, send_report, valid_email
from ..report_files import parse_period, render
from ..dsm import write_ui_config
from ..holidays import BUNDESLAENDER, half_free_for_year, holidays_for_year, parse_company_free_days, parse_half_free_days, parse_regional, regional_all, regional_options
from ..reports import (
    ABSENCE_KINDS,
    BREAK_MODES,
    WEEKDAYS_DE,
    account_balance,
    break_rule,
    compute_report,
    vacation_account,
)
from ..security import admin_user, current_user
from ..timeutil import now_utc_str, today_local
from .entries import default_range, resolve_user_id

class _SafeWriter:
    """csv.writer, der Freitext gegen Formel-Injektion entschärft (siehe csvsafe)."""

    def __init__(self, w):
        self._w = w

    def writerow(self, values):
        self._w.writerow(csvsafe.row(values))


router = APIRouter(prefix="/api/v1", tags=["Auswertungen"])


def _load_user(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Nutzer nicht gefunden")
    return row


@router.get("/reports/user")
def user_report(
    user_id: Optional[int] = None,
    from_: Optional[date] = Query(None, alias="from"),
    to: Optional[date] = None,
    user=Depends(current_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Tagesgenaue Auswertung eines Nutzers (Standard: ich selbst, aktueller Monat)
    plus Gleitzeit-, Überstunden- und Urlaubskonto."""
    uid = resolve_user_id(user, user_id)
    d_from, d_to = default_range(from_, to)
    target = _load_user(conn, uid)
    rep = compute_report(conn, target, d_from, d_to)
    rep["account"] = account_balance(conn, target)
    rep["vacation"] = vacation_account(conn, target, d_to.year)
    return rep


@router.get("/reports/year")
def year_report(
    user_id: Optional[int] = None,
    year: Optional[int] = Query(None, ge=1990, le=2100),
    user=Depends(current_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Kompakte Jahresansicht für den Kalender."""
    uid = resolve_user_id(user, user_id)
    year = year or today_local().year
    target = _load_user(conn, uid)
    rep = compute_report(conn, target, date(year, 1, 1), date(year, 12, 31))
    keep = ("date", "absence", "absence_id", "absence_label", "half_day", "holiday", "workday",
            "worked_s", "worked", "before_start", "overtime_day")
    return {
        "year": year,
        "user": rep["user"],
        "days": [{k: d[k] for k in keep} for d in rep["days"]],
        "absence_days": rep["totals"]["absence_days"],
        "vacation": vacation_account(conn, target, year),
    }


@router.get("/holidays", tags=["Einstellungen"])
def list_holidays(
    year: Optional[int] = Query(None, ge=1990, le=2100),
    user=Depends(current_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Feiertage und betriebsfreie Tage eines Jahres für das eingestellte Bundesland."""
    year = year or today_local().year
    bl = get_setting(conn, "bundesland")
    raw = get_setting(conn, "company_free_days")
    days = holidays_for_year(year, bl, raw, get_setting(conn, "regional_holidays") or "default")
    for d, n in half_free_for_year(year, raw).items():
        days.setdefault(d, n)
    days = dict(sorted(days.items()))
    return {
        "year": year,
        "bundesland": bl,
        "bundesland_name": BUNDESLAENDER.get(bl, bl),
        "days": [{"date": d.isoformat(), "name": n, "weekday": WEEKDAYS_DE[d.weekday()]} for d, n in days.items()],
    }


@router.get("/reports/overview")
def overview(
    from_: Optional[date] = Query(None, alias="from"),
    to: Optional[date] = None,
    admin=Depends(admin_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Summen aller aktiven Mitarbeiter im Zeitraum – plus Kontostände und wer gerade da ist."""
    d_from, d_to = default_range(from_, to)
    present = {r["user_id"] for r in conn.execute("SELECT user_id FROM entries WHERE end_utc IS NULL")}
    rows = []
    for u in conn.execute("SELECT * FROM users WHERE active = 1 ORDER BY display_name").fetchall():
        rep = compute_report(conn, u, d_from, d_to)
        acc = account_balance(conn, u)
        vac = vacation_account(conn, u, today_local().year)
        rows.append({
            **rep["user"], "present": u["id"] in present, **rep["totals"],
            "balance": acc["balance"], "balance_s": acc["balance_s"],
            "account_gleitzeit": acc["gleitzeit"], "account_gleitzeit_s": acc["gleitzeit_s"],
            "account_ueberstunden": acc["ueberstunden"], "account_ueberstunden_s": acc["ueberstunden_s"],
            "vacation_remaining": vac["remaining"] if vac else None,
        })
    return {"from": d_from.isoformat(), "to": d_to.isoformat(), "users": rows}


def _num(v: float) -> str:
    return (f"{v:.1f}" if v % 1 else f"{int(v)}").replace(".", ",")


@router.get("/reports/export.csv")
def export_csv(
    user_id: Optional[int] = None,
    from_: Optional[date] = Query(None, alias="from"),
    to: Optional[date] = None,
    user=Depends(current_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    """CSV mit Semikolon und BOM – öffnet sich in deutschem Excel direkt richtig."""
    uid = resolve_user_id(user, user_id)
    d_from, d_to = default_range(from_, to)
    target = _load_user(conn, uid)
    rep = compute_report(conn, target, d_from, d_to)
    acc = account_balance(conn, target)
    vac = vacation_account(conn, target, d_to.year)

    buf = io.StringIO()
    w = _SafeWriter(csv.writer(buf, delimiter=";", lineterminator="\r\n"))
    w.writerow(["Mitarbeiter", target["display_name"]])
    w.writerow(["Zeitraum", f"{d_from:%d.%m.%Y} – {d_to:%d.%m.%Y}"])
    w.writerow([])
    w.writerow(["Datum", "Tag", "Kommen", "Gehen", "Pausenabzug", "Ist", "Soll", "Differenz", "Konto", "Abwesenheit", "davon Wegezeit"])
    for d in rep["days"]:
        w.writerow([
            date.fromisoformat(d["date"]).strftime("%d.%m.%Y"),
            d["weekday"],
            d["first_in"] or "",
            ("läuft" if d["running"] else d["last_out"]) or "",
            f"{d['break_deducted_s'] // 60} min" if d["break_deducted_s"] else "",
            d["worked"],
            d["target"],
            d["diff"],
            ("Überstunden" if d["account"] == "ueberstunden" else "Gleitzeit") if d["diff_s"] else "",
            d["absence_label"] or "",
            f"{d['travel_min']} min" if d["travel_min"] else "",
        ])
    t = rep["totals"]
    w.writerow([])
    w.writerow(["Summe", "", "", "", "", t["worked"], t["target"], t["diff"], "", ""])
    w.writerow(["davon Gleitzeit", "", "", "", "", "", "", t["gleitzeit"], "", ""])
    w.writerow(["davon Überstunden", "", "", "", "", "", "", t["ueberstunden"], "", ""])
    w.writerow([])
    w.writerow([f"Kontostand heute (seit {date.fromisoformat(acc['since']):%d.%m.%Y}, inkl. Übertrag)"])
    w.writerow(["Gleitzeit-Konto", acc["gleitzeit"]])
    w.writerow(["Überstunden-Konto", acc["ueberstunden"]])
    if vac:
        w.writerow([f"Urlaub {vac['year']}", f"Anspruch {_num(vac['entitlement'])}", f"Übertrag {_num(vac['carryover'])}",
                    f"genommen {_num(vac['taken'])}", f"geplant {_num(vac['planned'])}", f"Rest {_num(vac['remaining'])}"])

    audit(conn, user["id"], "export_csv", f"user:{uid}", f"{d_from} – {d_to}")
    filename = f"zeiterfassung_{target['username']}_{d_from}_{d_to}.csv"
    return Response(
        content="﻿" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# --- Berichte als Datei und per Mail -----------------------------------------

@router.get("/reports/download")
def download_report(
    period: str = Query(..., description="JJJJ-MM für einen Monat, JJJJ für ein Jahr"),
    format: str = Query("pdf", description="pdf oder xlsx"),
    user_id: Optional[int] = None,
    user=Depends(current_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Monats- oder Jahresbericht als PDF oder Excel."""
    uid = resolve_user_id(user, user_id)
    target = _load_user(conn, uid)
    if format not in FORMATS:
        raise HTTPException(400, "Format muss pdf oder xlsx sein")
    try:
        body, name, mime = render(conn, target, period, format)
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit(conn, user["id"], "report_download", f"user:{uid}", f"{period} {format}")
    return Response(content=body, media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


class MailReportIn(BaseModel):
    period: str = Field(..., description="JJJJ-MM oder JJJJ")
    user_id: Optional[int] = None


@router.post("/reports/mail")
def mail_report(data: MailReportIn, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    """Bericht sofort an die hinterlegte Adresse der Person schicken."""
    uid = resolve_user_id(user, data.user_id)
    target = _load_user(conn, uid)
    try:
        parse_period(data.period)
        to = send_report(conn, target, data.period, actor_id=user["id"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    except MailError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "to": to, "message": f"Bericht an {to} verschickt"}


# --- Monatszusammenfassung (alle Mitarbeiter, Filiale oder Verteiler) --------------------

def _summary_scope(conn, list_id: Optional[int], branch_id: Optional[int]):
    """(only, scope, suffix) für Download: alle, ein Verteiler oder eine Filiale."""
    from .. import summary
    if list_id and branch_id:
        raise HTTPException(400, "Entweder list_id oder branch_id")
    if list_id:
        lst = summary.get_list(conn, list_id)
        if not lst:
            raise HTTPException(404, "Verteiler nicht gefunden")
        only = None if lst["all_users"] else summary.selection_user_ids(conn, lst["branch_ids"], lst["user_ids"])
        return only, summary.scope_text(conn, lst), lst["name"]
    if branch_id:
        b = conn.execute("SELECT name FROM branches WHERE id = ?", (branch_id,)).fetchone()
        if not b:
            raise HTTPException(404, "Filiale nicht gefunden")
        return summary.selection_user_ids(conn, [branch_id], []), f"Filiale {b['name']}", b["name"]
    return None, "Alle Mitarbeiter", ""


def _file_suffix(text: str) -> str:
    """Filialname als ASCII-Anhang für den Dateinamen (Süd → Sued)."""
    import unicodedata
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue"), ("ß", "ss")):
        text = text.replace(a, b)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    keep = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in text.replace(" ", "_"))
    return ("_" + keep.strip("_")[:40]) if keep.strip("_") else ""


@router.get("/reports/summary")
def summary_download(
    period: str = Query(..., description="JJJJ-MM"),
    file: str = Query("pdf", description="pdf, xlsx oder reports (alle Arbeitszeitnachweise in einem PDF)"),
    list_id: Optional[int] = Query(None, description="nur die Mitarbeiter dieses Verteilers"),
    branch_id: Optional[int] = Query(None, description="nur die Mitarbeiter dieser Filiale"),
    admin=Depends(admin_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Monatszusammenfassung (z. B. fürs Steuerbüro) als PDF oder Excel – alle, ein Verteiler oder eine Filiale."""
    from .. import summary
    if file not in ("pdf", "xlsx", "reports"):
        raise HTTPException(400, "file muss pdf, xlsx oder reports sein")
    only, scope, suffix = _summary_scope(conn, list_id, branch_id)
    try:
        s = summary.build_summary(conn, period, only, scope)
    except ValueError as e:
        raise HTTPException(400, str(e))
    suf = _file_suffix(suffix)
    if file == "pdf":
        body, name, mime = summary.summary_pdf(s), f"Monatszusammenfassung_{period}{suf}.pdf", summary.MIME_PDF
    elif file == "xlsx":
        body, name, mime = summary.summary_xlsx(s), f"Monatszusammenfassung_{period}{suf}.xlsx", summary.MIME_XLSX
    else:
        body, name, mime = summary.reports_pdf(s), f"Arbeitszeitnachweise_{period}{suf}.pdf", summary.MIME_PDF
    audit(conn, admin["id"], "summary_download", None, f"{period} {file} {scope}")
    return Response(content=body, media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


class SummaryMailIn(BaseModel):
    period: str = Field(..., description="JJJJ-MM")
    list_id: Optional[int] = Field(None, description="nur dieser Verteiler – leer = alle Verteiler")


@router.post("/reports/summary/mail")
def summary_mail(data: SummaryMailIn, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    """Monatszusammenfassung sofort verschicken – an einen oder an alle Verteiler."""
    from .. import summary
    try:
        kind = parse_period(data.period)[0]
    except ValueError:
        kind = None
    if kind != "month":
        raise HTTPException(400, "Die Zusammenfassung gibt es pro Monat (JJJJ-MM)")
    if data.list_id:
        lst = summary.get_list(conn, data.list_id)
        if not lst:
            raise HTTPException(404, "Verteiler nicht gefunden")
        targets = [lst]
    else:
        targets = [x for x in summary.lists(conn) if summary.split_addresses(x["recipients"])]
    if not targets:
        raise HTTPException(400, "Noch kein Verteiler angelegt (Verwaltung → Mail → Monatszusammenfassung)")
    if not mail_ready(conn):
        raise HTTPException(400, not_ready_message(conn))
    sent, errors = [], []
    for lst in targets:
        try:
            to = summary.send_list(conn, data.period, lst, actor_id=admin["id"])
            summary._log(conn, data.period, lst["id"], True, ", ".join(to))
            sent.append({"list": lst["name"], "to": to})
        except MailError as e:
            summary._log(conn, data.period, lst["id"], False, lst["recipients"], str(e))
            errors.append(f"{lst['name']}: {e}")
    if errors and not sent:
        raise HTTPException(400, " · ".join(errors))
    return {"ok": not errors, "sent": sent, "errors": errors}


# Verteiler verwalten

class SummaryListIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    recipients: str = Field("", max_length=1000, description="Adressen, durch Komma getrennt")
    all_users: bool = True
    branch_ids: List[int] = Field(default_factory=list)
    user_ids: List[int] = Field(default_factory=list)
    with_reports: bool = True
    auto: bool = False
    send_when: str = Field("first", pattern="^(first|last)$", description="first = am 1. des Folgemonats, "
                                                                          "last = am letzten Tag des Monats")
    send_hour: int = Field(6, ge=0, le=23, description="ab dieser Stunde (Ortszeit)")


def _check_list(conn, data: SummaryListIn) -> Dict:
    from .. import summary
    addrs = summary.split_addresses(data.recipients)
    bad = [a for a in addrs if not valid_email(a)]
    if bad:
        raise HTTPException(400, f"Ungültige Adresse: {', '.join(bad)}")
    if len(addrs) > 10:
        raise HTTPException(400, "Höchstens 10 Adressen je Verteiler")
    if data.auto and not addrs:
        raise HTTPException(400, "Für den automatischen Versand bitte mindestens eine Adresse eintragen")
    b = sorted({int(x) for x in data.branch_ids})
    u = sorted({int(x) for x in data.user_ids})
    if b and len(b) != conn.execute(f"SELECT COUNT(*) FROM branches WHERE id IN ({','.join('?' * len(b))})", b).fetchone()[0]:
        raise HTTPException(400, "Unbekannte Filiale")
    if u and len(u) != conn.execute(f"SELECT COUNT(*) FROM users WHERE id IN ({','.join('?' * len(u))})", u).fetchone()[0]:
        raise HTTPException(400, "Unbekannter Mitarbeiter")
    if not data.all_users and not (b or u):
        raise HTTPException(400, "Bitte Filialen oder Mitarbeiter auswählen – oder „alle Mitarbeiter“")
    return {"name": data.name.strip(), "recipients": ", ".join(addrs), "all_users": 1 if data.all_users else 0,
            "branch_ids": "" if data.all_users else ",".join(map(str, b)),
            "user_ids": "" if data.all_users else ",".join(map(str, u)),
            "with_reports": 1 if data.with_reports else 0, "auto": 1 if data.auto else 0,
            "send_when": data.send_when, "send_hour": data.send_hour}


@router.get("/summary-lists", tags=["Einstellungen"])
def summary_lists(admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    """Verteiler der Monatszusammenfassung."""
    from .. import summary
    return [{**x, "scope": summary.scope_text(conn, x)} for x in summary.lists(conn)]


@router.post("/summary-lists", status_code=201, tags=["Einstellungen"])
def summary_list_create(data: SummaryListIn, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    from .. import summary
    v = _check_list(conn, data)
    cur = conn.execute(
        "INSERT INTO summary_lists(name, recipients, all_users, branch_ids, user_ids, with_reports, auto, send_when, "
        "send_hour, created_at) VALUES (:name, :recipients, :all_users, :branch_ids, :user_ids, :with_reports, :auto, "
        ":send_when, :send_hour, :now)",
        {**v, "now": now_utc_str()})
    audit(conn, admin["id"], "summary_list_create", None, f"{v['name']} → {v['recipients']}")
    lst = summary.get_list(conn, cur.lastrowid)
    return {**lst, "scope": summary.scope_text(conn, lst)}


@router.put("/summary-lists/{list_id}", tags=["Einstellungen"])
def summary_list_update(list_id: int, data: SummaryListIn, admin=Depends(admin_user),
                        conn: sqlite3.Connection = Depends(get_db)):
    from .. import summary
    if not summary.get_list(conn, list_id):
        raise HTTPException(404, "Verteiler nicht gefunden")
    v = _check_list(conn, data)
    conn.execute("UPDATE summary_lists SET name = :name, recipients = :recipients, all_users = :all_users, "
                 "branch_ids = :branch_ids, user_ids = :user_ids, with_reports = :with_reports, auto = :auto, "
                 "send_when = :send_when, send_hour = :send_hour WHERE id = :id", {**v, "id": list_id})
    audit(conn, admin["id"], "summary_list_update", None, f"{v['name']} → {v['recipients']}")
    lst = summary.get_list(conn, list_id)
    return {**lst, "scope": summary.scope_text(conn, lst)}


@router.delete("/summary-lists/{list_id}", tags=["Einstellungen"])
def summary_list_delete(list_id: int, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    from .. import summary
    lst = summary.get_list(conn, list_id)
    if not lst:
        raise HTTPException(404, "Verteiler nicht gefunden")
    conn.execute("DELETE FROM summary_lists WHERE id = ?", (list_id,))
    audit(conn, admin["id"], "summary_list_delete", None, lst["name"])
    return {"ok": True}


@router.get("/reports/mail-log", tags=["Einstellungen"])
def mail_log(limit: int = Query(100, le=500), admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    """Automatisch verschickte Berichte (und Fehlversuche)."""
    rows = conn.execute(
        "SELECT m.*, u.display_name FROM report_mails m JOIN users u ON u.id = m.user_id "
        "ORDER BY m.last_attempt DESC LIMIT ?", (limit,)).fetchall()
    out = [dict(r) for r in rows]
    for r in conn.execute("SELECT m.*, l.name AS list_name FROM summary_mail_log m LEFT JOIN summary_lists l "
                          "ON l.id = m.list_id ORDER BY m.last_attempt DESC LIMIT ?", (limit,)):
        out.append({**dict(r), "user_id": None, "summary": True,
                    "display_name": "Monatszusammenfassung" + (f" ({r['list_name']})" if r["list_name"] else "")})
    out.sort(key=lambda r: r.get("last_attempt") or "", reverse=True)
    return out[:limit]


class MailTestIn(BaseModel):
    to: str = Field(..., max_length=200)


@router.post("/settings/mail-test", tags=["Einstellungen"])
def mail_test(data: MailTestIn, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    try:
        send_mail(conn, data.to.strip(), "Zeiterfassung: Testmail",
                  "Hallo,\n\nder Mailversand der Zeiterfassung funktioniert.\n\n"
                  "Monats- und Jahresberichte kommen ab jetzt an die Adressen der Mitarbeiter.")
    except MailError as e:
        raise HTTPException(400, str(e))
    audit(conn, admin["id"], "mail_test", "", data.to)
    return {"ok": True, "message": f"Testmail an {data.to.strip()} verschickt"}


# --- App-Einstellungen ------------------------------------------------------

class SettingsIn(BaseModel):
    bundesland: Optional[str] = None
    company_free_days: Optional[str] = Field(None, max_length=300, description="z. B. 12-24, 12-31 – halbe Tage: 12-24 halb")
    half_free_vacation: Optional[bool] = Field(None, description="halbe Betriebsruhetage: andere Hälfte automatisch als Urlaub")
    close_last_day_hour: Optional[str] = Field(None, pattern=r"^(|[0-9]|1[0-9]|2[0-3])$",
                                               description="Monatsabschluss schon am letzten Tag ab dieser Stunde; leer = ab dem 1.")
    lan_warn_dismissed: Optional[bool] = Field(None, description="Hinweis „direkt per http erreichbar“ ausblenden")
    theme_default: Optional[str] = Field(None, description="Standard-Design für alle (classic, dsm, dark, warm)")
    company_workdays: Optional[List[int]] = Field(None, description="Arbeitstage der Firma (1 = Mo … 7 = So), im Abwesenheitskalender weiß")
    regional_holidays: Optional[List[str]] = Field(
        None, description="eingeschaltete regionale Feiertage des Bundeslands (Schlüssel aus regional_options)")
    break_mode: Optional[str] = Field(None, description="none, arbzg oder fixed")
    break_minutes: Optional[int] = Field(None, ge=0, le=120)
    break_after_min: Optional[int] = Field(None, ge=0, le=1440, description="Modus threshold: Abzug, sobald die "
                                           "Arbeitszeit diese Minuten übersteigt (360 = über 6 Stunden)")
    break_self_service: Optional[str] = Field(None, description="Pausen nachtragen durch Mitarbeiter: direct, approval, off")
    auto_break: Optional[bool] = Field(None, description="veraltet – entspricht break_mode arbzg/none")
    public_url: Optional[str] = Field(None, max_length=200, description="z. B. https://zeit.meinedomain.de – leer = automatisch")
    dsm_login: Optional[bool] = None
    dsm_auto_create: Optional[bool] = None
    dsm_admins: Optional[bool] = None
    dsm_url: Optional[str] = Field(None, max_length=200)
    travel_in_minutes: Optional[int] = Field(None, ge=0, le=120, description="Wegezeit beim Kommen (früher stempeln)")
    travel_out_minutes: Optional[int] = Field(None, ge=0, le=120, description="Wegezeit beim Gehen (später stempeln)")
    travel_sources: Optional[List[str]] = Field(None, description="Stempelwege mit Wegezeit: nfc, shortcut, watch, web, kiosk, link, api")
    smtp_host: Optional[str] = Field(None, max_length=200)
    smtp_port: Optional[int] = Field(None, ge=1, le=65535)
    smtp_security: Optional[str] = Field(None, description="starttls, ssl oder none")
    smtp_user: Optional[str] = Field(None, max_length=200)
    smtp_password: Optional[str] = Field(None, max_length=200, description="leer lassen = unverändert")
    smtp_from: Optional[str] = Field(None, max_length=200)
    smtp_from_name: Optional[str] = Field(None, max_length=100)
    mail_transport: Optional[str] = Field(None, description="smtp, graph (Microsoft 365) oder external (config.env)")
    graph_tenant: Optional[str] = Field(None, max_length=100, description="Verzeichnis-ID (Tenant) der Entra-App")
    graph_client_id: Optional[str] = Field(None, max_length=100, description="Anwendungs-ID (Client-ID)")
    graph_secret: Optional[str] = Field(None, max_length=300, description="Client-Secret; leer = unverändert")
    graph_cert_pem: Optional[str] = Field(None, max_length=20000, description="Zertifikat + Schlüssel (PEM); leer = unverändert")
    graph_clear: Optional[str] = Field(None, description="secret oder cert: gespeicherte Anmeldedaten löschen")
    graph_save_sent: Optional[bool] = Field(None, description="Kopie in „Gesendete Elemente“ ablegen")
    mail_monthly: Optional[bool] = None
    mail_yearly: Optional[bool] = None
    mail_formats: Optional[List[str]] = None
    open_limit_hours: Optional[float] = Field(None, ge=0, le=48, description="Erinnern nach X Stunden, 0 = aus")
    open_auto_close: Optional[bool] = Field(None, description="Um Mitternacht nach der Grenze automatisch beenden")
    arbzg_warnings: Optional[bool] = Field(None, description="Hinweise: über 10 h am Tag, unter 11 h Ruhezeit")


def _external_target() -> str:
    from .. import mail_external
    return mail_external.target()


def _cert_thumbprint(conn) -> str:
    pem = get_setting(conn, "graph_cert_pem")
    if not pem:
        return ""
    from .. import mail_graph
    try:
        return mail_graph.load_credentials(pem)["thumbprint"]
    except mail_graph.GraphError:
        return "ungültig"


def _settings_out(conn) -> dict:
    rule = break_rule(conn)
    return {
        "lan_access": netcfg.lan_access(),
        "lan_access_configured": netcfg.configured_lan(),
        "lan_allow": get_setting(conn, "lan_allow") or "",
        "bundesland": get_setting(conn, "bundesland"),
        "company_free_days": get_setting(conn, "company_free_days"),
        "half_free_vacation": get_setting(conn, "half_free_vacation") != "0",
        "close_last_day_hour": get_setting(conn, "close_last_day_hour") or "",
        "lan_warn_dismissed": get_setting(conn, "lan_warn_dismissed") == "1",
        "regional_options": regional_options(get_setting(conn, "bundesland")),
        "regional_by_land": regional_all(),
        "theme_default": get_setting(conn, "theme_default") or "classic",
        "themes": THEMES,
        "company_workdays": company_workdays(conn),
        "regional_holidays": sorted(parse_regional(get_setting(conn, "regional_holidays") or "default",
                                                   get_setting(conn, "bundesland"))),
        "break_mode": rule["mode"],
        "break_minutes": rule["minutes"],
        "break_after_min": rule["after_min"],
        "break_self_service": get_setting(conn, "break_self_service") or "approval",
        "auto_break": rule["mode"] == "arbzg",
        "bundeslaender": BUNDESLAENDER,
        "break_modes": BREAK_MODES,
        "absence_kinds": ABSENCE_KINDS,
        "public_url": get_setting(conn, "public_url"),
        "public_url_env": app_settings.public_url,
        "app_port": app_settings.port,
        "dsm_login": get_setting(conn, "dsm_login") == "1",
        "dsm_auto_create": get_setting(conn, "dsm_auto_create") == "1",
        "dsm_admins": get_setting(conn, "dsm_admins") == "1",
        "dsm_url": get_setting(conn, "dsm_url"),
        "travel_in_minutes": int(get_setting(conn, "travel_in_minutes") or 0),
        "travel_out_minutes": int(get_setting(conn, "travel_out_minutes") or 0),
        "travel_sources": [x for x in (get_setting(conn, "travel_sources") or "").split(",") if x],
        "smtp_host": get_setting(conn, "smtp_host"),
        "smtp_port": int(get_setting(conn, "smtp_port") or 587),
        "smtp_security": get_setting(conn, "smtp_security") or "starttls",
        "smtp_user": get_setting(conn, "smtp_user"),
        "smtp_password_set": bool(get_setting(conn, "smtp_password")),
        "smtp_from": get_setting(conn, "smtp_from"),
        "smtp_from_name": get_setting(conn, "smtp_from_name"),
        "mail_transport": get_setting(conn, "mail_transport") or "smtp",
        "mail_external": _external_target(),
        "graph_tenant": get_setting(conn, "graph_tenant"),
        "graph_client_id": get_setting(conn, "graph_client_id"),
        "graph_secret_set": bool(get_setting(conn, "graph_secret")),
        "graph_cert_thumbprint": _cert_thumbprint(conn),
        "graph_save_sent": get_setting(conn, "graph_save_sent") == "1",
        "mail_monthly": get_setting(conn, "mail_monthly") == "1",
        "mail_yearly": get_setting(conn, "mail_yearly") == "1",
        "mail_formats": [x for x in (get_setting(conn, "mail_formats") or "").split(",") if x],
        "open_limit_hours": float(get_setting(conn, "open_limit_hours") or 0),
        "open_auto_close": get_setting(conn, "open_auto_close") == "1",
        "arbzg_warnings": get_setting(conn, "arbzg_warnings") != "0",
    }


def _set(conn, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO app_settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


@router.get("/settings", tags=["Einstellungen"])
def get_settings(request: Request, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    out = _settings_out(conn)
    # Mailserver-Zugang geht nur Admins etwas an – und nie über einen Stempel-Schlüssel
    if not user["is_admin"] or getattr(request.state, "via_token", False):
        for k in [k for k in out if k.startswith("smtp_")]:
            out.pop(k)
    return out


class LanIn(BaseModel):
    lan: bool


class LanAllowIn(BaseModel):
    allow: str = Field("", max_length=500, description="erlaubte Adressen/Netze, z. B. 192.168.1.20, 172.16.0.0/12")


@router.post("/settings/lan-allow", tags=["Einstellungen"])
def change_lan_allow(data: LanAllowIn, request: Request, admin=Depends(admin_user),
                     conn: sqlite3.Connection = Depends(get_db)):
    """Direktzugriff nur von bestimmten Adressen erlauben – z. B. dem eigenen Reverse Proxy (Nginx) auf einem
    anderen Gerät. Die NAS selbst (DSM-Fenster, DSM-Reverse-Proxy) darf immer. Gilt sofort."""
    try:
        nets = netcfg.parse_allow(data.allow)
    except ValueError as e:
        raise HTTPException(400, str(e))
    peer = request.scope.get("ze_peer") or ""
    if nets and not netcfg.peer_allowed(peer, nets):
        raise HTTPException(400, f"Damit würdest du dich selbst aussperren – dein Gerät ({peer}) ist nicht dabei. "
                                 "Ruf die Zeiterfassung über den Reverse Proxy oder das DSM-Fenster auf, oder nimm "
                                 "deine Adresse mit auf.")
    raw = ", ".join(str(n) if n.prefixlen != n.max_prefixlen else str(n.network_address) for n in nets)
    old = get_setting(conn, "lan_allow") or ""
    _set(conn, "lan_allow", raw)
    netcfg.set_allowed(raw)
    if raw != old:
        audit(conn, admin["id"], "lan_allow_changed", "settings", f"{old or 'alle'} → {raw or 'alle'}")
    return {"lan_allow": raw}


@router.post("/settings/lan", tags=["Einstellungen"])
def change_lan(data: LanIn, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    """Direkt im Netzwerk erreichbar (http://NAS:8765) ein- oder ausschalten – gilt nach dem Neustart des Pakets."""
    if data.lan != netcfg.configured_lan():
        try:
            netcfg.write_host(netcfg.LAN_HOST if data.lan else netcfg.LOCAL_HOST)
        except OSError as e:
            raise HTTPException(500, f"config.env nicht schreibbar: {e}")
        audit(conn, admin["id"], "lan_access_changed", "settings", "Direktzugriff im Netzwerk " + ("an" if data.lan else "aus"))
    return {"lan_access": netcfg.lan_access(), "lan_access_configured": netcfg.configured_lan()}


@router.patch("/settings", tags=["Einstellungen"])
def update_settings(data: SettingsIn, admin=Depends(admin_user), conn: sqlite3.Connection = Depends(get_db)):
    changes = data.model_dump(exclude_unset=True)
    if "bundesland" in changes:
        bl = (data.bundesland or "").upper()
        if bl not in BUNDESLAENDER:
            raise HTTPException(400, "Unbekanntes Bundesland")
        if bl != get_setting(conn, "bundesland") and "regional_holidays" not in changes:
            _set(conn, "regional_holidays", "default")  # neues Land → dessen Voreinstellung
        _set(conn, "bundesland", bl)
    if "company_workdays" in changes:
        days = sorted(set(data.company_workdays or []))
        if not days or any(d < 1 or d > 7 for d in days):
            raise HTTPException(400, "Arbeitstage: mindestens ein Wochentag (1 = Mo … 7 = So)")
        _set(conn, "company_workdays", ",".join(str(d) for d in days))
    if "theme_default" in changes:
        if data.theme_default not in THEMES:
            raise HTTPException(400, "Unbekanntes Design")
        _set(conn, "theme_default", data.theme_default)
    if "regional_holidays" in changes:
        bl_now = get_setting(conn, "bundesland")
        opts = regional_options(bl_now)
        chosen = [k for k in (data.regional_holidays or []) if k in opts]
        unknown = [k for k in (data.regional_holidays or []) if k not in opts]
        if unknown:
            raise HTTPException(400, f"Unbekannter regionaler Feiertag für {bl_now}: {', '.join(unknown)}")
        _set(conn, "regional_holidays", ",".join(chosen) or "-")  # "-" = bewusst keine
    if "company_free_days" in changes:
        raw = data.company_free_days or ""
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        valid = parse_company_free_days(raw)
        half = parse_half_free_days(raw)
        if len(valid) + len(half) != len(parts):
            raise HTTPException(400, "Betriebsfreie Tage im Format MM-TT angeben, z. B. 12-24, 12-31 – "
                                     "halbe Tage mit „halb“, z. B. 12-24 halb")
        _set(conn, "company_free_days", ", ".join([f"{m:02d}-{d:02d}" for m, d in valid]
                                                  + [f"{m:02d}-{d:02d} halb" for m, d in half]))
    if data.half_free_vacation is not None:
        _set(conn, "half_free_vacation", "1" if data.half_free_vacation else "0")
    if data.close_last_day_hour is not None:
        _set(conn, "close_last_day_hour", data.close_last_day_hour)
    if data.lan_warn_dismissed is not None:
        _set(conn, "lan_warn_dismissed", "1" if data.lan_warn_dismissed else "0")
    if data.auto_break is not None and data.break_mode is None:
        _set(conn, "break_mode", "arbzg" if data.auto_break else "none")
    if data.break_mode is not None:
        if data.break_mode not in BREAK_MODES:
            raise HTTPException(400, "Pausenmodus muss none, arbzg, fixed, threshold oder actual sein")
        _set(conn, "break_mode", data.break_mode)
    if data.break_minutes is not None:
        _set(conn, "break_minutes", str(data.break_minutes))
    if data.break_after_min is not None:
        _set(conn, "break_after_min", str(data.break_after_min))
    if data.break_self_service is not None:
        if data.break_self_service not in ("direct", "approval", "off"):
            raise HTTPException(400, "Pausen nachtragen: direct, approval oder off")
        _set(conn, "break_self_service", data.break_self_service)
    for key in ("travel_in_minutes", "travel_out_minutes"):
        if changes.get(key) is not None:
            _set(conn, key, str(changes[key]))
    if data.travel_sources is not None:
        allowed = ("nfc", "shortcut", "watch", "web", "kiosk", "link", "api")
        bad = [x for x in data.travel_sources if x not in allowed]
        if bad:
            raise HTTPException(400, f"Unbekannter Stempelweg: {', '.join(bad)}")
        _set(conn, "travel_sources", ",".join(dict.fromkeys(data.travel_sources)))
    for key in ("dsm_login", "dsm_auto_create", "dsm_admins"):
        if changes.get(key) is not None:
            _set(conn, key, "1" if changes[key] else "0")
    if changes.get("dsm_url"):
        from ..dsm_auth import local_dsm_url
        url = local_dsm_url(data.dsm_url)
        if not url:
            raise HTTPException(400, "Die DSM-Adresse muss auf die NAS selbst zeigen, z. B. http://127.0.0.1:5000 "
                                     "oder https://localhost:5001 – andere Rechner sind aus Sicherheitsgründen nicht erlaubt.")
        _set(conn, "dsm_url", url)
    for key in ("smtp_host", "smtp_user", "smtp_from_name"):
        if key in changes:
            _set(conn, key, (changes[key] or "").strip())
    if "smtp_from" in changes:
        addr = (data.smtp_from or "").strip()
        if addr and not valid_email(addr):
            raise HTTPException(400, "Absenderadresse ist ungültig")
        _set(conn, "smtp_from", addr)
    if changes.get("smtp_port") is not None:
        _set(conn, "smtp_port", str(data.smtp_port))
    if changes.get("smtp_security") is not None:
        if data.smtp_security not in ("starttls", "ssl", "none"):
            raise HTTPException(400, "Verschlüsselung muss starttls, ssl oder none sein")
        _set(conn, "smtp_security", data.smtp_security)
    if data.smtp_password:  # leer = unverändert
        _set(conn, "smtp_password", data.smtp_password)
    if changes.get("mail_transport") is not None:
        if data.mail_transport not in TRANSPORTS:
            raise HTTPException(400, "Mailweg muss smtp, graph oder external sein")
        if data.mail_transport == "external" and not _external_target():
            raise HTTPException(400, "Ein eigener Mailweg wird in der config.env der NAS eingetragen "
                                     "(ZE_MAIL_COMMAND oder ZE_MAIL_SOCKET) – danach Paket neu starten")
        _set(conn, "mail_transport", data.mail_transport)
    for key in ("graph_tenant", "graph_client_id"):
        if key in changes:
            val = (changes[key] or "").strip()
            if val and not re.match(r"^[A-Za-z0-9.-]{3,100}$", val):
                raise HTTPException(400, "Tenant- und Client-ID: z. B. 0f1e2d3c-… (GUID) oder firma.onmicrosoft.com")
            _set(conn, key, val)
    if data.graph_secret:
        _set(conn, "graph_secret", data.graph_secret.strip())
    if data.graph_cert_pem:
        from .. import mail_graph
        try:
            mail_graph.load_credentials(data.graph_cert_pem)
        except mail_graph.GraphError as e:
            raise HTTPException(400, str(e))
        _set(conn, "graph_cert_pem", data.graph_cert_pem.strip())
    if data.graph_clear in ("secret", "cert"):
        _set(conn, "graph_secret" if data.graph_clear == "secret" else "graph_cert_pem", "")
    if changes.get("graph_save_sent") is not None:
        _set(conn, "graph_save_sent", "1" if data.graph_save_sent else "0")
    if changes.get("open_limit_hours") is not None:
        _set(conn, "open_limit_hours", f"{data.open_limit_hours:g}")
    if changes.get("arbzg_warnings") is not None:
        _set(conn, "arbzg_warnings", "1" if data.arbzg_warnings else "0")
    if changes.get("open_auto_close") is not None:
        _set(conn, "open_auto_close", "1" if data.open_auto_close else "0")
    for key in ("mail_monthly", "mail_yearly"):
        if changes.get(key) is not None:
            _set(conn, key, "1" if changes[key] else "0")
    if data.mail_formats is not None:
        fm = [x for x in dict.fromkeys(data.mail_formats) if x in FORMATS]
        if not fm:
            raise HTTPException(400, "Mindestens ein Anhang (pdf oder xlsx) auswählen")
        _set(conn, "mail_formats", ",".join(fm))
    if "public_url" in changes:
        url = (data.public_url or "").strip().rstrip("/")
        if url and not re.match(r"^https?://[^\s/]+(/[^\s]*)?$", url):
            raise HTTPException(400, "Adresse muss mit http:// oder https:// beginnen, z. B. https://zeit.meinedomain.de")
        _set(conn, "public_url", url)
        write_ui_config(conn)
    if changes:
        logged = {k: ("***" if k in ("smtp_password", "graph_secret", "graph_cert_pem") else v) for k, v in changes.items()}
        audit(conn, admin["id"], "settings_updated", ",".join(sorted(changes)), str(logged))
    if {"company_free_days", "half_free_vacation", "bundesland"} & set(changes):
        from ..auto_absences import ensure_half_free_vacation
        ensure_half_free_vacation(conn)
    return _settings_out(conn)


AUDIT_ACTIONS = {
    # Aktion: (Bereich, Bezeichnung)
    "clock_in": ("buchungen", "Kommen gestempelt"),
    "clock_out": ("buchungen", "Gehen gestempelt"),
    "entry_created": ("buchungen", "Buchung angelegt"),
    "entry_updated": ("buchungen", "Buchung geändert"),
    "entry_deleted": ("buchungen", "Buchung gelöscht"),
    "entry_merged": ("buchungen", "Buchungen zusammengeführt"),
    "entry_auto_closed": ("buchungen", "Buchung automatisch beendet"),
    "entry_reminder": ("buchungen", "Erinnerung: noch eingestempelt"),
    "absence_set": ("buchungen", "Abwesenheit eingetragen"),
    "absence_deleted": ("buchungen", "Abwesenheit entfernt"),
    "dayflag_set": ("buchungen", "Ü-Tag geändert"),
    "import": ("buchungen", "CSV-Import"),
    "request_created": ("antraege", "Korrekturantrag gestellt"),
    "request_approved": ("antraege", "Korrekturantrag genehmigt"),
    "request_rejected": ("antraege", "Korrekturantrag abgelehnt"),
    "request_withdrawn": ("antraege", "Korrekturantrag zurückgezogen"),
    "month_closed": ("abschluss", "Monat abgeschlossen"),
    "month_reopened": ("abschluss", "Monat wieder geöffnet"),
    "user_created": ("mitarbeiter", "Mitarbeiter angelegt"),
    "user_created_dsm": ("mitarbeiter", "Mitarbeiter aus DSM angelegt"),
    "user_admin_dsm": ("mitarbeiter", "Admin-Recht aus DSM"),
    "user_updated": ("mitarbeiter", "Mitarbeiter geändert"),
    "user_purged": ("mitarbeiter", "Mitarbeiter endgültig gelöscht"),
    "schedule_set": ("mitarbeiter", "Wochenarbeitszeit geändert"),
    "schedule_deleted": ("mitarbeiter", "Wochenarbeitszeit-Eintrag gelöscht"),
    "password_changed": ("mitarbeiter", "Passwort geändert"),
    "profile_updated": ("mitarbeiter", "Eigene Angaben geändert"),
    "token_created": ("mitarbeiter", "iPhone-Zugang erstellt"),
    "token_deleted": ("mitarbeiter", "iPhone-Zugang gesperrt"),
    "pin_set": ("mitarbeiter", "Kiosk-PIN gesetzt"),
    "pin_removed": ("mitarbeiter", "Kiosk-PIN entfernt"),
    "kiosk_pin_wrong": ("anmeldung", "Falsche PIN am Kiosk"),
    "kiosk_created": ("einstellungen", "Kiosk-Tablet freigeschaltet"),
    "kiosk_deleted": ("einstellungen", "Kiosk-Tablet gesperrt"),
    "kiosk_branch": ("einstellungen", "Kiosk-Tablet: Filiale geändert"),
    "kiosk_updated": ("einstellungen", "Kiosk-Tablet: Anzeige geändert"),
    "calendar_feed_created": ("einstellungen", "Kalender-Abo angelegt"),
    "calendar_feed_deleted": ("einstellungen", "Kalender-Abo gelöscht"),
    "branch_saved": ("einstellungen", "Filiale gespeichert"),
    "branch_deleted": ("einstellungen", "Filiale gelöscht"),
    "leave_requested": ("antraege", "Urlaubsantrag gestellt"),
    "leave_approved": ("antraege", "Urlaubsantrag genehmigt"),
    "leave_rejected": ("antraege", "Urlaubsantrag abgelehnt"),
    "leave_withdrawn": ("antraege", "Urlaubsantrag zurückgezogen"),
    "login": ("anmeldung", "Anmeldung"),
    "settings_updated": ("einstellungen", "Einstellungen geändert"),
    "mail_test": ("einstellungen", "Testmail"),
    "backup_created": ("einstellungen", "Sicherung erstellt"),
    "backup_download": ("einstellungen", "Sicherung heruntergeladen"),
    "backup_restored": ("einstellungen", "Sicherung wiederhergestellt"),
    "backup_deleted": ("einstellungen", "Sicherung gelöscht"),
    "export_csv": ("berichte", "CSV-Export"),
    "report_download": ("berichte", "Bericht heruntergeladen"),
    "report_mailed": ("berichte", "Bericht per Mail"),
}
AUDIT_CATEGORIES = {
    "buchungen": "Buchungen & Abwesenheiten", "antraege": "Korrekturanträge", "abschluss": "Monatsabschluss",
    "mitarbeiter": "Mitarbeiter & Zugänge", "einstellungen": "Einstellungen & Sicherung",
    "berichte": "Berichte & Export", "anmeldung": "Anmeldungen",
}
_ISO_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?\+00:00")


def _audit_text(details: str, names: dict) -> str:
    """Zeitstempel in Ortszeit, „user:5“ als Name, „None“ als „offen“."""
    from ..timeutil import parse_utc, to_local
    text = _ISO_UTC.sub(lambda m: to_local(parse_utc(m.group(0))).strftime("%d.%m.%Y %H:%M"), details or "")
    text = re.sub(r"\buser:(\d+)", lambda m: names.get(int(m.group(1)), "Nutzer " + m.group(1)), text)
    return text.replace(" – None", " – offen")


_SOURCES = {"web": "über die Weboberfläche", "nfc": "per NFC", "shortcut": "per Kurzbefehl/Standort",
            "kiosk": "am Kiosk", "api": "über die Schnittstelle", "manual": "von Hand"}


def _audit_polish(action: str, text: str) -> str:
    """Technische Kürzel in Klartext."""
    if action == "login":
        return {"local": "mit Passwort", "dsm": "mit DSM-Konto"}.get(text, text)
    if action in ("clock_in", "clock_out"):
        src, _, rest = text.partition(" ")
        return (_SOURCES.get(src, src) + (" " + rest if rest else "")).strip()
    if action == "request_created":
        for k, v in (("add:", "Nachtrag:"), ("change:", "Änderung:"), ("delete:", "Löschung:")):
            if text.startswith(k):
                return v + text[len(k):]
    if action == "month_closed":
        def hm(m):
            v = int(m.group(1))
            return f"{'-' if v < 0 else '+' if v > 0 else ''}{abs(v) // 60}:{abs(v) % 60:02d} h"
        text = re.sub(r"(-?\d+) min", hm, text)
        text = re.sub(r"^(\d{4})-(\d{2})", lambda m: f"{m[2]}/{m[1]}", text)
    return text


def _audit_query(conn, user_id, d_from, d_to, category, q):
    from ..timeutil import day_start_utc, to_utc_str
    sql, args = " WHERE 1 = 1", []
    if user_id:
        sql += " AND (a.subject_user_id = ? OR a.actor_id = ?)"
        args += [user_id, user_id]
    if d_from:
        sql += " AND a.ts >= ?"
        args.append(to_utc_str(day_start_utc(d_from)))
    if d_to:
        from datetime import timedelta
        sql += " AND a.ts < ?"
        args.append(to_utc_str(day_start_utc(d_to + timedelta(days=1))))
    if category:
        acts = [k for k, (c, _) in AUDIT_ACTIONS.items() if c == category]
        if not acts:
            raise HTTPException(400, "Unbekannter Bereich")
        sql += f" AND a.action IN ({','.join('?' * len(acts))})"
        args += acts
    if q:
        # „14.10.2026“ → „2026-10-14“, so wie es gespeichert ist (Zeitstempel in UTC – kurz nach Mitternacht
        # kann ein Eintrag am Vortag stehen)
        iso = re.sub(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", lambda m: f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}", q.strip())
        sql += " AND (a.details LIKE ? OR a.details LIKE ? OR a.target LIKE ? OR a.action LIKE ?)"
        args += [f"%{q.strip()}%", f"%{iso}%", f"%{q.strip()}%", f"%{q.strip()}%"]
    return sql, args


def _audit_rows(conn, where, args, limit, before_id=None):
    from ..timeutil import local_iso
    if before_id:
        where += " AND a.id < ?"
        args = args + [before_id]
    rows = conn.execute(
        "SELECT a.*, COALESCE(u.display_name, du.display_name || ' (gelöscht)') AS actor, "
        "COALESCE(s.display_name, ds.display_name || ' (gelöscht)') AS subject FROM audit_log a "
        "LEFT JOIN users u ON u.id = a.actor_id LEFT JOIN users s ON s.id = a.subject_user_id "
        "LEFT JOIN deleted_users du ON du.id = a.actor_id LEFT JOIN deleted_users ds ON ds.id = a.subject_user_id"
        + where + " ORDER BY a.id DESC LIMIT ?", args + [limit]).fetchall()
    names = {r["id"]: r["display_name"] + " (gelöscht)" for r in conn.execute("SELECT id, display_name FROM deleted_users")}
    names.update({r["id"]: r["display_name"] for r in conn.execute("SELECT id, display_name FROM users")})
    out = []
    for r in rows:
        cat, label = AUDIT_ACTIONS.get(r["action"], ("", r["action"]))
        out.append({**dict(r), "ts_local": local_iso(r["ts"]), "category": cat, "label": label,
                    "text": _audit_polish(r["action"], _audit_text(r["details"], names))})
    return out


@router.get("/audit", tags=["Einstellungen"])
def audit_log(
    user_id: Optional[int] = Query(None, description="Mitarbeiter: betroffen oder handelnd"),
    from_: Optional[date] = Query(None, alias="from"),
    to: Optional[date] = None,
    category: Optional[str] = Query(None, description=", ".join(AUDIT_CATEGORIES)),
    q: Optional[str] = Query(None, max_length=100, description="Suchtext"),
    before_id: Optional[int] = Query(None, description="zum Nachladen: nur Einträge älter als diese ID"),
    limit: int = Query(200, ge=1, le=1000),
    admin=Depends(admin_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Protokoll aller Änderungen – wichtig für nachvollziehbare Arbeitszeitnachweise. Neueste zuerst."""
    where, args = _audit_query(conn, user_id, from_, to, category, q)
    return _audit_rows(conn, where, args, limit, before_id)


@router.get("/audit/categories", tags=["Einstellungen"])
def audit_categories(admin=Depends(admin_user)):
    return AUDIT_CATEGORIES


@router.get("/audit/export.csv", tags=["Einstellungen"])
def audit_export(
    user_id: Optional[int] = None,
    from_: Optional[date] = Query(None, alias="from"),
    to: Optional[date] = None,
    category: Optional[str] = None,
    q: Optional[str] = Query(None, max_length=100),
    admin=Depends(admin_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Änderungsprotokoll als CSV (Semikolon, für Excel)."""
    where, args = _audit_query(conn, user_id, from_, to, category, q)
    rows = _audit_rows(conn, where, args, 100000)
    buf = io.StringIO()
    w = _SafeWriter(csv.writer(buf, delimiter=";", lineterminator="\r\n"))
    w.writerow(["Zeitpunkt", "Wer", "Betrifft", "Bereich", "Aktion", "Details"])
    for r in rows:
        ts = r["ts_local"][:16].replace("T", " ") if r["ts_local"] else ""
        w.writerow([ts, r["actor"] or "System", r["subject"] or "", AUDIT_CATEGORIES.get(r["category"], ""),
                    r["label"], r["text"]])
    audit(conn, admin["id"], "export_csv", "audit", f"Änderungsprotokoll, {len(rows)} Einträge")
    return Response(content="\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="aenderungsprotokoll.csv"'})
