"""Task 4 regression tests: simulations support code subtype, snapshots, >20k rejection, idempotency."""

import json

from fastapi.testclient import TestClient

from app import main
from conftest import admin_headers


def _setup_sim_scope(client: TestClient) -> dict:
    tax = client.get("/api/taxonomy").json()
    school_id = tax["schools"][0]["id"]
    year_id = client.post(
        "/api/taxonomy", json={"kind": "year", "name": "2026-SIM", "parent_id": school_id}
    ).json()["id"]
    course_id = client.post(
        "/api/taxonomy", json={"kind": "course", "name": "SimSubtypeCourse", "parent_id": year_id}
    ).json()["id"]
    tax = client.get("/api/taxonomy").json()
    branch_id = next(b["id"] for b in tax["branches"] if b["course_id"] == course_id and b["class_id"] is None)
    phase_id = client.post(
        "/api/taxonomy", json={"kind": "phase", "name": "期末", "parent_id": branch_id}
    ).json()["id"]
    return {"branch_id": branch_id, "year_id": year_id, "phase_id": phase_id}


def test_simulation_includes_code_preserves_snapshot_and_is_idempotent():
    with TestClient(main.app) as client:
        client.headers.update(admin_headers())
        scope = _setup_sim_scope(client)

        q_code = client.post(
            "/api/questions",
            params=scope,
            json={
                "stem": "编写冒泡排序",
                "answer": "void bubbleSort(){}",
                "explanation": "双重循环",
                "type": "code",
                "subtype": "programming",
                "language": "c",
                "section": "六、编程题",
            },
        ).json()
        q_sql = client.post(
            "/api/questions",
            params=scope,
            json={
                "stem": "查询前10名",
                "answer": "SELECT * FROM s LIMIT 10;",
                "explanation": "使用 LIMIT",
                "type": "qa",
                "subtype": "sql_query",
                "language": "sql",
                "section": "（四）查询分析题",
            },
        ).json()

        # Draw with hide_answers=true includes subtype & language, leaks no answer/explanation
        draw = client.get(
            "/api/quiz",
            params={**scope, "types": "code,qa", "hide_answers": "true", "all_questions": "true"},
        ).json()
        assert len(draw["items"]) == 2
        for item in draw["items"]:
            assert "answer" not in item
            assert "explanation" not in item
            assert item["subtype"] in {"programming", "sql_query"}
            assert item["language"] in {"c", "sql"}

        # Reject >20,000 char text_answer explicitly (no silent truncation)
        too_long = "x" * 20001
        r_long = client.post(
            "/api/simulations",
            json={
                **scope,
                "submission_id": "sub-too-long",
                "question_ids": [q_code["id"]],
                "question_versions": {str(q_code["id"]): q_code["revision"]},
                "text_answers": {str(q_code["id"]): too_long},
                "duration_seconds": 10,
            },
        )
        assert r_long.status_code == 400

        # Submit structured JSON verbatim (<=20,000 chars)
        structured = json.dumps(
            {"v": 1, "subtype": "sql_query", "data": {"sql": "SELECT id FROM s;", "analysis": "按主键"}},
            ensure_ascii=False,
        )
        payload = {
            "submission_id": "sub-code-sql-1",
            **scope,
            "question_ids": [q_code["id"], q_sql["id"]],
            "question_versions": {
                str(q_code["id"]): q_code["revision"],
                str(q_sql["id"]): q_sql["revision"],
            },
            "text_answers": {
                str(q_code["id"]): "void bubbleSort() { /* ok */ }",
                str(q_sql["id"]): structured,
            },
            "duration_seconds": 120,
        }
        r1 = client.post("/api/simulations", json=payload)
        assert r1.status_code == 201, r1.text
        sim = r1.json()
        assert sim["total"] == 2
        assert sim["pending_count"] == 2
        items_by_qid = {i["question_id"]: i for i in sim["items"]}
        assert items_by_qid[q_code["id"]]["subtype"] == "programming"
        assert items_by_qid[q_code["id"]]["language"] == "c"
        assert items_by_qid[q_sql["id"]]["subtype"] == "sql_query"
        assert items_by_qid[q_sql["id"]]["language"] == "sql"
        assert items_by_qid[q_sql["id"]]["given_text"] == structured

        # Duplicate submit is idempotent
        r_dup = client.post("/api/simulations", json=payload)
        assert r_dup.status_code == 201
        assert r_dup.json()["id"] == sim["id"]

        # Self-grade code question once (attempts = 1), then re-grade (attempts stays 1!)
        r_g1 = client.post(
            f"/api/simulations/{sim['id']}/self-grade",
            json={"question_id": q_code["id"], "is_correct": True},
        )
        assert r_g1.status_code == 200
        assert r_g1.json()["correct_count"] == 1
        assert r_g1.json()["pending_count"] == 1

        r_g2 = client.post(
            f"/api/simulations/{sim['id']}/self-grade",
            json={"question_id": q_code["id"], "is_correct": False},
        )
        assert r_g2.status_code == 200
        assert r_g2.json()["correct_count"] == 0

        q_state = client.get("/api/questions", params={**scope, "type": "code"}).json()["items"][0]["state"]
        assert q_state["attempts"] == 1
        assert q_state["wrong"] == 1
        assert q_state["correct"] == 0

        # Modify original live question -> historical simulation snapshot MUST remain immutable!
        r_edit = client.patch(
            f"/api/questions/{q_code['id']}",
            json={
                "stem": "已改写的题干",
                "answer": "NEW ANSWER",
                "type": "qa",
                "subtype": "short_answer",
                "language": "text",
            },
        )
        assert r_edit.status_code == 200

        hist = client.get(f"/api/simulations/{sim['id']}").json()
        hist_item = next(i for i in hist["items"] if i["question_id"] == q_code["id"])
        assert hist_item["stem"] == "编写冒泡排序"
        assert hist_item["type"] == "code"
        assert hist_item["subtype"] == "programming"
        assert hist_item["language"] == "c"
        assert hist_item["answer"] == "void bubbleSort(){}"
