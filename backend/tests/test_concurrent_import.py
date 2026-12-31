"""Concurrency regression tests for multi-file analysis and upload."""

from __future__ import annotations

import concurrent.futures
import io
import json
import zipfile
from xml.sax.saxutils import escape

from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.services import question_media
from tests.conftest import admin_headers


def _make_docx(lines: list[str]) -> bytes:
    body = "".join(
        f'<w:p><w:r><w:t xml:space="preserve">{escape(line)}</w:t></w:r></w:p>'
        for line in lines
    )
    doc_xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    ).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        zf.writestr("word/document.xml", doc_xml)
        zf.writestr("word/_rels/document.xml.rels", b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
    return buf.getvalue()


def _create_isolated_scope(client: TestClient, headers: dict, tag: str) -> dict:
    tax = client.get("/api/taxonomy", headers=headers).json()
    school_id = tax["schools"][0]["id"]
    year = client.post("/api/taxonomy", headers=headers, json={"kind": "year", "name": f"cy-{tag}", "parent_id": school_id}).json()
    course = client.post("/api/taxonomy", headers=headers, json={"kind": "course", "name": f"cc-{tag}", "parent_id": year["id"]}).json()
    branch = client.post("/api/taxonomy", headers=headers, json={"kind": "branch", "name": "", "parent_id": course["id"]}).json()
    phase = client.post("/api/taxonomy", headers=headers, json={"kind": "phase", "name": "期末", "parent_id": branch["id"]}).json()
    return {"branch_id": branch["id"], "year_id": year["id"], "phase_id": phase["id"], "school_id": school_id}


def test_concurrent_json_and_csv_uploads_deduplicate_without_lock_errors():
    with TestClient(app) as client:
        headers = admin_headers()
        scope = _create_isolated_scope(client, headers, "jsoncsv")
        params = {k: scope[k] for k in ("branch_id", "year_id", "phase_id")}

        payloads = [
            ("batch1.json", json.dumps({"questions": [
                {"type": "qa", "stem": "并发重复题干A", "answer": "ansA"},
                {"type": "qa", "stem": "并发独立题1", "answer": "ans1"},
            ]}).encode("utf-8"), "application/json"),
            ("batch2.json", json.dumps({"questions": [
                {"type": "qa", "stem": "并发重复题干A", "answer": "ansA"},
                {"type": "qa", "stem": "并发独立题2", "answer": "ans2"},
            ]}).encode("utf-8"), "application/json"),
            ("batch3.csv", "stem,answer,type\n并发独立题3,ans3,qa\n并发重复题干A,ansA,qa\n".encode("utf-8"), "text/csv"),
            ("batch4.json", json.dumps({"questions": [
                {"type": "qa", "stem": "并发独立题4", "answer": "ans4"},
            ]}).encode("utf-8"), "application/json"),
        ]

        def upload_one(item):
            fname, raw, mime = item
            return client.post(
                "/api/import",
                params=params,
                headers=headers,
                files={"file": (fname, raw, mime)},
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(upload_one, payloads))

        assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
        total_imported = sum(r.json()["imported"] for r in responses)
        total_skipped = sum(r.json()["skipped"] for r in responses)
        assert total_imported == 5
        assert total_skipped == 2

        listed = client.get("/api/questions", params=params, headers=headers).json()
        assert listed["total"] == 5


def test_concurrent_docx_preview_and_confirm():
    with TestClient(app) as client:
        headers = admin_headers()
        scope = _create_isolated_scope(client, headers, "docx")
        form_data = {k: str(scope[k]) for k in ("branch_id", "year_id", "phase_id")}

        docs = [
            ("doc1.docx", _make_docx(["五、程序阅读题", "1. 阅读下面程序", "int main() { return 0; }", "答案：0"])),
            ("doc2.docx", _make_docx(["（四）查询分析题", "1. 查询全部学生", "答案：SELECT * FROM Student;"])),
            ("doc3.docx", _make_docx(["四、计算题", "1. 计算 2^10", "答案：1024"])),
        ]

        def preview_one(item):
            fname, raw = item
            return client.post(
                "/api/import/docx/preview",
                headers=headers,
                data=form_data,
                files={"file": (fname, raw, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            responses = list(pool.map(preview_one, docs))

        assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
        stage_ids = [r.json()["stage_id"] for r in responses]
        assert len(set(stage_ids)) == 3
        for r in responses:
            assert len(r.json()["rows"]) >= 1

        # Confirm all 3 concurrently with explicit answers
        def confirm_one(preview_resp):
            data = preview_resp.json()
            row = next((r for r in data["rows"] if r.get("answer")), data["rows"][0])
            return client.post(
                "/api/import/docx/confirm",
                headers=headers,
                json={
                    "stage_id": data["stage_id"],
                    "rows": [{
                        "index": row["index"],
                        "stem": row["stem"],
                        "answer": row["answer"] or "补充答案",
                        "type": row["type_guess"],
                        "subtype": row["subtype"],
                        "language": row["language"],
                        "section": row["section"],
                        "source_location": row["source_location"],
                    }],
                    "duplicate_actions": [],
                },
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            confirms = list(pool.map(confirm_one, responses))

        assert all(r.status_code == 200 for r in confirms), [r.text for r in confirms]
        assert sum(r.json()["imported"] for r in confirms) == 3


def test_concurrent_store_media_same_id_no_race():
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (33, 144, 88)).save(buf, format="PNG")
    raw = buf.getvalue()
    import hashlib
    media_id = hashlib.sha256(raw).hexdigest()

    def write_once(_):
        question_media.store_media(raw, media_id)
        return True

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(write_once, range(16)))

    assert all(results)
    assert question_media._path(media_id).exists()
