"""Regression tests for P1/P2 fixes:
- P1-1: Persist last_given_text in question_progress and return in wrong-questions
- P1-2: Portable backup embeds media_assets referenced by simulation_items snapshots
- P1-3: Password hashing with transparent legacy plaintext migration + account lifecycle
- P2-4: Startup/opportunistic cleanup of expired DOCX staging dirs and orphan media
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import time

from fastapi.testclient import TestClient
from PIL import Image

from app import auth, db
from app.main import app
from app.services import import_stages, question_media
from tests.conftest import admin_headers


def _png_bytes(color=(10, 120, 200), size=(16, 16)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _create_scope(client: TestClient, headers: dict) -> dict:
    tax = client.get("/api/taxonomy", headers=headers).json()
    for phase in tax["phases"]:
        branch = next((b for b in tax["branches"] if b["id"] == phase["branch_id"]), None)
        if not branch:
            continue
        course = next((c for c in tax["courses"] if c["id"] == branch["course_id"]), None)
        if course:
            return {"branch_id": branch["id"], "year_id": course["year_id"], "phase_id": phase["id"]}
    school = tax["schools"][0]
    year = client.post("/api/taxonomy", headers=headers, json={"kind": "year", "name": "p1p2-year", "parent_id": school["id"]}).json()
    course = client.post("/api/taxonomy", headers=headers, json={"kind": "course", "name": "p1p2-course", "parent_id": year["id"]}).json()
    branch = client.post("/api/taxonomy", headers=headers, json={"kind": "branch", "name": "", "parent_id": course["id"]}).json()
    phase = client.post("/api/taxonomy", headers=headers, json={"kind": "phase", "name": "期末", "parent_id": branch["id"]}).json()
    return {"branch_id": branch["id"], "year_id": year["id"], "phase_id": phase["id"]}


def test_last_given_text_migration_persistence_and_wrong_list():
    with TestClient(app) as client:
        db.init_db()
        db.init_db()
        conn = db.connect()
        try:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(question_progress)")}
            assert "last_given_text" in cols
        finally:
            conn.close()

        headers = admin_headers()
        scope = _create_scope(client, headers)
        q = client.post(
            "/api/questions",
            params=scope,
            headers=headers,
            json={
                "type": "qa",
                "subtype": "calculation",
                "language": "text",
                "section": "四、计算题",
                "stem": "计算 2^10（test_last_given_text）。",
                "answer": "1024",
            },
        ).json()

        structured = json.dumps(
            {
                "v": 1,
                "subtype": "calculation",
                "data": {"formula": "2^{10}", "steps": ["= 1024"], "result": "1024"},
            },
            ensure_ascii=False,
        )
        res = client.post(
            "/api/progress",
            headers=headers,
            json={
                "question_id": q["id"],
                "answer_ids": [],
                "is_correct": False,
                "given_text": structured,
            },
        )
        assert res.status_code == 200
        assert res.json()["progress"]["last_given_text"] == structured

        # Subsequent submit omitting given_text must preserve existing last_given_text
        res2 = client.post(
            "/api/progress",
            headers=headers,
            json={"question_id": q["id"], "answer_ids": [], "is_correct": False},
        )
        assert res2.status_code == 200
        assert res2.json()["progress"]["last_given_text"] == structured

        wrong = client.get("/api/wrong-questions", params=scope, headers=headers)
        assert wrong.status_code == 200
        matched = [i for i in wrong.json()["items"] if i["id"] == q["id"]]
        assert len(matched) == 1
        assert matched[0]["last_given_text"] == structured


def test_backup_embeds_media_from_deleted_question_simulation_snapshot(tmp_path):
    with TestClient(app) as client:
        headers = admin_headers()
        scope = _create_scope(client, headers)
        upload = client.post(
            "/api/media/upload",
            headers=headers,
            files={"file": ("diagram.png", _png_bytes((200, 40, 40)), "image/png")},
        )
        assert upload.status_code == 200
        media_id = upload.json()["id"]

        q = client.post(
            "/api/questions",
            params=scope,
            headers=headers,
            json={
                "type": "qa",
                "subtype": "application",
                "language": "text",
                "stem": "看图回答应用题（sim_backup_media）。",
                "answer": "参考答案",
                "images": [{"id": media_id, "placement": "stem", "alt": "示意图"}],
            },
        ).json()

        sim = client.post(
            "/api/simulations",
            headers=headers,
            json={
                **scope,
                "question_ids": [q["id"]],
                "question_versions": {str(q["id"]): q["revision"]},
                "answers": {},
                "text_answers": {str(q["id"]): "我的解答"},
                "duration_seconds": 15,
                "submission_id": "sim-media-backup-1",
            },
        )
        assert sim.status_code == 201

        assert client.delete(f"/api/questions/{q['id']}", headers=headers).status_code == 204

        backup_resp = client.get("/api/backup", headers=headers)
        assert backup_resp.status_code == 200
        backup_file = tmp_path / "portable-backup.db"
        backup_file.write_bytes(backup_resp.content)

        bconn = sqlite3.connect(backup_file)
        try:
            asset_ids = {row[0] for row in bconn.execute("SELECT id FROM media_assets")}
            assert media_id in asset_ids
        finally:
            bconn.close()


def test_password_hashing_migration_and_account_lifecycle():
    with TestClient(app) as client:
        accounts = json.loads(auth.USERS_FILE.read_text(encoding="utf-8"))
        accounts["users"] = [u for u in accounts["users"] if u["name"] not in ("legacy_user", "newbie_hash")]
        accounts["users"].append({"name": "legacy_user", "password": "plain_password_123"})
        auth.USERS_FILE.write_text(json.dumps(accounts, ensure_ascii=False, indent=2), encoding="utf-8")

        # Legacy plaintext auto-migrates on login
        login_legacy = client.post(
            "/api/auth/login",
            json={"name": "legacy_user", "password": "plain_password_123"},
        )
        assert login_legacy.status_code == 200
        legacy_token_1 = login_legacy.json()["token"]
        legacy_id = login_legacy.json()["user"]["id"]

        updated_accounts = json.loads(auth.USERS_FILE.read_text(encoding="utf-8"))
        stored_pw = next(u["password"] for u in updated_accounts["users"] if u["name"] == "legacy_user")
        assert stored_pw.startswith("pbkdf2_sha256$")
        assert "plain_password_123" not in stored_pw

        # New registration writes hashed password
        reg = client.post("/api/auth/register", json={"name": "newbie_hash", "password": "init_password"})
        assert reg.status_code == 201
        reg_accounts = json.loads(auth.USERS_FILE.read_text(encoding="utf-8"))
        newbie_pw = next(u["password"] for u in reg_accounts["users"] if u["name"] == "newbie_hash")
        assert newbie_pw.startswith("pbkdf2_sha256$")
        assert newbie_pw != "init_password"

        # Second session for legacy_user
        login_legacy_2 = client.post(
            "/api/auth/login",
            json={"name": "legacy_user", "password": "plain_password_123"},
        )
        legacy_token_2 = login_legacy_2.json()["token"]

        # Self change-password
        bad_cp = client.post(
            "/api/auth/password",
            headers={"Authorization": f"Bearer {legacy_token_1}"},
            json={"old_password": "wrong", "new_password": "new_password_456"},
        )
        assert bad_cp.status_code == 401

        ok_cp = client.post(
            "/api/auth/password",
            headers={"Authorization": f"Bearer {legacy_token_1}"},
            json={"old_password": "plain_password_123", "new_password": "new_password_456"},
        )
        assert ok_cp.status_code == 200
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {legacy_token_1}"}).status_code == 200
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {legacy_token_2}"}).status_code == 401
        assert client.post("/api/auth/login", json={"name": "legacy_user", "password": "plain_password_123"}).status_code == 401
        assert client.post("/api/auth/login", json={"name": "legacy_user", "password": "new_password_456"}).status_code == 200

        # Admin lifecycle endpoints
        headers = admin_headers()
        me_admin = client.get("/api/auth/me", headers=headers).json()["user"]
        assert client.patch(
            f"/api/users/{me_admin['id']}/disabled", headers=headers, json={"disabled": True}
        ).status_code == 400

        dis = client.patch(f"/api/users/{legacy_id}/disabled", headers=headers, json={"disabled": True})
        assert dis.status_code == 200
        assert dis.json()["disabled"] == 1
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {legacy_token_1}"}).status_code == 401
        assert client.post("/api/auth/login", json={"name": "legacy_user", "password": "new_password_456"}).status_code == 403

        en = client.patch(f"/api/users/{legacy_id}/disabled", headers=headers, json={"disabled": False})
        assert en.status_code == 200
        fresh_tok = client.post(
            "/api/auth/login", json={"name": "legacy_user", "password": "new_password_456"}
        ).json()["token"]

        rst = client.post(
            f"/api/users/{legacy_id}/reset-password",
            headers=headers,
            json={"new_password": "reset_password_789"},
        )
        assert rst.status_code == 200
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {fresh_tok}"}).status_code == 401
        assert client.post("/api/auth/login", json={"name": "legacy_user", "password": "reset_password_789"}).status_code == 200


def test_prune_expired_stages_and_orphan_media():
    with TestClient(app) as client:
        old_stage = import_stages._root() / "expired_stage_1"
        old_stage.mkdir(parents=True, exist_ok=True)
        (old_stage / "stage.json").write_text("{corrupt", encoding="utf-8")
        old_time = time.time() - 7200
        os.utime(old_stage / "stage.json", (old_time, old_time))
        os.utime(old_stage, (old_time, old_time))

        fresh_id = import_stages.create_stage({"rows": []})
        # create_stage() opportunistically prunes expired stages; calling again is idempotent
        assert not old_stage.exists()
        assert (import_stages._root() / fresh_id).exists()
        assert import_stages.prune_expired_stages(ttl_seconds=1800) == 0
        import_stages.clear_stage(fresh_id)

        headers = admin_headers()
        q_up = client.post(
            "/api/media/upload",
            headers=headers,
            files={"file": ("keep.png", _png_bytes((20, 200, 20)), "image/png")},
        ).json()
        old_orphan = client.post(
            "/api/media/upload",
            headers=headers,
            files={"file": ("old.png", _png_bytes((200, 200, 20)), "image/png")},
        ).json()
        fresh_orphan = client.post(
            "/api/media/upload",
            headers=headers,
            files={"file": ("fresh.png", _png_bytes((20, 20, 200)), "image/png")},
        ).json()

        scope = _create_scope(client, headers)
        client.post(
            "/api/questions",
            params=scope,
            headers=headers,
            json={
                "type": "qa",
                "subtype": "general",
                "stem": "引用图片（prune_orphan_media）。",
                "answer": "答案",
                "images": [{"id": q_up["id"], "placement": "stem", "alt": "图"}],
            },
        )

        old_path = question_media._path(old_orphan["id"])
        os.utime(old_path, (old_time, old_time))

        conn = db.connect()
        try:
            removed_media = question_media.prune_orphan_media(conn, min_age_seconds=3600)
        finally:
            conn.close()

        assert removed_media >= 1
        assert not old_path.exists()
        assert question_media._path(q_up["id"]).exists()
        assert question_media._path(fresh_orphan["id"]).exists()
