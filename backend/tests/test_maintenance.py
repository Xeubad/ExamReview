"""更新检查与自动快照保留策略。"""

import os
import sqlite3
import time

from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.services import backup_store, updater
from conftest import admin_headers

HEADERS = admin_headers()


def test_version_helpers():
    assert updater.parse_version("v0.11.0") == (0, 11, 0)
    assert updater.parse_version("0.11.0-rc1") == (0, 11, 0)
    assert updater.parse_version("bad") is None
    assert updater.is_newer("0.12.0", "0.11.0") is True
    assert updater.is_newer("0.11.0", "0.11.0") is False
    assert updater.is_newer(None, "0.11.0") is False


def test_update_check_requires_login():
    with TestClient(app) as c:
        assert c.get("/api/update/check").status_code == 401


def test_update_check_reports_newer_release(monkeypatch):
    monkeypatch.setattr(
        updater,
        "_fetch_latest",
        lambda repo: {
            "latest": "9.0.0",
            "release_url": "https://github.com/x/y/releases/tag/v9.0.0",
            "published_at": "2026-01-01T00:00:00Z",
            "notes": "更新说明",
        },
    )
    updater.clear_cache()
    with TestClient(app) as c:
        response = c.get("/api/update/check", headers=HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["current"]
    assert body["latest"] == "9.0.0"
    assert body["has_update"] is True
    assert body["notes"] == "更新说明"
    assert body["error"] is None


def test_update_check_failure_is_soft(monkeypatch):
    def fail(repo):
        raise updater.UpdateCheckError("offline")

    monkeypatch.setattr(updater, "_fetch_latest", fail)
    updater.clear_cache()
    with TestClient(app) as c:
        response = c.get("/api/update/check", headers=HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["has_update"] is False
    assert body["latest"] is None
    assert body["error"]


def test_snapshot_directory_and_retention(tmp_path):
    backup_store.prune_snapshots(tmp_path)
    old_time = time.time() - 60 * 86400
    for index in range(5):
        path = tmp_path / f"pre-restore-2026010{index}-000000.db"
        path.write_bytes(b"x")
        os.utime(path, (old_time - index, old_time - index))
    keep = tmp_path / "pre-restore-new.db"
    keep.write_bytes(b"x")
    # 最新一份即使已经很旧也必须保留
    other = tmp_path / "unrelated.db"
    other.write_bytes(b"x")
    removed = backup_store.prune_snapshots(tmp_path, keep_count=3, max_age_days=3650)
    assert len(removed) == 3
    assert keep.exists()
    assert other.exists()
    remaining = sorted(p.name for p in tmp_path.glob("pre-restore-*.db"))
    assert len(remaining) == 3


def test_create_snapshot_uses_online_backup(tmp_path, monkeypatch):
    database = tmp_path / "data" / "exam.db"
    database.parent.mkdir(parents=True)
    source = sqlite3.connect(database)
    source.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
    source.execute("INSERT INTO t(name) VALUES ('a')")
    source.commit()
    source.close()
    monkeypatch.setattr(db, "DATABASE_PATH", database)
    snapshot = backup_store.create_snapshot("manual")
    assert snapshot is not None
    assert snapshot.parent == database.parent / "backups"
    assert snapshot.name.startswith("pre-manual-")
    check = sqlite3.connect(snapshot)
    try:
        assert check.execute("SELECT name FROM t").fetchone() == ("a",)
    finally:
        check.close()
