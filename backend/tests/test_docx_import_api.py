import io
import zipfile

from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from conftest import add_account, admin_headers

ADMIN = admin_headers()


def _docx(*stems, with_image=False):
    body = "".join(f'<w:p><w:r><w:t>{stem}</w:t></w:r></w:p>' for stem in stems)
    rels = ""
    if with_image:
        body += (
            '<w:p><w:r><w:drawing><wp:inline><a:graphic><a:graphicData>'
            '<pic:pic><pic:blipFill><a:blip r:embed="rId1"/></pic:blipFill>'
            '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>'
        )
        rels = '<Relationship Id="rId1" Type="image" Target="media/image1.png"/>'
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<w:body>{body}</w:body></w:document>'
        ))
        archive.writestr("word/_rels/document.xml.rels", f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>')
        if with_image:
            image = io.BytesIO()
            Image.new("RGB", (12, 8), (25, 75, 125)).save(image, format="PNG")
            archive.writestr("word/media/image1.png", image.getvalue())
    return output.getvalue()


def _scope(client):
    tax = client.get("/api/taxonomy", headers=ADMIN).json()
    school = next(x for x in tax["schools"] if x["name"] == "默认学校")
    years = {x["id"]: x for x in tax["years"]}
    courses = {x["id"]: x for x in tax["courses"]}
    branches = {x["id"]: x for x in tax["branches"]}
    for phase in tax["phases"]:
        branch = branches[phase["branch_id"]]
        course = courses[branch["course_id"]]
        year = years[course["year_id"]]
        if year["school_id"] == school["id"]:
            return {"branch_id": branch["id"], "year_id": year["id"], "phase_id": phase["id"]}
    raise AssertionError("no scope in default school")


def test_docx_preview_requires_admin_and_returns_staged_rows():
    add_account("docx-member", "member-pass")
    with TestClient(app) as client:
        member = client.post("/api/auth/login", json={"name": "docx-member", "password": "member-pass"}).json()
        response = client.post("/api/import/docx/preview", headers={"Authorization": f"Bearer {member['token']}"}, data=_scope(client), files={"file": ("study.docx", _docx("1. First question", "2. Second question"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
        assert response.status_code == 403
        response = client.post("/api/import/docx/preview", headers=ADMIN, data=_scope(client), files={"file": ("study.docx", _docx("1. First question", "2. Second question"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["stage_id"]
        assert [row["stem"] for row in payload["rows"]] == ["First question", "Second question"]
        assert payload["image_count"] == 0
        assert payload["table_count"] == 0


def test_docx_confirm_inserts_and_repeat_duplicate_only_adds_attachments():
    with TestClient(app) as client:
        scope = _scope(client)
        docx = _docx("1. Question", with_image=True)
        first = client.post("/api/import/docx/preview", headers=ADMIN, data=scope, files={"file": ("study.docx", docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}).json()
        confirm = client.post("/api/import/docx/confirm", headers=ADMIN, json={"stage_id": first["stage_id"], "rows": [{"index": 0, "stem": "Question", "answer": "answer", "type": "qa"}], "duplicate_actions": []})
        assert confirm.status_code == 200, confirm.text
        qid = confirm.json()["imported_ids"][0]
        original = next(item for item in client.get("/api/questions", headers=ADMIN, params=scope).json()["items"] if item["id"] == qid)
        assert len(original["images"]) == 1
        assert original["images"][0]["placement"] == "stem"

        second = client.post("/api/import/docx/preview", headers=ADMIN, data=scope, files={"file": ("study.docx", docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}).json()
        assert second["duplicates"][0]["question_id"] == qid
        ref = second["duplicates"][0]["assets"][0]
        response = client.post("/api/import/docx/confirm", headers=ADMIN, json={"stage_id": second["stage_id"], "rows": [], "duplicate_actions": [{"question_id": qid, "action": "attach", "images": [{"id": ref["id"], "placement": "answer", "alt": "chart"}]}]})
        assert response.status_code == 200, response.text
        after = next(item for item in client.get("/api/questions", headers=ADMIN, params=scope).json()["items"] if item["id"] == qid)
        assert after["id"] == original["id"]
        assert after["stem"] == original["stem"]
        assert after["answer"] == original["answer"]
        assert after["revision"] == original["revision"]
        assert len(after["images"]) == 2
        assert after["images"][1] == {"id": after["images"][0]["id"], "placement": "answer", "alt": "chart"}
        repeated = client.post("/api/import/docx/confirm", headers=ADMIN, json={"stage_id": second["stage_id"], "rows": [], "duplicate_actions": [{"question_id": qid, "action": "attach", "images": [{"id": ref["id"], "placement": "answer", "alt": "chart"}]}]})
        assert repeated.json() == response.json()
        after_repeat = next(item for item in client.get("/api/questions", headers=ADMIN, params=scope).json()["items"] if item["id"] == qid)
        assert after_repeat["images"] == after["images"]
        assert client.delete(f"/api/questions/{qid}", headers=ADMIN).status_code == 204


def test_docx_explicit_duplicate_update_preserves_wrong_question_and_rejects_stale_preview():
    with TestClient(app) as client:
        scope = _scope(client)
        path = '/api/import/docx'
        def preview():
            response = client.post(f'{path}/preview', headers=ADMIN, data=scope,
                files={'file': ('study.docx', _docx('1. Update target'), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')})
            assert response.status_code == 200, response.text
            return response.json()['stage_id']

        row = {'index': 0, 'stem': 'Update target', 'answer': 'before', 'type': 'qa'}
        created = client.post(f'{path}/confirm', headers=ADMIN, json={'stage_id': preview(), 'rows': [row]})
        assert created.status_code == 200, created.text
        qid = created.json()['imported_ids'][0]
        attempt = client.post('/api/progress', headers=ADMIN, json={'question_id': qid, 'answer_ids': [], 'is_correct': False})
        assert attempt.status_code == 200, attempt.text
        def question():
            return next(item for item in client.get('/api/questions', params=scope, headers=ADMIN).json()['items'] if item['id'] == qid)
        before = question()
        stale, fresh = preview(), preview()
        action = {'action': 'update', 'question_id': qid, 'row': {**row, 'answer': 'after', 'section': 'Edited'}}
        updated = client.post(f'{path}/confirm', headers=ADMIN, json={'stage_id': fresh, 'duplicate_actions': [action]})
        assert updated.status_code == 200, updated.text
        after = question()
        assert (after['answer'], after['section']) == ('after', 'Edited')
        assert after['revision'] != before['revision']
        assert any(item['id'] == qid for item in client.get('/api/wrong-questions', params=scope, headers=ADMIN).json()['items'])
        rejected = client.post(f'{path}/confirm', headers=ADMIN, json={'stage_id': stale, 'duplicate_actions': [action]})
        assert rejected.status_code == 400, rejected.text
        assert question()['revision'] == after['revision']
        assert client.delete(f'/api/questions/{qid}', headers=ADMIN).status_code == 204


def test_docx_confirm_rejects_expired_or_unknown_stage():
    with TestClient(app) as client:
        response = client.post("/api/import/docx/confirm", headers=ADMIN, json={"stage_id": "missing-stage", "rows": [], "duplicate_actions": []})
        assert response.status_code == 404


def test_docx_confirm_is_atomic_when_media_write_fails(monkeypatch):
    from app.services import question_media

    with TestClient(app, raise_server_exceptions=False) as client:
        scope = _scope(client)
        preview = client.post("/api/import/docx/preview", headers=ADMIN, data=scope, files={"file": ("study.docx", _docx("1. Atomic", with_image=True), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}).json()
        before = client.get("/api/questions", headers=ADMIN, params=scope).json()["total"]

        def fail_write(*args, **kwargs):
            raise OSError("simulated media failure")

        monkeypatch.setattr(question_media, "store_media", fail_write)
        # The route imported the symbol directly, so patch that exact call site.
        import app.routers.import_ as import_router
        monkeypatch.setattr(import_router, "store_media", fail_write)
        response = client.post("/api/import/docx/confirm", headers=ADMIN, json={"stage_id": preview["stage_id"], "rows": [{"index": 0, "stem": "1. Atomic", "answer": "A", "type": "qa"}], "duplicate_actions": []})
        assert response.status_code == 500
        assert client.get("/api/questions", headers=ADMIN, params=scope).json()["total"] == before


def test_question_serialization_defaults_images_to_empty_and_validates_placement():
    from app.services.questions import normalize_question

    row = normalize_question("A question", "An answer", images=[{"id": "a" * 64, "placement": "answer", "alt": "diagram"}])
    assert row["images"] == [{"id": "a" * 64, "placement": "answer", "alt": "diagram"}]
    later = normalize_question("A question", "", explanation="教材 123 页")
    assert later["answer"] == ""
    try:
        normalize_question("A question", "", explanation="")
    except ValueError as exc:
        assert str(exc) == "主观题必须提供答案或解析"
    else:
        raise AssertionError("expected missing answer and explanation to be rejected")
    try:
        normalize_question("A question", "An answer", images=[{"id": "bad", "placement": "javascript", "alt": ""}])
    except ValueError as exc:
        assert "图片" in str(exc)
    else:
        raise AssertionError("expected invalid image metadata to be rejected")


def test_docx_confirm_supports_per_row_scope_and_rejects_partial_scope():
    with TestClient(app) as client:
        source_scope = _scope(client)
        before_source_total = client.get("/api/questions", headers=ADMIN, params=source_scope).json()["total"]
        school_id = next(x["id"] for x in client.get("/api/taxonomy", headers=ADMIN).json()["schools"] if x["name"] == "默认学校")
        year = client.post("/api/taxonomy", headers=ADMIN, json={"kind": "year", "name": "Word 范围学年", "parent_id": school_id})
        assert year.status_code == 201, year.text
        course = client.post("/api/taxonomy", headers=ADMIN, json={"kind": "course", "name": "Word 范围课程", "parent_id": year.json()["id"]})
        assert course.status_code == 201, course.text
        tax = client.get("/api/taxonomy", headers=ADMIN).json()
        branch = next(b for b in tax["branches"] if b["course_id"] == course.json()["id"] and b["class_id"] is None)
        phase = client.post("/api/taxonomy", headers=ADMIN, json={"kind": "phase", "name": "Word 范围阶段", "parent_id": branch["id"]})
        assert phase.status_code == 201, phase.text
        target_scope = {"branch_id": branch["id"], "year_id": year.json()["id"], "phase_id": phase.json()["id"]}
        preview = client.post(
            "/api/import/docx/preview",
            headers=ADMIN,
            data=source_scope,
            files={"file": ("scope.docx", _docx("1. Scoped question", "2. Partial scope"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        ).json()
        partial = client.post(
            "/api/import/docx/confirm",
            headers=ADMIN,
            json={
                "stage_id": preview["stage_id"],
                "rows": [{"index": 0, "stem": "Scoped question", "type": "qa", "year_id": target_scope["year_id"]}],
                "duplicate_actions": [],
            },
        )
        assert partial.status_code == 400

        response = client.post(
            "/api/import/docx/confirm",
            headers=ADMIN,
            json={
                "stage_id": preview["stage_id"],
                "rows": [{"index": 0, "stem": "Scoped question", "answer": "scoped answer", "type": "qa", **target_scope}],
                "duplicate_actions": [],
            },
        )
        assert response.status_code == 200, response.text
        qid = response.json()["imported_ids"][0]
        assert client.get("/api/questions", headers=ADMIN, params=source_scope).json()["total"] == before_source_total
        items = client.get("/api/questions", headers=ADMIN, params=target_scope).json()["items"]
        assert [item["id"] for item in items] == [qid]
        assert client.delete(f"/api/questions/{qid}", headers=ADMIN).status_code == 204


def test_docx_confirm_error_identifies_candidate_row():
    with TestClient(app) as client:
        scope = _scope(client)
        preview = client.post(
            "/api/import/docx/preview",
            headers=ADMIN,
            data=scope,
            files={"file": ("missing-answer.docx", _docx("1. First", "2. Choice"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        ).json()
        before = client.get("/api/questions", headers=ADMIN, params=scope).json()["total"]
        response = client.post(
            "/api/import/docx/confirm",
            headers=ADMIN,
            json={
                "stage_id": preview["stage_id"],
                "rows": [
                    {"index": 0, "stem": "First", "answer": "answer", "type": "qa"},
                    {
                        "index": 1,
                        "stem": "Choice",
                        "type": "single",
                        "options": [{"id": "A", "text": "甲"}, {"id": "B", "text": "乙"}],
                        "answer_ids": [],
                    },
                ],
                "duplicate_actions": [],
            },
        )
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert "候选 #2" in detail
        assert "选择题必须提供正确答案 answer_ids" in detail
        assert client.get("/api/questions", headers=ADMIN, params=scope).json()["total"] == before


def test_docx_confirm_allows_subjective_question_without_answer_when_explanation_exists():
    with TestClient(app) as client:
        scope = _scope(client)
        preview = client.post(
            "/api/import/docx/preview",
            headers=ADMIN,
            data=scope,
            files={
                "file": (
                    "later-answer.docx",
                    _docx("1. 无图但保留解析的主观题"),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        ).json()
        response = client.post(
            "/api/import/docx/confirm",
            headers=ADMIN,
            json={
                "stage_id": preview["stage_id"],
                "rows": [
                    {
                        "index": 0,
                        "stem": "无图但保留解析的主观题",
                        "answer": "",
                        "type": "qa",
                        "explanation": "教材 123 页 4.4 路由选择协议",
                    }
                ],
                "duplicate_actions": [],
            },
        )
        assert response.status_code == 200, response.text
        qid = response.json()["imported_ids"][0]
        item = next(
            item
            for item in client.get("/api/questions", headers=ADMIN, params=scope).json()["items"]
            if item["id"] == qid
        )
        assert item["answer"] == ""
        assert item["explanation"].startswith("教材 123 页")
        assert client.delete(f"/api/questions/{qid}", headers=ADMIN).status_code == 204
