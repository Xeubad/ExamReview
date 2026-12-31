"""Tests for automatic DOCX subject/scope recognition and pre-import analysis."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.services.import_analyzer import extract_scope_hints, match_taxonomy_scope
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


def test_extract_scope_hints_real_naming_patterns():
    h_c = extract_scope_hints(
        filename="2026级软件工程(专升本)5班-C语言程序设计-期末复习题库（含答案）.docx",
        header_lines=[
            "【标准题库】V1",
            "EXAM REVIEW / QUESTION BANK",
            "2026级软件工程(专升本)5班",
            "C语言程序设计",
            "期末复习题库",
            "2026—2027 学年  ·  期末复习  ·  标准题库 V1",
        ],
        parser_mode="standard_v1",
    )
    assert h_c["detected"]["course"] == "C语言程序设计"
    assert h_c["detected"]["class_name"] == "2026级软件工程(专升本)5班"
    assert h_c["detected"]["year"] == "2026-2027"
    assert h_c["detected"]["phase"] == "期末"
    assert h_c["sources"]["course"] == "document_title"

    h_db = extract_scope_hints(
        filename="数据库原理及应用复习材料（48学时）(1).docx",
        header_lines=[],
        parser_mode="structured_db",
    )
    assert h_db["detected"]["course"] == "数据库原理及应用"
    assert h_db["sources"]["course"] == "filename"

    h_co = extract_scope_hints(
        filename="计算机组成原理期末题库26-27-1.docx",
        header_lines=[],
        parser_mode="structured_computer",
    )
    assert h_co["detected"]["course"] == "计算机组成原理"
    assert h_co["detected"]["year"] == "2026-2027-1"
    assert h_co["detected"]["phase"] == "期末"

    h_fallback = extract_scope_hints(
        filename="题库1.docx",
        header_lines=[],
        parser_mode="structured_c",
    )
    assert h_fallback["detected"]["course"] == "C语言程序设计"
    assert h_fallback["sources"]["course"] == "parser_hint"


def test_match_taxonomy_scope_alias_and_missing_nodes():
    with TestClient(app) as client:
        headers = admin_headers()
        tax = client.get("/api/taxonomy", headers=headers).json()
        school_id = tax["schools"][0]["id"]
        year = client.post("/api/taxonomy", headers=headers, json={"kind": "year", "name": "2026-2027-1", "parent_id": school_id}).json()
        course = client.post("/api/taxonomy", headers=headers, json={"kind": "course", "name": "数据库原理", "parent_id": year["id"]}).json()
        branch = client.post("/api/taxonomy", headers=headers, json={"kind": "branch", "name": "", "parent_id": course["id"]}).json()
        client.post("/api/taxonomy", headers=headers, json={"kind": "phase", "name": "期末", "parent_id": branch["id"]})

        conn = db.connect()
        try:
            # Alias match: 数据库原理及应用 -> existing 数据库原理 (public branch)
            hints = extract_scope_hints(filename="数据库原理及应用-期末复习题库.docx")
            m = match_taxonomy_scope(conn, hints, school_id=school_id)
            assert m["is_full_match"] is True
            assert m["matched_names"]["course"] == "数据库原理"
            assert m["matched_names"]["phase"] == "期末"

            # Missing course & class
            hints_new = extract_scope_hints(filename="2026级软件工程(专升本)5班-不存在的新课程-期末题库.docx")
            m2 = match_taxonomy_scope(conn, hints_new, school_id=school_id)
            assert m2["is_full_match"] is False
            assert any("课程：" in node for node in m2["missing_nodes"])
            assert any("班级：" in node for node in m2["missing_nodes"])
            assert m2["suggested_create"]["course_name"] == "不存在的新课程"
            assert m2["suggested_create"]["class_name"] == "2026级软件工程(专升本)5班"
        finally:
            conn.close()


def test_docx_preview_analysis_and_auto_create_scope_confirm():
    with TestClient(app) as client:
        headers = admin_headers()
        tax = client.get("/api/taxonomy", headers=headers).json()
        school_id = tax["schools"][0]["id"]

        raw = _make_docx([
            "【标准题库】V1",
            "2026级计科1班",
            "编译原理",
            "2026—2027 学年 · 期末复习",
            "【题目开始】",
            "【题型】简答题",
            "【小节】简答题",
            "【题号】1",
            "【题干】简述词法分析器的作用。",
            "【答案】将源程序字符流转换为记号流。",
            "【题目结束】",
            "【题目开始】",
            "【题型】简答题",
            "【小节】简答题",
            "【题号】2",
            "【题干】简述词法分析器的作用。",
            "【答案】重复题测试。",
            "【题目结束】",
        ])
        prev = client.post(
            "/api/import/docx/preview",
            headers=headers,
            data={"school_id": str(school_id)},
            files={"file": ("2026级计科1班-编译原理-期末复习题库.docx", raw, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        assert prev.status_code == 200, prev.text
        pdata = prev.json()
        assert pdata["scope_detection"]["detected"]["course"] == "编译原理"
        assert pdata["scope_detection"]["detected"]["class_name"] == "2026级计科1班"
        assert pdata["analysis"]["parser_mode"] == "standard_v1"
        assert pdata["analysis"]["total_rows"] == 2
        assert pdata["analysis"]["intra_duplicate_count"] == 1
        assert pdata["analysis"]["by_type"]["qa"] == 2

        # Confirm with auto_create_scope (idempotently creates class, course, branch, phase)
        row0 = pdata["rows"][0]
        conf = client.post(
            "/api/import/docx/confirm",
            headers=headers,
            json={
                "stage_id": pdata["stage_id"],
                "auto_create_scope": pdata["scope_detection"]["suggested_create"],
                "rows": [{
                    "index": row0["index"],
                    "stem": row0["stem"],
                    "answer": row0["answer"],
                    "type": row0["type_guess"],
                    "subtype": row0["subtype"],
                    "language": row0["language"],
                    "section": row0["section"],
                    "source_location": row0["source_location"],
                }],
                "duplicate_actions": [],
            },
        )
        assert conf.status_code == 200, conf.text
        cdata = conf.json()
        assert cdata["imported"] == 1
        assert cdata["created_scopes"] >= 1
        assert cdata["target_scope"]["branch_id"] > 0


def test_import_analyze_json_and_csv_without_mutating_db():
    with TestClient(app) as client:
        headers = admin_headers()
        tax = client.get("/api/taxonomy", headers=headers).json()
        school_id = tax["schools"][0]["id"]
        before_total = client.get("/api/stats", headers=headers).json()["questions"]["total"]

        payload = json.dumps({
            "subject": "离散数学",
            "class_name": "2026级软件1班",
            "phase": "期末",
            "questions": [
                {"type": "qa", "subtype": "short_answer", "stem": "预分析题1", "answer": "a1"},
                {"type": "qa", "subtype": "short_answer", "stem": "预分析题1", "answer": "a1"},  # intra dup
                {"type": "unknown_type", "stem": "异常题", "answer": "a2"},  # invalid
            ],
        }, ensure_ascii=False).encode("utf-8")

        res = client.post(
            "/api/import/analyze",
            headers=headers,
            params={"school_id": school_id},
            files={"file": ("discrete.json", payload, "application/json")},
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["total_rows"] == 3
        assert data["valid_count"] == 2
        assert data["invalid_count"] == 1
        assert data["intra_duplicate_count"] == 1
        assert data["new_count"] == 1
        assert data["scope_detection"]["detected"]["course"] == "离散数学"
        assert data["scope_detection"]["detected"]["class_name"] == "2026级软件1班"
        assert len(data["errors"]) == 1

        # Regression: 2 identical stems + 1 distinct valid stem => intra_duplicate_count == 1, new_count == 2
        dedup_payload = json.dumps({
            "subject": "离散数学",
            "questions": [
                {"type": "qa", "subtype": "short_answer", "stem": "重复题干X", "answer": "a1"},
                {"type": "qa", "subtype": "short_answer", "stem": "重复题干X", "answer": "a1"},
                {"type": "single", "stem": "独立单选题Y", "options": [{"id": "A", "text": "对"}, {"id": "B", "text": "错"}], "answer_ids": ["A"]},
            ],
        }, ensure_ascii=False).encode("utf-8")
        res_dedup = client.post(
            "/api/import/analyze",
            headers=headers,
            params={"school_id": school_id},
            files={"file": ("dedup_check.json", dedup_payload, "application/json")},
        )
        assert res_dedup.status_code == 200, res_dedup.text
        dd = res_dedup.json()
        assert dd["intra_duplicate_count"] == 1
        assert dd["new_count"] == 2

        csv_raw = "stem,answer,type\nCSV分析题1,答案1,qa\n".encode("utf-8")
        res_csv = client.post(
            "/api/import/analyze",
            headers=headers,
            params={"school_id": school_id},
            files={"file": ("操作系统-期中.csv", csv_raw, "text/csv")},
        )
        assert res_csv.status_code == 200, res_csv.text
        assert res_csv.json()["scope_detection"]["detected"]["course"] == "操作系统"
        assert res_csv.json()["scope_detection"]["detected"]["phase"] == "期中"

        # DB must be completely untouched by /api/import/analyze
        after_total = client.get("/api/stats", headers=headers).json()["questions"]["total"]
        assert after_total == before_total


def test_real_deliverables_auto_detect_exact_courses():
    folder = Path(__file__).resolve().parents[2] / "deliverables" / "2026级软件工程(专升本)5班" / "可导入DOCX"
    if not folder.is_dir():
        pytest.skip("deliverables DOCX folder not present")
    expected = {
        "C语言程序设计": {
            "total": 296,
            "by_type": {"single": 100, "multiple": 25, "judgment": 55, "fill": 75, "code": 41},
            "by_subtype": {"program_reading": 25, "programming": 16},
            "lang_check": ("c", 41),
        },
        "数据库原理及应用": {
            "total": 107,
            "by_type": {"single": 50, "fill": 37, "qa": 20},
            "by_subtype": {"short_answer": 13, "sql_query": 3, "application": 4},
            "lang_check": ("sql", 3),
        },
        "计算机组成原理": {
            "total": 141,
            "by_type": {"single": 80, "fill": 31, "qa": 30},
            "by_subtype": {"short_answer": 10, "calculation": 5, "application": 15},
            "lang_check": None,
        },
    }
    with TestClient(app) as client:
        headers = admin_headers()
        tax = client.get("/api/taxonomy", headers=headers).json()
        school_id = tax["schools"][0]["id"]
        seen = {}
        for docx_path in sorted(folder.glob("*.docx")):
            raw = docx_path.read_bytes()
            res = client.post(
                "/api/import/docx/preview",
                headers=headers,
                data={"school_id": str(school_id)},
                files={"file": (docx_path.name, raw, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            )
            assert res.status_code == 200, res.text
            data = res.json()
            det = data["scope_detection"]["detected"]
            sources = data["scope_detection"]["sources"]
            analysis = data["analysis"]
            assert analysis["blocked_count"] == 0
            assert det["class_name"] == "2026级软件工程(专升本)5班"
            assert sources["course"] == "document_title"
            course_name = det["course"]
            spec = expected[course_name]
            assert analysis["total_rows"] == spec["total"]
            assert analysis["by_type"] == spec["by_type"]
            assert analysis["by_subtype"] == spec["by_subtype"]
            if spec["lang_check"]:
                lang, count = spec["lang_check"]
                assert analysis["by_language"].get(lang) == count
            seen[course_name] = analysis["total_rows"]

            # Even if renamed to an opaque filename, cover table still detects course & class
            renamed_res = client.post(
                "/api/import/docx/preview",
                headers=headers,
                data={"school_id": str(school_id)},
                files={"file": ("temp_renamed.docx", raw, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            )
            assert renamed_res.status_code == 200, renamed_res.text
            rdet = renamed_res.json()["scope_detection"]
            assert rdet["detected"]["course"] == course_name
            assert rdet["detected"]["class_name"] == "2026级软件工程(专升本)5班"
            assert rdet["sources"]["course"] == "document_title"

        assert seen == {k: v["total"] for k, v in expected.items()}
