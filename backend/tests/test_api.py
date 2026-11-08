"""端到端接口测试：token / 分类 / 导入 / 去重 / 检索。"""

import json

from fastapi.testclient import TestClient

from app.main import app

HEADERS = {"Authorization": "Bearer test-token"}


def _scope(c: TestClient) -> tuple[int, int, int]:
    tax = c.get("/api/taxonomy", headers=HEADERS).json()
    subj = tax["subjects"][0]
    term = next(t for t in tax["terms"] if t["subject_id"] == subj["id"])
    phase = next(p for p in tax["phases"] if p["term_id"] == term["id"])
    return subj["id"], term["id"], phase["id"]


def test_health():
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 200
        assert c.get("/health").json() == {"ok": True}


def test_requires_token():
    with TestClient(app) as c:
        assert c.get("/api/taxonomy").status_code == 401
        assert (
            c.get("/api/taxonomy", headers={"Authorization": "Bearer wrong"}).status_code
            == 401
        )


def test_taxonomy_seeded():
    with TestClient(app) as c:
        r = c.get("/api/taxonomy", headers=HEADERS)
        assert r.status_code == 200
        data = r.json()
        assert len(data["subjects"]) >= 1
        assert len(data["terms"]) >= 1
        assert len(data["phases"]) >= 1


def test_import_dedup_search():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        qs = f"subject_id={sid}&term_id={tid}&phase_id={pid}"
        payload = {
            "questions": [
                {"stem": "TCP 三次握手中第三次握手客户端发送什么", "answer": "ACK"},
                {"stem": "OSI 模型第二层是什么", "answer": "数据链路层"},
            ]
        }

        r = c.post(
            f"/api/import?{qs}",
            headers=HEADERS,
            files={"file": ("t.json", json.dumps(payload), "application/json")},
        )
        assert r.status_code == 200, r.text
        assert r.json()["imported"] == 2

        # 重复导入 → 全部跳过
        r2 = c.post(
            f"/api/import?{qs}",
            headers=HEADERS,
            files={"file": ("t.json", json.dumps(payload), "application/json")},
        )
        assert r2.json()["imported"] == 0
        assert r2.json()["skipped"] == 2

        # 检索（中文 2 字也能命中）
        r3 = c.get(f"/api/questions?{qs}&q=TCP", headers=HEADERS)
        assert r3.status_code == 200
        assert r3.json()["total"] >= 1

        r4 = c.get(f"/api/questions?{qs}&q=链路", headers=HEADERS)
        assert r4.json()["total"] >= 1


def test_csv_import():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        qs = f"subject_id={sid}&term_id={tid}&phase_id={pid}"
        csv_data = "stem,answer\n什么是进程,资源分配的基本单位\n"
        r = c.post(
            f"/api/import?{qs}",
            headers=HEADERS,
            files={"file": ("t.csv", csv_data.encode("utf-8"), "text/csv")},
        )
        assert r.status_code == 200, r.text
        assert r.json()["imported"] == 1


def test_invalid_scope_and_search_words():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        payload = {"questions": [{"stem": "分页测试 TCP 握手", "answer": "确认报文"}]}
        response = c.post(
            f"/api/import?subject_id={sid}&term_id={tid}&phase_id=999999",
            headers=HEADERS, files={"file": ("t.json", json.dumps(payload), "application/json")},
        )
        assert response.status_code == 400
        qs = f"subject_id={sid}&term_id={tid}&phase_id={pid}"
        assert c.post(f"/api/import?{qs}", headers=HEADERS,
                      files={"file": ("t.json", json.dumps(payload), "application/json")}).status_code == 200
        result = c.get(f"/api/questions?{qs}&q=TCP%20确认", headers=HEADERS).json()
        assert any(item["stem"] == "分页测试 TCP 握手" for item in result["items"])
        assert c.get(f"/api/questions?{qs}&q=TCP%20不存在的关键词", headers=HEADERS).json()["total"] == 0


def test_backup_contains_committed_data(tmp_path):
    import sqlite3

    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        qs = f"subject_id={sid}&term_id={tid}&phase_id={pid}"
        c.post(f"/api/questions?{qs}", headers=HEADERS,
               json={"stem": "备份测试题目", "answer": "备份答案"})
        response = c.get("/api/backup", headers=HEADERS)
        assert response.status_code == 200
        path = tmp_path / "backup.db"
        path.write_bytes(response.content)
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT answer FROM questions WHERE stem = ?", ("备份测试题目",)).fetchone() == ("备份答案",)


def test_invalid_json_rows():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        response = c.post(f"/api/import?subject_id={sid}&term_id={tid}&phase_id={pid}",
                          headers=HEADERS, files={"file": ("bad.json", '{"questions": [null]}', "application/json")})
        assert response.status_code == 400


def test_xlsx_import():
    from io import BytesIO
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.active.append(["题目", "答案"])
    workbook.active.append(["Excel 导入测试", "成功"])
    output = BytesIO()
    workbook.save(output)
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        response = c.post(f"/api/import?subject_id={sid}&term_id={tid}&phase_id={pid}",
                          headers=HEADERS, files={"file": ("questions.xlsx", output.getvalue())})
        assert response.status_code == 200, response.text
        assert response.json()["imported"] == 1


def test_restore_round_trip_and_invalid_backup():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        qs = f"subject_id={sid}&term_id={tid}&phase_id={pid}"
        before = c.get("/api/backup", headers=HEADERS).content
        response = c.post(f"/api/questions?{qs}", headers=HEADERS,
                          json={"stem": "恢复后应当消失的题目", "answer": "临时"})
        assert response.status_code == 201
        invalid = c.post("/api/restore", headers=HEADERS, files={"file": ("bad.db", b"bad")})
        assert invalid.status_code == 400
        assert c.get(f"/api/questions?{qs}&q=恢复后应当消失", headers=HEADERS).json()["total"] == 1
        restored = c.post("/api/restore", headers=HEADERS, files={"file": ("backup.db", before)})
        assert restored.status_code == 200, restored.text
        assert c.get(f"/api/questions?{qs}&q=恢复后应当消失", headers=HEADERS).json()["total"] == 0
        assert c.post("/api/restore", files={"file": ("backup.db", before)}).status_code == 401


def test_create_taxonomy_and_import():
    with TestClient(app) as c:
        body = {"subject": "测试科目", "term": "测试学期", "phase": "平时"}
        response = c.post("/api/taxonomy", headers=HEADERS, json=body)
        assert response.status_code == 201
        scope = response.json()
        assert c.post("/api/taxonomy", headers=HEADERS, json=body).json() == scope
        r = c.post("/api/questions", headers=HEADERS, params=scope,
                   json={"stem": "新分类题目", "answer": "新分类答案"})
        assert r.status_code == 201
        assert c.get("/api/questions", headers=HEADERS, params=scope).json()["total"] == 1
        assert c.post("/api/taxonomy", headers=HEADERS,
                      json={"subject": " ", "term": "一", "phase": "期末"}).status_code == 400


def test_auth_failure_limit():
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            for _ in range(10):
                assert c.get("/api/taxonomy", headers={"Authorization": "Bearer incorrect"}).status_code == 401
            response = c.get("/api/taxonomy", headers=HEADERS)
            assert response.status_code == 429
            assert int(response.headers["retry-after"]) > 0
    finally:
        _failures.clear()


def test_search_limits():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        params = {"subject_id": sid, "term_id": tid, "phase_id": pid, "q": " ".join(["a"] * 21)}
        assert c.get("/api/questions", headers=HEADERS, params=params).status_code == 400
