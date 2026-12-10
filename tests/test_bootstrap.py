import hashlib
import importlib.util
import sqlite3
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def load(tmp, monkeypatch):
    monkeypatch.setenv("ANCHORLINE_DATA_DIR", str(tmp / "disk" / "anchorline"))
    spec = importlib.util.spec_from_file_location("bootstrap_mod", ROOT / "deploy" / "render" / "bootstrap.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.DATA.mkdir(parents=True)
    m.INCOMING.mkdir(parents=True)
    return m


def sidecar(p):
    Path(str(p) + ".sha256").write_text(hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name)


def test_db_install_verifies_hash_and_integrity(tmp_path, monkeypatch):
    m = load(tmp_path, monkeypatch)
    db = m.INCOMING / "app.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE news_events(x)")
    c.execute("INSERT INTO news_events VALUES(1)")
    c.commit(); c.close()
    assert m.install_db() is False                         # no checksum sidecar: refused
    sidecar(db)
    db.write_bytes(db.read_bytes() + b"x")                  # corrupted after checksum
    assert m.install_db() is False
    c = sqlite3.connect(db); c.close()
    db.write_bytes(db.read_bytes()[:-1]); sidecar(db)
    assert m.install_db() is True and (m.DATA / "app.db").exists() and (m.DATA / ".db_ok").exists()


def test_seed_install_rejects_path_traversal(tmp_path, monkeypatch):
    m = load(tmp_path, monkeypatch)
    f = tmp_path / "x.txt"; f.write_text("a")
    pack = m.INCOMING / "seed.tar.gz"
    with tarfile.open(pack, "w:gz") as t:
        t.add(f, arcname="../evil.txt")
    sidecar(pack)
    with pytest.raises(SystemExit):
        m.install_seed()
    with tarfile.open(pack, "w:gz") as t:
        t.add(f, arcname="master/x.txt")
    sidecar(pack)
    assert m.install_seed() is True and (m.DATA / "master" / "x.txt").exists()
