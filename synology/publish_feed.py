#!/usr/bin/env python3
"""Lädt eine SPK in die zentrale Paketquelle hoch (Standard: https://paket.lapalutschi.de) – per FTPS.

Aufbau auf dem Server (Webroot der Paketquelle):
    index.php                     liefert dem Paket-Zentrum die Paketliste (aus meta/*.json)
    spk/<paket>/<datei>.spk       die letzten KEEP Versionen je Paket
    img/<paket>.png, <paket>_256.png   (nicht „icons/“ – den Pfad belegt Apache global per Alias)
    meta/<paket>.json             Eintrag fürs Paket-Zentrum (neueste Version)

Alles, was dafür nötig ist, steht in der SPK selbst (INFO und Icons) – das Skript ist deshalb für
alle Synology-Apps gleich und kann unverändert in andere Repos kopiert werden.

Zugangsdaten kommen aus Umgebungsvariablen (GitHub-Secrets):
    FTP_HOST, FTP_USER, FTP_PASSWORD   Pflicht (fehlt FTP_HOST, wird der Schritt übersprungen)
    FTP_PORT                           Standard 21
    FTP_DIR                            Webroot der Paketquelle aus Sicht des FTP-Benutzers (Standard: Startordner)
    FEED_URL                           öffentliche Adresse (Standard https://paket.lapalutschi.de)

Aufruf:
    python3 synology/publish_feed.py dist/zeiterfassung-1.2.3-0001-noarch.spk --notes notes.md
    python3 synology/publish_feed.py <spk> --local /tmp/feed     # ohne Server, zum Testen
"""
import argparse
import ftplib
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import socket
import ssl
import sys
import tarfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

KEEP = 3
DEFAULT_FEED_URL = "https://paket.lapalutschi.de"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


# --------------------------------------------------------------------------- SPK lesen

def parse_info(text: str) -> Dict[str, str]:
    """INFO-Datei (key="value" je Zeile) in ein Dict."""
    info = {}
    for line in text.splitlines():
        m = re.match(r'^\s*([A-Za-z0-9_]+)\s*=\s*"(.*)"\s*$', line)
        if m:
            info[m.group(1)] = m.group(2)
    return info


def read_spk(path: Path) -> Tuple[Dict[str, str], Optional[bytes], Optional[bytes]]:
    """INFO und die beiden Icons aus der SPK (ein unkomprimiertes tar)."""
    with tarfile.open(path, "r:*") as tar:
        def get(name: str) -> Optional[bytes]:
            for cand in (name, "./" + name):
                try:
                    f = tar.extractfile(cand)
                except KeyError:
                    continue
                if f is not None:
                    return f.read()
            return None

        raw = get("INFO")
        if raw is None:
            raise ValueError(f"{path.name}: keine INFO in der SPK")
        return parse_info(raw.decode("utf-8")), get("PACKAGE_ICON.PNG"), get("PACKAGE_ICON_256.PNG")


def version_tuple(v: str) -> Tuple[int, ...]:
    """'0.8.1-0002' → (0, 8, 1, 2)."""
    return tuple(int(x) for x in re.findall(r"\d+", v or "")) or (0,)


def plain_notes(md: str, limit: int = 1500) -> str:
    text = re.sub(r"[*_`#>]+", "", md or "")
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit]


def build_meta(info: Dict[str, str], spk_name: str, size: int, md5: str, feed_url: str,
               changelog: str = "") -> Dict:
    """meta/<paket>.json: der Eintrag fürs Paket-Zentrum plus os_min_ver zum Filtern in index.php."""
    pkg = info["package"]
    if not NAME_RE.match(pkg):
        raise ValueError(f"ungültiger Paketname: {pkg!r}")
    base = feed_url.rstrip("/")
    icon, icon256 = f"{base}/img/{pkg}.png", f"{base}/img/{pkg}_256.png"
    repo_url = info.get("maintainer_url", "")
    entry = {
        "package": pkg,
        "version": info["version"],
        "dname": info.get("displayname", pkg),
        "desc": info.get("description_ger") or info.get("description", ""),
        "link": f"{base}/spk/{pkg}/{spk_name}",
        "md5": md5,
        "size": size,
        "thumbnail": [icon, icon256],
        "thumbnail_retina": [icon256, icon256],
        "snapshot": [],
        # Neuinstallation mit Assistent, Updates ohne Rückfrage
        "qinst": False,
        "qupgrade": info.get("silent_upgrade", "no") == "yes",
        "qstart": False,
        "startable": info.get("startable", "yes"),
        "beta": info.get("beta", "no") == "yes",
        "deppkgs": None,
        "conflictpkgs": None,
        "download_count": 0,
        "recent_download_count": 0,
        "maintainer": info.get("maintainer", ""),
        "maintainer_url": repo_url,
        "distributor": info.get("distributor", info.get("maintainer", "")),
        "distributor_url": info.get("distributor_url", repo_url),
        "support_url": info.get("support_url", ""),
        "changelog": plain_notes(changelog),
    }
    return {"os_min_ver": info.get("os_min_ver", ""), "arch": info.get("arch", "noarch"), "entry": entry}


def to_prune(names: Iterable[str], package: str, keep: int = KEEP) -> List[str]:
    """SPK-Dateinamen eines Pakets, die über die neuesten `keep` Versionen hinausgehen."""
    rx = re.compile(r"^" + re.escape(package) + r"-(\d+(?:\.\d+)*(?:-\d+)?)-[a-z0-9_]+\.spk$")
    spks = [(version_tuple(m.group(1)), n) for n in names for m in [rx.match(posixpath.basename(n))] if m]
    spks.sort(reverse=True)
    return [n for _, n in spks[keep:]]


# --------------------------------------------------------------------------- Ziele

class LocalTarget:
    """Schreibt in einen lokalen Ordner – für Tests und zum Ausprobieren von index.php."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _p(self, rel: str) -> Path:
        return self.root / rel

    def mkdirs(self, rel: str) -> None:
        self._p(rel).mkdir(parents=True, exist_ok=True)

    def put(self, data: bytes, rel: str) -> None:
        self._p(rel).write_bytes(data)

    def put_file(self, src: Path, rel: str) -> None:
        shutil.copyfile(src, self._p(rel))

    def rename(self, src: str, dst: str) -> None:
        os.replace(self._p(src), self._p(dst))

    def list(self, rel: str) -> List[str]:
        d = self._p(rel)
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []

    def delete(self, rel: str) -> None:
        self._p(rel).unlink()

    def close(self) -> None:
        pass


class _FTP_TLS(ftplib.FTP_TLS):
    """FTPS mit wiederverwendeter TLS-Sitzung auf dem Datenkanal (verlangen ProFTPD/vsftpd meist)."""

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


class FtpTarget:
    def __init__(self, host: str, user: str, password: str, port: int = 21, root: str = ""):
        ctx = ssl.create_default_context()  # Zertifikat wird geprüft
        self.ftp = _FTP_TLS(context=ctx, timeout=120)
        self.ftp.connect(host, port)
        self.ftp.auth()
        self.ftp.login(user, password)
        self.ftp.prot_p()
        self.root = root.rstrip("/")

    def _p(self, rel: str) -> str:
        return f"{self.root}/{rel}" if self.root else rel

    def mkdirs(self, rel: str) -> None:
        full = self._p(rel)
        prefix = "/" if full.startswith("/") else ""
        parts = [p for p in full.split("/") if p]
        for i in range(1, len(parts) + 1):
            try:
                self.ftp.mkd(prefix + "/".join(parts[:i]))
            except ftplib.error_perm:
                pass  # gibt es schon

    def put(self, data: bytes, rel: str) -> None:
        self.ftp.storbinary(f"STOR {self._p(rel)}", io.BytesIO(data))

    def put_file(self, src: Path, rel: str) -> None:
        with open(src, "rb") as f:
            self.ftp.storbinary(f"STOR {self._p(rel)}", f)

    def rename(self, src: str, dst: str) -> None:
        try:
            self.ftp.delete(self._p(dst))
        except ftplib.error_perm:
            pass
        self.ftp.rename(self._p(src), self._p(dst))

    def list(self, rel: str) -> List[str]:
        try:
            return sorted(posixpath.basename(n) for n in self.ftp.nlst(self._p(rel)))
        except ftplib.error_perm:
            return []

    def delete(self, rel: str) -> None:
        self.ftp.delete(self._p(rel))

    def close(self) -> None:
        try:
            self.ftp.quit()
        except Exception:  # noqa: BLE001
            self.ftp.close()


# --------------------------------------------------------------------------- Ablauf

def publish(spk: Path, target, feed_url: str = DEFAULT_FEED_URL, notes: str = "", keep: int = KEEP,
            log=print) -> Dict:
    info, icon, icon256 = read_spk(spk)
    data = spk.read_bytes()
    md5 = hashlib.md5(data).hexdigest()  # noqa: S324 – DSM verlangt MD5
    meta = build_meta(info, spk.name, len(data), md5, feed_url, notes)
    pkg = info["package"]

    for d in (f"spk/{pkg}", "img", "meta"):
        target.mkdirs(d)
    log(f"SPK hochladen: spk/{pkg}/{spk.name} ({len(data)} Bytes)")
    target.put_file(spk, f"spk/{pkg}/{spk.name}.part")
    target.rename(f"spk/{pkg}/{spk.name}.part", f"spk/{pkg}/{spk.name}")
    if icon:
        target.put(icon, f"img/{pkg}.png")
    if icon256:
        target.put(icon256, f"img/{pkg}_256.png")
    # zuletzt der Eintrag – erst ab jetzt bietet das Paket-Zentrum die neue Version an
    target.put(json.dumps(meta, ensure_ascii=False, indent=1).encode("utf-8"), f"meta/{pkg}.json.part")
    target.rename(f"meta/{pkg}.json.part", f"meta/{pkg}.json")
    log(f"Eintrag aktualisiert: meta/{pkg}.json → {info['version']}")

    for old in to_prune(target.list(f"spk/{pkg}"), pkg, keep):
        log(f"alte Version löschen: spk/{pkg}/{old}")
        target.delete(f"spk/{pkg}/{old}")
    return meta


def parse_host(value: str) -> Tuple[str, Optional[int]]:
    """FTP_HOST tolerant lesen: 'ftp://host:21/pfad', 'ftps://host', 'host:2121', ' host ' → (host, port)."""
    v = (value or "").strip()
    v = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", v)  # ftp://, ftps://, https://
    v = v.split("/", 1)[0]
    if "@" in v:
        v = v.rsplit("@", 1)[1]
    port = None
    m = re.match(r"^(.*):(\d+)$", v)
    if m and not v.startswith("["):
        v, port = m.group(1), int(m.group(2))
    return v.strip(), port


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("spk", type=Path)
    ap.add_argument("--notes", type=Path, help="Release-Notizen (Markdown) für das Änderungsprotokoll")
    ap.add_argument("--local", type=Path, help="statt FTPS in diesen lokalen Ordner schreiben")
    ap.add_argument("--keep", type=int, default=KEEP)
    args = ap.parse_args(argv)

    feed_url = os.environ.get("FEED_URL") or DEFAULT_FEED_URL
    notes = args.notes.read_text(encoding="utf-8") if args.notes else ""
    if args.local:
        target = LocalTarget(args.local)
    else:
        host, port = parse_host(os.environ.get("FTP_HOST", ""))
        if not host:
            print("::notice::FTP_HOST nicht gesetzt – zentrale Paketquelle übersprungen")
            return 0
        port = int(os.environ.get("FTP_PORT") or port or 21)
        try:
            target = FtpTarget(host, os.environ.get("FTP_USER", ""), os.environ.get("FTP_PASSWORD", ""),
                               port, os.environ.get("FTP_DIR", ""))
        except socket.gaierror:
            print("::error::FTP_HOST ist kein gültiger Servername (Tippfehler im Secret? Erwartet z. B. "
                  "„key.example.org“ – ohne https://, ohne Leerzeichen).")
            return 1
        except ftplib.error_perm as e:
            print(f"::error::FTP-Anmeldung abgelehnt ({e}) – FTP_USER/FTP_PASSWORD prüfen.")
            return 1
    try:
        publish(args.spk, target, feed_url, notes, args.keep)
    finally:
        target.close()
    print(f"Fertig – Paketquelle: {feed_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
