"""Task 1 regression tests: subtype/language metadata, migration, validation, and legacy API compatibility."""

import sqlite3
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app import config, db, main
from app.services.questions import serialize_question
from conftest import admin_headers


def _make_legacy_db_path(tmp_path: Path, filename: str = "legacy.db") -> Path:
    return tmp_path / filename


def _create_legacy_db_without_subtype(path: Path) -> None:
    """Create a legacy DB with pre-subtype schema (questions has section/source_location, no subtype/language)."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript("""
        CREATE TABLE users (
          id            INTEGER PRIMARY KEY,
          name          TEXT UNIQUE NOT NULL,
          password_hash TEXT NOT NULL,
          role          TEXT NOT NULL DEFAULT 'member',
          disabled      INTEGER NOT NULL DEFAULT 0,
          created_at    TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE schools (
          id   INTEGER PRIMARY KEY,
          name TEXT UNIQUE NOT NULL
        );
        CREATE TABLE classes (
          id        INTEGER PRIMARY KEY,
          school_id INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
          name      TEXT NOT NULL,
          UNIQUE(school_id, name),
          UNIQUE(school_id, id)
        );
        CREATE TABLE years (
          id         INTEGER PRIMARY KEY,
          school_id  INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
          name       TEXT NOT NULL,
          sort_order INTEGER NOT NULL DEFAULT 0,
          UNIQUE(school_id, name)
        );
        CREATE TABLE courses (
          id         INTEGER PRIMARY KEY,
          year_id    INTEGER NOT NULL REFERENCES years(id) ON DELETE CASCADE,
          name       TEXT NOT NULL,
          sort_order INTEGER NOT NULL DEFAULT 0,
          UNIQUE(year_id, name)
        );
        CREATE TABLE branches (
          id         INTEGER PRIMARY KEY,
          course_id  INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
          class_id   INTEGER REFERENCES classes(id) ON DELETE CASCADE,
          sort_order INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE phases (
          id         INTEGER PRIMARY KEY,
          branch_id  INTEGER NOT NULL REFERENCES branches(id) ON DELETE CASCADE,
          name       TEXT NOT NULL,
          sort_order INTEGER NOT NULL DEFAULT 0,
          UNIQUE(branch_id, name)
        );
        CREATE TABLE questions (
          id              INTEGER PRIMARY KEY,
          branch_id       INTEGER NOT NULL REFERENCES branches(id) ON DELETE CASCADE,
          year_id         INTEGER NOT NULL REFERENCES years(id) ON DELETE CASCADE,
          phase_id        INTEGER NOT NULL REFERENCES phases(id) ON DELETE CASCADE,
          stem            TEXT NOT NULL,
          answer          TEXT NOT NULL,
          type            TEXT NOT NULL DEFAULT 'qa',
          options         TEXT,
          answer_ids      TEXT,
          explanation     TEXT NOT NULL DEFAULT '',
          section         TEXT NOT NULL DEFAULT '',
          source_location TEXT NOT NULL DEFAULT '',
          images          TEXT NOT NULL DEFAULT '[]',
          tables          TEXT NOT NULL DEFAULT '[]',
          stem_hash       TEXT,
          created_at      TEXT DEFAULT (datetime('now')),
          revision        TEXT
        );
        CREATE TABLE question_progress (
          user_id          INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          question_id      INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
          attempts         INTEGER NOT NULL DEFAULT 0,
          correct          INTEGER NOT NULL DEFAULT 0,
          wrong            INTEGER NOT NULL DEFAULT 0,
          last_correct     INTEGER,
          mastered         INTEGER NOT NULL DEFAULT 0,
          last_answered_at TEXT,
          known            INTEGER,
          flagged          INTEGER NOT NULL DEFAULT 0,
          last_reviewed_at TEXT,
          PRIMARY KEY (user_id, question_id)
        );
        CREATE TABLE simulations (
          id               INTEGER PRIMARY KEY,
          user_id          INTEGER REFERENCES users(id) ON DELETE CASCADE,
          branch_id        INTEGER NOT NULL,
          year_id          INTEGER NOT NULL,
          phase_id         INTEGER NOT NULL,
          total            INTEGER NOT NULL,
          correct_count    INTEGER NOT NULL,
          score            INTEGER NOT NULL,
          duration_seconds INTEGER NOT NULL,
          created_at       TEXT DEFAULT (datetime('now')),
          submission_id    TEXT
        );
        CREATE TABLE simulation_items (
          id               INTEGER PRIMARY KEY,
          simulation_id    INTEGER NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
          question_id      INTEGER REFERENCES questions(id) ON DELETE SET NULL,
          stem             TEXT NOT NULL,
          type             TEXT NOT NULL DEFAULT 'qa',
          options          TEXT,
          answer_ids       TEXT,
          answer_ids_given TEXT,
          answer           TEXT,
          given_text       TEXT,
          explanation      TEXT NOT NULL DEFAULT '',
          images           TEXT NOT NULL DEFAULT '[]',
          tables           TEXT NOT NULL DEFAULT '[]',
          self_graded      INTEGER,
          is_correct       INTEGER NOT NULL
        );
    """)
    conn.execute("INSERT INTO users(id, name, password_hash, role) VALUES (1, 'admin', '', 'admin')")
    conn.execute("INSERT INTO schools(id, name) VALUES (1, '默认学校')")
    conn.execute("INSERT INTO years(id, school_id, name) VALUES (1, 1, '2026')")
    conn.execute("INSERT INTO courses(id, year_id, name) VALUES (1, 1, '测试课程')")
    conn.execute("INSERT INTO branches(id, course_id, class_id) VALUES (1, 1, NULL)")
    conn.execute("INSERT INTO phases(id, branch_id, name) VALUES (1, 1, '期末')")

    questions = [
        (10, "读程序写输出", "42", "code", "五、程序阅读题", "P10", "h10", "rev-10"),
        (11, "编写排序函数", "void sort(){}", "code", "六、编程题", "P11", "h11", "rev-11"),
        (12, "其他代码题", "int x;", "code", "附加题", "P12", "h12", "rev-12"),
        (13, "查询学生成绩", "SELECT * FROM s;", "qa", "（四）查询分析题", "P13", "h13", "rev-13"),
        (14, "SQL 联表查询", "SELECT a.id FROM a;", "qa", "SQL 专题", "P14", "h14", "rev-14"),
        (15, "计算补码", "1010", "qa", "四、计算题", "P15", "h15", "rev-15"),
        (16, "综合设计题", "E-R图略", "qa", "（五）综合题", "P16", "h16", "rev-16"),
        (17, "应用设计题", "步骤略", "qa", "五、应用题", "P17", "h17", "rev-17"),
        (18, "简述范式", "1NF/2NF/3NF", "qa", "三、简答题", "P18", "h18", "rev-18"),
        (19, "一般问答（正文含编程和SQL字样不应模糊匹配）", "答", "qa", "其他", "P19", "h19", "rev-19"),
        (20, "单选题", "A. 对", "single", "一、单选题", "P20", "h20", "rev-20"),
    ]
    for qid, stem, ans, qtype, sec, loc, h, rev in questions:
        opts = '[{"id":"A","text":"对"},{"id":"B","text":"错"}]' if qtype == "single" else None
        aids = '["A"]' if qtype == "single" else None
        conn.execute(
            "INSERT INTO questions"
            " (id, branch_id, year_id, phase_id, stem, answer, type, options, answer_ids,"
            " section, source_location, stem_hash, revision)"
            " VALUES (?, 1, 1, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (qid, stem, ans, qtype, opts, aids, sec, loc, h, rev),
        )

    conn.execute(
        "INSERT INTO question_progress(user_id, question_id, attempts, correct, wrong, mastered)"
        " VALUES (1, 13, 3, 2, 1, 0)"
    )
    conn.execute(
        "INSERT INTO simulations(id, user_id, branch_id, year_id, phase_id, total, correct_count, score, duration_seconds)"
        " VALUES (1, 1, 1, 1, 1, 2, 1, 50, 60)"
    )
    # Historical simulation item referencing question 13, whose snapshot type is 'qa'.
    # Even if live question 13 changes later, migration must only use the snapshot's own fields.
    conn.execute(
        "INSERT INTO simulation_items(id, simulation_id, question_id, stem, type, answer, is_correct)"
        " VALUES (1, 1, 13, '历史SQL题快照', 'qa', 'SELECT 1;', 1)"
    )
    conn.execute(
        "INSERT INTO simulation_items(id, simulation_id, question_id, stem, type, answer, is_correct)"
        " VALUES (2, 1, 11, '历史代码题快照', 'code', 'int main(){}', 0)"
    )
    conn.commit()
    conn.close()


def test_legacy_db_migration_idempotent_and_preserves_state(tmp_path, monkeypatch):
    legacy_path = _make_legacy_db_path(tmp_path)
    _create_legacy_db_without_subtype(legacy_path)
    monkeypatch.setattr(config, "DATABASE_PATH", legacy_path)
    monkeypatch.setattr(db, "DATABASE_PATH", legacy_path)

    # First upgrade
    db.init_db()
    conn = db.connect()
    try:
        rows_1 = {
            r["id"]: dict(r)
            for r in conn.execute(
                "SELECT id, type, subtype, language, section, source_location, revision FROM questions ORDER BY id"
            )
        }
        assert rows_1[10]["subtype"] == "program_reading"
        assert rows_1[10]["language"] == "text"
        assert rows_1[11]["subtype"] == "programming"
        assert rows_1[11]["language"] == "text"
        assert rows_1[12]["subtype"] == "code_general"
        assert rows_1[13]["subtype"] == "sql_query"
        assert rows_1[13]["language"] == "sql"
        assert rows_1[14]["subtype"] == "sql_query"
        assert rows_1[14]["language"] == "sql"
        assert rows_1[15]["subtype"] == "calculation"
        assert rows_1[16]["subtype"] == "application"
        assert rows_1[17]["subtype"] == "application"
        assert rows_1[18]["subtype"] == "short_answer"
        # No fuzzy matching on question body text
        assert rows_1[19]["subtype"] == "general"
        assert rows_1[19]["language"] == "text"
        assert rows_1[20]["subtype"] == ""
        assert rows_1[20]["language"] == "text"

        # IDs, revisions, sections, source_locations intact
        assert rows_1[10]["revision"] == "rev-10"
        assert rows_1[10]["section"] == "五、程序阅读题"
        assert rows_1[10]["source_location"] == "P10"

        # Progress preserved
        prog = dict(conn.execute("SELECT * FROM question_progress WHERE user_id = 1 AND question_id = 13").fetchone())
        assert (prog["attempts"], prog["correct"], prog["wrong"]) == (3, 2, 1)

        # Simulation items fell back from their own snapshot fields ONLY (not live question 13)
        sim_items = {
            r["id"]: dict(r)
            for r in conn.execute("SELECT id, type, subtype, language FROM simulation_items ORDER BY id")
        }
        assert sim_items[1]["subtype"] == "general"
        assert sim_items[1]["language"] == "text"
        assert sim_items[2]["subtype"] == "code_general"
        assert sim_items[2]["language"] == "text"

        # Manually override question 11 & 13 metadata before re-running migration
        conn.execute("UPDATE questions SET subtype = 'code_general', language = 'c' WHERE id = 11")
        conn.execute("UPDATE questions SET subtype = 'short_answer', language = 'text' WHERE id = 13")
        conn.commit()
    finally:
        conn.close()

    # Second upgrade (idempotent)
    db.init_db()
    conn = db.connect()
    try:
        rows_2 = {
            r["id"]: dict(r)
            for r in conn.execute(
                "SELECT id, type, subtype, language, section, source_location, revision FROM questions ORDER BY id"
            )
        }
        # Manual settings preserved!
        assert rows_2[11]["subtype"] == "code_general"
        assert rows_2[11]["language"] == "c"
        assert rows_2[13]["subtype"] == "short_answer"
        assert rows_2[13]["language"] == "text"
        # All other rows identical
        for qid in rows_1:
            if qid not in (11, 13):
                assert rows_2[qid] == rows_1[qid]
    finally:
        conn.close()


def test_legacy_taxonomy_rebuild_preserves_section_and_source(tmp_path, monkeypatch):
    """Pre-taxonomy DB (subjects/terms/phases) rebuild must copy section and source_location."""
    old_path = tmp_path / "old_taxonomy.db"
    conn = sqlite3.connect(old_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript("""
        CREATE TABLE users (
          id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
          role TEXT NOT NULL DEFAULT 'member', disabled INTEGER NOT NULL DEFAULT 0,
          created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE schools (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
        CREATE TABLE classes (
          id INTEGER PRIMARY KEY, school_id INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
          name TEXT NOT NULL, UNIQUE(school_id, name), UNIQUE(school_id, id)
        );
        CREATE TABLE subjects (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL,
          school_id INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
          class_id INTEGER,
          FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id)
        );
        CREATE TABLE terms (
          id INTEGER PRIMARY KEY, subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
          name TEXT NOT NULL, UNIQUE(subject_id, name)
        );
        CREATE TABLE phases (
          id INTEGER PRIMARY KEY, term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
          name TEXT NOT NULL, UNIQUE(term_id, name)
        );
        CREATE TABLE questions (
          id INTEGER PRIMARY KEY,
          subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
          term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
          phase_id INTEGER NOT NULL REFERENCES phases(id) ON DELETE CASCADE,
          stem TEXT NOT NULL, answer TEXT NOT NULL, type TEXT NOT NULL DEFAULT 'qa',
          options TEXT, answer_ids TEXT, explanation TEXT NOT NULL DEFAULT '',
          section TEXT NOT NULL DEFAULT '', source_location TEXT NOT NULL DEFAULT '',
          images TEXT NOT NULL DEFAULT '[]', tables TEXT NOT NULL DEFAULT '[]',
          stem_hash TEXT, created_at TEXT DEFAULT (datetime('now')), revision TEXT
        );
        CREATE TABLE simulations (
          id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
          subject_id INTEGER NOT NULL, term_id INTEGER NOT NULL, phase_id INTEGER NOT NULL,
          total INTEGER NOT NULL, correct_count INTEGER NOT NULL, score INTEGER NOT NULL,
          duration_seconds INTEGER NOT NULL, created_at TEXT DEFAULT (datetime('now')),
          submission_id TEXT
        );
        CREATE TABLE simulation_items (
          id INTEGER PRIMARY KEY,
          simulation_id INTEGER NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
          question_id INTEGER REFERENCES questions(id) ON DELETE SET NULL,
          stem TEXT NOT NULL, type TEXT NOT NULL DEFAULT 'qa',
          options TEXT, answer_ids TEXT, answer_ids_given TEXT,
          answer TEXT, given_text TEXT, explanation TEXT NOT NULL DEFAULT '',
          images TEXT NOT NULL DEFAULT '[]', tables TEXT NOT NULL DEFAULT '[]',
          self_graded INTEGER, is_correct INTEGER NOT NULL
        );
        CREATE TABLE question_progress (
          user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
          attempts INTEGER NOT NULL DEFAULT 0, correct INTEGER NOT NULL DEFAULT 0,
          wrong INTEGER NOT NULL DEFAULT 0, last_correct INTEGER, mastered INTEGER NOT NULL DEFAULT 0,
          last_answered_at TEXT, known INTEGER, flagged INTEGER NOT NULL DEFAULT 0,
          last_reviewed_at TEXT, PRIMARY KEY (user_id, question_id)
        );
        CREATE TABLE practice_daily (
          user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          day TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY (user_id, day)
        );
    """)
    conn.execute("INSERT INTO users(id, name, password_hash, role) VALUES (1, 'admin', '', 'admin')")
    conn.execute("INSERT INTO schools(id, name) VALUES (1, '默认学校')")
    conn.execute("INSERT INTO subjects(id, name, school_id) VALUES (1, '数据库', 1)")
    conn.execute("INSERT INTO terms(id, subject_id, name) VALUES (1, 1, '2026')")
    conn.execute("INSERT INTO phases(id, term_id, name) VALUES (1, 1, '期末')")
    conn.execute(
        "INSERT INTO questions"
        " (id, subject_id, term_id, phase_id, stem, answer, type, section, source_location, stem_hash, revision)"
        " VALUES (5, 1, 1, 1, '写SQL', 'SELECT 1;', 'qa', '（四）查询分析题', 'DOCX:P42', 'h5', 'rev-5')"
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(config, "DATABASE_PATH", old_path)
    monkeypatch.setattr(db, "DATABASE_PATH", old_path)
    db.init_db()

    conn = db.connect()
    try:
        row = dict(conn.execute("SELECT * FROM questions WHERE id = 5").fetchone())
        assert row["section"] == "（四）查询分析题"
        assert row["source_location"] == "DOCX:P42"
        assert row["subtype"] == "sql_query"
        assert row["language"] == "sql"
        assert row["revision"] == "rev-5"
    finally:
        conn.close()


def test_serialize_question_safe_fallback_for_dirty_values():
    dirty_qa = {
        "id": 1,
        "branch_id": 1,
        "year_id": 1,
        "phase_id": 1,
        "stem": "test",
        "answer": "ans",
        "type": "qa",
        "subtype": "programming",  # mismatched with qa!
        "language": "brainfuck",   # invalid language!
        "section": "（四）查询分析题",
        "options": None,
        "answer_ids": None,
        "images": "[]",
        "tables": "[]",
        "created_at": "2026-01-01",
        "revision": "r1",
    }
    out = serialize_question(dirty_qa)
    assert out["subtype"] == "sql_query"
    assert out["language"] == "sql"

    dirty_single = {
        **dirty_qa,
        "type": "single",
        "subtype": "program_reading",
        "language": "invalid",
    }
    out_single = serialize_question(dirty_single)
    assert out_single["subtype"] == ""
    assert out_single["language"] == "text"


def _setup_api_scope(admin_client: TestClient, course_name: str = "SubtypeTest") -> dict:
    tax = admin_client.get("/api/taxonomy").json()
    school_id = tax["schools"][0]["id"]
    year_id = admin_client.post(
        "/api/taxonomy", json={"kind": "year", "name": "2026-S", "parent_id": school_id}
    ).json()["id"]
    course_id = admin_client.post(
        "/api/taxonomy", json={"kind": "course", "name": course_name, "parent_id": year_id}
    ).json()["id"]
    tax = admin_client.get("/api/taxonomy").json()
    branch_id = next(b["id"] for b in tax["branches"] if b["course_id"] == course_id and b["class_id"] is None)
    phase_id = admin_client.post(
        "/api/taxonomy", json={"kind": "phase", "name": "期末", "parent_id": branch_id}
    ).json()["id"]
    return {"branch_id": branch_id, "year_id": year_id, "phase_id": phase_id}


def test_api_subtype_language_validation_and_legacy_update_semantics():
    with TestClient(main.app) as admin_client:
        admin_client.headers.update(admin_headers())
        scope = _setup_api_scope(admin_client)

        # 1. Create without subtype/language -> inferred from section
        r = admin_client.post(
            "/api/questions",
            params=scope,
            json={
                "stem": "编写快速排序",
                "answer": "void qsort(){}",
                "type": "code",
                "section": "六、编程题",
            },
        )
        assert r.status_code == 201, r.text
        q = r.json()
        assert q["subtype"] == "programming"
        assert q["language"] == "text"

        # 2. Create with explicit valid subtype/language
        r = admin_client.post(
            "/api/questions",
            params=scope,
            json={
                "stem": "实现链表反转",
                "answer": "struct Node* rev(){}",
                "type": "code",
                "subtype": "programming",
                "language": "c",
                "section": "六、编程题",
            },
        )
        assert r.status_code == 201, r.text
        q2 = r.json()
        assert q2["subtype"] == "programming"
        assert q2["language"] == "c"

        # 3. Legacy client omits subtype/language when type unchanged -> preserves manual values!
        r = admin_client.patch(
            f"/api/questions/{q2['id']}",
            json={
                "stem": "实现链表反转（修订）",
                "answer": "struct Node* rev(){}",
                "type": "code",
                "section": "五、程序阅读题",
            },
        )
        assert r.status_code == 200, r.text
        q2_upd = r.json()
        assert q2_upd["subtype"] == "programming"
        assert q2_upd["language"] == "c"

        # 4. Explicit empty string resets to inferred defaults for current type + section
        r = admin_client.patch(
            f"/api/questions/{q2['id']}",
            json={
                "stem": "实现链表反转（修订）",
                "answer": "struct Node* rev(){}",
                "type": "code",
                "section": "五、程序阅读题",
                "subtype": "",
                "language": "",
            },
        )
        assert r.status_code == 200, r.text
        q2_reset = r.json()
        assert q2_reset["subtype"] == "program_reading"
        assert q2_reset["language"] == "text"

        # 5. Changing main type without passing subtype/language re-infers for the new type
        r = admin_client.patch(
            f"/api/questions/{q2['id']}",
            json={
                "stem": "实现链表反转（改SQL）",
                "answer": "SELECT 1;",
                "type": "qa",
                "section": "（四）查询分析题",
            },
        )
        assert r.status_code == 200, r.text
        q2_changed = r.json()
        assert q2_changed["subtype"] == "sql_query"
        assert q2_changed["language"] == "sql"

        # 6. Mismatched subtype returns 400
        bad_sub = admin_client.post(
            "/api/questions",
            params=scope,
            json={
                "stem": "错配子题型",
                "answer": "ans",
                "type": "qa",
                "subtype": "programming",
            },
        )
        assert bad_sub.status_code == 400

        # 7. Subtype on single/fill returns 400
        bad_single = admin_client.post(
            "/api/questions",
            params=scope,
            json={
                "stem": "单选题错配",
                "type": "single",
                "subtype": "general",
                "options": [{"id": "A", "text": "1"}, {"id": "B", "text": "2"}],
                "answer_ids": ["A"],
            },
        )
        assert bad_single.status_code == 400

        # 8. Invalid language returns 400
        bad_lang = admin_client.post(
            "/api/questions",
            params=scope,
            json={
                "stem": "非法语言",
                "answer": "print(1)",
                "type": "code",
                "subtype": "programming",
                "language": "python",
            },
        )
        assert bad_lang.status_code == 400


def test_list_quiz_filter_available_parity_and_redacted_metadata():
    with TestClient(main.app) as admin_client:
        admin_client.headers.update(admin_headers())
        scope = _setup_api_scope(admin_client, course_name="SubtypeFilterTest")
        # Seed diverse subtypes
        created = []
        samples = [
            ("阅读题1", "输出1", "code", "program_reading", "c", "五、程序阅读题", "P1"),
            ("编程题1", "int main(){}", "code", "programming", "c", "六、编程题", "P2"),
            ("SQL题1", "SELECT 1;", "qa", "sql_query", "sql", "（四）查询分析题", "P3"),
            ("计算题1", "10", "qa", "calculation", "text", "四、计算题", "P4"),
            ("应用题1", "设计", "qa", "application", "text", "五、应用题", "P5"),
            ("简答题1", "定义", "qa", "short_answer", "text", "三、简答题", "P6"),
            ("单选1", "", "single", "", "text", "一、单选题", "P7"),
        ]
        for stem, ans, qtype, sub, lang, sec, loc in samples:
            payload = {
                "stem": stem,
                "answer": ans,
                "type": qtype,
                "subtype": sub,
                "language": lang,
                "section": sec,
                "source_location": loc,
            }
            if qtype == "single":
                payload["options"] = [{"id": "A", "text": "对"}, {"id": "B", "text": "错"}]
                payload["answer_ids"] = ["A"]
            else:
                payload["explanation"] = f"解析-{stem}"
            r = admin_client.post("/api/questions", params=scope, json=payload)
            assert r.status_code == 201, r.text
            created.append(r.json())

        # GET /api/questions subtype filter intersects with scope + type
        r_sql = admin_client.get("/api/questions", params={**scope, "type": "qa", "subtype": "sql_query"})
        assert r_sql.status_code == 200
        assert r_sql.json()["total"] == 1
        assert r_sql.json()["items"][0]["stem"] == "SQL题1"

        # Mismatched type + subtype intersection returns 0
        r_empty = admin_client.get("/api/questions", params={**scope, "type": "code", "subtype": "sql_query"})
        assert r_empty.status_code == 200
        assert r_empty.json()["total"] == 0

        # Invalid subtype returns 400
        assert admin_client.get("/api/questions", params={**scope, "subtype": "nonexistent"}).status_code == 400
        assert admin_client.get("/api/quiz", params={**scope, "subtypes": "nonexistent"}).status_code == 400

        # GET /api/quiz subtypes filter + available_only parity
        sub_filter = "program_reading,programming,sql_query"
        r_count = admin_client.get(
            "/api/quiz",
            params={**scope, "types": "code,qa", "subtypes": sub_filter, "available_only": "true"},
        )
        assert r_count.status_code == 200
        assert r_count.json()["available"] == 3
        assert r_count.json()["items"] == []

        r_draw = admin_client.get(
            "/api/quiz",
            params={**scope, "types": "code,qa", "subtypes": sub_filter, "all_questions": "true", "hide_answers": "true"},
        )
        assert r_draw.status_code == 200
        draw_data = r_draw.json()
        assert draw_data["available"] == 3
        assert len(draw_data["items"]) == 3
        for item in draw_data["items"]:
            assert item["subtype"] in {"program_reading", "programming", "sql_query"}
            assert item["language"] in {"c", "sql"}
            # Hidden-answer redaction: no answer/explanation/answer_ids
            assert "answer" not in item
            assert "explanation" not in item
            assert "answer_ids" not in item

        # Specified-ID restore is NOT filtered out by subtype/types
        single_id = next(q["id"] for q in created if q["type"] == "single")
        calc_id = next(q["id"] for q in created if q["subtype"] == "calculation")
        r_restore = admin_client.get(
            "/api/quiz",
            params={
                **scope,
                "types": "code",
                "subtypes": "program_reading",
                "question_ids": f"{single_id},{calc_id}",
            },
        )
        assert r_restore.status_code == 200
        restored_ids = {item["id"] for item in r_restore.json()["items"]}
        assert restored_ids == {single_id, calc_id}

        # Export preserves subtype, language, section, source_location
        r_exp = admin_client.get("/api/export", params=scope)
        assert r_exp.status_code == 200
        exp_by_stem = {item["stem"]: item for item in r_exp.json()["questions"]}
        assert exp_by_stem["SQL题1"]["subtype"] == "sql_query"
        assert exp_by_stem["SQL题1"]["language"] == "sql"
        assert exp_by_stem["SQL题1"]["section"] == "（四）查询分析题"
        assert exp_by_stem["SQL题1"]["source_location"] == "P3"


def test_legacy_edit_and_copy_of_dirty_row_fallback_safely():
    with TestClient(main.app) as admin_client:
        admin_client.headers.update(admin_headers())
        src_scope = _setup_api_scope(admin_client, course_name="DirtyRowSrc")
        dst_scope = _setup_api_scope(admin_client, course_name="DirtyRowDst")
        r = admin_client.post(
            "/api/questions",
            params=src_scope,
            json={
                "stem": "脏数据行",
                "answer": "SELECT 1;",
                "type": "qa",
                "section": "（四）查询分析题",
            },
        )
        assert r.status_code == 201
        qid = r.json()["id"]

        # Inject dirty subtype/language directly into the DB row
        conn = db.connect()
        try:
            conn.execute(
                "UPDATE questions SET subtype = 'programming', language = 'brainfuck' WHERE id = ?",
                (qid,),
            )
            conn.commit()
        finally:
            conn.close()

        # Copy must NOT 500 — falls back cleanly to sql_query / sql
        r_copy = admin_client.post(
            "/api/questions/copy",
            json={"question_ids": [qid], **dst_scope},
        )
        assert r_copy.status_code == 200, r_copy.text
        assert r_copy.json()["copied"] == 1
        copied_item = admin_client.get("/api/questions", params=dst_scope).json()["items"][0]
        assert copied_item["subtype"] == "sql_query"
        assert copied_item["language"] == "sql"

        # Legacy client edit omitting subtype/language must NOT 400
        r_upd = admin_client.patch(
            f"/api/questions/{qid}",
            json={
                "stem": "脏数据行（已修）",
                "answer": "SELECT 1;",
                "type": "qa",
                "section": "（四）查询分析题",
            },
        )
        assert r_upd.status_code == 200, r_upd.text
        assert r_upd.json()["subtype"] == "sql_query"
        assert r_upd.json()["language"] == "sql"
