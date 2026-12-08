"""SQLite-Datenbank: Schema, Migrationen und Verbindung pro Request."""
import secrets
import sqlite3
from typing import Iterator

from .config import settings
from .timeutil import local_date_of, now_utc_str

SCHEMA_VERSION = 24

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name  TEXT NOT NULL,
    password_hash TEXT,
    is_admin      INTEGER NOT NULL DEFAULT 0,
    active        INTEGER NOT NULL DEFAULT 1,
    weekly_hours  REAL NOT NULL DEFAULT 40,
    workdays      TEXT NOT NULL DEFAULT '1,2,3,4,5',   -- ISO-Wochentage, 1 = Montag
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_tokens (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash   TEXT NOT NULL UNIQUE,
    label        TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    last_used_at TEXT
);

CREATE TABLE IF NOT EXISTS entries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    start_utc   TEXT NOT NULL,
    end_utc     TEXT,
    source      TEXT NOT NULL DEFAULT 'web',   -- web, shortcut, kiosk, nfc, manual
    note        TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT,
    updated_by  INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_entries_user_start ON entries(user_id, start_utc);
-- höchstens eine offene Buchung pro Nutzer
CREATE UNIQUE INDEX IF NOT EXISTS idx_entries_one_open ON entries(user_id) WHERE end_utc IS NULL;

CREATE TABLE IF NOT EXISTS absences (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day      TEXT NOT NULL,                    -- YYYY-MM-DD (lokal)
    kind     TEXT NOT NULL,                    -- urlaub, krank, feiertag, frei, sonstiges
    note     TEXT,
    UNIQUE(user_id, day)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT NOT NULL,
    actor_id  INTEGER,
    action    TEXT NOT NULL,
    target    TEXT,
    details   TEXT
);

CREATE TABLE IF NOT EXISTS app_settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {
    # Automatischer Pausenabzug nach ArbZG (>6h: 30 min, >9h: 45 min)
    "auto_break": "0",  # veraltet (bis 0.2.x), wird nach break_mode migriert
    # Pausenabzug: none | arbzg | fixed
    "break_mode": "none",
    "break_minutes": "30",
    "break_after_min": "360",
    "break_self_service": "approval",  # Pausen nachtragen durch Mitarbeiter: direct | approval | off      # Modus „threshold“: Abzug, sobald die Arbeitszeit das übersteigt
    # Öffentliche Adresse (Reverse Proxy) für QR-Code und DSM-Fenster; leer = automatisch
    "public_url": "",
    # Wegezeit: beim Kommen früher, beim Gehen später stempeln (Minuten) – nur für diese Stempelwege
    "travel_in_minutes": "0",
    "travel_out_minutes": "0",
    "travel_sources": "nfc",
    # Anmeldung mit DSM-Konten
    "dsm_login": "1",        # Login-Formular prüft auch DSM-Passwörter
    "dsm_auto_create": "1",  # unbekannte DSM-Benutzer beim ersten Login anlegen
    "dsm_admins": "1",       # DSM-Administratoren werden Admins der Zeiterfassung
    "dsm_url": "http://127.0.0.1:5000",
    # Mailversand der Berichte (SMTP)
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_security": "starttls",   # starttls | ssl | none
    "smtp_user": "",
    "smtp_password": "",
    "mail_transport": "smtp",
    "graph_tenant": "",
    "graph_client_id": "",
    "graph_secret": "",
    "graph_cert_pem": "",
    "graph_save_sent": "0",
    "smtp_from": "",
    "smtp_from_name": "Zeiterfassung",
    "mail_monthly": "0",           # am 1. des Monats ab 6 Uhr: Bericht für den Vormonat
    "mail_yearly": "0",            # am 1. Januar ab 6 Uhr: Jahresbericht fürs Vorjahr
    "mail_formats": "pdf,xlsx",    # Anhänge
    # Vergessenes Ausstempeln: nach X Stunden erinnern (0 = aus), um Mitternacht danach beenden
    "open_limit_hours": "12",
    # Hinweise nach Arbeitszeitgesetz (über 10 h am Tag, unter 11 h Ruhezeit)
    "arbzg_warnings": "1",
    "open_auto_close": "1",
    # Datensicherung: jede Nacht, lokal + optional in einen freigegebenen Ordner
    "backup_enabled": "1",
    "backup_hour": "2",
    "backup_keep_days": "30",
    "backup_dir": "",              # z. B. /volume1/backup/zeiterfassung
    # Bundesland für die Feiertage (Kürzel wie NW, BY, …)
    "bundesland": "NW",
    # Betriebsfreie Tage, jedes Jahr gleich: "12-24, 12-31"
    "company_free_days": "",
    "half_free_vacation": "1",
    "close_last_day_hour": "",     # Monatsabschluss schon am letzten Tag ab dieser Stunde (leer = erst ab dem 1.)
    "lan_allow": "",               # Direktzugriff nur von diesen Adressen/Netzen (z. B. Nginx auf anderem Gerät); leer = alle
    "lan_warn_dismissed": "0",     # Hinweis „direkt per http erreichbar“ ausgeblendet (Proxy auf anderem Gerät)   # halbe Betriebsruhetage („12-24 halb“): andere Hälfte automatisch als Urlaub buchen
    "regional_holidays": "default",
    "theme_default": "classic",
    "company_name": "",
    "company_workdays": "1,2,3,4,5",   # im Abwesenheitskalender weiß hinterlegte Wochentage (1 = Mo)
}


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def migrate(conn: sqlite3.Connection) -> None:
    """Bringt ältere Datenbanken auf den aktuellen Stand (Daten bleiben erhalten)."""
    from .timeutil import local_date_of

    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < 2:
        cols = _columns(conn, "users")
        if "tracking_start" not in cols:
            # Ab wann Soll und Saldo zählen (lokales Datum YYYY-MM-DD)
            conn.execute("ALTER TABLE users ADD COLUMN tracking_start TEXT")
        if "carryover_minutes" not in cols:
            # Saldo-Übertrag aus dem alten System, in Minuten (+/-)
            conn.execute("ALTER TABLE users ADD COLUMN carryover_minutes INTEGER NOT NULL DEFAULT 0")
        for row in conn.execute("SELECT id, created_at FROM users WHERE tracking_start IS NULL").fetchall():
            conn.execute(
                "UPDATE users SET tracking_start = ? WHERE id = ?",
                (local_date_of(row["created_at"]), row["id"]),
            )
    if version < 3:
        cols = _columns(conn, "users")
        for name, ddl in (
            ("vacation_days_per_year", "REAL NOT NULL DEFAULT 30"),
            ("carryover_vacation", "REAL NOT NULL DEFAULT 0"),
            ("carryover_overtime_minutes", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in cols:
                conn.execute(f"ALTER TABLE users ADD COLUMN {name} {ddl}")
        if "half_day" not in _columns(conn, "absences"):
            conn.execute("ALTER TABLE absences ADD COLUMN half_day INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS day_flags ("
            " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
            " day TEXT NOT NULL, overtime INTEGER NOT NULL DEFAULT 0,"
            " PRIMARY KEY (user_id, day))"
        )
        # „Freizeitausgleich“ (0.1/0.2) entspricht einem Gleittag
        conn.execute("UPDATE absences SET kind = 'gleittag' WHERE kind = 'frei'")
        # alter Schalter auto_break → neuer Pausenmodus
        old = conn.execute("SELECT value FROM app_settings WHERE key = 'auto_break'").fetchone()
        if old and old["value"] == "1":
            conn.execute(
                "INSERT INTO app_settings(key, value) VALUES ('break_mode', 'arbzg') "
                "ON CONFLICT(key) DO UPDATE SET value = 'arbzg'"
            )
    if version < 4:
        cols = _columns(conn, "entries")
        # Wegezeit, die beim Stempeln dazugerechnet wurde (nachvollziehbar pro Buchung)
        if "travel_in_min" not in cols:
            conn.execute("ALTER TABLE entries ADD COLUMN travel_in_min INTEGER NOT NULL DEFAULT 0")
        if "travel_out_min" not in cols:
            conn.execute("ALTER TABLE entries ADD COLUMN travel_out_min INTEGER NOT NULL DEFAULT 0")
    if version < 5:
        # Wochenarbeitszeit mit „gilt ab“-Datum. 1970-01-01 = „von Anfang an“.
        conn.execute(
            "CREATE TABLE IF NOT EXISTS work_schedules ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
            " valid_from TEXT NOT NULL, weekly_hours REAL NOT NULL, workdays TEXT NOT NULL,"
            " created_at TEXT NOT NULL, UNIQUE(user_id, valid_from))"
        )
        conn.execute(
            "INSERT OR IGNORE INTO work_schedules(user_id, valid_from, weekly_hours, workdays, created_at) "
            "SELECT id, '1970-01-01', weekly_hours, workdays, ? FROM users",
            (now_utc_str(),),
        )
    if version < 6:
        cols = _columns(conn, "users")
        if "email" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN email TEXT")
        if "report_mail" not in cols:
            # Berichte automatisch per Mail an diese Person (wenn Adresse hinterlegt)
            conn.execute("ALTER TABLE users ADD COLUMN report_mail INTEGER NOT NULL DEFAULT 1")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS report_mails ("
            " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
            " period TEXT NOT NULL,"            # 2026-09 oder 2026
            " status TEXT NOT NULL,"            # sent | error
            " attempts INTEGER NOT NULL DEFAULT 0,"
            " last_attempt TEXT, sent_at TEXT, recipient TEXT, error TEXT,"
            " PRIMARY KEY (user_id, period))"
        )
    if version < 7:
        cols = _columns(conn, "entries")
        # Vergessenes Ausstempeln: wann erinnert, ob automatisch beendet (Tag „bitte prüfen“)
        if "reminded_at" not in cols:
            conn.execute("ALTER TABLE entries ADD COLUMN reminded_at TEXT")
        if "auto_closed" not in cols:
            conn.execute("ALTER TABLE entries ADD COLUMN auto_closed INTEGER NOT NULL DEFAULT 0")
    if version < 8:
        # Monatsabschluss: Kontostände am Monatsende festgeschrieben
        conn.execute(
            "CREATE TABLE IF NOT EXISTS month_closings ("
            " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
            " month TEXT NOT NULL,"                 # 2026-09
            " closed_at TEXT NOT NULL, closed_by INTEGER,"
            " gleitzeit_s INTEGER NOT NULL, ueberstunden_s INTEGER NOT NULL,"
            " worked_s INTEGER NOT NULL DEFAULT 0, target_s INTEGER NOT NULL DEFAULT 0,"
            " PRIMARY KEY (user_id, month))"
        )
    if version < 9:
        # Korrekturanträge von Mitarbeitern
        conn.execute(
            "CREATE TABLE IF NOT EXISTS correction_requests ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
            " kind TEXT NOT NULL,"                       # add | change | delete
            " entry_id INTEGER,"                         # bei change/delete
            " old_start_utc TEXT, old_end_utc TEXT,"     # Stand bei Antragstellung
            " start_utc TEXT, end_utc TEXT,"             # beantragt (add/change)
            " reason TEXT NOT NULL,"
            " status TEXT NOT NULL DEFAULT 'offen',"     # offen | genehmigt | abgelehnt | zurueckgezogen
            " created_at TEXT NOT NULL,"
            " decided_at TEXT, decided_by INTEGER, decision_note TEXT)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_requests_status ON correction_requests(status, user_id)")
    if version < 10:
        # Änderungsprotokoll: betroffener Mitarbeiter (für Filter), Altbestand nachtragen
        if "subject_user_id" not in _columns(conn, "audit_log"):
            conn.execute("ALTER TABLE audit_log ADD COLUMN subject_user_id INTEGER")
        rows = conn.execute("SELECT id, actor_id, action, target, details FROM audit_log").fetchall()
        for r in rows:
            sid = audit_subject(conn, r["actor_id"], r["action"], r["target"], r["details"])
            if sid is not None:
                conn.execute("UPDATE audit_log SET subject_user_id = ? WHERE id = ?", (sid, r["id"]))
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_subject ON audit_log(subject_user_id, id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts)")
    if version < 11:
        # Kiosk: PIN pro Mitarbeiter, freigeschaltete Tablets
        if "pin_hash" not in _columns(conn, "users"):
            conn.execute("ALTER TABLE users ADD COLUMN pin_hash TEXT")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS kiosk_devices ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,"
            " token_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, created_by INTEGER,"
            " last_used_at TEXT)"
        )
    if version < 12:
        # Wochenarbeitszeit: Stunden und Pausenabzug je Wochentag (optional)
        cols = _columns(conn, "work_schedules")
        if "day_hours" not in cols:
            conn.execute("ALTER TABLE work_schedules ADD COLUMN day_hours TEXT")   # 7 Werte Mo..So, z. B. "0,8.5,8.5,8.5,8.5,4,0"
        if "day_breaks" not in cols:
            conn.execute("ALTER TABLE work_schedules ADD COLUMN day_breaks TEXT")  # 7 Werte: leer=Standard, none, arbzg, Minuten
        # Endgültig gelöschte Mitarbeiter: Name bleibt fürs Änderungsprotokoll erhalten
        conn.execute("CREATE TABLE IF NOT EXISTS deleted_users (id INTEGER PRIMARY KEY, username TEXT NOT NULL,"
                     " display_name TEXT NOT NULL, deleted_at TEXT NOT NULL, deleted_by INTEGER)")
    if version < 13:
        # Filialen: Mitarbeiter gehören zu einer oder mehreren Filialen, ein Kiosk-Tablet zu einer
        conn.execute("CREATE TABLE IF NOT EXISTS branches (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                     " name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS user_branches ("
                     " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
                     " branch_id INTEGER NOT NULL REFERENCES branches(id) ON DELETE CASCADE,"
                     " PRIMARY KEY (user_id, branch_id))")
        if "branch_id" not in _columns(conn, "kiosk_devices"):
            conn.execute("ALTER TABLE kiosk_devices ADD COLUMN branch_id INTEGER REFERENCES branches(id) ON DELETE SET NULL")
    if version < 14:
        # Vorgesetzter (z. B. Filialleiter) und Urlaubsanträge
        if "manager_id" not in _columns(conn, "users"):
            conn.execute("ALTER TABLE users ADD COLUMN manager_id INTEGER REFERENCES users(id) ON DELETE SET NULL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS leave_requests ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
            " kind TEXT NOT NULL, from_day TEXT NOT NULL, to_day TEXT NOT NULL,"
            " half_day INTEGER NOT NULL DEFAULT 0, days REAL NOT NULL DEFAULT 0, note TEXT,"
            " status TEXT NOT NULL DEFAULT 'offen',"     # offen | genehmigt | abgelehnt | zurueckgezogen
            " created_at TEXT NOT NULL, decided_at TEXT, decided_by INTEGER, decision_note TEXT)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_leave_status ON leave_requests(status, user_id)")
    if version < 15:
        # Design pro Mitarbeiter (leer = Standard der Firma)
        if "theme" not in _columns(conn, "users"):
            conn.execute("ALTER TABLE users ADD COLUMN theme TEXT")
    if version < 16:
        # Kiosk pro Tablet anpassbar: Darstellung der Namen, Anwesende zuerst, Anzeigedauer der Bestätigung
        cols = _columns(conn, "kiosk_devices")
        if "layout" not in cols:
            conn.execute("ALTER TABLE kiosk_devices ADD COLUMN layout TEXT NOT NULL DEFAULT 'tiles'")  # tiles | small | list
        if "present_first" not in cols:
            conn.execute("ALTER TABLE kiosk_devices ADD COLUMN present_first INTEGER NOT NULL DEFAULT 0")
        if "done_seconds" not in cols:
            conn.execute("ALTER TABLE kiosk_devices ADD COLUMN done_seconds INTEGER NOT NULL DEFAULT 4")
    if version < 17:
        # Abwesenheitskalender auch für einzelne Mitarbeiter (eigene Filiale, nur „abwesend“)
        if "calendar_access" not in _columns(conn, "users"):
            conn.execute("ALTER TABLE users ADD COLUMN calendar_access INTEGER NOT NULL DEFAULT 0")
    if version < 18:
        # Abwesenheiten als Kalender-Abo (ICS): persönliche Links und Filial-Links
        conn.execute("""CREATE TABLE IF NOT EXISTS calendar_feeds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_hash TEXT NOT NULL UNIQUE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind TEXT NOT NULL DEFAULT 'personal',
            branch_id INTEGER REFERENCES branches(id) ON DELETE CASCADE,
            include_pending INTEGER NOT NULL DEFAULT 0,
            show_kinds INTEGER NOT NULL DEFAULT 1,
            label TEXT,
            created_at TEXT NOT NULL,
            last_used_at TEXT)""")
    if version < 19:
        # Abwesenheitskalender: calendar_access ist jetzt eine Stufe (0 kein, 1 nur „abwesend“,
        # 2 mit Art ohne Krankheit, 3 alles) – bisherige Freigaben (1) bleiben „nur abwesend“. Dazu der Umfang.
        if "calendar_scope" not in _columns(conn, "users"):
            conn.execute("ALTER TABLE users ADD COLUMN calendar_scope TEXT NOT NULL DEFAULT 'branch'")
    if version < 20:
        # Monatszusammenfassung aller Mitarbeiter (z. B. ans Steuerbüro): Versandprotokoll je Monat
        conn.execute(
            "CREATE TABLE IF NOT EXISTS summary_mails ("
            " period TEXT PRIMARY KEY,"
            " status TEXT NOT NULL,"
            " attempts INTEGER NOT NULL DEFAULT 0,"
            " last_attempt TEXT, sent_at TEXT, recipient TEXT, error TEXT)"
        )
    if version < 21:
        # Verteiler für die Monatszusammenfassung: eigene Adressen und Auswahl (alle / Filialen / Mitarbeiter)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS summary_lists ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " name TEXT NOT NULL,"
            " recipients TEXT NOT NULL DEFAULT '',"
            " all_users INTEGER NOT NULL DEFAULT 1,"
            " branch_ids TEXT NOT NULL DEFAULT '',"
            " user_ids TEXT NOT NULL DEFAULT '',"
            " with_reports INTEGER NOT NULL DEFAULT 1,"
            " auto INTEGER NOT NULL DEFAULT 0,"
            " created_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS summary_mail_log ("
            " period TEXT NOT NULL, list_id INTEGER NOT NULL,"
            " status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,"
            " last_attempt TEXT, sent_at TEXT, recipient TEXT, error TEXT,"
            " PRIMARY KEY (period, list_id))"
        )
        # bisherige Einstellung (eine Adressliste für alle) wird zum ersten Verteiler
        old = {r["key"]: r["value"] for r in conn.execute(
            "SELECT key, value FROM app_settings WHERE key IN ('summary_recipients', 'summary_mail', 'summary_with_reports')")}
        list_id = 0
        if (old.get("summary_recipients") or "").strip():
            cur = conn.execute(
                "INSERT INTO summary_lists(name, recipients, all_users, with_reports, auto, created_at) "
                "VALUES ('Alle Mitarbeiter', ?, 1, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))",
                (old["summary_recipients"], 0 if old.get("summary_with_reports") == "0" else 1,
                 1 if old.get("summary_mail") == "1" else 0))
            list_id = cur.lastrowid
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'summary_mails'").fetchone():
            conn.execute(
                "INSERT OR IGNORE INTO summary_mail_log SELECT period, ?, status, attempts, last_attempt, sent_at, "
                "recipient, error FROM summary_mails", (list_id,))
            conn.execute("DROP TABLE summary_mails")
        conn.execute("DELETE FROM app_settings WHERE key IN ('summary_recipients', 'summary_mail', 'summary_with_reports')")
    if version < 22:
        # tatsächliche Pausen je Tag (ersetzen für diesen Tag den Standardabzug)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS day_breaks ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
            " day TEXT NOT NULL,"
            " start_min INTEGER, end_min INTEGER,"   # Ortszeit, Minuten ab Mitternacht – oder leer (nur Dauer)
            " minutes INTEGER NOT NULL,"
            " created_at TEXT NOT NULL, created_by INTEGER)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_day_breaks ON day_breaks(user_id, day)")
        # Korrekturanträge auch für Pausen: Tag + beantragte Pausen (JSON)
        cols = _columns(conn, "correction_requests")
        if cols and "break_day" not in cols:
            conn.execute("ALTER TABLE correction_requests ADD COLUMN break_day TEXT")
        if cols and "payload" not in cols:
            conn.execute("ALTER TABLE correction_requests ADD COLUMN payload TEXT")
    if version < 23:
        # Urlaubsanspruch je Jahr abweichend vom Standard (z. B. Azubis) – auch im Voraus
        conn.execute(
            "CREATE TABLE IF NOT EXISTS vacation_entitlements ("
            " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
            " year INTEGER NOT NULL, days REAL NOT NULL,"
            " PRIMARY KEY (user_id, year))"
        )
        # automatisch gebuchte halbe Urlaubstage an halben Betriebsruhetagen (24./31.12.) – merkt sich,
        # was schon gebucht war, damit ein gelöschter Eintrag nicht wiederkommt
        conn.execute(
            "CREATE TABLE IF NOT EXISTS auto_absences ("
            " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
            " day TEXT NOT NULL, created_at TEXT NOT NULL,"
            " PRIMARY KEY (user_id, day))"
        )
    if version < 24:
        # Versandzeitpunkt je Verteiler: am 1. des Folgemonats (bisher) oder am letzten Tag des Monats, mit Uhrzeit
        cols = _columns(conn, "summary_lists")
        if cols and "send_when" not in cols:
            conn.execute("ALTER TABLE summary_lists ADD COLUMN send_when TEXT NOT NULL DEFAULT 'first'")
        if cols and "send_hour" not in cols:
            conn.execute("ALTER TABLE summary_lists ADD COLUMN send_hour INTEGER NOT NULL DEFAULT 6")
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def connect() -> sqlite3.Connection:
    # Autocommit: jede Änderung ist sofort gespeichert. Wichtig, weil FastAPI das
    # Aufräumen von get_db() erst NACH dem Senden der Antwort ausführt – sonst
    # fragt der Browser direkt nach dem Login /me ab, bevor die Session in der
    # Datenbank steht (auf langsamen NAS-Platten reproduzierbar).
    # check_same_thread=False: FastAPI öffnet die Verbindung und führt den Endpunkt
    # u. U. in verschiedenen Threads aus. Jede Verbindung gehört nur einem Request.
    conn = sqlite3.connect(
        str(settings.db_path), timeout=10, isolation_level=None, check_same_thread=False
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def get_db() -> Iterator[sqlite3.Connection]:
    """FastAPI-Dependency: eine Verbindung pro Request (Autocommit)."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


PRE_UPDATE_KEEP = 3


def _backup_before_migration():
    """Steht ein Update der Datenbank an (ältere Schema-Version), vorher eine Sicherung anlegen
    („…_vor-update.db.gz“ im Paketordner, die letzten drei bleiben). Klappt das nicht, startet die App nicht –
    lieber gar nicht als ohne Sicherung umbauen."""
    db_file = settings.db_path
    if not db_file.exists() or db_file.stat().st_size == 0:
        return None
    probe = sqlite3.connect(str(db_file))
    try:
        version = probe.execute("PRAGMA user_version").fetchone()[0]
    finally:
        probe.close()
    if version == 0 or version >= SCHEMA_VERSION:
        return None
    from . import backup
    from .timeutil import now_utc, to_local
    folder = backup.local_dir()
    folder.mkdir(parents=True, exist_ok=True)
    name = f"zeiterfassung_{to_local(now_utc()).strftime('%Y-%m-%d_%H%M')}_vor-update.db.gz"
    try:
        backup._snapshot(folder / name)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Sicherung vor dem Datenbank-Update fehlgeschlagen – Update abgebrochen, nichts verändert: {e}")
    old = sorted(folder.glob("zeiterfassung_*_vor-update.db.gz"))
    for f in old[:-PRE_UPDATE_KEEP]:
        f.unlink()
    return name


def init_db() -> None:
    """Legt Datenordner, Schema und (beim ersten Start) den Admin an."""
    from .security import hash_password  # vermeidet Import-Zyklus

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    pre_update = _backup_before_migration()
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        migrate(conn)
        if pre_update:
            audit(conn, None, "backup_created", pre_update, "automatisch vor dem Update der Datenbank")
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO app_settings(key, value) VALUES (?, ?)", (key, value)
            )

        has_users = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
        if not has_users:
            password = settings.initial_admin_password or secrets.token_urlsafe(12)
            now = now_utc_str()
            conn.execute(
                "INSERT INTO users(username, display_name, password_hash, is_admin, created_at, tracking_start) "
                "VALUES ('admin', 'Administrator', ?, 1, ?, ?)",
                (hash_password(password), now, local_date_of(now)),
            )
            if not settings.initial_admin_password:
                cred_file = settings.data_dir / "ERSTES_ADMIN_PASSWORT.txt"
                cred_file.write_text(
                    "Benutzer: admin\nPasswort: " + password + "\n\n"
                    "Bitte nach dem ersten Login ändern und diese Datei löschen.\n",
                    encoding="utf-8",
                )
                print(f"[zeiterfassung] Admin angelegt, Passwort steht in {cred_file}")
        conn.commit()
    finally:
        conn.close()


def get_setting(conn: sqlite3.Connection, key: str) -> str:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else DEFAULT_SETTINGS.get(key, "")


# Aktionen, die immer den Handelnden selbst betreffen
SELF_ACTIONS = {"login", "password_changed", "profile_updated", "clock_in", "clock_out", "request_withdrawn"}


def audit_subject(conn: sqlite3.Connection, actor_id, action: str, target: str, details: str):
    """Welchen Mitarbeiter betrifft der Eintrag? (für den Filter im Änderungsprotokoll)"""
    import re
    kind, _, ref = (target or "").partition(":")
    try:
        if kind == "user" and ref.isdigit():
            return int(ref)
        if kind == "entry" and ref.isdigit():
            row = conn.execute("SELECT user_id FROM entries WHERE id = ?", (int(ref),)).fetchone()
            if row:
                return row[0]
        if kind == "request" and ref.isdigit():
            row = conn.execute("SELECT user_id FROM correction_requests WHERE id = ?", (int(ref),)).fetchone()
            if row:
                return row[0]
    except sqlite3.OperationalError:
        pass  # Tabelle (noch) nicht da – z. B. während der Migration
    m = re.search(r"\buser:(\d+)", details or "")
    if m:
        return int(m.group(1))
    if action in SELF_ACTIONS:
        return actor_id
    return None


def audit(conn: sqlite3.Connection, actor_id, action: str, target: str = "", details: str = "") -> None:
    conn.execute(
        "INSERT INTO audit_log(ts, actor_id, action, target, details, subject_user_id) VALUES (?, ?, ?, ?, ?, ?)",
        (now_utc_str(), actor_id, action, target, details, audit_subject(conn, actor_id, action, target, details)),
    )


def company_workdays(conn) -> list:
    """Wochentage, an denen die Firma arbeitet (1 = Mo … 7 = So) – für den Abwesenheitskalender."""
    raw = get_setting(conn, "company_workdays") or "1,2,3,4,5"
    days = sorted({int(x) for x in raw.split(",") if x.strip().isdigit() and 1 <= int(x) <= 7})
    return days or [1, 2, 3, 4, 5]
