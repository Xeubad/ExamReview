"""Media round-trip tests for portable JSON packages and full backups."""

import base64
import hashlib
import io
import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from conftest import admin_headers

HEADERS = admin_headers()
_TRACKED_QUESTIONS: list[int] = []


@pytest.fixture(autouse=True)
def _cleanup_media_questions():
    _TRACKED_QUESTIONS.clear()
    yield
    if not _TRACKED_QUESTIONS:
        return
    with TestClient(app) as c:
        for question_id in _TRACKED_QUESTIONS:
            response = c.delete(f"/api/questions/{question_id}", headers=HEADERS)
            assert response.status_code in (204, 404), response.text


def _png_bytes():
    output = io.BytesIO()
    Image.new("RGB", (10, 6), (30, 90, 150)).save(output, format="PNG")
    return output.getvalue()


def _new_scope(c: TestClient, label: str):
    tax = c.get("/api/taxonomy", headers=HEADERS).json()
    school_id = tax["schools"][0]["id"]
    suffix = uuid4().hex[:8]
    year = c.post(
        "/api/taxonomy",
        headers=HEADERS,
        json={"kind": "year", "name": f"{label}-学年-{suffix}", "parent_id": school_id},
    )
    assert year.status_code in (200, 201), year.text
    course = c.post(
        "/api/taxonomy",
        headers=HEADERS,
        json={"kind": "course", "name": f"{label}-课程-{suffix}", "parent_id": year.json()["id"]},
    )
    assert course.status_code in (200, 201), course.text
    tax2 = c.get("/api/taxonomy", headers=HEADERS).json()
    branch = next(b for b in tax2["branches"] if b["course_id"] == course.json()["id"] and b["class_id"] is None)
    phase = c.post(
        "/api/taxonomy",
        headers=HEADERS,
        json={"kind": "phase", "name": f"{label}-阶段-{suffix}", "parent_id": branch["id"]},
    )
    assert phase.status_code in (200, 201), phase.text
    return branch["id"], year.json()["id"], phase.json()["id"]


def _create_image_question(c: TestClient, scope, stem: str):
    import app.services.question_media as media

    content = _png_bytes()
    media_id = hashlib.sha256(content).hexdigest()
    media.store_media(content, media_id)
    response = c.post(
        "/api/questions",
        params={"branch_id": scope[0], "year_id": scope[1], "phase_id": scope[2]},
        headers=HEADERS,
        json={
            "stem": stem,
            "answer": "图片题答案",
            "images": [{"id": media_id, "placement": "stem", "alt": "测试配图"}],
            "tables": [{"markdown": "| 列1 | 列2 |\n| --- | --- |\n| A | B |", "placement": "explanation"}],
        },
    )
    assert response.status_code == 201, response.text
    _TRACKED_QUESTIONS.append(response.json()["id"])
    return media_id, content, response.json()


def test_simulation_start_redacts_answer_media_and_snapshot_keeps_it():
    import app.services.question_media as media

    with TestClient(app) as c:
        scope = _new_scope(c, "模拟隐藏答案媒体")
        colors = [(10, 20, 30), (40, 50, 60), (70, 80, 90), (100, 110, 120)]
        media_ids = []
        for color in colors:
            output = io.BytesIO()
            Image.new("RGB", (8, 8), color).save(output, format="PNG")
            content = output.getvalue()
            media_id = hashlib.sha256(content).hexdigest()
            media.store_media(content, media_id)
            media_ids.append(media_id)
        stem_image, option_image, answer_image, explanation_image = media_ids
        response = c.post(
            "/api/questions",
            params={"branch_id": scope[0], "year_id": scope[1], "phase_id": scope[2]},
            headers=HEADERS,
            json={
                "stem": f"模拟考试隐藏答案媒体-{uuid4().hex}",
                "type": "single",
                "options": [{"id": "A", "text": "甲"}, {"id": "B", "text": "乙"}],
                "answer_ids": ["A"],
                "answer": "A",
                "explanation": "解析",
                "images": [
                    {"id": stem_image, "placement": "stem"},
                    {"id": option_image, "placement": "option", "option_id": "A"},
                    {"id": answer_image, "placement": "answer"},
                    {"id": explanation_image, "placement": "explanation"},
                ],
                "tables": [
                    {"markdown": "| 题干 |", "placement": "stem"},
                    {"markdown": "| 答案 |", "placement": "answer"},
                    {"markdown": "| 解析 |", "placement": "explanation"},
                ],
            },
        )
        assert response.status_code == 201, response.text
        question = response.json()
        _TRACKED_QUESTIONS.append(question["id"])
        base = {
            "branch_id": scope[0],
            "year_id": scope[1],
            "phase_id": scope[2],
            "types": "single",
            "count": 1,
            "mode": "sequential",
        }
        started = c.get("/api/quiz", params={**base, "hide_answers": "1"}, headers=HEADERS)
        assert started.status_code == 200, started.text
        item = started.json()["items"][0]
        assert item["id"] == question["id"]
        assert "answer" not in item
        assert "answer_ids" not in item
        assert "explanation" not in item
        assert {image["placement"] for image in item["images"]} == {"stem", "option"}
        assert [table["placement"] for table in item["tables"]] == ["stem"]

        full = c.get("/api/quiz", params=base, headers=HEADERS).json()["items"][0]
        assert full["answer_ids"] == ["A"]
        assert {image["placement"] for image in full["images"]} == {
            "stem", "option", "answer", "explanation"
        }

        submitted = c.post(
            "/api/simulations",
            headers=HEADERS,
            json={
                "branch_id": scope[0],
                "year_id": scope[1],
                "phase_id": scope[2],
                "question_ids": [question["id"]],
                "answers": {str(question["id"]): ["A"]},
                "text_answers": {},
                "duration_seconds": 1,
                "question_versions": {str(question["id"]): question["revision"]},
            },
        )
        assert submitted.status_code == 201, submitted.text
        saved = submitted.json()["items"][0]
        assert {image["placement"] for image in saved["images"]} == {
            "stem", "option", "answer", "explanation"
        }
        assert {table["placement"] for table in saved["tables"]} == {
            "stem", "answer", "explanation"
        }
        assert saved["answer_ids"] == ["A"]
        assert saved["explanation"] == "解析"


def test_export_package_embeds_media_and_imports_it_into_fresh_scope(tmp_path, monkeypatch):
    import app.services.question_media as media

    source_root = tmp_path / "source-media"
    target_root = tmp_path / "target-media"
    monkeypatch.setattr(media, "MEDIA_ROOT", source_root)
    with TestClient(app) as c:
        source_scope = _new_scope(c, "导出源")
        target_scope = _new_scope(c, "导出目标")
        media_id, content, question = _create_image_question(c, source_scope, f"图片导出来源-{uuid4().hex}")
        payload = c.get(
            "/api/export",
            params={"branch_id": source_scope[0], "year_id": source_scope[1], "phase_id": source_scope[2]},
            headers=HEADERS,
        )
        assert payload.status_code == 200, payload.text
        package = payload.json()
        exported = next(item for item in package["questions"] if item["stem"] == question["stem"])
        assert exported["images"][0]["id"] == media_id
        assert exported["tables"][0]["placement"] == "explanation"
        embedded = {item["id"]: item for item in package["media"]}
        assert embedded[media_id]["content_type"] == "image/png"
        assert base64.b64decode(embedded[media_id]["content"]) == content

        # Import into a different scope with a clean media directory: the JSON
        # package itself must carry and restore the image bytes.
        monkeypatch.setattr(media, "MEDIA_ROOT", target_root)
        result = c.post(
            "/api/import",
            params={"branch_id": target_scope[0], "year_id": target_scope[1], "phase_id": target_scope[2]},
            headers=HEADERS,
            files={"file": ("package.json", json.dumps(package, ensure_ascii=False).encode(), "application/json")},
        )
        assert result.status_code == 200, result.text
        assert result.json()["imported"] == 1
        assert media._path(media_id).read_bytes() == content
        rows = c.get(
            "/api/questions",
            params={"branch_id": target_scope[0], "year_id": target_scope[1], "phase_id": target_scope[2]},
            headers=HEADERS,
        ).json()
        imported = next(item for item in rows["items"] if item["stem"] == question["stem"])
        _TRACKED_QUESTIONS.append(imported["id"])
        assert imported["images"][0]["id"] == media_id
        assert imported["tables"][0]["placement"] == "explanation"
        served = c.get(f"/api/media/{media_id}", headers=HEADERS)
        assert served.status_code == 200
        assert served.content == content


def test_import_package_rejects_missing_media_file(tmp_path, monkeypatch):
    import app.services.question_media as media

    monkeypatch.setattr(media, "MEDIA_ROOT", tmp_path / "media")
    with TestClient(app) as c:
        scope = _new_scope(c, "缺图拒绝")
        media_id, content, question = _create_image_question(c, scope, f"缺图题包-{uuid4().hex}")
        package = c.get(
            "/api/export",
            params={"branch_id": scope[0], "year_id": scope[1], "phase_id": scope[2]},
            headers=HEADERS,
        ).json()
        package.pop("media", None)
        media._path(media_id).unlink()
        result = c.post(
            "/api/import",
            params={"branch_id": scope[0], "year_id": scope[1], "phase_id": scope[2]},
            headers=HEADERS,
            files={"file": ("broken.json", json.dumps(package, ensure_ascii=False).encode(), "application/json")},
        )
        assert result.status_code == 400
        assert "缺少图片" in result.json()["detail"] or "图片" in result.json()["detail"]


def test_backup_embeds_media_and_restore_recovers_missing_file(tmp_path, monkeypatch):
    import app.services.question_media as media

    monkeypatch.setattr(media, "MEDIA_ROOT", tmp_path / "media")
    with TestClient(app) as c:
        scope = _new_scope(c, "备份图片")
        media_id, content, question = _create_image_question(c, scope, f"备份图片题-{uuid4().hex}")
        backup = c.get("/api/backup", headers=HEADERS)
        assert backup.status_code == 200, backup.text
        snapshot = backup.content
        snapshot_path = tmp_path / "snapshot.db"
        snapshot_path.write_bytes(snapshot)
        with sqlite3.connect(snapshot_path) as conn:
            rows = conn.execute("SELECT id, content, content_type FROM media_assets").fetchall()
        assert any(row[0] == media_id and row[1] == content and row[2] == "image/png" for row in rows)

        # Simulate moving the backup to another host where the media directory
        # is empty: restore must bring the referenced bytes back.
        media._path(media_id).unlink()
        restored = c.post(
            "/api/restore",
            headers=HEADERS,
            files={"file": ("snapshot.db", snapshot, "application/octet-stream")},
        )
        assert restored.status_code == 200, restored.text
        assert restored.json()["restored"] >= 1
        assert media._path(media_id).read_bytes() == content
        detail = c.get(f"/api/media/{media_id}", headers=HEADERS)
        assert detail.status_code == 200
        assert detail.content == content


def test_backup_rejects_missing_referenced_media(tmp_path, monkeypatch):
    import app.services.question_media as media

    monkeypatch.setattr(media, "MEDIA_ROOT", tmp_path / "media")
    with TestClient(app) as c:
        scope = _new_scope(c, "备份缺图")
        media_id, _, _ = _create_image_question(c, scope, f"备份缺图题-{uuid4().hex}")
        media._path(media_id).unlink()
        result = c.get("/api/backup", headers=HEADERS)
        assert result.status_code == 409
        assert "图片" in result.json()["detail"]


def test_restore_rejects_backup_with_missing_embedded_media(tmp_path, monkeypatch):
    import app.services.question_media as media

    monkeypatch.setattr(media, "MEDIA_ROOT", tmp_path / "media")
    with TestClient(app) as c:
        scope = _new_scope(c, "恢复缺图")
        media_id, _, _ = _create_image_question(c, scope, f"恢复缺图题-{uuid4().hex}")
        snapshot = c.get("/api/backup", headers=HEADERS).content
        snapshot_path = tmp_path / "broken-media.db"
        snapshot_path.write_bytes(snapshot)
        with sqlite3.connect(snapshot_path) as conn:
            conn.execute("DELETE FROM media_assets WHERE id=?", (media_id,))
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        media._path(media_id).unlink()
        broken = snapshot_path.read_bytes()
        result = c.post(
            "/api/restore",
            headers=HEADERS,
            files={"file": ("broken-media.db", broken, "application/octet-stream")},
        )
        assert result.status_code == 400


def test_question_write_rejects_missing_media_attachment(tmp_path, monkeypatch):
    import app.services.question_media as media

    monkeypatch.setattr(media, "MEDIA_ROOT", tmp_path / "media")
    with TestClient(app) as c:
        scope = _new_scope(c, "手写缺图")
        response = c.post(
            "/api/questions",
            params={"branch_id": scope[0], "year_id": scope[1], "phase_id": scope[2]},
            headers=HEADERS,
            json={
                "stem": f"手写缺图-{uuid4().hex}",
                "answer": "答案",
                "images": [{"id": "a" * 64, "placement": "stem"}],
            },
        )
        assert response.status_code == 400
        assert "图片" in response.json()["detail"]

        media_id, _, question = _create_image_question(c, scope, f"手写缺图-{uuid4().hex}")
        media._path(media_id).unlink()
        patched = c.patch(
            f"/api/questions/{question['id']}",
            headers=HEADERS,
            json={
                "stem": question["stem"],
                "answer": question["answer"],
                "images": question["images"],
                "tables": question["tables"],
            },
        )
        assert patched.status_code == 400
        assert "图片" in patched.json()["detail"]
