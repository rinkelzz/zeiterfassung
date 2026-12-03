"""Erreichbarkeit im Netzwerk: ZE_HOST in <Paketordner>/var/config.env.

0.0.0.0 = auch direkt im Heimnetz über http://NAS:8765 erreichbar (unverschlüsselt),
127.0.0.1 = nur über die NAS selbst (DSM-Fenster, Reverse Proxy von DSM mit https).
Das Start-Skript liest die Datei – die Änderung gilt nach dem nächsten Neustart des Pakets.
"""
import re
from pathlib import Path
from typing import Optional

from .config import settings

LOCAL_HOST, LAN_HOST = "127.0.0.1", "0.0.0.0"
KEY = "ZE_HOST"


def config_file() -> Path:
    return settings.data_dir / "config.env"


def lan_access() -> bool:
    """Lauscht die laufende App auf allen Netzwerk-Adressen?"""
    return settings.host not in (LOCAL_HOST, "localhost", "::1")


def configured_lan(path: Optional[Path] = None) -> bool:
    """Was in config.env steht (gilt nach dem nächsten Neustart). Ohne Eintrag: wie bisher im Netzwerk erreichbar."""
    try:
        text = (path or config_file()).read_text(encoding="utf-8")
    except OSError:
        return lan_access()
    m = re.search(rf'^{KEY}="?([^"\s#]*)', text, re.M)
    return (m.group(1) if m else LAN_HOST) not in (LOCAL_HOST, "localhost", "::1")


def write_host(host: str, path: Optional[Path] = None) -> Path:
    path = path or config_file()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = "# Zeiterfassung – Einstellungen. Nach Änderungen das Paket neu starten.\n"
    line = f"{KEY}={host}"
    if re.search(rf"^#?\s*{KEY}=.*$", text, flags=re.M):
        text = re.sub(rf"^#?\s*{KEY}=.*$", line, text, count=1, flags=re.M)
    else:
        text = text.rstrip("\n") + "\n" + line + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return path
