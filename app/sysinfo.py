"""„Problem melden“: Link auf ein vorausgefülltes GitHub-Issue (App-, DSM- und Python-Version).

Nur für angemeldete Benutzer ausgeliefert – die DSM-Version gehört nicht auf öffentliche Seiten.
"""
import platform
import re
from pathlib import Path
from urllib.parse import urlencode

from . import __version__

REPO = "rinkelzz/zeiterfassung"
VERSION_FILE = Path("/etc.defaults/VERSION")


def dsm_version(path: Path = VERSION_FILE) -> str:
    """„7.2.2-72806 Update 3“ aus /etc.defaults/VERSION, leer außerhalb einer Synology."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    vals = dict(re.findall(r'^\s*(\w+)\s*=\s*"?([^"\n]*)"?\s*$', text, re.M))
    ver = vals.get("productversion", "").strip()
    if not ver:
        return ""
    build = vals.get("buildnumber", "").strip()
    fix = vals.get("smallfixnumber", "").strip()
    out = f"{ver}-{build}" if build else ver
    if fix and fix != "0":
        out += f" Update {fix}"
    return out


def issue_url() -> str:
    """Neues Issue mit Fehler-Vorlage; Version, DSM und Python sind schon eingetragen."""
    q = {"template": "fehler.yml", "version": __version__,
         "dsm": dsm_version() or "unbekannt", "python": platform.python_version()}
    return f"https://github.com/{REPO}/issues/new?" + urlencode(q)
