"""Erreichbarkeit im Netzwerk: ZE_HOST in <Paketordner>/var/config.env.

0.0.0.0 = auch direkt im Heimnetz über http://NAS:8765 erreichbar (unverschlüsselt),
127.0.0.1 = nur über die NAS selbst (DSM-Fenster, Reverse Proxy von DSM mit https).
Das Start-Skript liest die Datei – die Änderung gilt nach dem nächsten Neustart des Pakets.
"""
import ipaddress
import re
from pathlib import Path
from typing import List, Optional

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


# --- erlaubte Adressen für den Direktzugriff (z. B. Nginx auf einem anderen Gerät) --------------------------
# Leer = jedes Gerät im Netz darf. Sonst nur diese Adressen/Netze und die NAS selbst (DSM-Fenster, DSM-Proxy).
_allowed: List = []


def parse_allow(raw: str) -> List:
    """'192.168.1.20, 172.16.0.0/12' → Netze. Wirft ValueError mit der ungültigen Angabe."""
    nets = []
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            raise ValueError(f"„{part}“ ist keine IP-Adresse und kein Netz (z. B. 192.168.1.20 oder 192.168.1.0/24)")
    return nets


def set_allowed(raw: str) -> None:
    global _allowed
    try:
        _allowed = parse_allow(raw)
    except ValueError:
        _allowed = []


def restricted() -> bool:
    return bool(_allowed)


def peer_allowed(ip: str, nets: Optional[List] = None) -> bool:
    nets = _allowed if nets is None else nets
    if not nets:
        return True
    try:
        addr = ipaddress.ip_address((ip or "").split("%")[0])
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return any(addr in n for n in nets if n.version == addr.version)
