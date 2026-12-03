"""#8: Urlaubsanspruch je Jahr (Azubis) und halbe Betriebsruhetage mit automatischem halben Urlaub."""
import os
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.auto_absences import ensure_half_free_vacation
from app.db import connect
from app.main import app


@pytest.fixture(scope="module")
def admin():
    with TestClient(app) as c:
        assert c.post("/api/v1/auth/login", json={"username": "admin", "password": os.environ["ZE_ADMIN_PASSWORD"]}).status_code == 200
        yield c


def _user(admin, name, start="2026-01-01"):
    r = admin.post("/api/v1/users", json={"username": name, "display_name": name.title(), "password": "geheim123",
                                         "tracking_start": start, "weekly_hours": 40, "vacation_days_per_year": 30})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_vacation_per_year(admin):
    uid = _user(admin, "azubi")
    r = admin.put(f"/api/v1/users/{uid}/vacation-years", json={"years": {"2027": 25, "2028": 27.5}})
    assert r.status_code == 200 and r.json()["years"] == {"2027": 25.0, "2028": 27.5}
    acc = lambda y: admin.get("/api/v1/reports/year", params={"user_id": uid, "year": y}).json()["vacation"]
    assert acc(2026)["entitlement"] == 30
    v27 = acc(2027)
    assert v27["entitlement"] == 25 and v27["carryover"] == 30  # Rest aus 2026 wird übertragen
    assert acc(2028)["entitlement"] == 27.5 and acc(2029)["entitlement"] == 30
    users = admin.get("/api/v1/users").json()
    assert [u for u in users if u["id"] == uid][0]["vacation_years"] == {"2027": 25.0, "2028": 27.5}
    assert admin.put(f"/api/v1/users/{uid}/vacation-years", json={"years": {"2027": 99}}).status_code == 400
    assert admin.put(f"/api/v1/users/{uid}/vacation-years", json={"years": {}}).json()["years"] == {}
    assert acc(2027)["entitlement"] == 30


def test_half_free_days(admin):
    uid = _user(admin, "halbtag")
    r = admin.patch("/api/v1/settings", json={"company_free_days": "12-24 halb, 12-31 halb", "half_free_vacation": False})
    assert r.status_code == 200, r.text
    assert r.json()["company_free_days"] == "12-24 halb, 12-31 halb"
    assert admin.patch("/api/v1/settings", json={"company_free_days": "12-24 quatsch"}).status_code == 400
    # 24.12.2026 ist ein Donnerstag: halbes Soll
    rep = admin.get("/api/v1/reports/user", params={"user_id": uid, "from": "2026-12-24", "to": "2026-12-24"}).json()
    d = rep["days"][0]
    assert d["half_free"] == "Betriebsruhe (½)" and d["absence_label"] == "Betriebsruhe (½)"
    hol = admin.get("/api/v1/holidays", params={"year": 2026}).json()["days"]
    assert {"date": "2026-12-24", "name": "Betriebsruhe (½)", "weekday": "Do"} in hol
    # automatisch: halber Urlaub, Soll 0
    admin.patch("/api/v1/settings", json={"half_free_vacation": True})
    with connect() as conn:
        ensure_half_free_vacation(conn, date(2026, 12, 1))  # (läuft auch schon beim Speichern der Einstellung)
        assert ensure_half_free_vacation(conn, date(2026, 12, 1)) == 0  # nur einmal
        ab = conn.execute("SELECT * FROM absences WHERE user_id = ? AND day = '2026-12-24'", (uid,)).fetchone()
        assert ab["kind"] == "urlaub" and ab["half_day"] == 1
    rep = admin.get("/api/v1/reports/user", params={"user_id": uid, "from": "2026-12-24", "to": "2026-12-24"}).json()
    d = rep["days"][0]
    assert d["absence_label"] == "Urlaub (½) · Betriebsruhe (½)"
    vac = admin.get("/api/v1/reports/year", params={"user_id": uid, "year": 2026}).json()["vacation"]
    assert vac["taken"] + vac["planned"] == 1.0  # 2 × ½
    # gelöscht → kommt nicht wieder
    with connect() as conn:
        conn.execute("DELETE FROM absences WHERE user_id = ? AND day = '2026-12-31'", (uid,))
        ensure_half_free_vacation(conn, date(2026, 12, 1))
        assert not conn.execute("SELECT 1 FROM absences WHERE user_id = ? AND day = '2026-12-31'", (uid,)).fetchone()
    rep = admin.get("/api/v1/reports/user", params={"user_id": uid, "from": "2026-12-31", "to": "2026-12-31"}).json()
    assert rep["days"][0]["absence_label"] == "Betriebsruhe (½)"  # halb frei, halb arbeiten
    admin.patch("/api/v1/settings", json={"company_free_days": ""})


def test_half_free_target_math():
    """Soll an einem halben Betriebsruhetag (vergangenes Datum, damit es zählt)."""
    from app.reports import compute_report

    def set_setting(conn, k, v):
        conn.execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?, ?)", (k, v))
    with connect() as conn:
        set_setting(conn, "company_free_days", "03-02 halb, 03-03 halb")
        set_setting(conn, "half_free_vacation", "0")
        conn.execute("INSERT INTO users(username, display_name, password_hash, weekly_hours, workdays, created_at, "
                     "tracking_start) VALUES ('hfmath', 'HF', 'x', 40, '1,2,3,4,5', '2026-01-01T00:00:00Z', '2026-01-01')")
        u = conn.execute("SELECT * FROM users WHERE username = 'hfmath'").fetchone()
        conn.execute("INSERT INTO absences(user_id, day, kind, half_day) VALUES (?, '2026-03-03', 'urlaub', 1)", (u["id"],))
        days = compute_report(conn, u, date(2026, 3, 2), date(2026, 3, 3))["days"]
        set_setting(conn, "company_free_days", "")
    assert days[0]["target_s"] == 4 * 3600   # halb frei
    assert days[1]["target_s"] == 0          # halb frei + halber Urlaub
