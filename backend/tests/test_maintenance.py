"""更新检查与自动快照保留策略。"""

import os
import importlib.util
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.routers import update as update_router
from app.services import backup_store, update_control, updater
from conftest import add_account, admin_headers

HEADERS = admin_headers()


def _load_host_updater():
    script = Path(__file__).resolve().parents[2] / "scripts" / "host_updater.py"
    spec = importlib.util.spec_from_file_location("host_updater", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


host_updater = _load_host_updater()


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


def test_update_check_reports_newer_tag(monkeypatch):
    monkeypatch.setattr(
        updater,
        "_fetch_latest",
        lambda repo: {
            "latest": "v9.0.0",
            "package_url": updater.package_url(repo),
        },
    )
    updater.clear_cache()
    with TestClient(app) as c:
        response = c.get("/api/update/check", headers=HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["current"]
    assert body["latest"] == "v9.0.0"
    assert body["has_update"] is True
    assert body["package_url"].endswith("/pkgs/container/examreview")
    assert "notes" not in body
    assert body["error"] is None


def test_fetch_latest_picks_highest_semver_tag(monkeypatch):
    monkeypatch.setattr(
        updater,
        "_github_get",
        lambda url: [
            {"name": "bad-tag"},
            {"name": "v0.9.0"},
            {"name": "v0.12.0"},
            {"name": "v0.11.0"},
        ],
    )
    info = updater._fetch_latest("Xeubad/ExamReview")
    assert info["latest"] == "v0.12.0"
    assert info["package_url"] == "https://github.com/Xeubad/ExamReview/pkgs/container/examreview"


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


def test_update_control_queue_and_busy(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATABASE_PATH", tmp_path / "exam.db")
    update_control.reset_runtime()
    update_control.touch_heartbeat()
    request = update_control.request_update("9.0.0", "0.11.0", "admin")
    assert update_control.agent_available() is True
    status = update_control.effective_status()
    assert status["phase"] == "queued"
    assert status["request_id"] == request["request_id"]
    with pytest.raises(update_control.UpdateBusy):
        update_control.request_update("9.0.0", "0.11.0", "admin")
    update_control.clear_request()
    update_control.write_status({**request, "phase": "done", "step": "更新完成"})
    assert update_control.effective_status()["phase"] == "done"
    update_control.reset_runtime()


def test_update_api_applies_and_rejects_without_agent(tmp_path, monkeypatch):
    # 只隔离更新控制目录，保留 TestClient 使用的全局测试数据库与会话。
    monkeypatch.setattr(update_control, "control_directory", lambda: tmp_path / "update")
    update_control.reset_runtime()
    monkeypatch.setattr(
        update_router,
        "check_for_update",
        lambda force=False: {
            "current": "0.11.0",
            "latest": "9.0.0",
            "has_update": True,
            "package_url": "https://github.com/Xeubad/ExamReview/pkgs/container/examreview",
            "checked_at": "2026-01-01T00:00:00+00:00",
            "error": None,
        },
    )
    with TestClient(app) as c:
        unavailable = c.post("/api/update/apply", headers=HEADERS)
        assert unavailable.status_code == 409
        assert "未启用自动更新" in unavailable.json()["detail"]

        update_control.touch_heartbeat()
        applied = c.post("/api/update/apply", headers=HEADERS)
        assert applied.status_code == 200, applied.text
        body = applied.json()
        assert body["accepted"] is True
        assert body["status"]["status"]["phase"] == "queued"

        busy = c.post("/api/update/apply", headers=HEADERS)
        assert busy.status_code == 409
        assert "正在进行" in busy.json()["detail"]

        status = c.get("/api/update/status", headers=HEADERS).json()
        assert status["can_self_update"] is True
        assert status["status"]["phase"] == "queued"

        add_account("update-member")
        login = c.post("/api/auth/login", json={"name": "update-member", "password": "pw123456"})
        assert login.status_code == 200
        member_headers = {"Authorization": f"Bearer {login.json()['token']}"}
        assert c.post("/api/update/apply", headers=member_headers).status_code == 403

    update_control.reset_runtime()


def _fake_agent_run(
    calls,
    *,
    new_image_id="sha256:new",
    pull_code=0,
    up_codes=None,
    backup_name="pre-update.db",
):
    up_codes = list(up_codes or [0])

    def run(args, timeout):
        calls.append(args)
        joined = " ".join(args)
        if "inspect" in args and "--format" in args:
            fmt = args[args.index("--format") + 1]
            if ".Image" in fmt:
                return subprocess.CompletedProcess(args, 0, "sha256:old\nghcr.io/xeubad/examreview:latest\n", "")
            if "{{.Id}}" in fmt:
                return subprocess.CompletedProcess(args, 0, f"{new_image_id}\n", "")
            if "{{if .State.Health}}" in fmt:
                return subprocess.CompletedProcess(args, 0, "healthy\n", "")
        if "exec" in args:
            if "create_snapshot('update')" in joined:
                return subprocess.CompletedProcess(
                    args, 0, f"/app/data/backups/{backup_name}\n", ""
                )
            return subprocess.CompletedProcess(args, 0, "9.0.0\n", "")
        if "logs" in args:
            return subprocess.CompletedProcess(args, 0, "log line\n", "")
        if "pull" in args:
            return subprocess.CompletedProcess(args, pull_code, "" if pull_code == 0 else "pull failed", "")
        if "up" in args:
            code = up_codes.pop(0) if up_codes else 0
            return subprocess.CompletedProcess(args, code, "" if code == 0 else "up failed", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    return run


def _agent_request(tmp_path, monkeypatch):
    deploy = tmp_path / "deploy"
    (deploy / "docker").mkdir(parents=True)
    (deploy / "docker" / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    (deploy / "docker" / ".env").write_text("EXAM_IMAGE_TAG=latest\n", encoding="utf-8")
    (deploy / "docker" / "data").mkdir()
    monkeypatch.setattr(db, "DATABASE_PATH", deploy / "docker" / "data" / "exam.db")
    update_control.reset_runtime()
    return deploy, {
        "request_id": "req-1",
        "target_version": "9.0.0",
        "from_version": "0.11.0",
        "requested_by": "admin",
        "requested_at": "2026-01-01T00:00:00+00:00",
    }


def test_host_updater_success(tmp_path, monkeypatch):
    deploy, request = _agent_request(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(host_updater, "_run", _fake_agent_run(calls))
    host_updater.process_request(request, deploy=deploy)
    status = update_control.read_status()
    assert status["phase"] == "done"
    assert status["changed"] is True
    assert status["running_version"] == "9.0.0"
    assert status["backup"] == "pre-update.db"
    assert status["executor"] == "host-systemd"
    assert any("--env-file" in call for call in calls if "compose" in call)
    backup_call = next(
        call for call in calls if "create_snapshot('update')" in " ".join(call)
    )
    assert "exec" in backup_call and "-T" in backup_call
    assert "exam" in backup_call


def test_host_updater_same_image_does_not_restart(tmp_path, monkeypatch):
    deploy, request = _agent_request(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(
        host_updater,
        "_run",
        _fake_agent_run(calls, new_image_id="sha256:old"),
    )
    host_updater.process_request(request, deploy=deploy)
    status = update_control.read_status()
    assert status["phase"] == "done"
    assert status["changed"] is False
    assert not any("up" in call for call in calls)
    update_control.reset_runtime()


def test_host_updater_rolls_back_when_restart_fails(tmp_path, monkeypatch):
    deploy, request = _agent_request(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(
        host_updater,
        "_run",
        _fake_agent_run(calls, up_codes=[1, 0]),
    )
    host_updater.process_request(request, deploy=deploy)
    status = update_control.read_status()
    assert status["phase"] == "failed"
    assert "已回滚" in status["detail"]
    up_calls = [call for call in calls if "up" in call]
    assert len(up_calls) == 2
    assert "--force-recreate" in up_calls[1]
    update_control.reset_runtime()


def test_host_updater_pull_failure_keeps_service(tmp_path, monkeypatch):
    deploy, request = _agent_request(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(
        host_updater,
        "_run",
        _fake_agent_run(calls, pull_code=1),
    )
    host_updater.process_request(request, deploy=deploy)
    status = update_control.read_status()
    assert status["phase"] == "failed"
    assert "拉取最新镜像失败" in status["detail"]
    assert not any("up" in call for call in calls)
    update_control.reset_runtime()


def test_backup_runs_inside_exam_container(tmp_path, monkeypatch):
    deploy = tmp_path / "deploy"
    (deploy / "docker").mkdir(parents=True)
    (deploy / "docker" / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    calls = []

    def fake_run(args, timeout):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "/app/data/backups/pre-update.db\n", "")

    monkeypatch.setattr(host_updater, "_run", fake_run)
    assert host_updater._create_backup(deploy) == "pre-update.db"
    args = calls[0]
    assert args[:2] == ["docker", "compose"]
    assert "exec" in args and "-T" in args and "exam" in args
    assert "create_snapshot('update')" in args[-1]
    assert "user=" not in args


def test_host_updater_clears_legacy_failed_status(tmp_path):
    deploy = tmp_path / "deploy"
    update = deploy / "docker" / "data" / "update"
    update.mkdir(parents=True)
    (update / "status").write_text(
        '{"phase": "failed", "step": "应用新镜像", "detail": "旧的 docker 错误"}\n',
        encoding="utf-8",
    )
    host_updater._initial_status(deploy)
    assert host_updater.read_status(deploy) is None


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
