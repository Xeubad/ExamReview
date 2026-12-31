"""v0.6 融合功能测试：题型、抽题、答题记录、错题本、模拟测试、统计、管理。"""

import json
import sqlite3
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import connect, init_db
from app.main import app
from conftest import add_account, admin_headers

HEADERS = admin_headers()


def _scope(c: TestClient) -> tuple[int, int, int]:
    tax = c.get("/api/taxonomy", headers=HEADERS).json()
    branches = {item["id"]: item for item in tax["branches"]}
    courses = {item["id"]: item for item in tax["courses"]}
    years = {item["id"]: item for item in tax["years"]}
    for phase in tax["phases"]:
        branch = branches.get(phase["branch_id"])
        course = courses.get(branch["course_id"]) if branch else None
        year = years.get(course["year_id"]) if course else None
        if year:
            return branch["id"], year["id"], phase["id"]
    raise AssertionError("taxonomy has no usable scope")


def _create(c: TestClient, scope, stem: str, body: dict | None = None):
    sid, tid, pid = scope
    payload = {"stem": stem, **(body or {})}
    return c.post(
        "/api/questions",
        params={"branch_id": sid, "year_id": tid, "phase_id": pid},
        headers=HEADERS,
        json=payload,
    )


def _new_chain(
    c: TestClient, year: str, course: str, phase: str = "阶段",
    class_id: int | None = None, school_id: int | None = None,
) -> dict:
    """在指定（默认）学校下创建 学年→课程→公共/班级分支→阶段，返回 scope dict。"""
    tax = c.get("/api/taxonomy", headers=HEADERS).json()
    if school_id is None:
        school_id = next(s["id"] for s in tax["schools"] if s["name"] == "默认学校")
    r = c.post("/api/taxonomy", headers=HEADERS, json={"kind": "year", "name": year, "parent_id": school_id})
    assert r.status_code == 201, r.text
    year_id = r.json()["id"]
    r = c.post("/api/taxonomy", headers=HEADERS, json={"kind": "course", "name": course, "parent_id": year_id})
    assert r.status_code == 201, r.text
    course_id = r.json()["id"]
    if class_id is None:
        tax = c.get("/api/taxonomy", headers=HEADERS).json()
        branch_id = next(b["id"] for b in tax["branches"] if b["course_id"] == course_id and b["class_id"] is None)
    else:
        r = c.post("/api/taxonomy", headers=HEADERS, json={"kind": "branch", "name": "", "parent_id": course_id, "class_id": class_id})
        assert r.status_code == 201, r.text
        branch_id = r.json()["id"]
    r = c.post("/api/taxonomy", headers=HEADERS, json={"kind": "phase", "name": phase, "parent_id": branch_id})
    assert r.status_code == 201, r.text
    return {"branch_id": branch_id, "year_id": year_id, "phase_id": r.json()["id"]}


def _choice(stem: str, answer: list[str], qtype: str = "single", n: int = 3) -> dict:
    options = [{"id": chr(65 + i), "text": f"选项{i + 1}"} for i in range(n)]
    return {"type": qtype, "options": options, "answer_ids": answer}


def test_schema_migration_is_idempotent():
    init_db()
    init_db()
    with connect() as conn:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(questions)")}
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        unique = _unique_index_columns(conn)
    assert {"type", "options", "answer_ids"} <= columns
    assert {"question_progress", "simulations", "simulation_items"} <= tables
    sim_item_columns = {r[1] for r in conn.execute("PRAGMA table_info(simulation_items)")}
    assert {"answer", "given_text", "self_graded"} <= sim_item_columns
    assert unique == {("stem_hash", "branch_id", "year_id", "phase_id")}


def test_class_migration_keeps_public_question_and_progress_ids(monkeypatch, tmp_path):
    """旧版（科目→学期→阶段）数据升级：题目和进度 id 保留并迁移到新分类，升级幂等。"""
    from app import db

    monkeypatch.setattr(db, 'DATABASE_PATH', tmp_path / 'before-classes.db')
    path = tmp_path / 'before-classes.db'
    with sqlite3.connect(path) as legacy:
        legacy.executescript(OLD_SCHEMA)
        legacy.execute('INSERT INTO subjects (name) VALUES (?)', ('旧Web科目',))
        legacy.execute('INSERT INTO terms (subject_id, name) VALUES (1, ?)', ('旧学期',))
        legacy.execute('INSERT INTO phases (term_id, name) VALUES (1, ?)', ('期末',))
        qid = legacy.execute(
            'INSERT INTO questions (subject_id, term_id, phase_id, stem, answer, stem_hash)'
            ' VALUES (1, 1, 1, ?, ?, ?)', ('旧题', '旧答案', 'hash-old')
        ).lastrowid
        legacy.execute(
            'INSERT INTO question_progress (question_id, attempts, correct, wrong) VALUES (?, 3, 2, 1)',
            (qid,),
        )
        legacy.commit()
    for _ in range(2):
        init_db()
        with connect() as migrated:
            assert not migrated.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='subjects'"
            ).fetchone()
            year = migrated.execute('SELECT id, name FROM years').fetchone()
            assert year['name'] == '旧学期'
            course = migrated.execute(
                'SELECT id, name FROM courses WHERE year_id=?', (year['id'],)
            ).fetchone()
            assert course['name'] == '旧Web科目'
            branch = migrated.execute(
                'SELECT id FROM branches WHERE course_id=? AND class_id IS NULL', (course['id'],)
            ).fetchone()
            assert tuple(migrated.execute(
                'SELECT branch_id, year_id, phase_id FROM questions WHERE id=?', (qid,)
            ).fetchone()) == (branch['id'], year['id'], 1)
            assert tuple(migrated.execute(
                'SELECT attempts, correct, wrong FROM question_progress WHERE question_id=?', (qid,)
            ).fetchone()) == (3, 2, 1)
            assert migrated.execute('PRAGMA foreign_key_check').fetchall() == []


def test_default_school_scopes_subjects():
    """种子分类挂在默认学校：学年→课程→公共题库分支→阶段；同校同层名唯一，跨校可同名。"""
    init_db()
    with connect() as conn:
        row = conn.execute("SELECT id FROM schools WHERE name = ?", ("默认学校",)).fetchone()
        assert row
        default_id = row[0]
        names = {
            r[0]
            for r in conn.execute(
                "SELECT c.name FROM courses c JOIN years y ON y.id = c.year_id WHERE y.school_id = ?",
                (default_id,),
            )
        }
        assert {"计算机网络", "高等数学", "大学英语", "线性代数", "数据库原理"} <= names
        assert conn.execute(
            "SELECT COUNT(*) FROM years WHERE school_id = ?", (default_id,)
        ).fetchone()[0] >= 2
        assert conn.execute(
            "SELECT COUNT(*) FROM courses c JOIN years y ON y.id = c.year_id"
            " WHERE y.school_id = ? AND NOT EXISTS ("
            " SELECT 1 FROM branches b WHERE b.course_id = c.id AND b.class_id IS NULL)",
            (default_id,),
        ).fetchone()[0] == 0

        other = conn.execute("INSERT INTO schools(name) VALUES ('学校B')").lastrowid
        sample_year = conn.execute(
            "SELECT name FROM years WHERE school_id = ? LIMIT 1", (default_id,)
        ).fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO years(school_id, name) VALUES (?, ?)", (default_id, sample_year)
            )
        other_year = conn.execute(
            "INSERT INTO years(school_id, name) VALUES (?, ?)", (other, sample_year)
        ).lastrowid
        course_id = conn.execute(
            "INSERT INTO courses(year_id, name) VALUES (?, '同校课程')", (other_year,)
        ).lastrowid
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO courses(year_id, name) VALUES (?, '同校课程')", (other_year,)
            )
        conn.execute(
            "INSERT INTO branches(course_id, class_id) VALUES (?, NULL)", (course_id,)
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO branches(course_id, class_id) VALUES (?, NULL)", (course_id,)
            )
        conn.rollback()


def test_question_validation():
    with TestClient(app) as c:
        scope = _scope(c)
        assert _create(c, scope, "校验：单选两个答案", _choice("校验：单选两个答案", ["A", "B"])).status_code == 400
        assert _create(c, scope, "校验：问答带选项", {"answer": "x", "options": [{"id": "A", "text": "a"}]}).status_code == 400
        assert _create(c, scope, "校验：问答空答案", {"answer": "  "}).status_code == 400
        dup = {"type": "multiple", "options": [{"id": "A", "text": "a"}, {"id": "A", "text": "b"}], "answer_ids": ["A"]}
        assert _create(c, scope, "校验：选项 id 重复", dup).status_code == 400
        bad_answer = {"type": "single", "options": [{"id": "A", "text": "a"}], "answer_ids": ["B"]}
        assert _create(c, scope, "校验：答案越界", bad_answer).status_code == 400
        r = _create(c, scope, "校验：判断题自动补选项", {"type": "judgment", "answer_ids": ["A"]})
        assert r.status_code == 201
        body = r.json()
        assert body["options"] == [{"id": "A", "text": "对"}, {"id": "B", "text": "错"}]
        assert body["answer"] == "A. 对"
        assert body["answer_ids"] == ["A"]


def test_multiple_question_serialization_and_search():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        r = _create(
            c,
            (sid, tid, pid),
            "多选：以下哪些属于 HTTP 请求方法",
            {
                "type": "multiple",
                "options": [
                    {"id": "A", "text": "GET 读取资源"},
                    {"id": "B", "text": "POST 提交数据"},
                    {"id": "C", "text": "TCP 建立连接"},
                ],
                "answer_ids": ["A", "B"],
            },
        )
        assert r.status_code == 201
        body = r.json()
        assert body["answer"] == "A. GET 读取资源；B. POST 提交数据"
        found = c.get(
            "/api/questions",
            params={"branch_id": sid, "year_id": tid, "phase_id": pid, "q": "提交数据", "type": "multiple"},
            headers=HEADERS,
        ).json()
        assert found["total"] == 1
        excluded = c.get(
            "/api/questions",
            params={"branch_id": sid, "year_id": tid, "phase_id": pid, "q": "提交数据", "type": "single"},
            headers=HEADERS,
        ).json()
        assert excluded["total"] == 0


def test_quizmaster_format_and_csv_options_import():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        qs = {"branch_id": sid, "year_id": tid, "phase_id": pid}
        payload = {
            "questions": [
                {
                    "content": "QuizMaster 导入：CSS 中用于定位的属性值是？",
                    "type": "single",
                    "options": [{"id": "A", "text": "absolute"}, {"id": "B", "text": "float"}],
                    "answerText": "A",
                },
                {
                    "content": "QuizMaster 导入：哪些是块级元素？",
                    "type": "multiple",
                    "options": [{"id": "A", "text": "div"}, {"id": "B", "text": "span"}, {"id": "C", "text": "p"}],
                    "answerText": "A、C",
                },
            ]
        }
        r = c.post(
            "/api/import",
            params=qs,
            headers=HEADERS,
            files={"file": ("q.json", json.dumps(payload, ensure_ascii=False).encode(), "application/json")},
        )
        assert r.status_code == 200, r.text
        assert r.json()["imported"] == 2
        csv_text = (
            "stem,answer,type,options,answer_ids\n"
            '"CSV 结构化：TCP 属于哪一层？","",single,"[{""id"":""A"",""text"":""传输层""},{""id"":""B"",""text"":""网络层""}]","A"\n'
        )
        r = c.post(
            "/api/import",
            params=qs,
            headers=HEADERS,
            files={"file": ("q.csv", csv_text.encode("utf-8"), "text/csv")},
        )
        assert r.status_code == 200, r.text
        assert r.json()["imported"] == 1
        search = c.get(
            "/api/questions",
            params={**qs, "q": "传输层", "type": "single"},
            headers=HEADERS,
        ).json()
        assert search["total"] == 1
        assert search["items"][0]["stem"].startswith("CSV 结构化")
        assert search["items"][0]["type"] == "single"
        assert search["items"][0]["answer_ids"] == ["A"]


def test_quiz_modes_and_progress():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        scope = (sid, tid, pid)
        ids = []
        for i in range(3):
            r = _create(c, scope, f"抽题模式：题目 {i}", _choice(f"抽题模式：题目 {i}", ["A"]))
            assert r.status_code == 201
            ids.append(r.json()["id"])
        base = {"branch_id": sid, "year_id": tid, "phase_id": pid, "types": "single", "count": 50}
        sequential = c.get("/api/quiz", params={**base, "mode": "sequential"}, headers=HEADERS).json()
        assert sequential["available"] >= 3
        mine = [q["id"] for q in sequential["items"] if q["id"] in ids]
        assert mine == ids
        # 答错第 1 题 → 进入错题本与 wrong 模式
        wrong = c.post("/api/progress", headers=HEADERS, json={"question_id": ids[0], "answer_ids": ["B"]})
        assert wrong.status_code == 200 and wrong.json()["is_correct"] is False
        wrong_list = c.get("/api/wrong-questions", params={**base}, headers=HEADERS).json()
        assert any(item["id"] == ids[0] for item in wrong_list["items"])
        wrong_mode = c.get("/api/quiz", params={**base, "mode": "wrong"}, headers=HEADERS).json()
        assert [q["id"] for q in wrong_mode["items"]] == [ids[0]]
        # 标记已掌握 → 退出错题本
        assert c.post(f"/api/wrong-questions/{ids[0]}/mastered", headers=HEADERS, json={"mastered": True}).status_code == 200
        wrong_list = c.get("/api/wrong-questions", params={**base}, headers=HEADERS).json()
        assert all(item["id"] != ids[0] for item in wrong_list["items"])
        # 再次答错 → 重新进入错题本
        c.post("/api/progress", headers=HEADERS, json={"question_id": ids[0], "answer_ids": ["C"]})
        wrong_list = c.get("/api/wrong-questions", params={**base}, headers=HEADERS).json()
        assert any(item["id"] == ids[0] for item in wrong_list["items"])
        # unseen 模式排除已答过的题
        unseen = c.get("/api/quiz", params={**base, "mode": "unseen"}, headers=HEADERS).json()
        assert all(q["id"] != ids[0] for q in unseen["items"])
        summary = c.get("/api/progress/summary", params=base, headers=HEADERS).json()
        assert summary["overall"]["attempts"] >= 2
        assert 0 <= summary["overall"]["accuracy"] <= 100


def test_qa_self_assessment_requires_flag():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        r = _create(c, (sid, tid, pid), "自评：为什么需要三次握手", {"answer": "确认双方收发能力"})
        qid = r.json()["id"]
        assert c.post("/api/progress", headers=HEADERS, json={"question_id": qid}).status_code == 400
        ok = c.post("/api/progress", headers=HEADERS, json={"question_id": qid, "is_correct": True})
        assert ok.status_code == 200 and ok.json()["is_correct"] is True


def test_simulation_flow_and_snapshot():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        scope = (sid, tid, pid)
        single = _create(c, scope, "模拟：单选的正确选项", _choice("模拟：单选的正确选项", ["A"]))
        multi = _create(
            c,
            scope,
            "模拟：多选的正确选项",
            {
                "type": "multiple",
                "options": [{"id": "A", "text": "a"}, {"id": "B", "text": "b"}, {"id": "C", "text": "c"}],
                "answer_ids": ["A", "C"],
            },
        )
        qa = _create(c, scope, "模拟：问答交卷后自评", {"type": "qa", "answer": "参考答案"})
        fill = _create(c, scope, "模拟：填空交卷后自评", {"type": "fill", "answer": "氢"})
        code = _create(c, scope, "模拟：编程题参与模拟并自评", {"type": "code", "answer": "print(1)"})
        pickable = [single.json(), multi.json(), qa.json(), fill.json(), code.json()]
        ids = [q["id"] for q in pickable]
        answers = {str(ids[0]): ["A"], str(ids[1]): ["C", "A"]}
        r = c.post(
            "/api/simulations",
            headers=HEADERS,
            json={
                "branch_id": sid,
                "year_id": tid,
                "phase_id": pid,
                "question_ids": ids,
                "question_versions": {str(q["id"]): q["revision"] for q in pickable},
                "answers": answers,
                "text_answers": {str(ids[2]): "我的回答", str(ids[3]): "氢", str(ids[4]): "print(1)"},
                "duration_seconds": 300,
            },
        )
        assert r.status_code == 201, r.text
        sim = r.json()
        assert sim["total"] == 5  # 填空/问答/编程题均计入试卷，交卷后自评
        assert sim["correct_count"] == 2
        assert sim["pending_count"] == 3
        assert sim["score"] == 40.0
        assert len(sim["items"]) == 5
        subjective = [item for item in sim["items"] if not item["self_graded"]]
        assert {item["given_text"] for item in subjective} == {"我的回答", "氢", "print(1)"}
        assert {item["answer"] for item in subjective} == {"参考答案", "氢", "print(1)"}
        with connect() as conn:
            recorded = {
                row[0] for row in conn.execute("SELECT question_id FROM question_progress")
            }
        assert ids[0] in recorded and ids[1] in recorded
        assert ids[2] not in recorded and ids[3] not in recorded and ids[4] not in recorded

        graded = c.post(
            f"/api/simulations/{sim['id']}/self-grade",
            headers=HEADERS,
            json={"question_id": ids[2], "is_correct": True},
        )
        assert graded.status_code == 200, graded.text
        assert graded.json()["correct_count"] == 3
        assert graded.json()["pending_count"] == 2
        assert graded.json()["score"] == 60.0
        with connect() as conn:
            row = conn.execute(
                "SELECT attempts, correct, wrong FROM question_progress WHERE question_id=?",
                (ids[2],),
            ).fetchone()
        assert tuple(row) == (1, 1, 0)
        # 改判只调整差量，不重复计次
        regraded = c.post(
            f"/api/simulations/{sim['id']}/self-grade",
            headers=HEADERS,
            json={"question_id": ids[2], "is_correct": False},
        )
        assert regraded.json()["correct_count"] == 2
        assert regraded.json()["score"] == 40.0
        with connect() as conn:
            row = conn.execute(
                "SELECT attempts, correct, wrong FROM question_progress WHERE question_id=?",
                (ids[2],),
            ).fetchone()
        assert tuple(row) == (1, 0, 1)
        # 客观题不能自评；不存在的题目 404
        assert c.post(
            f"/api/simulations/{sim['id']}/self-grade",
            headers=HEADERS,
            json={"question_id": ids[0], "is_correct": True},
        ).status_code == 400
        assert c.post(
            f"/api/simulations/{sim['id']}/self-grade",
            headers=HEADERS,
            json={"question_id": 999999, "is_correct": True},
        ).status_code == 404
        # 历史与详情
        listing = c.get("/api/simulations", params={"branch_id": sid}, headers=HEADERS).json()
        assert any(item["id"] == sim["id"] for item in listing["items"])
        detail = c.get(f"/api/simulations/{sim['id']}", headers=HEADERS).json()
        assert detail["items"][0]["answer_ids"] == ["A"]
        # 删除题目后快照仍在，question_id 置空
        assert c.delete(f"/api/questions/{ids[0]}", headers=HEADERS).status_code == 204
        detail = c.get(f"/api/simulations/{sim['id']}", headers=HEADERS).json()
        assert any(item["stem"].startswith("模拟：单选") for item in detail["items"])
        assert all(item["question_id"] != ids[0] for item in detail["items"])
        assert c.delete(f"/api/simulations/{sim['id']}", headers=HEADERS).status_code == 204
        assert c.get(f"/api/simulations/{sim['id']}", headers=HEADERS).status_code == 404
        # 只有编程题且带版本快照 → 允许交卷（自评）
        only_code = c.post(
            "/api/simulations",
            headers=HEADERS,
            json={
                "branch_id": sid,
                "year_id": tid,
                "phase_id": pid,
                "question_ids": [code.json()["id"]],
                "question_versions": {str(code.json()["id"]): code.json()["revision"]},
                "answers": {},
                "text_answers": {str(code.json()["id"]): "print(1)"},
            },
        )
        assert only_code.status_code == 201
        only_qa = c.post(
            "/api/simulations",
            headers=HEADERS,
            json={"branch_id": sid, "year_id": tid, "phase_id": pid, "question_ids": [qa.json()["id"]], "answers": {}, "question_versions": {str(qa.json()["id"]): qa.json()["revision"]}, "text_answers": {str(qa.json()["id"]): "答"}},
        )
        assert only_qa.status_code == 201
        assert only_qa.json()["total"] == 1 and only_qa.json()["pending_count"] == 1
        missing = c.post(
            "/api/simulations",
            headers=HEADERS,
            json={"branch_id": sid, "year_id": tid, "phase_id": pid, "question_ids": [999999], "answers": {}},
        )
        assert missing.status_code == 404


def test_edit_conflict_and_taxonomy_delete():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        a = _create(c, (sid, tid, pid), "编辑：题目 A", {"answer": "a"})
        b = _create(c, (sid, tid, pid), "编辑：题目 B", {"answer": "b"})
        qid = b.json()["id"]
        clash = c.patch(f"/api/questions/{qid}", headers=HEADERS, json={"stem": "编辑：题目 A", "answer": "b"})
        assert clash.status_code == 409
        ok = c.patch(f"/api/questions/{qid}", headers=HEADERS, json={"stem": "编辑：题目 B 改", "answer": "b2"})
        assert ok.status_code == 200 and ok.json()["stem"] == "编辑：题目 B 改"
        assert c.patch("/api/questions/999999", headers=HEADERS, json={"stem": "x", "answer": "y"}).status_code == 404
        assert c.delete(f"/api/questions/{qid}", headers=HEADERS).status_code == 204
        assert c.delete(f"/api/questions/{qid}", headers=HEADERS).status_code == 404
        # 新建分类 → 有题时禁止删除，force 后连题一起删
        made = _new_chain(c, "删除测试学期", "删除测试科目", "删除测试阶段")
        r = c.post(
            "/api/questions",
            params=made,
            headers=HEADERS,
            json={"stem": "删除测试：唯一题目", "answer": "x"},
        )
        assert r.status_code == 201
        assert c.delete(f"/api/taxonomy/branches/{made['branch_id']}", headers=HEADERS).status_code == 409
        forced = c.delete(
            f"/api/taxonomy/branches/{made['branch_id']}", params={"force": True}, headers=HEADERS
        )
        assert forced.status_code == 200 and forced.json()["deleted_questions"] == 1
        assert c.delete(f"/api/taxonomy/branches/{made['branch_id']}", headers=HEADERS).status_code == 404
        assert c.delete("/api/taxonomy/widgets/1", headers=HEADERS).status_code == 400
        assert a.status_code == 201


def test_stats_and_export_round_trip():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        scope = (sid, tid, pid)
        _create(c, scope, "导出：单选题", _choice("导出：单选题", ["B"]))
        _create(c, scope, "导出：问答题", {"answer": "答案内容"})
        export = c.get("/api/export", params={"branch_id": sid, "year_id": tid, "phase_id": pid}, headers=HEADERS)
        assert export.status_code == 200
        payload = export.json()
        stems = {item["stem"] for item in payload["questions"]}
        assert {"导出：单选题", "导出：问答题"} <= stems
        choice = next(item for item in payload["questions"] if item["stem"] == "导出：单选题")
        assert choice["type"] == "single" and choice["answer_ids"] == ["B"] and choice["options"]
        assert c.get("/api/export", params={"branch_id": sid}, headers=HEADERS).status_code == 400
        # 不带范围参数导出全库，包含其他范围的题目
        whole = c.get("/api/export", headers=HEADERS)
        assert whole.status_code == 200
        whole_questions = whole.json()["questions"]
        assert {"导出：单选题", "导出：问答题"} <= {item["stem"] for item in whole_questions}
        assert len(whole_questions) >= len(payload["questions"])
        # 导出内容可再次导入（去重跳过）
        r = c.post(
            "/api/import",
            params={"branch_id": sid, "year_id": tid, "phase_id": pid},
            headers=HEADERS,
            files={"file": ("e.json", json.dumps(payload, ensure_ascii=False).encode(), "application/json")},
        )
        assert r.status_code == 200
        assert r.json()["imported"] == 0
        assert r.json()["skipped"] == len(payload["questions"])
        stats = c.get("/api/stats", headers=HEADERS).json()
        assert stats["questions"]["total"] >= 2
        assert set(stats["questions"]["by_type"]) == {"qa", "single", "multiple", "judgment", "fill", "code"}
        assert len(stats["activity"]) == 7


def test_restore_old_backup_without_new_columns():
    """v0.5 备份只有 8 列 questions 表，恢复时按 qa/NULL/NULL 补齐。"""
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        _create(c, (sid, tid, pid), "旧备份恢复前：应被覆盖的题目", {"answer": "x"})
        path = Path(tempfile.mkdtemp()) / "old.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE subjects (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
            CREATE TABLE terms (id INTEGER PRIMARY KEY, subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE, name TEXT NOT NULL, UNIQUE(subject_id, name));
            CREATE TABLE phases (id INTEGER PRIMARY KEY, term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE, name TEXT NOT NULL, UNIQUE(term_id, name));
            CREATE TABLE questions (id INTEGER PRIMARY KEY, subject_id INTEGER NOT NULL, term_id INTEGER NOT NULL, phase_id INTEGER NOT NULL, stem TEXT NOT NULL, answer TEXT NOT NULL, stem_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL DEFAULT (datetime('now')));
            INSERT INTO subjects VALUES (1, '旧科目');
            INSERT INTO terms VALUES (1, 1, '旧学期');
            INSERT INTO phases VALUES (1, 1, '旧阶段');
            """
        )
        from app.services.importer import stem_hash

        stem = "旧备份里的题目"
        conn.execute(
            "INSERT INTO questions (subject_id, term_id, phase_id, stem, answer, stem_hash) VALUES (1, 1, 1, ?, ?, ?)",
            (stem, "旧答案", stem_hash(stem)),
        )
        conn.commit()
        conn.close()
        with path.open("rb") as fh:
            r = c.post("/api/restore", headers=HEADERS, files={"file": ("old.db", fh.read(), "application/octet-stream")})
        assert r.status_code == 200, r.text
        assert r.json()["restored"] == 1
        rows = c.get(
            "/api/questions",
            params={"branch_id": 1, "year_id": 1, "phase_id": 1},
            headers=HEADERS,
        ).json()
        assert rows["total"] == 1
        assert rows["items"][0]["type"] == "qa"
        assert rows["items"][0]["options"] == []
        assert rows["items"][0]["answer_ids"] == []
        tax = c.get("/api/taxonomy", headers=HEADERS).json()
        assert [school["name"] for school in tax["schools"]] == ["默认学校"]
        assert [(y["name"], y["school_id"]) for y in tax["years"]] == [("旧学期", tax["schools"][0]["id"])]
        assert [(co["name"], co["year_id"]) for co in tax["courses"]] == [("旧科目", tax["years"][0]["id"])]
        branch = next(b for b in tax["branches"] if b["class_id"] is None)
        assert branch["course_id"] == tax["courses"][0]["id"]
        assert branch["id"] == 1


def test_backup_roundtrip_preserves_multiple_schools():
    """新备份跨校往返：学校→学年→课程→分支映射；恢复只动题库。"""
    with TestClient(app) as c:
        school_a = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'school', 'name': 'T3 备份学校A'}).json()
        school_b = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'school', 'name': 'T3 备份学校B'}).json()
        ids_a = _new_chain(c, 'T3 学年', 'T3 同名科目', 'T3 阶段', school_id=school_a['id'])
        ids_b = _new_chain(c, 'T3 学年', 'T3 同名科目', 'T3 阶段', school_id=school_b['id'])
        q_a = _create(c, tuple(ids_a.values()), 'T3 学校A的题', _choice('', ['A'])).json()
        q_b = _create(c, tuple(ids_b.values()), 'T3 学校B的题', {'answer': '答案'}).json()
        assert c.post('/api/progress', headers=HEADERS, json={'question_id': q_a['id'], 'answer_ids': ['A']}).status_code == 200
        assert c.post('/api/progress', headers=HEADERS, json={'question_id': q_b['id'], 'is_correct': True}).status_code == 200
        sim = c.post('/api/simulations', headers=HEADERS, json={
            **ids_a,
            'question_ids': [q_a['id']],
            'question_versions': {str(q_a['id']): q_a['revision']},
            'answers': {str(q_a['id']): ['A']}, 'duration_seconds': 60,
        })
        assert sim.status_code == 201, sim.text
        sim_id = sim.json()['id']
        snapshot = c.get('/api/backup', headers=HEADERS).content

        assert c.delete(f"/api/taxonomy/schools/{school_a['id']}", params={'force': True}, headers=HEADERS).status_code == 200
        assert c.get('/api/questions', params=ids_a, headers=HEADERS).json()['total'] == 0
        restored = c.post('/api/restore', headers=HEADERS, files={'file': ('schools.db', snapshot, 'application/octet-stream')})
        assert restored.status_code == 200, restored.text

        tax = c.get('/api/taxonomy', headers=HEADERS).json()
        schools = {s['id']: s for s in tax['schools']}
        assert schools[school_a['id']]['name'] == 'T3 备份学校A'
        assert schools[school_b['id']]['name'] == 'T3 备份学校B'
        years = {y['id']: y for y in tax['years']}
        assert years[ids_a['year_id']]['school_id'] == school_a['id']
        assert years[ids_b['year_id']]['school_id'] == school_b['id']
        assert c.get('/api/questions', params=ids_a, headers=HEADERS).json()['total'] == 1
        assert c.get('/api/questions', params=ids_b, headers=HEADERS).json()['total'] == 1
        with connect() as conn:
            # 题目随分类被删过，进度已经级联消失；恢复不会把它找回来
            assert not conn.execute(
                'SELECT 1 FROM question_progress WHERE question_id=?', (q_a['id'],)
            ).fetchone()
            # 没被动过的题目，进度原样保留
            assert conn.execute(
                'SELECT attempts FROM question_progress WHERE question_id=?', (q_b['id'],)
            ).fetchone()[0] == 1
        detail = c.get(f'/api/simulations/{sim_id}', headers=HEADERS)
        assert detail.status_code == 200
        assert detail.json()['items'][0]['question_id'] is None
        assert detail.json()['items'][0]['stem'] == q_a['stem']
        assert detail.json()['score'] == 100.0


def test_restore_rejects_unknown_school_reference():
    """years.school_id 指向不存在的学校 → 400，且现库不被覆盖。"""
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        _create(c, (sid, tid, pid), 'T3 校验失败后保留的题目', {'answer': 'x'})
        snapshot = c.get('/api/backup', headers=HEADERS).content
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bad-school.db'
            path.write_bytes(snapshot)
            with sqlite3.connect(path) as conn:
                conn.execute('PRAGMA journal_mode=DELETE')
                conn.execute('UPDATE years SET school_id=999999 WHERE id=(SELECT MIN(id) FROM years)')
            bad = c.post(
                '/api/restore', headers=HEADERS,
                files={'file': ('bad-school.db', path.read_bytes(), 'application/octet-stream')},
            )
            assert bad.status_code == 400
        found = c.get(
            '/api/questions',
            params={'branch_id': sid, 'year_id': tid, 'phase_id': pid, 'q': 'T3 校验失败后保留的题目'},
            headers=HEADERS,
        ).json()
        assert found['total'] == 1


OLD_SCHEMA = """
CREATE TABLE subjects (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE terms (
  id INTEGER PRIMARY KEY,
  subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  UNIQUE(subject_id, name)
);
CREATE TABLE phases (
  id INTEGER PRIMARY KEY,
  term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  UNIQUE(term_id, name)
);
CREATE TABLE questions (
  id INTEGER PRIMARY KEY,
  subject_id INTEGER NOT NULL,
  term_id INTEGER NOT NULL,
  phase_id INTEGER NOT NULL,
  stem TEXT NOT NULL,
  answer TEXT NOT NULL,
  stem_hash TEXT UNIQUE,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE question_progress (
  question_id      INTEGER PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
  attempts         INTEGER NOT NULL DEFAULT 0,
  correct          INTEGER NOT NULL DEFAULT 0,
  wrong            INTEGER NOT NULL DEFAULT 0,
  last_correct     INTEGER,
  mastered         INTEGER NOT NULL DEFAULT 0,
  last_answered_at TEXT
);
CREATE TABLE simulations (
  id               INTEGER PRIMARY KEY,
  subject_id       INTEGER NOT NULL,
  term_id          INTEGER NOT NULL,
  phase_id         INTEGER NOT NULL,
  total            INTEGER NOT NULL,
  correct_count    INTEGER NOT NULL,
  score            INTEGER NOT NULL,
  duration_seconds INTEGER NOT NULL,
  created_at       TEXT DEFAULT (datetime('now'))
);
CREATE TABLE simulation_items (
  id              INTEGER PRIMARY KEY,
  simulation_id   INTEGER NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
  question_id     INTEGER REFERENCES questions(id) ON DELETE SET NULL,
  stem            TEXT NOT NULL,
  type            TEXT NOT NULL DEFAULT 'qa',
  options         TEXT,
  answer_ids      TEXT,
  answer_ids_given TEXT,
  is_correct      INTEGER NOT NULL
);
"""


def _unique_index_columns(conn) -> set[tuple[str, ...]]:
    result = set()
    for row in conn.execute("PRAGMA index_list(questions)"):
        if not row[2]:
            continue
        name = str(row[1]).replace('"', '""')
        result.add(tuple(info[2] for info in conn.execute(f'PRAGMA index_info("{name}")')))
    return result


def test_init_db_upgrades_old_schema(monkeypatch):
    """v0.5 的库直接启动必须能自动补列并迁移为 学年→课程→分支→阶段 的租户级唯一。"""
    from app import db as db_module

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "old.db"
        conn = sqlite3.connect(path)
        conn.executescript(OLD_SCHEMA)
        conn.execute("INSERT INTO subjects (name) VALUES ('旧科目')")
        conn.execute("INSERT INTO terms (subject_id, name) VALUES (1, '旧学期')")
        conn.execute("INSERT INTO phases (term_id, name) VALUES (1, '旧阶段')")
        conn.execute("INSERT INTO phases (term_id, name) VALUES (1, '旧阶段2')")
        conn.execute(
            "INSERT INTO questions (subject_id, term_id, phase_id, stem, answer, stem_hash)"
            " VALUES (1, 1, 1, '旧题', '旧答案', 'hash-old')"
        )
        conn.execute(
            "INSERT INTO question_progress (question_id, attempts, correct, wrong, last_correct)"
            " VALUES (1, 3, 2, 1, 1)"
        )
        conn.execute(
            "INSERT INTO simulations (id, subject_id, term_id, phase_id, total, correct_count, score, duration_seconds)"
            " VALUES (1, 1, 1, 1, 1, 1, 100, 30)"
        )
        conn.execute(
            "INSERT INTO simulation_items (simulation_id, question_id, stem, type, answer_ids, answer_ids_given, is_correct)"
            " VALUES (1, 1, '旧题', 'qa', NULL, '[]', 1)"
        )
        conn.commit()
        conn.close()

        monkeypatch.setattr(db_module, "DATABASE_PATH", path)
        init_db()
        init_db()

        conn = sqlite3.connect(path)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(questions)")}
        assert {"type", "options", "answer_ids", "revision"} <= columns
        school = conn.execute("SELECT id, name FROM schools").fetchall()
        assert len(school) == 1 and school[0][1] == "默认学校"
        assert not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name IN ('subjects','terms')"
        ).fetchone()
        assert conn.execute("SELECT name, school_id FROM years").fetchall() == [
            ("旧学期", school[0][0])
        ]
        assert conn.execute("SELECT name FROM courses").fetchall() == [("旧科目",)]
        branches = conn.execute("SELECT id, class_id FROM branches").fetchall()
        assert len(branches) == 1 and branches[0][1] is None
        assert conn.execute("SELECT COUNT(*) FROM phases").fetchone()[0] == 2
        unique = _unique_index_columns(conn)
        assert ("stem_hash",) not in unique
        assert ("stem_hash", "branch_id", "year_id", "phase_id") in unique
        assert conn.execute("SELECT type FROM questions").fetchone() == ("qa",)
        row = conn.execute(
            "SELECT id, branch_id, year_id, phase_id, stem, answer, type, stem_hash, revision FROM questions"
        ).fetchone()
        assert row[:8] == (1, branches[0][0], 1, 1, "旧题", "旧答案", "qa", "hash-old")
        assert row[8]
        assert conn.execute("SELECT attempts, correct, wrong FROM question_progress WHERE question_id=1").fetchone() == (3, 2, 1)
        assert conn.execute("SELECT id, total, branch_id, year_id FROM simulations").fetchone() == (1, 1, branches[0][0], 1)
        assert conn.execute("SELECT question_id FROM simulation_items").fetchone() == (1,)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_question_type'"
        ).fetchone() == ("idx_question_type",)
        # 迁移后允许同分支跨阶段同题干
        conn.execute(
            "INSERT INTO questions (branch_id, year_id, phase_id, stem, answer, stem_hash)"
            " VALUES (1, 1, 2, '旧题', '旧答案', 'hash-old')"
        )
        conn.commit()
        conn.close()


def test_taxonomy_individual_levels():
    with TestClient(app) as c:
        tax = c.get('/api/taxonomy', headers=HEADERS).json()
        school = next(s for s in tax['schools'] if s['name'] == '默认学校')
        y = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'year', 'name': '逐级创建学年', 'parent_id': school['id']})
        assert y.status_code == 201, y.text
        yid = y.json()['id']
        co = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'course', 'name': '逐级创建课程', 'parent_id': yid})
        assert co.status_code == 201, co.text
        cid = co.json()['id']
        tax = c.get('/api/taxonomy', headers=HEADERS).json()
        branch = next(b for b in tax['branches'] if b['course_id'] == cid and b['class_id'] is None)
        assert branch['id']
        br = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'branch', 'name': '', 'parent_id': cid})
        assert br.status_code == 201 and br.json()['id'] == branch['id']
        ph = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': '逐级创建阶段', 'parent_id': branch['id']})
        assert ph.status_code == 201, ph.text
        pid = ph.json()['id']
        assert c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': '无上级', 'parent_id': 999999}).status_code == 404
        assert c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'branch', 'name': '', 'parent_id': 999999}).status_code == 404
        assert c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'year', 'name': '  ', 'parent_id': school['id']}).status_code == 400
        assert _create(c, (branch['id'], yid, pid), '逐级范围题目', {'answer': '答案'}).status_code == 201


def test_taxonomy_school_levels_and_counts():
    """学校顶层、同校层级名唯一、跨校同名分类与题干共存，并带各层题目计数。"""
    with TestClient(app) as c:
        aid = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'school', 'name': 'T2 学校A'}).json()['id']
        bid = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'school', 'name': 'T2 学校B'}).json()['id']
        ya = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'year', 'name': 'T2 学年', 'parent_id': aid}).json()
        yb = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'year', 'name': 'T2 学年', 'parent_id': bid}).json()
        assert ya['id'] != yb['id']
        again = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'year', 'name': 'T2 学年', 'parent_id': aid}).json()
        assert again['id'] == ya['id']
        ca = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'course', 'name': 'T2 计算机网络', 'parent_id': ya['id']}).json()
        cb = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'course', 'name': 'T2 计算机网络', 'parent_id': yb['id']}).json()
        assert ca['id'] != cb['id']
        tax = c.get('/api/taxonomy', headers=HEADERS).json()
        ba = next(b for b in tax['branches'] if b['course_id'] == ca['id'] and b['class_id'] is None)
        bb = next(b for b in tax['branches'] if b['course_id'] == cb['id'] and b['class_id'] is None)
        pa = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': 'T2 阶段', 'parent_id': ba['id']}).json()
        pb = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': 'T2 阶段', 'parent_id': bb['id']}).json()
        assert _create(c, (ba['id'], ya['id'], pa['id']), 'T2 跨校同题干', {'answer': '答案'}).status_code == 201
        assert _create(c, (bb['id'], yb['id'], pb['id']), 'T2 跨校同题干', {'answer': '答案'}).status_code == 201

        tax = c.get('/api/taxonomy', headers=HEADERS).json()
        assert set(tax) == {'schools', 'classes', 'years', 'courses', 'branches', 'phases'}
        schools = {s['id']: s for s in tax['schools']}
        assert schools[aid]['question_count'] == 1
        assert schools[bid]['question_count'] == 1
        years = {y['id']: y for y in tax['years']}
        assert years[ya['id']]['school_id'] == aid and years[ya['id']]['question_count'] == 1
        assert years[yb['id']]['school_id'] == bid and years[yb['id']]['question_count'] == 1
        courses = {co['id']: co for co in tax['courses']}
        assert courses[ca['id']]['year_id'] == ya['id'] and courses[ca['id']]['question_count'] == 1
        phases = {p['id']: p for p in tax['phases']}
        assert phases[pa['id']]['branch_id'] == ba['id']
        assert next(b for b in tax['branches'] if b['id'] == ba['id'])['question_count'] == 1
        # 班级分支：同一课程下同一班级只建一次
        cls = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'class', 'name': 'T2 计算机1班', 'parent_id': aid}).json()
        br1 = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'branch', 'name': '', 'parent_id': ca['id'], 'class_id': cls['id']}).json()
        br2 = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'branch', 'name': '', 'parent_id': ca['id'], 'class_id': cls['id']}).json()
        assert br1['id'] == br2['id']
        assert br1['name'] == 'T2 计算机1班'
        assert c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'branch', 'name': '', 'parent_id': ca['id'], 'class_id': 999999}).status_code == 404


def test_delete_school_cascades():
    """删除学校：题目/进度/分类级联删除，模拟快照保留原题文本。"""
    with TestClient(app) as c:
        school = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'school', 'name': 'T2 删除学校'}).json()
        year = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'year', 'name': 'T2 删除学年', 'parent_id': school['id']}).json()
        course = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'course', 'name': 'T2 删除科目', 'parent_id': year['id']}).json()
        tax = c.get('/api/taxonomy', headers=HEADERS).json()
        branch = next(b for b in tax['branches'] if b['course_id'] == course['id'] and b['class_id'] is None)
        phase = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': 'T2 删除阶段', 'parent_id': branch['id']}).json()
        scope = (branch['id'], year['id'], phase['id'])
        q = _create(c, scope, 'T2 删除学校里的单选', _choice('T2 删除学校里的单选', ['A'])).json()
        assert c.post('/api/progress', headers=HEADERS, json={'question_id': q['id'], 'answer_ids': ['A']}).status_code == 200
        sim = c.post('/api/simulations', headers=HEADERS, json={
            'branch_id': scope[0], 'year_id': scope[1], 'phase_id': scope[2],
            'question_ids': [q['id']],
            'answers': {str(q['id']): ['A']},
            'question_versions': {str(q['id']): q['revision']},
        }).json()

        path = f"/api/taxonomy/schools/{school['id']}"
        assert c.delete(path, headers=HEADERS).status_code == 409
        result = c.delete(path, params={'force': True}, headers=HEADERS)
        assert result.status_code == 200 and result.json()['deleted_questions'] == 1
        assert c.delete(path, headers=HEADERS).status_code == 404

        tax = c.get('/api/taxonomy', headers=HEADERS).json()
        assert all(item['name'] != 'T2 删除学校' for item in tax['schools'])
        assert all(item['id'] != branch['id'] for item in tax['branches'])
        assert all(item['id'] != year['id'] for item in tax['years'])
        assert all(item['id'] != course['id'] for item in tax['courses'])
        assert all(item['id'] != phase['id'] for item in tax['phases'])

        detail = c.get(f"/api/simulations/{sim['id']}", headers=HEADERS)
        assert detail.status_code == 200
        assert any(item['stem'].startswith('T2 删除学校里的单选') for item in detail.json()['items'])
        assert all(item['question_id'] is None for item in detail.json()['items'])

        with connect() as conn:
            assert conn.execute(
                'SELECT COUNT(*) FROM question_progress WHERE question_id=?', (q['id'],)
            ).fetchone()[0] == 0
            assert conn.execute(
                'SELECT COUNT(*) FROM questions WHERE branch_id=?', (branch['id'],)
            ).fetchone()[0] == 0


def test_simulation_scope_and_idempotent_submission():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        q = _create(c, (sid, tid, pid), '重试交卷不能重复计次', _choice('', ['A'])).json()
        body = {'branch_id': sid, 'year_id': tid, 'phase_id': pid, 'question_ids': [q['id']], 'answers': {}, 'submission_id': 'test-retry-once', 'question_versions': {str(q['id']): q['revision']}}
        invalid = c.post('/api/simulations', headers=HEADERS, json={**body, 'phase_id': 999999})
        assert invalid.status_code == 400
        first = c.post('/api/simulations', headers=HEADERS, json=body)
        again = c.post('/api/simulations', headers=HEADERS, json=body)
        assert first.status_code == 201 and again.status_code == 201
        assert first.json()['id'] == again.json()['id']
        with connect() as conn:
            assert conn.execute('SELECT attempts FROM question_progress WHERE question_id=?', (q['id'],)).fetchone()[0] == 1


def test_backup_restores_progress_simulations_and_validates_choices():
    """恢复只替换题库：进度与成绩不动，被删的题目回来后进度不会跟着回来。"""
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        q = _create(c, (sid, tid, pid), '完整备份的单选', _choice('', ['A'])).json()
        c.post('/api/progress', headers=HEADERS, json={'question_id': q['id'], 'answer_ids': ['B']})
        sim = c.post('/api/simulations', headers=HEADERS, json={'branch_id': sid, 'year_id': tid, 'phase_id': pid, 'question_ids': [q['id']], 'answers': {str(q['id']): ['A']}, 'question_versions': {str(q['id']): q['revision']}}).json()
        before = c.get('/api/stats', headers=HEADERS).json()
        snapshot = c.get('/api/backup', headers=HEADERS).content
        # 备份后改动题库：改答案、新增一题
        c.patch(f"/api/questions/{q['id']}", headers=HEADERS, json={'stem': q['stem'], **_choice('', ['B'])})
        extra = _create(c, (sid, tid, pid), '备份里没有的题', {'answer': 'x'}).json()
        restored = c.post('/api/restore', headers=HEADERS, files={'file': ('full.db', snapshot, 'application/octet-stream')})
        assert restored.status_code == 200, restored.text
        # 备份里没有的那道题被删掉；restored 是备份里的题目总数，随用例库规模变化
        assert restored.json()['removed'] == 1
        assert restored.json()['restored'] >= 1
        # 题目回到备份时的样子，备份里没有的题被删掉
        rows = c.get('/api/questions', params={'branch_id': sid, 'year_id': tid, 'phase_id': pid}, headers=HEADERS).json()
        ids = [item['id'] for item in rows['items']]
        assert q['id'] in ids and extra['id'] not in ids
        assert next(item for item in rows['items'] if item['id'] == q['id'])['answer_ids'] == ['A']
        # 进度、成绩、统计一律不受影响
        assert c.get('/api/stats', headers=HEADERS).json() == before
        assert c.get(f"/api/simulations/{sim['id']}", headers=HEADERS).json() == sim
        with connect() as conn:
            assert not conn.execute('SELECT 1 FROM question_progress WHERE question_id=?', (extra['id'],)).fetchone()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'broken.db'
            path.write_bytes(snapshot)
            with sqlite3.connect(path) as conn:
                conn.execute('PRAGMA journal_mode=DELETE')
                conn.execute('UPDATE questions SET options=? WHERE id=?', ('{}', q['id']))
            bad = c.post('/api/restore', headers=HEADERS, files={'file': ('broken.db', path.read_bytes(), 'application/octet-stream')})
            assert bad.status_code == 400
        assert c.get('/api/stats', headers=HEADERS).json() == before


def test_activity_counts_attempts_instead_of_unique_questions():
    with TestClient(app) as c:
        scope = _scope(c)
        q = _create(c, scope, '每日统计重复刷题', {'answer': '答案'}).json()
        before = c.get('/api/stats', headers=HEADERS).json()['activity'][-1]['practice']
        for _ in range(3):
            assert c.post('/api/progress', headers=HEADERS, json={'question_id': q['id'], 'is_correct': True}).status_code == 200
        assert c.get('/api/stats', headers=HEADERS).json()['activity'][-1]['practice'] == before + 3


def test_invalid_import_is_atomic():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        params = {'branch_id': sid, 'year_id': tid, 'phase_id': pid}
        for filename, raw in [('mixed.json', json.dumps([{'stem': '批量导入应回滚', 'answer': 'x'}, {'stem': None, 'answer': 'x'}])), ('mixed.csv', 'stem,answer\n批量导入应回滚,x\n,有答案但没题干\n')]:
            result = c.post('/api/import', params=params, headers=HEADERS, files={'file': (filename, raw.encode(), 'application/octet-stream')})
            assert result.status_code == 400, result.text
        found = c.get('/api/questions', params={**params, 'q': '批量导入应回滚'}, headers=HEADERS).json()
        assert found['total'] == 0


def test_mastered_filter_can_restore_wrong_question():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        qid = _create(c, (sid, tid, pid), '掌握筛选可逆回归', {'answer': '答案'}).json()['id']
        c.post('/api/progress', headers=HEADERS, json={'question_id': qid, 'is_correct': False})
        c.post(f'/api/wrong-questions/{qid}/mastered', headers=HEADERS, json={'mastered': True})
        params = dict(branch_id=sid, year_id=tid, phase_id=pid, mastered=True)
        assert qid in [q['id'] for q in c.get('/api/wrong-questions', params=params, headers=HEADERS).json()['items']]
        c.post(f'/api/wrong-questions/{qid}/mastered', headers=HEADERS, json={'mastered': False})
        assert qid not in [q['id'] for q in c.get('/api/wrong-questions', params=params, headers=HEADERS).json()['items']]


def test_clear_questions_requires_confirmation_and_is_scoped():
    with TestClient(app) as c:
        ids = _new_chain(c, '学期', '清空回归', '阶段')
        qid = _create(c, tuple(ids.values()), '仅清空这一范围', {'answer': 'x'}).json()['id']
        other = _create(c, _scope(c), '清空不波及其他范围', {'answer': 'y'}).json()['id']
        c.post('/api/progress', headers=HEADERS, json={'question_id': qid, 'is_correct': False})
        assert c.delete('/api/questions', params=ids, headers=HEADERS).status_code == 409
        r = c.delete('/api/questions', params={**ids, 'force': True}, headers=HEADERS)
        assert r.status_code == 200 and r.json()['deleted_questions'] == 1
        with connect() as conn:
            assert conn.execute('SELECT 1 FROM questions WHERE id=?', (other,)).fetchone()
            assert not conn.execute('SELECT 1 FROM question_progress WHERE question_id=?', (qid,)).fetchone()


def test_original_quizmaster_fixture_roundtrip():
    from app.services.importer import parse_json
    rows = parse_json((Path(__file__).parent / 'fixtures/quizmaster.json').read_bytes())
    assert len(rows) == 5
    assert [r['type'] for r in rows] == ['single', 'single', 'multiple', 'judgment', 'judgment']
    assert json.loads(rows[2]['answer_ids']) == ['A', 'B', 'C']


def test_parse_json_strips_code_fence():
    from app.services.importer import parse_json, strip_json_fence
    fenced_object = '```json\n{"questions":[{"stem":"围栏对象形态","answer":"答案"}]}\n```'
    assert parse_json(fenced_object)[0]['stem'] == '围栏对象形态'
    fenced_array = '```\n[{"content":"围栏数组形态","answer":"答案"}]\n```'
    assert parse_json(fenced_array)[0]['stem'] == '围栏数组形态'
    plain = ' {"questions":[{"stem":"无围栏不变","answer":"答案"}]} '
    assert strip_json_fence(plain) == plain.strip()
    assert strip_json_fence('```json\n{"questions":[]}') == '```json\n{"questions":[]}'


def test_fenced_json_upload_imports_questions():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        params = {'branch_id': sid, 'year_id': tid, 'phase_id': pid}
        payload = {
            'questions': [
                {
                    'stem': '围栏上传：哪一层负责可靠传输？',
                    'type': 'single',
                    'options': [{'id': 'A', 'text': '传输层'}, {'id': 'B', 'text': '网络层'}],
                    'answer_ids': ['A'],
                },
                {
                    'stem': '围栏上传：TCP 面向连接。',
                    'type': 'judgment',
                    'options': [{'id': 'A', 'text': '对'}, {'id': 'B', 'text': '错'}],
                    'answer_ids': ['A'],
                },
            ]
        }
        fenced = '```json\n' + json.dumps(payload, ensure_ascii=False) + '\n```'
        r = c.post(
            '/api/import',
            params=params,
            headers=HEADERS,
            files={'file': ('ai-export.json', fenced.encode(), 'application/json')},
        )
        assert r.status_code == 200, r.text
        assert r.json()['imported'] == 2
        single = c.get('/api/questions', params={**params, 'q': '围栏上传：哪一层', 'type': 'single'}, headers=HEADERS).json()
        judgment = c.get('/api/questions', params={**params, 'q': '围栏上传：TCP', 'type': 'judgment'}, headers=HEADERS).json()
        assert single['total'] == 1 and single['items'][0]['answer_ids'] == ['A']
        assert judgment['total'] == 1 and judgment['items'][0]['answer_ids'] == ['A']


# 答案文本归一与前端 parseAnswerIds 的对照约定：
# - 判断题别名：对/正确/√/✓/T/TRUE/是 → 对；错/错误/×/✗/F/FALSE/否 → 错。
# - 文本匹配：完全相等 → 答案包含选项文本 → 选项文本包含答案；多命中报错。
# - 多选拆分：、，,;；空白 分隔，或连续字母（AC）展开。


@pytest.mark.parametrize(
    ('answer', 'expected'),
    [
        ('正确', ['A']), ('对', ['A']), ('√', ['A']), ('✓', ['A']),
        ('T', ['A']), ('TRUE', ['A']), ('是', ['A']), ('正确。', ['A']),
        ('错误', ['B']), ('错', ['B']), ('×', ['B']), ('✗', ['B']),
        ('F', ['B']), ('FALSE', ['B']), ('否', ['B']),
        ('A', ['A']), ('B', ['B']),
    ],
)
def test_answer_text_maps_to_judgment_ids(answer, expected):
    from app.services.importer import coerce_row
    row = coerce_row({'stem': f'判断答案写法：{answer}', 'type': 'judgment', 'answer': answer})
    assert json.loads(row['answer_ids']) == expected


def test_answer_text_maps_to_custom_judgment_options():
    from app.services.importer import coerce_row
    row = coerce_row({
        'stem': '自定义判断选项',
        'type': 'judgment',
        'options': [{'id': 'X', 'text': '是'}, {'id': 'Y', 'text': '否'}],
        'answer': '正确',
    })
    assert json.loads(row['answer_ids']) == ['X']


@pytest.mark.parametrize(
    ('answer', 'expected'),
    [
        ('传输层', ['A']),
        ('A', ['A']),
        ('A. 传输层', ['A']),
        ('（A）传输层', ['A']),
        ('(A) 传输层', ['A']),
        ('选A', ['A']),
        ('B', ['B']),
        ('网络层', ['B']),
    ],
)
def test_answer_text_maps_single_ids(answer, expected):
    from app.services.importer import coerce_row
    row = coerce_row({
        'stem': f'单选答案写法：{answer}',
        'type': 'single',
        'options': [{'id': 'A', 'text': '传输层'}, {'id': 'B', 'text': '网络层'}, {'id': 'C', 'text': '应用层'}],
        'answer': answer,
    })
    assert json.loads(row['answer_ids']) == expected


@pytest.mark.parametrize(
    ('answer', 'expected'),
    [
        ('A、C', ['A', 'C']),
        ('AC', ['A', 'C']),
        ('A. 甲；C. 丙', ['A', 'C']),
        ('甲、丙', ['A', 'C']),
    ],
)
def test_answer_text_maps_multiple_ids(answer, expected):
    from app.services.importer import coerce_row
    row = coerce_row({
        'stem': f'多选答案写法：{answer}',
        'type': 'multiple',
        'options': [{'id': 'A', 'text': '甲'}, {'id': 'B', 'text': '乙'}, {'id': 'C', 'text': '丙'}],
        'answer': answer,
    })
    assert json.loads(row['answer_ids']) == expected


def test_ambiguous_answer_text_is_rejected():
    from app.services.importer import coerce_row
    from app.services.questions import QuestionError
    with pytest.raises(QuestionError, match='同时匹配多个选项'):
        coerce_row({
            'stem': '歧义答案',
            'type': 'single',
            'options': [{'id': 'A', 'text': '以上'}, {'id': 'B', 'text': '都对'}, {'id': 'C', 'text': '其他'}],
            'answer': '以上都对',
        })


def test_unmatched_answer_text_is_rejected():
    from app.services.importer import coerce_row
    from app.services.questions import QuestionError
    with pytest.raises(QuestionError, match='无法将答案'):
        coerce_row({
            'stem': '无法映射的答案',
            'type': 'single',
            'options': [{'id': 'A', 'text': '传输层'}, {'id': 'B', 'text': '网络层'}],
            'answer': '不存在的答案',
        })


def test_explicit_answer_ids_stay_strict():
    from app.services.importer import coerce_row
    from app.services.questions import QuestionError
    with pytest.raises(QuestionError, match='不在选项中'):
        coerce_row({
            'stem': '显式答案严格校验',
            'type': 'single',
            'options': [{'id': 'A', 'text': '甲'}, {'id': 'B', 'text': '乙'}],
            'answer_ids': ['C'],
        })


def test_answer_text_import_end_to_end():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        params = {'branch_id': sid, 'year_id': tid, 'phase_id': pid}
        payload = {
            'questions': [
                {
                    'stem': '答案归一导入：TCP 在哪一层？',
                    'type': 'single',
                    'options': [{'id': 'A', 'text': '传输层'}, {'id': 'B', 'text': '网络层'}],
                    'answer': 'A. 传输层',
                },
                {'stem': '答案归一导入：UDP 面向连接。', 'type': 'judgment', 'answer': '错误'},
                {
                    'stem': '答案归一导入：哪些属于传输层协议？',
                    'type': 'multiple',
                    'options': [{'id': 'A', 'text': 'TCP'}, {'id': 'B', 'text': 'UDP'}, {'id': 'C', 'text': 'IP'}],
                    'answer': 'A、B',
                },
            ]
        }
        r = c.post(
            '/api/import',
            params=params,
            headers=HEADERS,
            files={'file': ('answers.json', json.dumps(payload, ensure_ascii=False).encode(), 'application/json')},
        )
        assert r.status_code == 200, r.text
        assert r.json()['imported'] == 3
        csv_text = (
            'stem,answer,type,options\n'
            '"答案归一 CSV：HTTP 默认端口？","80","single",'
            '"[{""id"":""A"",""text"":""80""},{""id"":""B"",""text"":""443""}]"\n'
        )
        r = c.post('/api/import', params=params, headers=HEADERS, files={'file': ('answers.csv', csv_text.encode(), 'text/csv')})
        assert r.status_code == 200, r.text
        assert r.json()['imported'] == 1
        single = c.get('/api/questions', params={**params, 'q': '答案归一导入：TCP', 'type': 'single'}, headers=HEADERS).json()['items'][0]
        judgment = c.get('/api/questions', params={**params, 'q': '答案归一导入：UDP', 'type': 'judgment'}, headers=HEADERS).json()['items'][0]
        multiple = c.get('/api/questions', params={**params, 'q': '答案归一导入：哪些', 'type': 'multiple'}, headers=HEADERS).json()['items'][0]
        csv_q = c.get('/api/questions', params={**params, 'q': '答案归一 CSV'}, headers=HEADERS).json()['items'][0]
        assert single['answer_ids'] == ['A'] and single['answer'] == 'A. 传输层'
        assert judgment['answer_ids'] == ['B'] and judgment['answer'] == 'B. 错'
        assert multiple['answer_ids'] == ['A', 'B']
        assert csv_q['answer_ids'] == ['A']


def test_import_dedupes_per_scope_not_globally():
    from app.services.importer import stem_hash
    with TestClient(app) as c:
        ids = _new_chain(c, '学期', '范围去重科目', '阶段A')
        second = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': '阶段B', 'parent_id': ids['branch_id']}).json()
        raw = json.dumps({'questions': [{'stem': '范围去重：同一道题', 'answer': '答案'}]}, ensure_ascii=False).encode()

        def upload(phase_id):
            return c.post(
                '/api/import',
                params={'branch_id': ids['branch_id'], 'year_id': ids['year_id'], 'phase_id': phase_id},
                headers=HEADERS,
                files={'file': ('same.json', raw, 'application/json')},
            )

        first = upload(ids['phase_id']).json()
        assert first['imported'] == 1 and first['skipped'] == 0 and first['skipped_items'] == []
        assert upload(second['id']).json()['imported'] == 1
        assert upload(ids['phase_id']).json()['imported'] == 0
        assert upload(ids['phase_id']).json()['skipped'] == 1
        with connect() as conn:
            count = conn.execute('SELECT COUNT(*) FROM questions WHERE stem_hash=?', (stem_hash('范围去重：同一道题'),)).fetchone()[0]
        assert count == 2


def test_import_returns_skipped_items_with_positions():
    with TestClient(app) as c:
        ids = _new_chain(c, '学期', '跳过明细科目', '阶段')
        rows = [
            {'stem': '跳过明细：第一条', 'answer': '答案1'},
            {'stem': '跳过明细：第二条', 'answer': '答案2'},
            {'stem': '跳过明细：第三条', 'answer': '答案3'},
        ]
        raw = json.dumps({'questions': rows}, ensure_ascii=False).encode()
        first = c.post('/api/import', params=ids, headers=HEADERS, files={'file': ('a.json', raw, 'application/json')})
        assert first.status_code == 200
        assert {'imported', 'skipped', 'total', 'skipped_items', 'mode', 'created'} <= set(first.json())
        assert first.json()['skipped_items'] == []
        second = c.post('/api/import', params=ids, headers=HEADERS, files={'file': ('a.json', raw, 'application/json')})
        body = second.json()
        assert body['imported'] == 0 and body['skipped'] == 3 and body['total'] == 3
        assert [item['index'] for item in body['skipped_items']] == [1, 2, 3]
        assert [item['stem'] for item in body['skipped_items']] == ['跳过明细：第一条', '跳过明细：第二条', '跳过明细：第三条']
        assert {item['reason'] for item in body['skipped_items']} == {'同一范围内已存在相同题干'}


def test_skipped_items_exclude_other_scopes_and_cap_at_50():
    with TestClient(app) as c:
        ids = _new_chain(c, '学期', '跳过明细上限', '阶段A')
        second_phase = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': '阶段B', 'parent_id': ids['branch_id']}).json()
        rows = [{'stem': f'跳过明细上限：第 {i} 题', 'answer': '答案'} for i in range(51)]
        raw = json.dumps({'questions': rows}, ensure_ascii=False).encode()
        scope_a = {'branch_id': ids['branch_id'], 'year_id': ids['year_id'], 'phase_id': ids['phase_id']}
        scope_b = {**scope_a, 'phase_id': second_phase['id']}
        assert c.post('/api/import', params=scope_a, headers=HEADERS, files={'file': ('big.json', raw, 'application/json')}).json()['imported'] == 51
        other = c.post('/api/import', params=scope_b, headers=HEADERS, files={'file': ('big.json', raw, 'application/json')}).json()
        assert other['imported'] == 51 and other['skipped'] == 0 and other['skipped_items'] == []
        again = c.post('/api/import', params=scope_a, headers=HEADERS, files={'file': ('big.json', raw, 'application/json')}).json()
        assert again['skipped'] == 51 and len(again['skipped_items']) == 50
        assert again['skipped_items'][0]['index'] == 1 and again['skipped_items'][-1]['index'] == 50


def test_skipped_stem_truncated_to_80_chars():
    with TestClient(app) as c:
        ids = _new_chain(c, '学期', '跳过明细截断', '阶段')
        stem = '长题干' + '甲' * 100
        raw = json.dumps({'questions': [{'stem': stem, 'answer': '答案'}]}, ensure_ascii=False).encode()
        assert c.post('/api/import', params=ids, headers=HEADERS, files={'file': ('long.json', raw, 'application/json')}).json()['imported'] == 1
        again = c.post('/api/import', params=ids, headers=HEADERS, files={'file': ('long.json', raw, 'application/json')}).json()
        assert again['skipped_items'][0]['stem'] == stem[:80]


def test_edit_stem_uniqueness_is_scoped():
    with TestClient(app) as c:
        ids = _new_chain(c, '学期', '编辑去重科目', '阶段A')
        second = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': '阶段B', 'parent_id': ids['branch_id']}).json()
        first = _create(c, (ids['branch_id'], ids['year_id'], ids['phase_id']), '编辑去重：原始题', {'answer': '答案'})
        assert first.status_code == 201
        other = _create(c, (ids['branch_id'], ids['year_id'], second['id']), '编辑去重：另一范围题', {'answer': '答案'})
        assert other.status_code == 201
        r = c.patch(f"/api/questions/{other.json()['id']}", headers=HEADERS, json={'stem': '编辑去重：原始题', 'answer': '答案'})
        assert r.status_code == 200, r.text
        third = _create(c, (ids['branch_id'], ids['year_id'], second['id']), '编辑去重：再一题', {'answer': '答案'})
        assert third.status_code == 201
        r = c.patch(f"/api/questions/{third.json()['id']}", headers=HEADERS, json={'stem': '编辑去重：原始题', 'answer': '答案'})
        assert r.status_code == 409, r.text


def test_backup_roundtrip_with_cross_scope_duplicates():
    from app.services.importer import stem_hash
    with TestClient(app) as c:
        ids = _new_chain(c, '学期', '备份范围去重', '阶段A')
        second = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': '阶段B', 'parent_id': ids['branch_id']}).json()
        raw = json.dumps({'questions': [{'stem': '备份跨范围同题', 'answer': '答案'}]}, ensure_ascii=False).encode()
        for phase_id in (ids['phase_id'], second['id']):
            r = c.post(
                '/api/import',
                params={'branch_id': ids['branch_id'], 'year_id': ids['year_id'], 'phase_id': phase_id},
                headers=HEADERS,
                files={'file': ('dup.json', raw, 'application/json')},
            )
            assert r.json()['imported'] == 1, r.text
        snapshot = c.get('/api/backup', headers=HEADERS)
        assert snapshot.status_code == 200
        restored = c.post('/api/restore', headers=HEADERS, files={'file': ('full.db', snapshot.content, 'application/octet-stream')})
        assert restored.status_code == 200, restored.text
        with connect() as conn:
            count = conn.execute('SELECT COUNT(*) FROM questions WHERE stem_hash=?', (stem_hash('备份跨范围同题'),)).fetchone()[0]
        assert count == 2


def test_simulation_rejects_changed_or_replaced_questions():
    with TestClient(app) as c:
        ids = _new_chain(c, '测试', '题目版本', '测试')
        q = _create(c, tuple(ids.values()), '开考时的原始问题', _choice('', ['A'])).json()
        body = {**ids, 'question_ids': [q['id']], 'question_versions': {str(q['id']): q['revision']}, 'answers': {str(q['id']): ['A']}}
        with connect() as conn:
            before = conn.execute('SELECT COUNT(*) FROM simulations').fetchone()[0]
        c.patch(f"/api/questions/{q['id']}", headers=HEADERS, json={'stem': q['stem'], **_choice('', ['B'])})
        assert c.post('/api/simulations', headers=HEADERS, json=body).status_code == 409
        c.delete(f"/api/questions/{q['id']}", headers=HEADERS)
        replacement = _create(c, tuple(ids.values()), '重新创建的不相关问题', _choice('', ['A'])).json()
        assert replacement['id'] == q['id']
        assert c.post('/api/simulations', headers=HEADERS, json=body).status_code == 409
        with connect() as conn:
            assert conn.execute('SELECT COUNT(*) FROM simulations').fetchone()[0] == before
            assert not conn.execute('SELECT 1 FROM question_progress WHERE question_id=?', (replacement['id'],)).fetchone()


def _copy(c: TestClient, target, question_ids: list[int]):
    return c.post('/api/questions/copy', headers=HEADERS, json={'question_ids': question_ids, **target})


def test_copy_questions_to_empty_scope():
    with TestClient(app) as c:
        ids = _new_chain(c, '学期', '复制科目', '期中')
        final = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': '期末', 'parent_id': ids['branch_id']}).json()
        source = (ids['branch_id'], ids['year_id'], ids['phase_id'])
        target = {'branch_id': ids['branch_id'], 'year_id': ids['year_id'], 'phase_id': final['id']}
        qa = _create(c, source, '复制：问答题', {'answer': '答案A'})
        choice = _create(c, source, '复制：单选题', _choice('', ['C']))
        assert qa.status_code == 201 and choice.status_code == 201
        assert c.post('/api/progress', headers=HEADERS, json={'question_id': qa.json()['id'], 'answer_ids': [], 'is_correct': True}).status_code == 200
        r = _copy(c, target, [qa.json()['id'], choice.json()['id']])
        assert r.status_code == 200, r.text
        body = r.json()
        assert body['copied'] == 2 and body['skipped'] == 0 and body['skipped_items'] == []
        found = c.get('/api/questions', params=target, headers=HEADERS).json()
        assert found['total'] == 2
        copied_qa = next(item for item in found['items'] if item['stem'] == '复制：问答题')
        copied_choice = next(item for item in found['items'] if item['stem'] == '复制：单选题')
        assert copied_qa['id'] != qa.json()['id']
        assert copied_qa['revision'] != qa.json()['revision']
        assert copied_qa['answer'] == '答案A'
        assert copied_choice['options'] == choice.json()['options']
        assert copied_choice['answer_ids'] == ['C']
        with connect() as conn:
            assert not conn.execute('SELECT 1 FROM question_progress WHERE question_id=?', (copied_qa['id'],)).fetchone()
            assert conn.execute('SELECT COUNT(*) FROM question_progress WHERE question_id=?', (qa.json()['id'],)).fetchone()[0] == 1


def test_copy_questions_skips_stems_existing_in_target():
    with TestClient(app) as c:
        ids = _new_chain(c, '学期', '复制去重科目', '阶段A')
        other = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': '阶段B', 'parent_id': ids['branch_id']}).json()
        source = (ids['branch_id'], ids['year_id'], ids['phase_id'])
        target = {'branch_id': ids['branch_id'], 'year_id': ids['year_id'], 'phase_id': other['id']}
        first = _create(c, source, '复制去重：第一题', {'answer': '答案'}).json()
        second = _create(c, source, '复制去重：第二题', {'answer': '答案'}).json()
        assert _copy(c, target, [first['id']]).json()['copied'] == 1
        body = _copy(c, target, [first['id'], second['id']]).json()
        assert body['copied'] == 1 and body['skipped'] == 1
        assert body['skipped_items'] == [
            {'index': 1, 'stem': '复制去重：第一题', 'reason': '同一范围内已存在相同题干'}
        ]
        found = c.get('/api/questions', params=target, headers=HEADERS).json()
        assert found['total'] == 2


def test_copy_questions_rejects_bad_scope_missing_source_and_empty_list():
    with TestClient(app) as c:
        ids = _new_chain(c, '学期', '复制校验科目', '阶段A')
        other = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': '阶段B', 'parent_id': ids['branch_id']}).json()
        source = (ids['branch_id'], ids['year_id'], ids['phase_id'])
        target = {'branch_id': ids['branch_id'], 'year_id': ids['year_id'], 'phase_id': other['id']}
        q = _create(c, source, '复制校验：题目', {'answer': '答案'}).json()
        assert _copy(c, {**target, 'phase_id': 999999}, [q['id']]).status_code == 400
        assert _copy(c, {**target, 'year_id': 999999}, [q['id']]).status_code == 400
        r = _copy(c, target, [q['id'], 999999])
        assert r.status_code == 404, r.text
        assert c.get('/api/questions', params=target, headers=HEADERS).json()['total'] == 0
        assert _copy(c, target, []).status_code == 422


def test_copy_questions_across_subject_updates_counts():
    with TestClient(app) as c:
        a = _new_chain(c, '学期', '复制跨科目A', '阶段')
        b = _new_chain(c, '学期', '复制跨科目B', '阶段')
        first = _create(c, (a['branch_id'], a['year_id'], a['phase_id']), '复制跨科目：第一题', {'answer': '答案'}).json()
        second = _create(c, (a['branch_id'], a['year_id'], a['phase_id']), '复制跨科目：第二题', _choice('', ['B'])).json()
        target = {'branch_id': b['branch_id'], 'year_id': b['year_id'], 'phase_id': b['phase_id']}
        assert _copy(c, target, [first['id'], second['id']]).json()['copied'] == 2
        tax = c.get('/api/taxonomy', headers=HEADERS).json()
        branch = next(s for s in tax['branches'] if s['id'] == b['branch_id'])
        phase = next(p for p in tax['phases'] if p['id'] == b['phase_id'])
        assert branch['question_count'] == 2
        assert phase['question_count'] == 2


def test_copy_questions_dedupes_ids_and_enforces_cap():
    with TestClient(app) as c:
        ids = _new_chain(c, '学期', '复制上限科目', '阶段A')
        other = c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': '阶段B', 'parent_id': ids['branch_id']}).json()
        source = (ids['branch_id'], ids['year_id'], ids['phase_id'])
        target = {'branch_id': ids['branch_id'], 'year_id': ids['year_id'], 'phase_id': other['id']}
        first = _create(c, source, '复制上限：第一题', {'answer': '答案'}).json()
        second = _create(c, source, '复制上限：第二题', {'answer': '答案'}).json()
        body = _copy(c, target, [first['id'], first['id'], second['id']]).json()
        assert body['copied'] == 2 and body['skipped'] == 0
        assert c.get('/api/questions', params=target, headers=HEADERS).json()['total'] == 2
        too_many = _copy(c, target, list(range(1, 202)))
        assert too_many.status_code == 422


def _study_scope(c: TestClient, subject: str) -> dict:
    return _new_chain(c, '学期', subject, '阶段')


def test_review_flag_and_study_overview():
    with TestClient(app) as c:
        scope = _study_scope(c, '背题状态科目')
        triple = tuple(scope.values())
        known = _create(c, triple, '背题状态：会了', {'answer': '答案'}).json()
        unknown = _create(c, triple, '背题状态：不会', {'answer': '答案'}).json()
        fresh = _create(c, triple, '背题状态：没背过', {'answer': '答案'}).json()

        overview = c.get('/api/study/overview', params=scope, headers=HEADERS).json()
        assert overview['total'] == 3
        assert overview['unreviewed'] == 3

        marked = c.post('/api/review', headers=HEADERS, json={'question_id': known['id'], 'known': True})
        assert marked.status_code == 200
        assert marked.json()['progress']['known'] is True
        assert marked.json()['progress']['attempts'] == 0
        c.post('/api/review', headers=HEADERS, json={'question_id': unknown['id'], 'known': False})
        flagged = c.post(f"/api/questions/{unknown['id']}/flag", headers=HEADERS, json={'flagged': True})
        assert flagged.status_code == 200 and flagged.json()['progress']['flagged'] is True
        assert c.post('/api/review', headers=HEADERS, json={'question_id': 999999, 'known': True}).status_code == 404
        assert c.post('/api/questions/999999/flag', headers=HEADERS, json={'flagged': True}).status_code == 404
        # 背题标记不动作答统计
        summary = c.get('/api/progress/summary', params=scope, headers=HEADERS).json()
        assert summary['overall']['attempts'] == 0

        overview = c.get('/api/study/overview', params=scope, headers=HEADERS).json()
        assert overview['known'] == 1 and overview['unknown'] == 1 and overview['unreviewed'] == 1
        assert overview['flagged'] == 1

        base = {**scope, 'count': 50}
        quiz = lambda mode: c.get('/api/quiz', params={**base, 'mode': mode}, headers=HEADERS).json()
        unknown_items = quiz('unknown')['items']
        assert [q['id'] for q in unknown_items] == [unknown['id']]
        assert [q['id'] for q in quiz('flagged')['items']] == [unknown['id']]
        assert [q['id'] for q in quiz('unreviewed')['items']] == [fresh['id']]
        state = unknown_items[0]['state']
        assert state['known'] is False and state['flagged'] is True
        assert c.get('/api/quiz', params={**base, 'mode': 'nonsense'}, headers=HEADERS).status_code == 400
        assert c.get('/api/quiz', params={**base, 'mode': 'today'}, headers=HEADERS).status_code == 400

        found = c.get('/api/questions', params={**scope, 'q': '背题状态：不会'}, headers=HEADERS).json()
        assert found['items'][0]['state']['known'] is False
        assert found['items'][0]['state']['flagged'] is True


def test_quiz_accepts_question_ids_for_redrill():
    with TestClient(app) as c:
        scope = _study_scope(c, '重刷指定题目')
        triple = tuple(scope.values())
        first = _create(c, triple, '重刷：第一题', {'answer': '答案'}).json()
        second = _create(c, triple, '重刷：第二题', {'answer': '答案'}).json()
        _create(c, triple, '重刷：第三题', {'answer': '答案'})
        other_scope = _study_scope(c, '重刷范围外')
        outsider = _create(c, tuple(other_scope.values()), '重刷：范围外题目', {'answer': '答案'}).json()

        drill = c.get(
            '/api/quiz',
            params={**scope, 'question_ids': f"{second['id']},{first['id']}"},
            headers=HEADERS,
        ).json()
        assert drill['mode'] == 'custom' and drill['available'] == 2
        assert sorted(q['id'] for q in drill['items']) == sorted([first['id'], second['id']])
        assert drill['types'] == ['qa']

        leaked = c.get(
            '/api/quiz', params={**scope, 'question_ids': str(outsider['id'])}, headers=HEADERS
        ).json()
        assert leaked['items'] == []
        assert c.get('/api/quiz', params={**scope, 'question_ids': 'abc'}, headers=HEADERS).status_code == 400
        assert c.get(
            '/api/quiz', params={**scope, 'question_ids': ','.join(str(i) for i in range(1, 202))},
            headers=HEADERS,
        ).status_code == 400


def test_backup_roundtrip_preserves_review_state():
    with TestClient(app) as c:
        scope = _study_scope(c, '备份背题状态')
        question = _create(c, tuple(scope.values()), '备份背题：题目', {'answer': '答案'}).json()
        c.post('/api/review', headers=HEADERS, json={'question_id': question['id'], 'known': False})
        c.post(f"/api/questions/{question['id']}/flag", headers=HEADERS, json={'flagged': True})
        snapshot = c.get('/api/backup', headers=HEADERS).content
        assert c.patch(
            f"/api/questions/{question['id']}", headers=HEADERS,
            json={'stem': '备份背题：改过的题目', 'answer': '改过的答案'},
        ).status_code == 200
        restored = c.post(
            '/api/restore', headers=HEADERS,
            files={'file': ('state.db', snapshot, 'application/octet-stream')},
        )
        assert restored.status_code == 200, restored.text
        overview = c.get('/api/study/overview', params=scope, headers=HEADERS).json()
        assert overview['unknown'] == 1 and overview['flagged'] == 1
        rows = c.get('/api/questions', params=scope, headers=HEADERS).json()
        assert [item['stem'] for item in rows['items']] == ['备份背题：题目']


def test_restore_ignores_progress_from_backup():
    """恢复只动题库：备份里的进度不导入，本机已有的进度不被覆盖或清空。"""
    with TestClient(app) as c:
        scope = _study_scope(c, '恢复不动进度')
        question = _create(c, tuple(scope.values()), '恢复保留进度的题', {'answer': '答案'}).json()
        c.post('/api/review', headers=HEADERS, json={'question_id': question['id'], 'known': True})
        with connect() as conn:
            before = [
                tuple(row) for row in conn.execute(
                    'SELECT user_id, question_id, attempts, known, flagged'
                    ' FROM question_progress ORDER BY question_id'
                )
            ]
        snapshot = c.get('/api/backup', headers=HEADERS).content
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'tampered-progress.db'
            path.write_bytes(snapshot)
            with sqlite3.connect(path) as conn:
                conn.execute('PRAGMA journal_mode=DELETE')
                conn.execute('UPDATE question_progress SET attempts = 999, known = 0')
            restored = c.post(
                '/api/restore', headers=HEADERS,
                files={'file': ('tampered.db', path.read_bytes(), 'application/octet-stream')},
            )
        assert restored.status_code == 200, restored.text
        with connect() as conn:
            after = [
                tuple(row) for row in conn.execute(
                    'SELECT user_id, question_id, attempts, known, flagged'
                    ' FROM question_progress ORDER BY question_id'
                )
            ]
            assert conn.execute(
                'SELECT 1 FROM questions WHERE id = ?', (question['id'],)
            ).fetchone()
        assert after == before


def _mate_headers(c: TestClient, name: str) -> dict:
    from app.auth import _failures

    _failures.clear()
    add_account(name)
    r = c.post("/api/auth/login", json={"name": name, "password": "pw123456"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_progress_is_isolated_between_users():
    """v0.9 多用户：背题标记、疑问、错题本、抽题、统计都按人隔离。"""
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            scope = _study_scope(c, "多用户隔离")
            triple = tuple(scope.values())
            first = _create(c, triple, "隔离：第一题", {"answer": "答案"}).json()
            second = _create(c, triple, "隔离：第二题", {"answer": "答案"}).json()
            mate = _mate_headers(c, "隔离-舍友")
            # /api/stats 是全库口径，用各自的基线做差值断言，避免依赖用例执行顺序
            admin_before = c.get("/api/stats", headers=HEADERS).json()
            mate_before = c.get("/api/stats", headers=mate).json()

            c.post("/api/review", headers=mate, json={"question_id": first["id"], "known": False})
            c.post(f"/api/questions/{first['id']}/flag", headers=mate, json={"flagged": True})
            c.post("/api/review", headers=HEADERS, json={"question_id": second["id"], "known": True})

            admin = c.get("/api/study/overview", params=scope, headers=HEADERS).json()
            other = c.get("/api/study/overview", params=scope, headers=mate).json()
            assert (admin["known"], admin["unknown"], admin["flagged"]) == (1, 0, 0)
            assert (other["known"], other["unknown"], other["flagged"]) == (0, 1, 1)
            assert admin["unreviewed"] == other["unreviewed"] == 1

            base = {**scope, "count": 50}
            quiz = lambda mode, headers: c.get(
                "/api/quiz", params={**base, "mode": mode}, headers=headers
            ).json()
            assert [q["id"] for q in quiz("unknown", mate)["items"]] == [first["id"]]
            assert quiz("unknown", HEADERS)["items"] == []
            assert [q["id"] for q in quiz("flagged", mate)["items"]] == [first["id"]]
            assert quiz("flagged", HEADERS)["items"] == []

            # 检索结果里的 state 也是自己的
            found = c.get("/api/questions", params={**scope, "q": "隔离：第一题"}, headers=HEADERS).json()
            assert found["items"][0]["state"]["known"] is None
            assert found["items"][0]["state"]["flagged"] is False

            # 错题本与「已掌握」互不影响
            c.post(
                "/api/progress", headers=mate,
                json={"question_id": first["id"], "answer_ids": [], "is_correct": False},
            )
            assert c.get("/api/wrong-questions", params=scope, headers=mate).json()["total"] == 1
            assert c.get("/api/wrong-questions", params=scope, headers=HEADERS).json()["total"] == 0
            c.post(
                f"/api/wrong-questions/{first['id']}/mastered", headers=HEADERS,
                json={"mastered": True},
            )
            assert c.get("/api/wrong-questions", params=scope, headers=mate).json()["total"] == 1
            assert c.get("/api/wrong-questions", params=scope, headers=HEADERS).json()["total"] == 0

            admin_stats = c.get("/api/stats", headers=HEADERS).json()
            mate_stats = c.get("/api/stats", headers=mate).json()
            assert admin_stats["review"]["known"] == admin_before["review"]["known"] + 1
            assert admin_stats["review"]["unknown"] == admin_before["review"]["unknown"]
            assert mate_stats["review"]["known"] == mate_before["review"]["known"]
            assert mate_stats["review"]["unknown"] == mate_before["review"]["unknown"] + 1
            assert admin_stats["practice"]["attempts"] == admin_before["practice"]["attempts"]
            assert mate_stats["practice"]["attempts"] == mate_before["practice"]["attempts"] + 1
            assert admin_stats["activity"][-1]["practice"] == admin_before["activity"][-1]["practice"]
            assert mate_stats["activity"][-1]["practice"] == mate_before["activity"][-1]["practice"] + 1
            assert admin_stats["wrong_open"] == admin_before["wrong_open"]
            assert mate_stats["wrong_open"] == mate_before["wrong_open"] + 1
    finally:
        _failures.clear()


def test_simulations_are_isolated_between_users():
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            scope = _study_scope(c, "模拟隔离")
            triple = tuple(scope.values())
            single = _create(c, triple, "模拟隔离：单选", _choice("模拟隔离：单选", ["A"])).json()
            mate = _mate_headers(c, "模拟-舍友")
            body = {
                **scope,
                "question_ids": [single["id"]],
                "question_versions": {str(single["id"]): single["revision"]},
                "answers": {str(single["id"]): ["A"]},
                "duration_seconds": 60,
            }
            admin_sim = c.post("/api/simulations", headers=HEADERS, json=body).json()
            mate_sim = c.post("/api/simulations", headers=mate, json=body).json()
            assert admin_sim["id"] != mate_sim["id"]

            assert [i["id"] for i in c.get("/api/simulations", params=scope, headers=HEADERS).json()["items"]] == [admin_sim["id"]]
            assert [i["id"] for i in c.get("/api/simulations", params=scope, headers=mate).json()["items"]] == [mate_sim["id"]]
            # 别人的成绩读不到也删不掉
            assert c.get(f"/api/simulations/{admin_sim['id']}", headers=mate).status_code == 404
            assert c.delete(f"/api/simulations/{admin_sim['id']}", headers=mate).status_code == 404
            assert c.get(f"/api/simulations/{admin_sim['id']}", headers=HEADERS).status_code == 200
            # 同一 submission_id 各自幂等，互不串号
            shared = {**body, "submission_id": "shared-submission"}
            first = c.post("/api/simulations", headers=HEADERS, json=shared).json()
            again = c.post("/api/simulations", headers=HEADERS, json=shared).json()
            other = c.post("/api/simulations", headers=mate, json=shared).json()
            assert first["id"] == again["id"]
            assert other["id"] != first["id"]
            # 模拟也会写各自的答题进度
            assert c.get("/api/progress/summary", params=scope, headers=HEADERS).json()["overall"]["attempts"] == 2
            assert c.get("/api/progress/summary", params=scope, headers=mate).json()["overall"]["attempts"] == 2
    finally:
        _failures.clear()


def test_old_progress_migrates_to_admin(monkeypatch):
    """v0.8 的库没有 user_id：启动后进度与每日统计全部归管理员，主键变成 (user_id, question_id)。"""
    from app import db as db_module
    from app.db import admin_user_id

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "legacy-users.db"
        conn = sqlite3.connect(path)
        conn.executescript(OLD_SCHEMA)
        conn.execute(
            "CREATE TABLE practice_daily (day TEXT PRIMARY KEY, attempts INTEGER NOT NULL DEFAULT 0)"
        )
        conn.execute("INSERT INTO subjects (name) VALUES ('旧科目')")
        conn.execute("INSERT INTO terms (subject_id, name) VALUES (1, '旧学期')")
        conn.execute("INSERT INTO phases (term_id, name) VALUES (1, '旧阶段')")
        conn.execute(
            "INSERT INTO questions (subject_id, term_id, phase_id, stem, answer, stem_hash)"
            " VALUES (1, 1, 1, '旧题', '旧答案', 'hash-old')"
        )
        conn.execute(
            "INSERT INTO question_progress (question_id, attempts, correct, wrong, last_correct)"
            " VALUES (1, 3, 2, 1, 1)"
        )
        conn.execute("INSERT INTO practice_daily (day, attempts) VALUES ('2026-11-28', 7)")
        conn.commit()
        conn.close()

        monkeypatch.setattr(db_module, "DATABASE_PATH", path)
        init_db()

        conn = sqlite3.connect(path)
        admin_id = admin_user_id(conn)
        assert conn.execute(
            "SELECT user_id, question_id, attempts, known, flagged FROM question_progress"
        ).fetchall() == [(admin_id, 1, 3, None, 0)]
        assert conn.execute("SELECT user_id, day, attempts FROM practice_daily").fetchall() == [
            (admin_id, "2026-11-28", 7)
        ]
        assert [
            row[1] for row in conn.execute("PRAGMA table_info(question_progress)") if row[5]
        ] == ["user_id", "question_id"]
        conn.close()


def test_restore_keeps_every_users_progress():
    """恢复只动题库：两个人的背题进度在恢复后都原样保留。"""
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            scope = _study_scope(c, "恢复保留两人进度")
            first = _create(c, tuple(scope.values()), "两人进度：第一题", {"answer": "答案"}).json()
            mate = _mate_headers(c, "恢复-舍友")
            c.post("/api/review", headers=HEADERS, json={"question_id": first["id"], "known": True})
            c.post("/api/review", headers=mate, json={"question_id": first["id"], "known": False})
            c.post(f"/api/questions/{first['id']}/flag", headers=mate, json={"flagged": True})
            snapshot = c.get("/api/backup", headers=HEADERS).content
            assert c.patch(
                f"/api/questions/{first['id']}", headers=HEADERS,
                json={"stem": "两人进度：改过的题", "answer": "改过"},
            ).status_code == 200
            restored = c.post(
                "/api/restore", headers=HEADERS,
                files={"file": ("two-users.db", snapshot, "application/octet-stream")},
            )
            assert restored.status_code == 200, restored.text
            admin = c.get("/api/study/overview", params=scope, headers=HEADERS).json()
            other = c.get("/api/study/overview", params=scope, headers=mate).json()
            assert (admin["known"], admin["unknown"], admin["flagged"]) == (1, 0, 0)
            assert (other["known"], other["unknown"], other["flagged"]) == (0, 1, 1)
            rows = c.get("/api/questions", params=scope, headers=HEADERS).json()["items"]
            assert [item["stem"] for item in rows] == ["两人进度：第一题"]
    finally:
        _failures.clear()


def _school(c: TestClient, name: str) -> int:
    return c.post("/api/taxonomy", headers=HEADERS, json={"kind": "school", "name": name}).json()["id"]


def _node(c: TestClient, kind: str, name: str, parent_id: int) -> int:
    return c.post(
        "/api/taxonomy", headers=HEADERS, json={"kind": kind, "name": name, "parent_id": parent_id}
    ).json()["id"]


def test_export_by_school_includes_scope_names():
    with TestClient(app) as c:
        school = _school(c, "按学校导出学校")
        year = _node(c, "year", "2026-2027-1", school)
        course = _node(c, "course", "按学校导出科目", year)
        tax = c.get("/api/taxonomy", headers=HEADERS).json()
        branch = next(b for b in tax["branches"] if b["course_id"] == course and b["class_id"] is None)
        phase = _node(c, "phase", "期末", branch["id"])
        scope = {"branch_id": branch["id"], "year_id": year, "phase_id": phase}
        assert c.post("/api/questions", params=scope, headers=HEADERS,
                      json={"stem": "按学校导出题", "answer": "答案"}).status_code == 201

        export = c.get("/api/export", params={"school_id": school}, headers=HEADERS)
        assert export.status_code == 200
        payload = export.json()
        assert payload["school"] == "按学校导出学校"
        assert len(payload["questions"]) == 1
        item = payload["questions"][0]
        assert (item["school"], item["year"], item["course"], item["class"], item["phase"]) == (
            "按学校导出学校", "2026-2027-1", "按学校导出科目", None, "期末",
        )

        assert c.get("/api/export", params={"school_id": school, "branch_id": branch["id"]},
                     headers=HEADERS).status_code == 400
        assert c.get("/api/export", params={"school_id": 999999}, headers=HEADERS).status_code == 404


def test_school_import_creates_taxonomy_and_round_trips():
    with TestClient(app) as c:
        target = _school(c, "目标学校")
        payload = {
            "school": "来源学校",
            "questions": [
                {"stem": "学校导入：问答A", "answer": "答A",
                 "subject": "数据结构", "term": "2026-2027-1", "phase": "期末"},
                {"stem": "学校导入：单选B", "type": "single",
                 "options": [{"id": "A", "text": "甲"}, {"id": "B", "text": "乙"}], "answer_ids": ["B"],
                 "subject": "数据结构", "term": "2026-2027-1", "phase": "期末"},
                {"stem": "学校导入：问答C", "answer": "答C",
                 "subject": "网络", "term": "2026-2027-1", "phase": "期中"},
            ],
        }
        raw = json.dumps(payload, ensure_ascii=False).encode()
        first = c.post(
            "/api/import",
            params={"school_id": target},
            headers=HEADERS,
            files={"file": ("school.json", raw, "application/json")},
        )
        assert first.status_code == 200, first.text
        body = first.json()
        assert (body["mode"], body["imported"], body["skipped"], body["created"]) == ("school", 3, 0, 7)

        tax = c.get("/api/taxonomy", headers=HEADERS).json()
        year = next(y for y in tax["years"] if y["name"] == "2026-2027-1" and y["school_id"] == target)
        course = next(co for co in tax["courses"] if co["name"] == "数据结构" and co["year_id"] == year["id"])
        branch = next(b for b in tax["branches"] if b["course_id"] == course["id"] and b["class_id"] is None)
        phase = next(p for p in tax["phases"] if p["name"] == "期末" and p["branch_id"] == branch["id"])
        scope = {"branch_id": branch["id"], "year_id": year["id"], "phase_id": phase["id"]}
        items = c.get("/api/questions", params={**scope, "q": "学校导入"}, headers=HEADERS).json()["items"]
        assert {item["stem"] for item in items} == {"学校导入：问答A", "学校导入：单选B"}

        again = c.post("/api/import", params={"school_id": target}, headers=HEADERS,
                       files={"file": ("school.json", raw, "application/json")}).json()
        assert (again["imported"], again["skipped"], again["created"]) == (0, 3, 0)

        export = c.get("/api/export", params={"school_id": target}, headers=HEADERS).json()
        assert export["school"] == "目标学校"
        assert {item["stem"] for item in export["questions"]} == {
            "学校导入：问答A", "学校导入：单选B", "学校导入：问答C",
        }
        copy = _school(c, "复制学校")
        copied = c.post("/api/import", params={"school_id": copy}, headers=HEADERS,
                        files={"file": ("copy.json", json.dumps(export, ensure_ascii=False).encode(),
                                        "application/json")}).json()
        assert (copied["imported"], copied["created"]) == (3, 7)


def test_school_import_requires_classification_on_every_row():
    with TestClient(app) as c:
        target = _school(c, "分类缺失学校")
        missing = {"questions": [{"stem": "学校导入：没有分类", "answer": "答案"}]}
        response = c.post("/api/import", params={"school_id": target}, headers=HEADERS,
                          files={"file": ("m.json", json.dumps(missing, ensure_ascii=False).encode(),
                                          "application/json")})
        assert response.status_code == 400
        assert "没有分类" in response.json()["detail"]

        mixed = {"questions": [
            {"stem": "学校导入：有分类", "answer": "答案",
             "subject": "科目", "term": "学期", "phase": "阶段"},
            {"stem": "学校导入：没分类", "answer": "答案"},
        ]}
        response = c.post("/api/import", params={"school_id": target}, headers=HEADERS,
                          files={"file": ("m.json", json.dumps(mixed, ensure_ascii=False).encode(),
                                          "application/json")})
        assert response.status_code == 400
        assert "有的题目带分类" in response.json()["detail"]


def test_school_import_csv_with_classification():
    with TestClient(app) as c:
        target = _school(c, "CSV学校导入学校")
        csv_text = (
            "stem,answer,subject,term,phase\n"
            "CSV学校导入：问答,答,CSV科目,2026-2027-1,期末\n"
        )
        response = c.post(
            "/api/import", params={"school_id": target}, headers=HEADERS,
            files={"file": ("school.csv", csv_text.encode("utf-8"), "text/csv")},
        )
        assert response.status_code == 200, response.text
        assert (response.json()["imported"], response.json()["created"]) == (1, 4)


def test_question_sections_are_saved_searchable_and_editable():
    with TestClient(app) as c:
        branch_id, year_id, phase_id = _scope(c)
        params = {"branch_id": branch_id, "year_id": year_id, "phase_id": phase_id}
        created = c.post(
            "/api/questions", params=params, headers=HEADERS,
            json={"stem": "章节分组测试单选", "type": "single", "options": [{"id": "A", "text": "甲"}, {"id": "B", "text": "乙"}],
                  "answer_ids": ["A"], "section": "第一章 基础", "source_location": "单选题 第 12 题"},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert (body["section"], body["source_location"]) == ("第一章 基础", "单选题 第 12 题")
        c.post(
            "/api/questions", params=params, headers=HEADERS,
            json={"stem": "章节分组测试填空", "type": "fill", "answer": "答案", "section": "第二章 进阶"},
        )
        sections = c.get("/api/questions/sections", params=params, headers=HEADERS).json()["items"]
        assert {item["section"] for item in sections} >= {"第一章 基础", "第二章 进阶"}
        filtered = c.get("/api/questions", params={**params, "section": "第一章 基础"}, headers=HEADERS).json()
        assert [item["stem"] for item in filtered["items"]] == ["章节分组测试单选"]
        edited = c.patch(
            f"/api/questions/{body['id']}", headers=HEADERS,
            json={"stem": body["stem"], "type": "single", "options": body["options"], "answer_ids": ["A"],
                  "section": "第一章 修订", "source_location": "第 13 题"},
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["section"] == "第一章 修订"


def test_quiz_available_only_returns_count_without_questions_or_answers():
    with TestClient(app) as c:
        branch_id, year_id, phase_id = _scope(c)
        scope = {"branch_id": branch_id, "year_id": year_id, "phase_id": phase_id}
        created = c.post(
            "/api/questions", params=scope, headers=HEADERS,
            json={"stem": "仅统计题量单选", "type": "single",
                  "options": [{"id": "A", "text": "甲"}, {"id": "B", "text": "乙"}],
                  "answer_ids": ["A"]},
        )
        assert created.status_code == 201, created.text
        response = c.get(
            "/api/quiz", params={**scope, "types": "single", "mode": "random", "available_only": 1},
            headers=HEADERS,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["available"] >= 1
        assert body["items"] == []
        assert body["types"] == ["single"]
        assert "answer" not in response.text
