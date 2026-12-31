"""Regression tests for subtype/language across import, docx, backup, wrong-list, and stats."""

import io
import json
import sqlite3
import zipfile
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from app.services.docx_importer import parse_docx
from conftest import admin_headers

ADMIN = admin_headers()


def _new_scope(client: TestClient, label: str = "subtype-ibp"):
    tax = client.get("/api/taxonomy", headers=ADMIN).json()
    school_id = tax["schools"][0]["id"]
    suffix = uuid4().hex[:8]
    year = client.post(
        "/api/taxonomy",
        headers=ADMIN,
        json={"kind": "year", "name": f"{label}-学年-{suffix}", "parent_id": school_id},
    )
    assert year.status_code in (200, 201), year.text
    course = client.post(
        "/api/taxonomy",
        headers=ADMIN,
        json={"kind": "course", "name": f"{label}-课程-{suffix}", "parent_id": year.json()["id"]},
    )
    assert course.status_code in (200, 201), course.text
    tax2 = client.get("/api/taxonomy", headers=ADMIN).json()
    branch = next(b for b in tax2["branches"] if b["course_id"] == course.json()["id"] and b["class_id"] is None)
    phase = client.post(
        "/api/taxonomy",
        headers=ADMIN,
        json={"kind": "phase", "name": f"{label}-阶段-{suffix}", "parent_id": branch["id"]},
    )
    assert phase.status_code in (200, 201), phase.text
    return {"branch_id": branch["id"], "year_id": year.json()["id"], "phase_id": phase.json()["id"]}


def _xml(body: str) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        )
        archive.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f"<w:body>{body}</w:body></w:document>"
            ).encode("utf-8"),
        )
        archive.writestr(
            "word/_rels/document.xml.rels",
            b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>',
        )
    return output.getvalue()


def _p(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def _c_docx() -> bytes:
    return _xml("".join(_p(x) for x in [
        "一、单选题", "1. 第一题（ ）。", "A. 甲", "B. 乙",
        "五、程序阅读题", "1. printf(\"%d\", 1);", "请写出输出。",
        "六、编程题", "第 1 题：", "输入整数并输出。",
    ]))


def _db_docx() -> bytes:
    return _xml("".join(_p(x) for x in [
        "（一）单项选择题（共 1 题）",
        "1. 下列描述正确的是（ ）。A．甲 B．乙 【答案】B",
        "（三）简答题（每题 5 分）",
        "1. 简述区别。",
        "【参考答案】第一点；第二点。",
        "（四）查询分析题（共 10 分）",
        "1. 查询全部学生。【答案】SELECT * FROM Student;",
        "（五）综合题（共 10 分）",
        "1. 设计表结构。CREATE TABLE T(id INT PRIMARY KEY);",
    ]))


def _comp_docx() -> bytes:
    return _xml("".join(_p(x) for x in [
        "一、单项选择题", "1. 运算器与控制器合称为（ ）", "A. 主机", "B. 中央处理器",
        "三、简答题", "1. 为什么刷新？", "答：补充电荷。",
        "四、计算题", "1. 计算 A+B。", "答：结果为 0。",
        "五、应用题", "1. 分析地址映射。", "答：直接映射。",
    ]))


def test_json_import_preserves_metadata_and_infers_legacy():
    with TestClient(app) as client:
        scope = _new_scope(client, "json-meta")
        uid = uuid4().hex[:6]
        payload = {
            "questions": [
                {
                    "stem": f"C编程导入-{uid}",
                    "answer": "int main() {}",
                    "type": "code",
                    "subtype": "programming",
                    "language": "c",
                    "section": "六、编程题",
                    "source_location": "六、编程题 第1题",
                },
                {
                    "stem": f"旧版SQL推断-{uid}",
                    "answer": "SELECT 1;",
                    "type": "qa",
                    "section": "（四）查询分析题",
                },
                {
                    "stem": f"旧版计算推断-{uid}",
                    "answer": "42",
                    "type": "qa",
                    "section": "四、计算题",
                },
            ]
        }
        resp = client.post(
            "/api/import",
            params=scope,
            headers=ADMIN,
            files={"file": ("pack.json", json.dumps(payload, ensure_ascii=False).encode(), "application/json")},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["imported"] == 3

        items = client.get("/api/questions", params=scope, headers=ADMIN).json()["items"]
        by_stem = {item["stem"]: item for item in items}

        c_q = by_stem[f"C编程导入-{uid}"]
        assert c_q["subtype"] == "programming"
        assert c_q["language"] == "c"
        assert c_q["section"] == "六、编程题"
        assert c_q["source_location"] == "六、编程题 第1题"

        sql_q = by_stem[f"旧版SQL推断-{uid}"]
        assert sql_q["subtype"] == "sql_query"
        assert sql_q["language"] == "sql"
        assert sql_q["section"] == "（四）查询分析题"

        calc_q = by_stem[f"旧版计算推断-{uid}"]
        assert calc_q["subtype"] == "calculation"
        assert calc_q["language"] == "text"
        assert calc_q["section"] == "四、计算题"


def test_json_import_rejects_invalid_subtype_or_language():
    with TestClient(app) as client:
        scope = _new_scope(client, "json-bad")
        bad_subtype = {"questions": [{"stem": "mismatch", "answer": "ok", "type": "qa", "subtype": "programming"}]}
        r1 = client.post(
            "/api/import",
            params=scope,
            headers=ADMIN,
            files={"file": ("bad1.json", json.dumps(bad_subtype).encode(), "application/json")},
        )
        assert r1.status_code == 400

        bad_lang = {"questions": [{"stem": "badlang", "answer": "ok", "type": "code", "language": "python"}]}
        r2 = client.post(
            "/api/import",
            params=scope,
            headers=ADMIN,
            files={"file": ("bad2.json", json.dumps(bad_lang).encode(), "application/json")},
        )
        assert r2.status_code == 400


def test_structured_docx_parser_suggests_subtype_and_language():
    c_preview = parse_docx(_c_docx())
    c_map = {(r.section, r.original_number): (r.type_guess, r.subtype, r.language) for r in c_preview.rows}
    assert c_map[("程序阅读题", "1")] == ("code", "program_reading", "c")
    assert c_map[("编程题", "1")] == ("code", "programming", "c")
    assert c_map[("单选题", "1")] == ("single", "", "text")

    db_preview = parse_docx(_db_docx())
    db_map = {r.section: (r.type_guess, r.subtype, r.language) for r in db_preview.rows}
    assert db_map["（三）简答题（每题 5 分）"] == ("qa", "short_answer", "text")
    assert db_map["（四）查询分析题（共 10 分）"] == ("qa", "sql_query", "sql")
    assert db_map["（五）综合题（共 10 分）"] == ("qa", "application", "text")

    comp_preview = parse_docx(_comp_docx())
    comp_map = {r.section: (r.type_guess, r.subtype, r.language) for r in comp_preview.rows}
    assert comp_map["三、简答题"] == ("qa", "short_answer", "text")
    assert comp_map["四、计算题"] == ("qa", "calculation", "text")
    assert comp_map["五、应用题"] == ("qa", "application", "text")


def test_docx_preview_confirm_and_inplace_update_subtype_language():
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    with TestClient(app) as client:
        scope = _new_scope(client, "docx-sub")
        preview = client.post(
            "/api/import/docx/preview",
            headers=ADMIN,
            data=scope,
            files={"file": ("c.docx", _c_docx(), mime)},
        )
        assert preview.status_code == 200, preview.text
        pdata = preview.json()
        reading_idx = next(i for i, r in enumerate(pdata["rows"]) if r["section"] == "程序阅读题")
        prog_idx = next(i for i, r in enumerate(pdata["rows"]) if r["section"] == "编程题")
        assert pdata["rows"][reading_idx]["subtype"] == "program_reading"
        assert pdata["rows"][reading_idx]["language"] == "c"
        assert pdata["rows"][prog_idx]["subtype"] == "programming"
        assert pdata["rows"][prog_idx]["language"] == "c"

        # Invalid subtype/type combination rejected with 400
        bad = client.post(
            "/api/import/docx/confirm",
            headers=ADMIN,
            json={
                "stage_id": pdata["stage_id"],
                "rows": [
                    {
                        "index": reading_idx,
                        "stem": "程序阅读题干",
                        "answer": "1",
                        "type": "qa",
                        "subtype": "program_reading",
                    }
                ],
                "duplicate_actions": [],
            },
        )
        assert bad.status_code == 400

        # Admin override on confirm + preserve preview default on second row
        ok = client.post(
            "/api/import/docx/confirm",
            headers=ADMIN,
            json={
                "stage_id": pdata["stage_id"],
                "rows": [
                    {
                        "index": reading_idx,
                        "stem": "程序阅读题干",
                        "answer": "1",
                        "type": "code",
                        "subtype": "programming",
                        "language": "text",
                    },
                    {
                        "index": prog_idx,
                        "stem": "编程题干",
                        "answer": "int main() { return 0; }",
                        "type": "code",
                    },
                ],
                "duplicate_actions": [],
            },
        )
        assert ok.status_code == 200, ok.text
        items = client.get("/api/questions", params=scope, headers=ADMIN).json()["items"]
        by_stem = {item["stem"]: item for item in items}
        assert by_stem["程序阅读题干"]["subtype"] == "programming"
        assert by_stem["程序阅读题干"]["language"] == "text"
        assert by_stem["程序阅读题干"]["section"] == "程序阅读题"
        assert by_stem["程序阅读题干"]["source_location"] == "五、程序阅读题 第1题"
        assert by_stem["编程题干"]["subtype"] == "programming"
        assert by_stem["编程题干"]["language"] == "c"

        # In-place duplicate update preserves question ID and updates revision/subtype/language
        target = by_stem["编程题干"]
        update_docx = _xml("".join(_p(x) for x in [
            "五、程序阅读题", "1. 占位",
            "六、编程题", "第 1 题：", "编程题干",
        ]))
        p2 = client.post(
            "/api/import/docx/preview",
            headers=ADMIN,
            data=scope,
            files={"file": ("c2.docx", update_docx, mime)},
        ).json()
        dup = next(d for d in p2["duplicates"] if d["question_id"] == target["id"])
        upd = client.post(
            "/api/import/docx/confirm",
            headers=ADMIN,
            json={
                "stage_id": p2["stage_id"],
                "rows": [],
                "duplicate_actions": [
                    {
                        "question_id": target["id"],
                        "action": "update",
                        "row": {
                            "index": dup["index"],
                            "stem": "编程题干",
                            "answer": "updated answer",
                            "type": "code",
                            "subtype": "program_reading",
                            "language": "c",
                        },
                    }
                ],
            },
        )
        assert upd.status_code == 200, upd.text
        after = next(
            item for item in client.get("/api/questions", params=scope, headers=ADMIN).json()["items"]
            if item["id"] == target["id"]
        )
        assert after["id"] == target["id"]
        assert after["revision"] != target["revision"]
        assert after["answer"] == "updated answer"
        assert after["subtype"] == "program_reading"
        assert after["language"] == "c"
        assert after["section"] == "编程题"


def test_backup_restore_preserves_and_infers_subtype_language(tmp_path):
    with TestClient(app) as client:
        scope = _new_scope(client, "backup-sub")
        created = client.post(
            "/api/questions",
            params=scope,
            headers=ADMIN,
            json={
                "stem": f"备份子题型-{uuid4().hex[:6]}",
                "answer": "SELECT * FROM T;",
                "type": "qa",
                "subtype": "sql_query",
                "language": "sql",
                "section": "（四）查询分析题",
                "source_location": "（四）查询分析题 案例1",
            },
        )
        assert created.status_code == 201, created.text
        qid = created.json()["id"]

        snap_bytes = client.get("/api/backup", headers=ADMIN).content
        snap_path = tmp_path / "new-backup.db"
        snap_path.write_bytes(snap_bytes)

        # Restore new backup preserves all four fields
        r_new = client.post(
            "/api/restore",
            headers=ADMIN,
            files={"file": ("new-backup.db", snap_bytes, "application/octet-stream")},
        )
        assert r_new.status_code == 200, r_new.text
        after_new = next(
            item for item in client.get("/api/questions", params=scope, headers=ADMIN).json()["items"]
            if item["id"] == qid
        )
        assert after_new["subtype"] == "sql_query"
        assert after_new["language"] == "sql"
        assert after_new["section"] == "（四）查询分析题"
        assert after_new["source_location"] == "（四）查询分析题 案例1"

        # Simulate an old backup lacking subtype & language columns
        old_path = tmp_path / "old-backup.db"
        old_path.write_bytes(snap_bytes)
        with sqlite3.connect(old_path) as conn:
            conn.execute("ALTER TABLE questions DROP COLUMN subtype")
            conn.execute("ALTER TABLE questions DROP COLUMN language")
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        r_old = client.post(
            "/api/restore",
            headers=ADMIN,
            files={"file": ("old-backup.db", old_path.read_bytes(), "application/octet-stream")},
        )
        assert r_old.status_code == 200, r_old.text
        after_old = next(
            item for item in client.get("/api/questions", params=scope, headers=ADMIN).json()["items"]
            if item["id"] == qid
        )
        assert after_old["subtype"] == "sql_query"
        assert after_old["language"] == "sql"
        assert after_old["section"] == "（四）查询分析题"
        from app.db import connect

        with connect() as conn:
            row = conn.execute(
                "SELECT subtype, language, section, source_location FROM questions WHERE id = ?",
                (qid,),
            ).fetchone()
        assert tuple(row) == ("sql_query", "sql", "（四）查询分析题", "（四）查询分析题 案例1")


def test_wrong_questions_subtype_filter_and_stats_by_subtype():
    with TestClient(app) as client:
        scope = _new_scope(client, "prog-sub")
        q_sql = client.post(
            "/api/questions",
            params=scope,
            headers=ADMIN,
            json={
                "stem": f"错题SQL-{uuid4().hex[:6]}",
                "answer": "SELECT 1;",
                "type": "qa",
                "subtype": "sql_query",
                "language": "sql",
            },
        ).json()
        q_calc = client.post(
            "/api/questions",
            params=scope,
            headers=ADMIN,
            json={
                "stem": f"错题计算-{uuid4().hex[:6]}",
                "answer": "42",
                "type": "qa",
                "subtype": "calculation",
                "language": "text",
            },
        ).json()
        q_code = client.post(
            "/api/questions",
            params=scope,
            headers=ADMIN,
            json={
                "stem": f"统计代码-{uuid4().hex[:6]}",
                "answer": "return 0;",
                "type": "code",
                "subtype": "programming",
                "language": "c",
            },
        ).json()

        for q in (q_sql, q_calc):
            r = client.post(
                "/api/progress",
                headers=ADMIN,
                json={"question_id": q["id"], "answer_ids": [], "is_correct": False},
            )
            assert r.status_code == 200, r.text

        wrong_sql = client.get(
            "/api/wrong-questions",
            params={**scope, "type": "qa", "subtype": "sql_query"},
            headers=ADMIN,
        )
        assert wrong_sql.status_code == 200, wrong_sql.text
        ids = [item["id"] for item in wrong_sql.json()["items"]]
        assert ids == [q_sql["id"]]
        assert wrong_sql.json()["items"][0]["subtype"] == "sql_query"
        assert wrong_sql.json()["items"][0]["language"] == "sql"

        # Invalid subtype rejected with 400
        bad_wrong = client.get(
            "/api/wrong-questions",
            params={**scope, "subtype": "not_a_subtype"},
            headers=ADMIN,
        )
        assert bad_wrong.status_code == 400

        # Legacy empty subtype matches general (qa) and code_general (code)
        q_legacy_qa = client.post(
            "/api/questions",
            params=scope,
            headers=ADMIN,
            json={"stem": f"旧空QA-{uuid4().hex[:6]}", "answer": "a", "type": "qa"},
        ).json()
        q_legacy_code = client.post(
            "/api/questions",
            params=scope,
            headers=ADMIN,
            json={"stem": f"旧空CODE-{uuid4().hex[:6]}", "answer": "c", "type": "code"},
        ).json()
        from app.db import connect

        with connect() as conn:
            conn.execute(
                "UPDATE questions SET subtype = '' WHERE id IN (?, ?)",
                (q_legacy_qa["id"], q_legacy_code["id"]),
            )
            conn.commit()
        for q in (q_legacy_qa, q_legacy_code):
            client.post(
                "/api/progress",
                headers=ADMIN,
                json={"question_id": q["id"], "answer_ids": [], "is_correct": False},
            )
        wrong_gen = client.get(
            "/api/wrong-questions",
            params={**scope, "subtype": "general"},
            headers=ADMIN,
        )
        assert wrong_gen.status_code == 200
        assert [item["id"] for item in wrong_gen.json()["items"]] == [q_legacy_qa["id"]]
        wrong_cgen = client.get(
            "/api/wrong-questions",
            params={**scope, "subtype": "code_general"},
            headers=ADMIN,
        )
        assert wrong_cgen.status_code == 200
        assert [item["id"] for item in wrong_cgen.json()["items"]] == [q_legacy_code["id"]]

        stats = client.get("/api/stats", headers=ADMIN)
        assert stats.status_code == 200, stats.text
        sdata = stats.json()
        assert "by_type" in sdata["questions"]
        assert "by_subtype" in sdata["questions"]
        assert sdata["questions"]["by_subtype"]["sql_query"] >= 1
        assert sdata["questions"]["by_subtype"]["calculation"] >= 1
        assert sdata["questions"]["by_subtype"]["programming"] >= 1
        assert sdata["questions"]["by_subtype"].get("general", 0) >= 0
        assert sdata["questions"]["by_subtype"].get("code_general", 0) >= 0

        summary = client.get("/api/progress/summary", params=scope, headers=ADMIN)
        assert summary.status_code == 200, summary.text
        sum_data = summary.json()
        assert "by_type" in sum_data
        assert "by_subtype" in sum_data
        by_sub = {item["subtype"]: item for item in sum_data["by_subtype"]}
        assert by_sub["sql_query"]["wrong"] == 1
        assert by_sub["calculation"]["wrong"] == 1
        assert by_sub["programming"]["attempts"] == 0
        assert q_code["id"]


def test_progress_given_text_20k_boundary_and_export_import_roundtrip():
    with TestClient(app) as client:
        src = _new_scope(client, "rt-src")
        dst = _new_scope(client, "rt-dst")
        uid = uuid4().hex[:6]
        q = client.post(
            "/api/questions",
            params=src,
            headers=ADMIN,
            json={
                "stem": f"导出往返-{uid}",
                "answer": "int main() { return 0; }",
                "type": "code",
                "subtype": "programming",
                "language": "c",
                "section": "六、编程题",
                "source_location": "六、编程题 第2题",
            },
        ).json()

        # given_text at exact 20,000-char boundary succeeds; > 20,000 returns 400
        ok_prog = client.post(
            "/api/progress",
            headers=ADMIN,
            json={"question_id": q["id"], "answer_ids": [], "is_correct": True, "given_text": "x" * 20000},
        )
        assert ok_prog.status_code == 200, ok_prog.text
        bad_prog = client.post(
            "/api/progress",
            headers=ADMIN,
            json={"question_id": q["id"], "answer_ids": [], "is_correct": True, "given_text": "x" * 20001},
        )
        assert bad_prog.status_code == 400

        # JSON pack export -> import round-trip preserves subtype/language/section/source_location
        exported = client.get("/api/export", params=src, headers=ADMIN)
        assert exported.status_code == 200, exported.text
        pack = exported.json()
        exp_q = next(item for item in pack["questions"] if item["stem"] == f"导出往返-{uid}")
        assert exp_q["subtype"] == "programming"
        assert exp_q["language"] == "c"
        assert exp_q["section"] == "六、编程题"
        assert exp_q["source_location"] == "六、编程题 第2题"

        imp = client.post(
            "/api/import",
            params=dst,
            headers=ADMIN,
            files={"file": ("roundtrip.json", json.dumps(pack, ensure_ascii=False).encode(), "application/json")},
        )
        assert imp.status_code == 200, imp.text
        assert imp.json()["imported"] == 1
        imported = client.get("/api/questions", params=dst, headers=ADMIN).json()["items"][0]
        assert imported["subtype"] == "programming"
        assert imported["language"] == "c"
        assert imported["section"] == "六、编程题"
        assert imported["source_location"] == "六、编程题 第2题"
