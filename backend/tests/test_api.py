"""端到端接口测试：登录 / 分类 / 导入 / 去重 / 检索。"""

import json

from fastapi.testclient import TestClient

from app.main import app
from conftest import add_account, admin_headers

HEADERS = admin_headers()


def _scope(c: TestClient) -> tuple[int, int, int]:
    tax = c.get("/api/taxonomy", headers=HEADERS).json()
    default_school = next(item for item in tax["schools"] if item["name"] == "默认学校")
    subj = next(item for item in tax["subjects"] if item["school_id"] == default_school["id"] and item["class_id"] is None)
    term = next(t for t in tax["terms"] if t["subject_id"] == subj["id"])
    phase = next(p for p in tax["phases"] if p["term_id"] == term["id"])
    return subj["id"], term["id"], phase["id"]


def test_health():
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 200
        body = c.get("/health").json()
        assert body["ok"] is True
        assert body["version"]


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


def test_class_taxonomy_keeps_same_subject_names_in_separate_branches():
    with TestClient(app) as c:
        def create(kind, name, **fields):
            return c.post('/api/taxonomy', headers=HEADERS, json={'kind': kind, 'name': name, **fields})

        school = create('school', '班级测试学校').json()['id']
        other = create('school', '班级测试另一学校').json()['id']
        first = create('class', '5班', parent_id=school)
        assert first.status_code == 201, first.text
        fifth = first.json()['id']
        sixth = create('class', '6班', parent_id=school).json()['id']
        ids = []
        for class_id in (None, fifth, sixth):
            result = create('subject', 'web', parent_id=school, class_id=class_id)
            assert result.status_code == 201, result.text
            ids.append(result.json()['id'])
        assert len(set(ids)) == 3
        assert create('subject', 'web', parent_id=other, class_id=fifth).status_code == 404
        assert c.patch(f'/api/taxonomy/classes/{fifth}', headers=HEADERS, json={'name': '软件5班'}).status_code == 200
        tax = c.get('/api/taxonomy', headers=HEADERS).json()
        assert {s['id']: s['class_id'] for s in tax['subjects'] if s['school_id'] == school} == dict(zip(ids, (None, fifth, sixth)))
        assert next(item for item in tax['classes'] if item['id'] == fifth)['name'] == '软件5班'


def test_class_delete_requires_confirmation_and_preserves_public_questions():
    with TestClient(app) as c:
        def create(kind, name, **fields):
            result = c.post('/api/taxonomy', headers=HEADERS, json={'kind': kind, 'name': name, **fields})
            assert result.status_code == 201, result.text
            return result.json()['id']

        school = create('school', '班级删除测试学校')
        group = create('class', '5班', parent_id=school)
        scopes = []
        for class_id in (None, group):
            subject = create('subject', 'web', parent_id=school, class_id=class_id)
            term = create('term', '2026-2027-1', parent_id=subject)
            phase = create('phase', '期末', parent_id=term)
            scope = dict(subject_id=subject, term_id=term, phase_id=phase)
            scopes.append(scope)
            assert c.post('/api/questions', params=scope, headers=HEADERS, json={'stem': '同一题', 'answer': '答案'}).status_code == 201
        endpoint = f'/api/taxonomy/classes/{group}'
        assert c.delete(endpoint, headers=HEADERS).status_code == 409
        assert c.delete(endpoint, params={'force': True}, headers=HEADERS).json()['deleted_questions'] == 1
        assert c.get('/api/questions', params=scopes[0], headers=HEADERS).json()['total'] == 1
        assert c.get('/api/questions', params=scopes[1], headers=HEADERS).json()['total'] == 0


def test_move_subject_to_class_preserves_question_and_progress(tmp_path, monkeypatch):
    from app import db

    monkeypatch.setattr(db, 'DATABASE_PATH', tmp_path / 'move-subject.db')
    with TestClient(app, headers=admin_headers()) as c:
        school = c.get('/api/taxonomy').json()['schools'][0]['id']
        group = c.post('/api/taxonomy', json={'kind': 'class', 'name': '5班', 'parent_id': school}).json()['id']
        scope = c.post('/api/taxonomy', json={'subject': '误导入 Web', 'term': '上学期', 'phase': '期末'}).json()
        question = c.post('/api/questions', params=scope, json={'stem': '测试题', 'answer': '答案'}).json()
        assert c.post('/api/review', json={'question_id': question['id'], 'known': True}).status_code == 200
        endpoint = f"/api/taxonomy/subjects/{scope['subject_id']}/move"
        for _ in range(2):
            response = c.patch(endpoint, json={'class_id': group})
            assert response.status_code == 200, response.text
        tax = c.get('/api/taxonomy').json()
        subject = next(item for item in tax['subjects'] if item['id'] == scope['subject_id'])
        assert (subject['class_id'], subject['question_count']) == (group, 1)
        assert c.get('/api/questions', params=scope).json()['items'][0]['id'] == question['id']
        assert c.get('/api/study/overview', params=scope).json()['known'] == 1
        assert c.patch(endpoint, json={'class_id': None}).status_code == 200
        assert c.get('/api/study/overview', params=scope).json()['known'] == 1


def test_move_subject_rejects_name_conflict_and_cross_school_target(tmp_path, monkeypatch):
    from app import db

    monkeypatch.setattr(db, 'DATABASE_PATH', tmp_path / 'move-conflicts.db')
    with TestClient(app, headers=admin_headers()) as c:
        school = c.get('/api/taxonomy').json()['schools'][0]['id']
        other = c.post('/api/taxonomy', json={'kind': 'school', 'name': '另一学校'}).json()['id']
        group, foreign = [c.post('/api/taxonomy', json={'kind': 'class', 'name': '5班', 'parent_id': parent}).json()['id'] for parent in (school, other)]
        payload = {'kind': 'subject', 'name': 'web', 'parent_id': school}
        subject = c.post('/api/taxonomy', json=payload).json()['id']
        assert c.post('/api/taxonomy', json={**payload, 'class_id': group}).status_code == 201
        endpoint = f'/api/taxonomy/subjects/{subject}/move'
        assert c.patch(endpoint, json={'class_id': group}).status_code == 409
        assert c.patch(endpoint, json={'class_id': foreign}).status_code == 404
        assert c.patch(endpoint, json={}).status_code == 422
        subjects = c.get('/api/taxonomy').json()['subjects']
        assert next(item for item in subjects if item['id'] == subject)['class_id'] is None


def test_class_backup_roundtrip_keeps_class_and_public_subjects(tmp_path, monkeypatch):
    from app import db

    monkeypatch.setattr(db, 'DATABASE_PATH', tmp_path / 'class-backup.db')
    with TestClient(app, headers=admin_headers()) as c:
        school = c.get('/api/taxonomy').json()['schools'][0]['id']
        group = c.post('/api/taxonomy', json={'kind': 'class', 'name': '5班', 'parent_id': school}).json()['id']
        for class_id in (None, group):
            assert c.post('/api/taxonomy', json={'kind': 'subject', 'name': 'web', 'parent_id': school, 'class_id': class_id}).status_code == 201
        snapshot = c.get('/api/backup').content
        assert c.delete(f'/api/taxonomy/classes/{group}').status_code == 200
        restored = c.post('/api/restore', files={'file': ('class.db', snapshot, 'application/octet-stream')})
        assert restored.status_code == 200, restored.text
        tax = c.get('/api/taxonomy').json()
        assert [item['id'] for item in tax['classes']] == [group]
        assert {item['class_id'] for item in tax['subjects'] if item['name'] == 'web'} == {None, group}


def test_class_backup_restores_swapped_class_names(tmp_path, monkeypatch):
    from app import db

    monkeypatch.setattr(db, 'DATABASE_PATH', tmp_path / 'class-names.db')
    with TestClient(app, headers=admin_headers()) as c:
        school = c.get('/api/taxonomy').json()['schools'][0]['id']
        ids = [c.post('/api/taxonomy', json={'kind': 'class', 'name': name, 'parent_id': school}).json()['id'] for name in ('5班', '6班')]
        snapshot = c.get('/api/backup').content
        for group, name in [(ids[0], '临时班名'), (ids[1], '5班'), (ids[0], '6班')]:
            assert c.patch(f'/api/taxonomy/classes/{group}', json={'name': name}).status_code == 200
        restored = c.post('/api/restore', files={'file': ('classes.db', snapshot, 'application/octet-stream')})
        assert restored.status_code == 200, restored.text
        assert {item['id']: item['name'] for item in c.get('/api/taxonomy').json()['classes']} == dict(zip(ids, ('5班', '6班')))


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


def test_rename_school():
    with TestClient(app) as c:
        school = c.post("/api/taxonomy", headers=HEADERS,
                        json={"kind": "school", "name": "待改名学校"}).json()
        other = c.post("/api/taxonomy", headers=HEADERS,
                       json={"kind": "school", "name": "另一所学校"}).json()
        subject = c.post("/api/taxonomy", headers=HEADERS,
                         json={"kind": "subject", "name": "改名下的科目",
                               "parent_id": school["id"]}).json()
        made = c.post("/api/taxonomy", headers=HEADERS,
                      json={"kind": "term", "name": "学期", "parent_id": subject["id"]}).json()
        phase = c.post("/api/taxonomy", headers=HEADERS,
                       json={"kind": "phase", "name": "期末", "parent_id": made["id"]}).json()
        scope = {"subject_id": subject["id"], "term_id": made["id"], "phase_id": phase["id"]}
        c.post("/api/questions", headers=HEADERS, params=scope,
               json={"stem": "改名不影响题目", "answer": "答案"})

        renamed = c.patch(f"/api/taxonomy/schools/{school['id']}", headers=HEADERS,
                          json={"name": "  福工商学校  "})
        assert renamed.status_code == 200 and renamed.json() == {"id": school["id"], "name": "福工商学校"}
        tax = c.get("/api/taxonomy", headers=HEADERS).json()
        assert [s["name"] for s in tax["schools"] if s["id"] == school["id"]] == ["福工商学校"]
        assert c.get("/api/questions", headers=HEADERS, params=scope).json()["total"] == 1

        assert c.patch(f"/api/taxonomy/schools/{school['id']}", headers=HEADERS,
                       json={"name": other["name"]}).status_code == 409
        assert c.patch(f"/api/taxonomy/schools/{school['id']}", headers=HEADERS,
                       json={"name": "   "}).status_code == 400
        assert c.patch("/api/taxonomy/schools/999999", headers=HEADERS,
                       json={"name": "不存在的学校"}).status_code == 404
        assert c.patch(f"/api/taxonomy/schools/{school['id']}", headers=HEADERS,
                       json={"name": ""}).status_code == 422


def test_register_writes_accounts_file():
    from app.auth import load_accounts

    with TestClient(app) as c:
        name = "新同学"
        password = "roommate-pass"
        response = c.post("/api/auth/register", json={"name": f"  {name}  ", "password": password})
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["user"]["name"] == name and body["user"]["role"] == "member"
        headers = {"Authorization": f"Bearer {body['token']}"}
        assert c.get("/api/auth/me", headers=headers).json()["user"]["name"] == name

        # 写回账号文件，之后可以直接用密码登录
        assert load_accounts()[name] == password
        assert c.post("/api/auth/login", json={"name": name, "password": password}).status_code == 200

        assert c.post("/api/auth/register", json={"name": name, "password": password}).status_code == 409
        assert c.post("/api/auth/register", json={"name": "admin", "password": password}).status_code == 409
        assert c.post("/api/auth/register", json={"name": "短密码", "password": "123"}).status_code == 422
        assert c.post("/api/auth/register", json={"name": "   ", "password": password}).status_code == 400


def test_import_ai_generated_format():
    """答案带「答案：」前缀、题型带「新增」、选项内联在题干里都要能导入。"""
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        qs = f"subject_id={sid}&term_id={tid}&phase_id={pid}"
        payload = {
            "questions": [
                {"题型": "新增判断题", "题目": "Go 编译速度快。 (√)", "答案": "答案：正确"},
                {
                    "题型": "新增单选题",
                    "题目": "不属于 Go 特性的是？( ) A. 语法简单 B. 并发模型 C. 自动界面 UI 设计 D. 工具链",
                    "答案": "答案：自动界面 UI 设计",
                },
                {
                    "题型": "单选题",
                    "题目": "GOPATH 的作用是 ( ) A.Go 安装包所在目录 B.Go 项目的存储路径 C. 代理地址 D. 可执行文件路径",
                    "答案": "答案：Go 项目的存储路径",
                },
                {"题型": "单选题", "题目": "fmt.Println(1) 输出什么", "答案": "答案：1"},
            ]
        }
        response = c.post(
            f"/api/import?{qs}",
            headers=HEADERS,
            files={"file": ("ai.json", json.dumps(payload, ensure_ascii=False), "application/json")},
        )
        assert response.status_code == 200, response.text
        assert response.json()["imported"] == 4

        items = c.get(f"/api/questions?{qs}&q=Go", headers=HEADERS).json()["items"]
        by_stem = {item["stem"]: item for item in items}
        judgment = by_stem["Go 编译速度快。 (√)"]
        assert judgment["type"] == "judgment" and judgment["answer_ids"] == ["A"]
        assert [option["text"] for option in judgment["options"]] == ["对", "错"]

        inline = by_stem["不属于 Go 特性的是？( )"]
        assert inline["type"] == "single" and inline["answer_ids"] == ["C"]
        assert [option["id"] for option in inline["options"]] == ["A", "B", "C", "D"]

        spaced = by_stem["GOPATH 的作用是 ( )"]
        assert spaced["answer_ids"] == ["B"]

        # 标明单选题但没有选项：保留题目和答案，按问答导入
        fallback = c.get(f"/api/questions?{qs}&q=Println", headers=HEADERS).json()["items"][0]
        assert fallback["type"] == "qa" and fallback["answer"] == "1"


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
    add_account(name, password)
    r = c.post("/api/auth/login", json={"name": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_login_logout():
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            add_account("roommate", "pw123456")
            r = c.post("/api/auth/login", json={"name": " roommate ", "password": "pw123456"})
            assert r.status_code == 200, r.text
            token = r.json()["token"]
            assert r.json()["user"] == {"id": r.json()["user"]["id"], "name": "roommate", "role": "member"}
            headers = {"Authorization": f"Bearer {token}"}
            assert c.get("/api/auth/me", headers=headers).json()["user"]["name"] == "roommate"
            # 密码不对、账号文件里没有这个名字
            assert c.post("/api/auth/login", json={"name": "roommate", "password": "wrong-password"}).status_code == 401
            assert c.post("/api/auth/login", json={"name": "nobody", "password": "pw123456"}).status_code == 401
            # 注册接口已恢复：直接注册并拿到会话
            late = c.post("/api/auth/register", json={"name": "late", "password": "roommate-pass"})
            assert late.status_code == 201, late.text
            assert late.json()["user"]["role"] == "member"
            # 密码登录换新会话，旧会话仍有效
            again = c.post("/api/auth/login", json={"name": "roommate", "password": "pw123456"})
            assert again.status_code == 200
            # 登出后该会话失效
            assert c.post("/api/auth/logout", headers=headers).status_code == 204
            assert c.get("/api/auth/me", headers=headers).status_code == 401
    finally:
        _failures.clear()


def test_password_change_in_accounts_file_takes_effect():
    """账号文件是唯一密码来源：改完立即生效，不用重启。"""
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            add_account("file-user", "old-pass")
            assert c.post("/api/auth/login", json={"name": "file-user", "password": "old-pass"}).status_code == 200
            add_account("file-user", "new-pass")
            assert c.post("/api/auth/login", json={"name": "file-user", "password": "old-pass"}).status_code == 401
            assert c.post("/api/auth/login", json={"name": "file-user", "password": "new-pass"}).status_code == 200
    finally:
        _failures.clear()


def test_disabled_account_cannot_log_in():
    from app.auth import _failures
    from app.db import connect

    _failures.clear()
    try:
        with TestClient(app) as c:
            _member(c, "disabled-user")
            conn = connect()
            try:
                conn.execute("UPDATE users SET disabled = 1 WHERE name = ?", ("disabled-user",))
                conn.commit()
            finally:
                conn.close()
            assert c.post("/api/auth/login",
                          json={"name": "disabled-user", "password": "pw123456"}).status_code == 403
    finally:
        _failures.clear()


def test_admin_logs_in_with_initial_password():
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            assert c.get("/api/auth/me", headers=HEADERS).json()["user"]["role"] == "admin"
            wrong = c.post("/api/auth/login", json={"name": "admin", "password": "not-the-password"})
            assert wrong.status_code == 401
    finally:
        _failures.clear()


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
            assert c.patch("/api/taxonomy/schools/1", headers=headers,
                           json={"name": "成员不能改名"}).status_code == 403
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


def test_admin_lists_accounts():
    """管理页用户面板只读：账号与密码来自账号文件，面板只展示学习数据。"""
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
            # 账号文件里的新名字重启前不会出现在列表里，密码也不在响应里
            assert all("password" not in item and "password_hash" not in item for item in listed)
    finally:
        _failures.clear()


def test_member_cannot_list_accounts():
    from app.auth import _failures

    _failures.clear()
    try:
        with TestClient(app) as c:
            headers = _member(c, "guard-member")
            assert c.get("/api/users", headers=headers).status_code == 403
    finally:
        _failures.clear()


def test_rename_subject_term_phase():
    with TestClient(app) as c:
        school = c.post("/api/taxonomy", headers=HEADERS,
                        json={"kind": "school", "name": "改名分层学校"}).json()["id"]
        subject = c.post("/api/taxonomy", headers=HEADERS,
                         json={"kind": "subject", "name": "旧科目", "parent_id": school}).json()["id"]
        term = c.post("/api/taxonomy", headers=HEADERS,
                      json={"kind": "term", "name": "旧学期", "parent_id": subject}).json()["id"]
        phase = c.post("/api/taxonomy", headers=HEADERS,
                       json={"kind": "phase", "name": "旧阶段", "parent_id": term}).json()["id"]
        other_subject = c.post("/api/taxonomy", headers=HEADERS,
                               json={"kind": "subject", "name": "另一个科目", "parent_id": school}).json()["id"]
        c.post("/api/questions", headers=HEADERS,
               params={"subject_id": subject, "term_id": term, "phase_id": phase},
               json={"stem": "改名后仍能检索到的题", "answer": "答案"})

        renamed = c.patch(f"/api/taxonomy/subjects/{subject}", headers=HEADERS, json={"name": "新科目"})
        assert renamed.status_code == 200 and renamed.json()["name"] == "新科目"
        renamed = c.patch(f"/api/taxonomy/terms/{term}", headers=HEADERS, json={"name": "新学期"})
        assert renamed.status_code == 200
        renamed = c.patch(f"/api/taxonomy/phases/{phase}", headers=HEADERS, json={"name": "新阶段"})
        assert renamed.status_code == 200

        tax = c.get("/api/taxonomy", headers=HEADERS).json()
        assert any(item["name"] == "新科目" and item["id"] == subject for item in tax["subjects"])
        assert any(item["name"] == "新学期" and item["id"] == term for item in tax["terms"])
        assert any(item["name"] == "新阶段" and item["id"] == phase for item in tax["phases"])
        scope = {"subject_id": subject, "term_id": term, "phase_id": phase}
        assert c.get("/api/questions", headers=HEADERS,
                     params={**scope, "q": "改名后"}).json()["total"] == 1

        assert c.patch(f"/api/taxonomy/subjects/{subject}", headers=HEADERS,
                       json={"name": "另一个科目"}).status_code == 409
        assert c.patch(f"/api/taxonomy/subjects/{subject}", headers=HEADERS,
                       json={"name": "   "}).status_code == 400
        assert c.patch(f"/api/taxonomy/subjects/999999", headers=HEADERS,
                       json={"name": "不存在"}).status_code == 404
        assert c.patch(f"/api/taxonomy/widgets/{other_subject}", headers=HEADERS,
                       json={"name": "未知"}).status_code == 400
