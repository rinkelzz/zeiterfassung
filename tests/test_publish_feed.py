"""Zentrale Paketquelle: SPK → meta/<paket>.json, Icons, alte Versionen aufräumen (synology/publish_feed.py)."""
import hashlib
import importlib.util
import io
import json
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("publish_feed", ROOT / "synology" / "publish_feed.py")
pf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pf)

INFO = (ROOT / "synology" / "INFO.in").read_text(encoding="utf-8")
PKG = pf.parse_info(INFO)["package"]


def make_spk(tmp_path: Path, version: str = "1.2.3-0001", icons: bool = True) -> Path:
    name = f"{PKG}-{version}-noarch.spk"
    path = tmp_path / name
    files = {"INFO": INFO.replace("@VERSION@", version).encode("utf-8"), "package.tgz": b"x" * 500}
    if icons:
        files["PACKAGE_ICON.PNG"] = b"png72"
        files["PACKAGE_ICON_256.PNG"] = b"png256"
    with tarfile.open(path, "w") as tar:
        for n, data in files.items():
            ti = tarfile.TarInfo(n)
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))
    return path


def test_parse_info_liest_echte_info():
    info = pf.parse_info(INFO.replace("@VERSION@", "0.1.0-0001"))
    assert info["package"] == PKG
    assert info["version"] == "0.1.0-0001"
    assert info["os_min_ver"] == "7.0-40000"
    assert info["displayname"]


def test_build_meta():
    info = pf.parse_info(INFO.replace("@VERSION@", "2.0.0-0001"))
    meta = pf.build_meta(info, "zeiterfassung-2.0.0-0001-noarch.spk", 1234, "abc", "https://paket.example.org/",
                         "### Neu\n- **Fett** und [Link](https://x)")
    e = meta["entry"]
    assert meta["os_min_ver"].startswith("7.")
    assert e["package"] == PKG and e["version"] == "2.0.0-0001"
    assert e["link"] == f"https://paket.example.org/spk/{PKG}/zeiterfassung-2.0.0-0001-noarch.spk"
    assert e["thumbnail"][0] == f"https://paket.example.org/img/{PKG}.png"
    assert e["md5"] == "abc" and e["size"] == 1234
    assert e["qupgrade"] is True and e["beta"] is False
    assert e["changelog"] == "Neu\n- Fett und Link"


def test_build_meta_lehnt_komische_paketnamen_ab():
    with pytest.raises(ValueError):
        pf.build_meta({"package": "../evil", "version": "1"}, "x.spk", 1, "m", "https://x")


def test_to_prune_behaelt_die_neuesten_nach_version():
    names = [
        "zeiterfassung-0.9.0-0001-noarch.spk",
        "zeiterfassung-0.10.0-0001-noarch.spk",   # neuer als 0.9.0 (numerisch, nicht alphabetisch)
        "zeiterfassung-0.36.2-0001-noarch.spk",
        "zeiterfassung-0.8.1-0001-noarch.spk",
        "zeiterfassung-0.36.2-0001-noarch.spk.part",  # wird nie angefasst
        "anderes-9.9.9-0001-noarch.spk",
    ]
    assert pf.to_prune(names, "zeiterfassung", keep=3) == ["zeiterfassung-0.8.1-0001-noarch.spk"]
    assert pf.to_prune(names, "zeiterfassung", keep=1) == [
        "zeiterfassung-0.10.0-0001-noarch.spk", "zeiterfassung-0.9.0-0001-noarch.spk",
        "zeiterfassung-0.8.1-0001-noarch.spk"]


def test_publish_lokal_ende_zu_ende(tmp_path):
    feed = tmp_path / "feed"
    target = pf.LocalTarget(feed)
    for v in ("1.0.0-0001", "1.1.0-0001", "1.2.0-0001", "1.3.0-0001"):
        spk = make_spk(tmp_path, v)
        pf.publish(spk, target, "https://paket.example.org", notes="- neu", log=lambda *_: None)

    spks = sorted(p.name for p in (feed / "spk" / PKG).iterdir())
    assert spks == [f"{PKG}-{v}-0001-noarch.spk" for v in ("1.1.0", "1.2.0", "1.3.0")]
    assert (feed / "img" / f"{PKG}.png").read_bytes() == b"png72"
    assert (feed / "img" / f"{PKG}_256.png").read_bytes() == b"png256"
    assert not list(feed.rglob("*.part"))

    meta = json.loads((feed / "meta" / f"{PKG}.json").read_text(encoding="utf-8"))
    newest = feed / "spk" / PKG / f"{PKG}-1.3.0-0001-noarch.spk"
    assert meta["entry"]["version"] == "1.3.0-0001"
    assert meta["entry"]["md5"] == hashlib.md5(newest.read_bytes()).hexdigest()
    assert meta["entry"]["size"] == newest.stat().st_size


def test_publish_ohne_icons(tmp_path):
    feed = tmp_path / "feed"
    pf.publish(make_spk(tmp_path, icons=False), pf.LocalTarget(feed), log=lambda *_: None)
    assert not (feed / "img" / f"{PKG}.png").exists()
    assert (feed / "meta" / f"{PKG}.json").exists()


def test_main_ohne_ftp_host_wird_uebersprungen(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("FTP_HOST", raising=False)
    assert pf.main([str(make_spk(tmp_path))]) == 0
    assert "übersprungen" in capsys.readouterr().out


def test_main_lokal(tmp_path, monkeypatch):
    monkeypatch.setenv("FEED_URL", "https://paket.example.org")
    notes = tmp_path / "notes.md"
    notes.write_text("### Behoben\n- etwas", encoding="utf-8")
    assert pf.main([str(make_spk(tmp_path)), "--notes", str(notes), "--local", str(tmp_path / "f")]) == 0
    meta = json.loads((tmp_path / "f" / "meta" / f"{PKG}.json").read_text(encoding="utf-8"))
    assert meta["entry"]["link"].startswith(f"https://paket.example.org/spk/{PKG}/")
    assert "etwas" in meta["entry"]["changelog"]


@pytest.mark.parametrize("value,expected", [
    ("key.example.org", ("key.example.org", None)),
    ("  key.example.org \n", ("key.example.org", None)),
    ("ftp://key.example.org", ("key.example.org", None)),
    ("ftps://key.example.org:2121/www/", ("key.example.org", 2121)),
    ("https://user@key.example.org/", ("key.example.org", None)),
    ("", ("", None)),
])
def test_parse_host(value, expected):
    assert pf.parse_host(value) == expected


def test_main_unbekannter_host_klare_meldung(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FTP_HOST", "gibt-es-nicht.invalid")
    assert pf.main([str(make_spk(tmp_path))]) == 1
    assert "kein gültiger Servername" in capsys.readouterr().out
