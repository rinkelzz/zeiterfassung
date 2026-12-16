"""Einstiegspunkt der Zeiterfassung."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from . import csrf, netcfg
from .config import settings
from .db import connect, init_db
from .dsm import write_ui_config
from .dsm_auth import proxy_info, publish_proxy_files
from .mailer import start_scheduler, stop_scheduler
from .routers import auth, backup, breaks, branding, calendar_feed, clock, closings, entries, importer, kiosk, leave, reports, requests, stamp, updates, users


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    conn = connect()
    try:
        write_ui_config(conn)
        publish_proxy_files()
        from .db import get_setting
        netcfg.set_allowed(get_setting(conn, "lan_allow") or "")
        try:  # halbe Betriebsruhetage: halben Urlaub für kommende Tage buchen
            from .auto_absences import ensure_half_free_vacation
            ensure_half_free_vacation(conn)
        except Exception as e:  # noqa: BLE001
            print(f"[zeiterfassung] halbe Betriebsruhetage: {e}", flush=True)
    finally:
        conn.close()
    if settings.mail_scheduler:
        start_scheduler()
    if settings.update_check:
        from . import updates
        updates.check_in_background()  # gleich beim Start, damit die Paketquelle sofort etwas liefert
    yield
    stop_scheduler()


app = FastAPI(
    title="Zeiterfassung",
    version=__version__,
    description="Kommen/Gehen-Zeiterfassung für die Synology NAS – Web, iPhone-Kurzbefehle, NFC, Kiosk.",
    root_path=settings.root_path,
    lifespan=lifespan,
)

# Echte Absenderadresse hinter dem Reverse Proxy (X-Forwarded-For/-Proto) – aber nur, wenn die Anfrage
# von der NAS selbst kommt (DSM-Reverse-Proxy, 127.0.0.1). Direkt aus dem Netz mitgeschickte Header werden
# ignoriert; bei einer Kette zählt die letzte Adresse, die nicht von der NAS stammt (die trägt der Proxy ein).
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware  # noqa: E402

TRUSTED_PROXIES = ["127.0.0.1", "::1"]
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=TRUSTED_PROXIES)


class _RememberPeer:
    """Merkt sich die echte TCP-Gegenstelle, bevor X-Forwarded-For sie umschreibt
    (für die Prüfung, ob eine Anfrage wirklich von ui/app.cgi auf der NAS kommt)."""

    def __init__(self, app_):
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            client = scope.get("client")
            scope["ze_peer"] = client[0] if client else ""
        await self.app(scope, receive, send)


app.add_middleware(_RememberPeer)  # zuletzt hinzugefügt = läuft zuerst

for r in (auth.router, backup.router, breaks.router, branding.router, calendar_feed.router, clock.router, closings.router, entries.router, importer.router, kiosk.router, leave.router, reports.router, requests.router, stamp.router, updates.router, users.router):
    app.include_router(r)


@app.middleware("http")
async def lan_allowlist(request: Request, call_next):
    """Direktzugriff nur von erlaubten Adressen (z. B. dem eigenen Reverse Proxy), wenn welche eingetragen sind.
    Maßgeblich ist die echte TCP-Gegenstelle, nicht X-Forwarded-For."""
    # läuft vor ProxyHeadersMiddleware → scope["client"] ist hier noch die echte Gegenstelle
    peer = request.scope.get("ze_peer") or ((request.scope.get("client") or ("",))[0])
    if netcfg.restricted() and not netcfg.peer_allowed(peer):
        return PlainTextResponse("Kein Zugriff: Die Zeiterfassung ist nur über den eingerichteten Reverse Proxy erreichbar.",
                                 status_code=403)
    return await call_next(request)


@app.middleware("http")
async def csrf_guard(request: Request, call_next):
    reason = csrf.blocked(request.method, request.url.path, request.headers)
    if reason:
        return JSONResponse({"detail": reason}, status_code=403)
    return await call_next(request)

@app.middleware("http")
async def frame_guard(request: Request, call_next):
    """Schutz vor Clickjacking: nur die App selbst darf sich in einen Rahmen laden. Das DSM-Fenster läuft über
    app.cgi (gleicher Ursprung wie DSM) und ist davon nicht betroffen."""
    response = await call_next(request)
    csp = response.headers.get("content-security-policy")
    if csp is None:
        response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
    elif "frame-ancestors" not in csp:
        response.headers["Content-Security-Policy"] = csp + "; frame-ancestors 'self'"
    if "x-frame-options" not in response.headers:
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
    return response


@app.middleware("http")
async def no_cache_for_api(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def index(request: Request):
    # Versionsnummer an CSS/JS hängen, damit nach einem Update nichts Altes aus dem Cache kommt.
    # Im DSM-Fenster laufen alle Adressen über app.cgi?p=… (gleicher Ursprung wie DSM).
    proxied = proxy_info(request)
    base = (proxied["base"] + "?p=/") if proxied else ""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8").replace("{{v}}", __version__)
    html = html.replace('"static/', '"' + base + "static/")
    html = html.replace("<head>", "<head>\n<script>window.ZE_PROXY=" + ("\"" + proxied["base"] + "\"" if proxied else "null") + ";</script>", 1)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/setup", include_in_schema=False)
def setup_page():
    """Einrichtungsseite fürs iPhone (QR-Code). Das Token kommt per #t=… und bleibt im Browser."""
    html = (STATIC_DIR / "setup.html").read_text(encoding="utf-8").replace("{{v}}", __version__)
    signed = (STATIC_DIR / "Stempeln.shortcut").is_file()
    html = html.replace("{{watch_auto}}", "" if signed else "hidden")
    html = html.replace("{{watch_manual}}", "" if signed else "open")
    build = Path(__file__).with_name("BUILD_NO")
    html = html.replace("{{build}}", build.read_text().strip() if build.is_file() else "lokal")
    return HTMLResponse(html, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@app.get("/kiosk", include_in_schema=False)
def kiosk_page():
    """Tablet-Seite. Der Freischalt-Schlüssel kommt per #k=… und wird nur im Tablet gespeichert."""
    html = (STATIC_DIR / "kiosk.html").read_text(encoding="utf-8").replace("{{v}}", __version__)
    return HTMLResponse(html, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@app.get("/stempeln", include_in_schema=False)
def stamp_page():
    """Stempel-Link für Home-Bildschirm und NFC-Aufkleber (siehe routers/stamp.py)."""
    html = (STATIC_DIR / "stempeln.html").read_text(encoding="utf-8").replace("{{v}}", __version__)
    return HTMLResponse(html, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@app.get("/api/v1/health", tags=["System"])
def health():
    """Ohne Login – für DSM-Statusprüfung und Reverse-Proxy-Checks."""
    return {"status": "ok", "version": __version__}


def run() -> None:
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        proxy_headers=False,  # übernimmt die Middleware oben (nur 127.0.0.1/::1 vertraut)
    )


if __name__ == "__main__":
    run()
