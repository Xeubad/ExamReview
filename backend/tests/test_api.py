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


def _member(c: TestClient, name: str, password: str = "pw123456") -> dict:
    from app.auth import _failures

    _failures.clear()
    r = c.post("/api/auth/register", json={"name": name, "password": password})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_register_login_logout():
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            r = c.post("/api/auth/register", json={"name": " roommate ", "password": "pw123456"})
            assert r.status_code == 201, r.text
            token = r.json()["token"]
            assert r.json()["user"] == {"id": r.json()["user"]["id"], "name": "roommate", "role": "member"}
            headers = {"Authorization": f"Bearer {token}"}
            assert c.get("/api/auth/me", headers=headers).json()["user"]["name"] == "roommate"
            # 重名与弱密码
            assert c.post("/api/auth/register", json={"name": "roommate", "password": "pw123456"}).status_code == 409
            assert c.post("/api/auth/register", json={"name": "short", "password": "123"}).status_code == 422
            assert c.post("/api/auth/register", json={"name": "short", "password": "admin"}).status_code == 422
            # 密码登录换新会话，旧会话仍有效
            again = c.post("/api/auth/login", json={"name": "roommate", "password": "pw123456"})
            assert again.status_code == 200
            assert c.post("/api/auth/login", json={"name": "roommate", "password": "wrong-password"}).status_code == 401
            # 登出后该会话失效
            assert c.post("/api/auth/logout", headers=headers).status_code == 204
            assert c.get("/api/auth/me", headers=headers).status_code == 401
    finally:
        _failures.clear()


def test_app_token_logs_in_as_admin():
    with TestClient(app) as c:
        assert c.get("/api/auth/me", headers=HEADERS).json()["user"]["role"] == "admin"


def test_member_cannot_use_admin_endpoints():
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            headers = _member(c, "member-403")
            sid, tid, pid = _scope(c)
            scope = {"subject_id": sid, "term_id": tid, "phase_id": pid}
            assert c.get("/api/taxonomy", headers=headers).status_code == 200
            assert c.get("/api/questions", headers=headers, params=scope).status_code == 200
            assert c.post("/api/taxonomy", headers=headers,
                          json={"subject": "s", "term": "t", "phase": "p"}).status_code == 403
            assert c.delete(f"/api/taxonomy/subject/{sid}", headers=headers).status_code == 403
            assert c.post("/api/questions", headers=headers, params=scope,
                          json={"stem": "成员不能加题", "answer": "a"}).status_code == 403
            assert c.patch("/api/questions/1", headers=headers,
                           json={"stem": "成员不能改题", "answer": "a"}).status_code == 403
            assert c.delete("/api/questions", headers=headers, params=scope).status_code == 403
            assert c.get("/api/export", headers=headers, params=scope).status_code == 403
            assert c.get("/api/backup", headers=headers).status_code == 403
            assert c.post("/api/import", headers=headers, params=scope,
                          files={"file": ("q.json", b"[]")}).status_code == 403
            # 管理员不受影响
            assert c.post("/api/taxonomy", headers=HEADERS,
                          json={"subject": "管理员科目", "term": "t", "phase": "p"}).status_code == 201
    finally:
        _failures.clear()


def test_registration_can_be_closed(monkeypatch):
    from app.auth import _failures

    _failures.clear()
    monkeypatch.setattr("app.main.REGISTRATION_OPEN", False)
    with TestClient(app) as c:
        assert c.post("/api/auth/register", json={"name": "late", "password": "pw123456"}).status_code == 403
        assert c.post("/api/auth/login", json={"name": "admin", "password": "test-token"}).status_code == 200
    _failures.clear()



def test_admin_manages_accounts():
    """管理页用户面板：停用立刻踢掉会话，重置密码后旧密码失效。"""
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            headers = _member(c, "panel-member")
            member_id = c.get("/api/auth/me", headers=headers).json()["user"]["id"]
            listed = c.get("/api/users", headers=HEADERS).json()["items"]
            row = next(item for item in listed if item["id"] == member_id)
            assert row["name"] == "panel-member" and row["role"] == "member"
            assert row["disabled"] == 0 and row["attempts"] == 0

            # 停用：已签发的会话立刻失效，密码登录被拒
            assert c.patch(f"/api/users/{member_id}", headers=HEADERS,
                           json={"disabled": True}).status_code == 200
            assert c.get("/api/auth/me", headers=headers).status_code == 401
            assert c.post("/api/auth/login",
                          json={"name": "panel-member", "password": "pw123456"}).status_code == 403

            # 启用后原密码可登录
            assert c.patch(f"/api/users/{member_id}", headers=HEADERS,
                           json={"disabled": False}).status_code == 200
            fresh = c.post("/api/auth/login",
                           json={"name": "panel-member", "password": "pw123456"})
            assert fresh.status_code == 200
            fresh_headers = {"Authorization": f"Bearer {fresh.json()['token']}"}

            # 重置密码：旧会话失效、旧密码不通、新密码可登录
            assert c.patch(f"/api/users/{member_id}", headers=HEADERS,
                           json={"password": "newpass123"}).status_code == 200
            assert c.get("/api/auth/me", headers=fresh_headers).status_code == 401
            assert c.post("/api/auth/login",
                          json={"name": "panel-member", "password": "pw123456"}).status_code == 401
            assert c.post("/api/auth/login",
                          json={"name": "panel-member", "password": "newpass123"}).status_code == 200
            # 管理员重置的短密码可以正常登录，登录不再按长度拦截
            assert c.patch(f"/api/users/{member_id}", headers=HEADERS,
                           json={"password": "abcd"}).status_code == 200
            assert c.post("/api/auth/login",
                          json={"name": "panel-member", "password": "abcd"}).status_code == 200
    finally:
        _failures.clear()


def test_account_management_guardrails():
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            headers = _member(c, "guard-member")
            assert c.get("/api/users", headers=headers).status_code == 403
            assert c.patch("/api/users/1", headers=headers,
                           json={"disabled": True}).status_code == 403
            admin_id = c.get("/api/auth/me", headers=HEADERS).json()["user"]["id"]
            assert c.patch(f"/api/users/{admin_id}", headers=HEADERS,
                           json={"disabled": True}).status_code == 400
            assert c.patch(f"/api/users/{admin_id}", headers=HEADERS, json={}).status_code == 400
            assert c.patch("/api/users/999999", headers=HEADERS,
                           json={"disabled": True}).status_code == 404
            assert c.patch(f"/api/users/{admin_id}", headers=HEADERS,
                           json={"password": "123"}).status_code == 422
    finally:
        _failures.clear()
