"""端到端接口测试：登录 / 分类 / 导入 / 去重 / 检索。"""

import json

from fastapi.testclient import TestClient

from app.main import app
from conftest import add_account, admin_headers

HEADERS = admin_headers()


def _node(c: TestClient, kind: str, name: str, parent_id: int | None = None, headers=None, **fields) -> int:
    payload = {"kind": kind, "name": name, **fields}
    if parent_id is not None:
        payload["parent_id"] = parent_id
    response = c.post("/api/taxonomy", headers=headers or HEADERS, json=payload)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _public_branch(c: TestClient, course_id: int, headers=None) -> int:
    tax = c.get("/api/taxonomy", headers=headers or HEADERS).json()
    return next(
        item["id"] for item in tax["branches"]
        if item["course_id"] == course_id and item["class_id"] is None
    )


def _scope(c: TestClient) -> tuple[int, int, int]:
    tax = c.get("/api/taxonomy", headers=HEADERS).json()
    default_school = next(item for item in tax["schools"] if item["name"] == "默认学校")
    years = {item["id"]: item for item in tax["years"]}
    courses = {item["id"]: item for item in tax["courses"]}
    branches = {item["id"]: item for item in tax["branches"]}
    for phase in tax["phases"]:
        branch = branches.get(phase["branch_id"])
        course = courses.get(branch["course_id"]) if branch else None
        year = years.get(course["year_id"]) if course else None
        if year and year["school_id"] == default_school["id"] and branch["class_id"] is None:
            return branch["id"], year["id"], phase["id"]
    raise AssertionError("taxonomy has no usable scope")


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
        assert len(data["years"]) >= 1
        assert len(data["courses"]) >= 1
        assert len(data["branches"]) >= 1
        assert len(data["phases"]) >= 1
        for key in ("years", "courses", "branches", "phases"):
            assert all("sort_order" in item for item in data[key])


def test_class_branches_keep_same_course_in_separate_classes():
    with TestClient(app) as c:
        def create(kind, name, **fields):
            return c.post('/api/taxonomy', headers=HEADERS, json={'kind': kind, 'name': name, **fields})

        school = create('school', '班级测试学校').json()['id']
        other = create('school', '班级测试另一学校').json()['id']
        first = create('class', '5班', parent_id=school)
        assert first.status_code == 201, first.text
        fifth = first.json()['id']
        sixth = create('class', '6班', parent_id=school).json()['id']
        foreign = create('class', '其他班', parent_id=other).json()['id']
        year = create('year', '2026-2027', parent_id=school).json()['id']
        course = create('course', 'web', parent_id=year).json()['id']
        ids = []
        for class_id in (None, fifth, sixth):
            result = create('branch', '', parent_id=course, class_id=class_id)
            assert result.status_code == 201, result.text
            ids.append(result.json()['id'])
        assert len(set(ids)) == 3
        assert create('branch', '', parent_id=course, class_id=foreign).status_code == 404
        assert c.patch(f'/api/taxonomy/classes/{fifth}', headers=HEADERS, json={'name': '软件5班'}).status_code == 200
        tax = c.get('/api/taxonomy', headers=HEADERS).json()
        assert {s['id']: s['class_id'] for s in tax['branches'] if s['course_id'] == course} == dict(zip(ids, (None, fifth, sixth)))
        assert next(item for item in tax['classes'] if item['id'] == fifth)['name'] == '软件5班'


def test_class_delete_requires_branch_cleanup_and_public_questions_survive():
    with TestClient(app) as c:
        school = _node(c, 'school', '班级删除测试学校')
        group = _node(c, 'class', '5班', school)
        year = _node(c, 'year', '2026-2027', school)
        course = _node(c, 'course', 'web', year)
        public = _public_branch(c, course)
        class_branch = _node(c, 'branch', '', course, class_id=group)
        public_phase = _node(c, 'phase', '期末', public)
        class_phase = _node(c, 'phase', '期末', class_branch)
        public_scope = {'branch_id': public, 'year_id': year, 'phase_id': public_phase}
        class_scope = {'branch_id': class_branch, 'year_id': year, 'phase_id': class_phase}
        assert c.post('/api/questions', params=public_scope, headers=HEADERS, json={'stem': '公共题', 'answer': '答案'}).status_code == 201
        assert c.post('/api/questions', params=class_scope, headers=HEADERS, json={'stem': '班级题', 'answer': '答案'}).status_code == 201
        endpoint = f'/api/taxonomy/classes/{group}'
        response = c.delete(endpoint, headers=HEADERS)
        assert response.status_code == 409
        assert '课程分支' in response.json()['detail']
        assert c.delete(f'/api/taxonomy/branches/{class_branch}', headers=HEADERS).status_code == 409
        assert c.delete(f'/api/taxonomy/branches/{class_branch}', params={'force': True}, headers=HEADERS).json()['deleted_questions'] == 1
        assert c.get('/api/questions', params=class_scope, headers=HEADERS).json()['total'] == 0
        assert c.get('/api/questions', params=public_scope, headers=HEADERS).json()['total'] == 1
        assert c.delete(endpoint, headers=HEADERS).status_code == 200


def test_move_branch_to_another_course_preserves_question_and_progress(tmp_path, monkeypatch):
    from app import db

    monkeypatch.setattr(db, 'DATABASE_PATH', tmp_path / 'move-branch.db')
    h = admin_headers()
    with TestClient(app, headers=h) as c:
        school = c.get('/api/taxonomy').json()['schools'][0]['id']
        group = _node(c, 'class', '5班', school, headers=h)
        year = _node(c, 'year', '2026-2027', school, headers=h)
        course_a = _node(c, 'course', 'web', year, headers=h)
        course_b = _node(c, 'course', '数据库', year, headers=h)
        branch = _node(c, 'branch', '', course_a, class_id=group, headers=h)
        phase = _node(c, 'phase', '期末', branch, headers=h)
        scope = {'branch_id': branch, 'year_id': year, 'phase_id': phase}
        question = c.post('/api/questions', params=scope, json={'stem': '测试题', 'answer': '答案'}).json()
        assert c.post('/api/review', json={'question_id': question['id'], 'known': True}).status_code == 200
        endpoint = f"/api/taxonomy/branches/{branch}/move"
        for target in (course_b, course_a):
            response = c.patch(endpoint, json={'parent_id': target})
            assert response.status_code == 200, response.text
            tax = c.get('/api/taxonomy').json()
            item = next(x for x in tax['branches'] if x['id'] == branch)
            assert (item['course_id'], item['question_count']) == (target, 1)
            assert c.get('/api/questions', params=scope).json()['items'][0]['id'] == question['id']
            assert c.get('/api/study/overview', params=scope).json()['known'] == 1


def test_move_rejects_name_conflict_and_cross_school_target(tmp_path, monkeypatch):
    from app import db

    monkeypatch.setattr(db, 'DATABASE_PATH', tmp_path / 'move-conflicts.db')
    h = admin_headers()
    with TestClient(app, headers=h) as c:
        school = c.get('/api/taxonomy').json()['schools'][0]['id']
        other = _node(c, 'school', '另一学校', headers=h)
        group = _node(c, 'class', '5班', school, headers=h)
        year = _node(c, 'year', '2026-2027', school, headers=h)
        other_year = _node(c, 'year', '2026-2027', other, headers=h)
        target_year = _node(c, 'year', '2025-2026', school, headers=h)
        course = _node(c, 'course', 'web', year, headers=h)
        _node(c, 'course', 'web', target_year, headers=h)
        endpoint = f'/api/taxonomy/courses/{course}/move'
        assert c.patch(endpoint, json={'parent_id': other_year}).status_code == 400
        assert c.patch(endpoint, json={'parent_id': target_year}).status_code == 409
        assert c.patch(endpoint, json={}).status_code == 422
        assert c.patch(f'/api/taxonomy/years/{year}/move', json={'parent_id': other}).status_code == 400
        branch = _node(c, 'branch', '', course, class_id=group, headers=h)
        other_course = _node(c, 'course', 'math', other_year, headers=h)
        assert c.patch(f'/api/taxonomy/branches/{branch}/move', json={'parent_id': other_course}).status_code == 400
        tax = c.get('/api/taxonomy').json()
        assert next(item for item in tax['courses'] if item['id'] == course)['year_id'] == year
        assert next(item for item in tax['branches'] if item['id'] == branch)['course_id'] == course


def test_backup_roundtrip_keeps_class_and_branches(tmp_path, monkeypatch):
    from app import db

    monkeypatch.setattr(db, 'DATABASE_PATH', tmp_path / 'class-backup.db')
    h = admin_headers()
    with TestClient(app, headers=h) as c:
        school = c.get('/api/taxonomy').json()['schools'][0]['id']
        group = _node(c, 'class', '5班', school, headers=h)
        year = _node(c, 'year', '2026-2027', school, headers=h)
        course = _node(c, 'course', 'web', year, headers=h)
        public = _public_branch(c, course, headers=h)
        class_branch = _node(c, 'branch', '', course, class_id=group, headers=h)
        snapshot = c.get('/api/backup').content
        assert c.delete(f'/api/taxonomy/branches/{class_branch}', params={'force': True}).status_code == 200
        assert c.delete(f'/api/taxonomy/classes/{group}').status_code == 200
        restored = c.post('/api/restore', files={'file': ('class.db', snapshot, 'application/octet-stream')})
        assert restored.status_code == 200, restored.text
        tax = c.get('/api/taxonomy').json()
        assert [item['id'] for item in tax['classes'] if item['id'] == group] == [group]
        assert {item['class_id'] for item in tax['branches'] if item['course_id'] == course} == {None, group}
        assert public in {item['id'] for item in tax['branches']}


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
        qs = f"branch_id={sid}&year_id={tid}&phase_id={pid}"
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
        qs = f"branch_id={sid}&year_id={tid}&phase_id={pid}"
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
            f"/api/import?branch_id={sid}&year_id={tid}&phase_id=999999",
            headers=HEADERS, files={"file": ("t.json", json.dumps(payload), "application/json")},
        )
        assert response.status_code == 400
        qs = f"branch_id={sid}&year_id={tid}&phase_id={pid}"
        assert c.post(f"/api/import?{qs}", headers=HEADERS,
                      files={"file": ("t.json", json.dumps(payload), "application/json")}).status_code == 200
        result = c.get(f"/api/questions?{qs}&q=TCP%20确认", headers=HEADERS).json()
        assert any(item["stem"] == "分页测试 TCP 握手" for item in result["items"])
        assert c.get(f"/api/questions?{qs}&q=TCP%20不存在的关键词", headers=HEADERS).json()["total"] == 0


def test_backup_contains_committed_data(tmp_path):
    import sqlite3

    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        qs = f"branch_id={sid}&year_id={tid}&phase_id={pid}"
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
        response = c.post(f"/api/import?branch_id={sid}&year_id={tid}&phase_id={pid}",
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
        response = c.post(f"/api/import?branch_id={sid}&year_id={tid}&phase_id={pid}",
                          headers=HEADERS, files={"file": ("questions.xlsx", output.getvalue())})
        assert response.status_code == 200, response.text
        assert response.json()["imported"] == 1


def test_restore_round_trip_and_invalid_backup():
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        qs = f"branch_id={sid}&year_id={tid}&phase_id={pid}"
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
        school = _node(c, 'school', '测试学校')
        year = _node(c, 'year', '测试学年', school)
        course = _node(c, 'course', '测试科目', year)
        branch = _public_branch(c, course)
        phase = _node(c, 'phase', '平时', branch)
        scope = {'branch_id': branch, 'year_id': year, 'phase_id': phase}
        assert c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'year', 'name': '测试学年', 'parent_id': school}).json()['id'] == year
        assert c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'course', 'name': '测试科目', 'parent_id': year}).json()['id'] == course
        assert c.post('/api/taxonomy', headers=HEADERS, json={'kind': 'phase', 'name': '平时', 'parent_id': branch}).json()['id'] == phase
        r = c.post('/api/questions', headers=HEADERS, params=scope,
                   json={'stem': '新分类题目', 'answer': '新分类答案'})
        assert r.status_code == 201
        assert c.get('/api/questions', headers=HEADERS, params=scope).json()['total'] == 1
        assert c.post('/api/taxonomy', headers=HEADERS,
                      json={'kind': 'year', 'name': ' ', 'parent_id': school}).status_code == 400


def test_rename_school():
    with TestClient(app) as c:
        school = _node(c, 'school', '待改名学校')
        other = _node(c, 'school', '另一所学校')
        year = _node(c, 'year', '学年', school)
        course = _node(c, 'course', '科目', year)
        branch = _public_branch(c, course)
        phase = _node(c, 'phase', '期末', branch)
        scope = {'branch_id': branch, 'year_id': year, 'phase_id': phase}
        c.post('/api/questions', headers=HEADERS, params=scope,
               json={'stem': '改名不影响题目', 'answer': '答案'})

        renamed = c.patch(f'/api/taxonomy/schools/{school}', headers=HEADERS,
                          json={'name': '  福工商学校  '})
        assert renamed.status_code == 200 and renamed.json() == {'id': school, 'name': '福工商学校'}
        tax = c.get('/api/taxonomy', headers=HEADERS).json()
        assert [s['name'] for s in tax['schools'] if s['id'] == school] == ['福工商学校']
        assert c.get('/api/questions', headers=HEADERS, params=scope).json()['total'] == 1

        other_tax = c.get('/api/taxonomy', headers=HEADERS).json()
        other_name = next(item['name'] for item in other_tax['schools'] if item['id'] == other)
        assert c.patch(f'/api/taxonomy/schools/{school}', headers=HEADERS,
                       json={'name': other_name}).status_code == 409
        assert c.patch(f'/api/taxonomy/schools/{school}', headers=HEADERS,
                       json={'name': '   '}).status_code == 400
        assert c.patch('/api/taxonomy/schools/999999', headers=HEADERS,
                       json={'name': '不存在的学校'}).status_code == 404
        assert c.patch(f'/api/taxonomy/schools/{school}', headers=HEADERS,
                       json={'name': ''}).status_code == 422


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

        # 写回账号文件（哈希存储），之后可以直接用密码登录
        from app.auth import is_password_hashed, verify_password

        stored = load_accounts()[name]
        assert is_password_hashed(stored)
        assert verify_password(password, stored)
        assert c.post("/api/auth/login", json={"name": name, "password": password}).status_code == 200

        assert c.post("/api/auth/register", json={"name": name, "password": password}).status_code == 409
        assert c.post("/api/auth/register", json={"name": "admin", "password": password}).status_code == 409
        assert c.post("/api/auth/register", json={"name": "短密码", "password": "123"}).status_code == 422
        assert c.post("/api/auth/register", json={"name": "   ", "password": password}).status_code == 400


def test_import_ai_generated_format():
    """答案带「答案：」前缀、题型带「新增」、选项内联在题干里都要能导入。"""
    with TestClient(app) as c:
        sid, tid, pid = _scope(c)
        qs = f"branch_id={sid}&year_id={tid}&phase_id={pid}"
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
        params = {"branch_id": sid, "year_id": tid, "phase_id": pid, "q": " ".join(["a"] * 21)}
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
            scope = {"branch_id": sid, "year_id": tid, "phase_id": pid}
            school_id = c.get('/api/taxonomy', headers=HEADERS).json()['schools'][0]['id']
            assert c.get("/api/taxonomy", headers=headers).status_code == 200
            assert c.get("/api/questions", headers=headers, params=scope).status_code == 200
            assert c.post("/api/taxonomy", headers=headers,
                          json={"kind": "year", "name": "s", "parent_id": school_id}).status_code == 403
            assert c.delete(f"/api/taxonomy/years/{tid}", headers=headers).status_code == 403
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
                          json={"kind": "year", "name": "管理员学年", "parent_id": school_id}).status_code == 201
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


def test_rename_year_course_phase():
    with TestClient(app) as c:
        school = _node(c, 'school', '改名分层学校')
        year = _node(c, 'year', '旧学年', school)
        course = _node(c, 'course', '旧课程', year)
        branch = _public_branch(c, course)
        phase = _node(c, 'phase', '旧阶段', branch)
        other_year = _node(c, 'year', '另一个学年', school)
        _node(c, 'course', '另一个课程', year)
        c.post("/api/questions", headers=HEADERS,
               params={'branch_id': branch, 'year_id': year, 'phase_id': phase},
               json={"stem": "改名后仍能检索到的题", "answer": "答案"})

        renamed = c.patch(f'/api/taxonomy/years/{year}', headers=HEADERS, json={'name': '新学年'})
        assert renamed.status_code == 200 and renamed.json()['name'] == '新学年'
        renamed = c.patch(f'/api/taxonomy/courses/{course}', headers=HEADERS, json={'name': '新课程'})
        assert renamed.status_code == 200
        renamed = c.patch(f'/api/taxonomy/phases/{phase}', headers=HEADERS, json={'name': '新阶段'})
        assert renamed.status_code == 200

        tax = c.get("/api/taxonomy", headers=HEADERS).json()
        assert any(item["name"] == "新学年" and item["id"] == year for item in tax["years"])
        assert any(item["name"] == "新课程" and item["id"] == course for item in tax["courses"])
        assert any(item["name"] == "新阶段" and item["id"] == phase for item in tax["phases"])
        scope = {"branch_id": branch, "year_id": year, "phase_id": phase}
        assert c.get("/api/questions", headers=HEADERS,
                     params={**scope, "q": "改名后"}).json()["total"] == 1

        assert c.patch(f'/api/taxonomy/courses/{course}', headers=HEADERS,
                       json={'name': '另一个课程'}).status_code == 409
        assert c.patch(f'/api/taxonomy/years/{year}', headers=HEADERS,
                       json={'name': '   '}).status_code == 400
        assert c.patch(f'/api/taxonomy/courses/{course}', headers=HEADERS,
                       json={'name': ''}).status_code in (400, 422)
        assert c.patch(f'/api/taxonomy/years/999999', headers=HEADERS,
                       json={'name': '不存在'}).status_code == 404
        assert c.patch(f'/api/taxonomy/widgets/{other_year}', headers=HEADERS,
                       json={'name': '未知'}).status_code == 400
        assert c.patch(f'/api/taxonomy/branches/{branch}', headers=HEADERS,
                       json={'name': '新班级'}).status_code == 400
