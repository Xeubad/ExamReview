"""模拟测试：抽题、判分、快照与历史。"""

import json

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth import require_user
from ..db import get_db, transaction
from ..schemas import SimulationGradeIn, SimulationIn
from ..services.questions import (
    ALLOWED_LANGUAGES,
    ALLOWED_SUBTYPES,
    check_scope,
    grade,
    infer_language,
    infer_subtype,
    serialize_question,
)

router = APIRouter(prefix="/api", tags=["simulations"], dependencies=[Depends(require_user)])

# 模拟测试收录客观题与主观题（含编程与操作题，交卷后按主观题自评）。
SIMULATION_TYPES = ("single", "multiple", "judgment", "fill", "qa", "code")
SUBJECTIVE_TYPES = ("fill", "qa", "code")
MAX_GIVEN_TEXT = 20000


def _json_list(raw: str | None) -> list:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _load_items(conn, simulation_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM simulation_items WHERE simulation_id = ? ORDER BY id ASC", (simulation_id,)
    )
    items = []
    for row in rows:
        graded = row["self_graded"]
        qtype = (row["type"] or "qa").strip().lower()
        row_keys = row.keys()
        raw_sub = row["subtype"] if "subtype" in row_keys else ""
        sub = raw_sub.strip().lower() if isinstance(raw_sub, str) else ""
        allowed = ALLOWED_SUBTYPES.get(qtype, ())
        if not allowed:
            safe_sub = ""
        elif sub not in allowed:
            safe_sub = infer_subtype(qtype, "")
        else:
            safe_sub = sub
        raw_lang = row["language"] if "language" in row_keys else ""
        lang = raw_lang.strip().lower() if isinstance(raw_lang, str) else ""
        safe_lang = lang if lang in ALLOWED_LANGUAGES else infer_language(qtype, safe_sub, "")
        item = {
            "question_id": row["question_id"],
            "stem": row["stem"],
            "type": row["type"],
            "subtype": safe_sub,
            "language": safe_lang,
            "options": json.loads(row["options"] or "[]"),
            "answer_ids": json.loads(row["answer_ids"] or "[]"),
            "answer_ids_given": json.loads(row["answer_ids_given"] or "[]"),
            "answer": row["answer"] or "",
            "given_text": row["given_text"] or "",
            "explanation": row["explanation"] or "",
            "images": _json_list(row["images"]),
            "tables": _json_list(row["tables"]),
            # 旧成绩没有 self_graded 列，按题型推断：客观题早已判分
            "self_graded": bool(graded) if graded is not None else row["type"] not in SUBJECTIVE_TYPES,
            "is_correct": bool(row["is_correct"]),
        }
        items.append(item)
    return items


def _load(conn, simulation_id: int, user_id: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM simulations WHERE id = ? AND user_id = ?", (simulation_id, user_id)
    ).fetchone()
    if not row:
        return None
    items = _load_items(conn, simulation_id)
    return {
        "id": row["id"],
        "branch_id": row["branch_id"],
        "year_id": row["year_id"],
        "phase_id": row["phase_id"],
        "total": row["total"],
        "correct_count": row["correct_count"],
        "incorrect_count": row["total"] - row["correct_count"],
        "score": row["score"],
        "duration_seconds": row["duration_seconds"],
        "created_at": row["created_at"],
        "pending_count": sum(1 for item in items if not item["self_graded"]),
        "items": items,
    }


@router.post("/simulations", status_code=201)
def create_simulation(body: SimulationIn, user=Depends(require_user), conn=Depends(get_db)):
    # 同一张试卷重试（包括网络断开后刷新）只落一次成绩与进度。
    with transaction(conn, immediate=True):
        if body.submission_id:
            previous = conn.execute(
                "SELECT id FROM simulations WHERE submission_id=? AND user_id=?",
                (body.submission_id, user["id"]),
            ).fetchone()
            if previous:
                return _load(conn, previous[0], user["id"])
        ids = list(dict.fromkeys(body.question_ids))
        placeholders = ",".join("?" for _ in ids)
        rows = {
            row["id"]: row
            for row in conn.execute(
                f"SELECT * FROM questions WHERE id IN ({placeholders})", ids
            )
        }
        if len(rows) != len(ids):
            raise HTTPException(status_code=404, detail="部分题目不存在")
        try:
            check_scope(conn, body.branch_id, body.year_id, body.phase_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if any((row["branch_id"], row["year_id"], row["phase_id"]) != (body.branch_id, body.year_id, body.phase_id) for row in rows.values()):
            raise HTTPException(status_code=400, detail="试卷题目不属于所选范围")
        # 客观题自动判分；填空题、问答题收文本作答，交卷后在成绩页自评
        selected = [rows[i] for i in ids if rows[i]["type"] in SIMULATION_TYPES]
        if not selected:
            raise HTTPException(status_code=400, detail="所选范围没有可用于模拟测试的题目")
        if any(body.question_versions.get(str(row["id"])) != row["revision"] for row in selected):
            raise HTTPException(status_code=409, detail="题库已发生变化，请放弃本场并重新开始考试")
        cur = conn.execute(
            "INSERT INTO simulations"
            " (user_id, branch_id, year_id, phase_id, total, correct_count, score, duration_seconds, submission_id)"
            " VALUES (?, ?, ?, ?, ?, 0, 0, ?, ?)",
            (user["id"], body.branch_id, body.year_id, body.phase_id, len(selected), body.duration_seconds, body.submission_id),
        )
        simulation_id = cur.lastrowid
        correct = 0
        progress_hits: dict[int, tuple[int, int]] = {}
        for row in selected:
            data = serialize_question(row)
            given = body.answers.get(str(row["id"]), [])
            subjective = data["type"] in SUBJECTIVE_TYPES
            raw_given_text = body.text_answers.get(str(row["id"]), "")
            if raw_given_text is None:
                raw_given_text = ""
            if not isinstance(raw_given_text, str):
                raise HTTPException(status_code=400, detail="作答文本必须是字符串")
            if len(raw_given_text) > MAX_GIVEN_TEXT:
                raise HTTPException(status_code=400, detail=f"作答文本不能超过 {MAX_GIVEN_TEXT} 字符")
            given_text = raw_given_text
            is_correct = False if subjective else bool(grade(row, given))
            correct += int(is_correct)
            conn.execute(
                "INSERT INTO simulation_items"
                " (simulation_id, question_id, stem, type, subtype, language, options, answer_ids,"
                "  answer_ids_given, answer, given_text, explanation, images, tables, self_graded, is_correct)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    simulation_id,
                    row["id"],
                    data["stem"],
                    data["type"],
                    data.get("subtype", ""),
                    data.get("language", ""),
                    json.dumps(data["options"], ensure_ascii=False),
                    json.dumps(data["answer_ids"], ensure_ascii=False),
                    json.dumps(given, ensure_ascii=False),
                    data["answer"],
                    given_text if subjective else "",
                    data.get("explanation", ""),
                    json.dumps(data.get("images", []), ensure_ascii=False),
                    json.dumps(data.get("tables", []), ensure_ascii=False),
                    0 if subjective else 1,
                    int(is_correct),
                ),
            )
            # 主观题等自评时再记进度，否则会把「还没看答案」算成答错
            if not subjective:
                progress_hits[row["id"]] = (int(is_correct), 0 if is_correct else 1)
        score = round(correct * 100 / len(selected), 1)
        conn.execute(
            "UPDATE simulations SET correct_count = ?, score = ? WHERE id = ?",
            (correct, score, simulation_id),
        )
        for question_id, (c, w) in progress_hits.items():
            conn.execute(
                "INSERT INTO question_progress"
                " (user_id, question_id, attempts, correct, wrong, last_correct, mastered, last_answered_at)"
                " VALUES (?, ?, 1, ?, ?, ?, 0, datetime('now'))"
                " ON CONFLICT(user_id, question_id) DO UPDATE SET"
                " attempts = attempts + 1,"
                " correct = correct + excluded.correct,"
                " wrong = wrong + excluded.wrong,"
                " last_correct = excluded.last_correct,"
                " mastered = CASE WHEN excluded.last_correct = 0 THEN 0 ELSE mastered END,"
                " last_answered_at = excluded.last_answered_at",
                (user["id"], question_id, c, w, c),
            )
        conn.execute(
            "INSERT INTO practice_daily(user_id,day,attempts) VALUES (?,date('now'),?)"
            " ON CONFLICT(user_id,day) DO UPDATE SET attempts=attempts+excluded.attempts",
            (user["id"], len(selected)),
        )
    return _load(conn, simulation_id, user["id"])


@router.get("/simulations")
def list_simulations(
    branch_id: int | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user=Depends(require_user),
    conn=Depends(get_db),
):
    where, params = " WHERE user_id = ?", [user["id"]]
    if branch_id is not None:
        where += " AND branch_id = ?"
        params.append(branch_id)
    total = conn.execute("SELECT COUNT(*) FROM simulations" + where, params).fetchone()[0]
    rows = conn.execute(
        "SELECT id, branch_id, year_id, phase_id, total, correct_count, score,"
        " duration_seconds, created_at FROM simulations"
        + where
        + " ORDER BY id DESC LIMIT ? OFFSET ?",
        params + [limit, offset],
    )
    items = []
    for row in rows:
        item = dict(row)
        item["incorrect_count"] = row["total"] - row["correct_count"]
        items.append(item)
    return {"total": total, "items": items}


@router.get("/simulations/{simulation_id}")
def get_simulation(simulation_id: int, user=Depends(require_user), conn=Depends(get_db)):
    data = _load(conn, simulation_id, user["id"])
    if not data:
        raise HTTPException(status_code=404, detail="成绩不存在")
    return data


@router.post("/simulations/{simulation_id}/self-grade")
def self_grade_simulation(
    simulation_id: int,
    body: SimulationGradeIn,
    user=Depends(require_user),
    conn=Depends(get_db),
):
    """主观题自评：交卷后逐题标记对错，重算成绩并补记学习进度。"""
    with transaction(conn, immediate=True):
        sim = conn.execute(
            "SELECT id, total FROM simulations WHERE id = ? AND user_id = ?",
            (simulation_id, user["id"]),
        ).fetchone()
        if not sim:
            raise HTTPException(status_code=404, detail="成绩不存在")
        item = conn.execute(
            "SELECT * FROM simulation_items WHERE simulation_id = ? AND question_id = ?",
            (simulation_id, body.question_id),
        ).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail="这场考试没有这道题")
        if item["type"] not in SUBJECTIVE_TYPES:
            raise HTTPException(status_code=400, detail="只有填空题、问答题和编程题需要自评")
        was_graded = bool(item["self_graded"])
        was_correct = bool(item["is_correct"])
        conn.execute(
            "UPDATE simulation_items SET is_correct = ?, self_graded = 1 WHERE id = ?",
            (int(body.is_correct), item["id"]),
        )
        correct = conn.execute(
            "SELECT COUNT(*) FROM simulation_items"
            " WHERE simulation_id = ? AND self_graded = 1 AND is_correct = 1",
            (simulation_id,),
        ).fetchone()[0]
        score = round(correct * 100 / sim["total"], 1) if sim["total"] else 0.0
        conn.execute(
            "UPDATE simulations SET correct_count = ?, score = ? WHERE id = ?",
            (correct, score, simulation_id),
        )
        if item["question_id"] is not None and (not was_graded or was_correct != body.is_correct):
            if not was_graded:
                conn.execute(
                    "INSERT INTO question_progress"
                    " (user_id, question_id, attempts, correct, wrong, last_correct, mastered, last_answered_at)"
                    " VALUES (?, ?, 1, ?, ?, ?, 0, datetime('now'))"
                    " ON CONFLICT(user_id, question_id) DO UPDATE SET"
                    " attempts = attempts + 1,"
                    " correct = correct + excluded.correct,"
                    " wrong = wrong + excluded.wrong,"
                    " last_correct = excluded.last_correct,"
                    " mastered = CASE WHEN excluded.last_correct = 0 THEN 0 ELSE mastered END,"
                    " last_answered_at = excluded.last_answered_at",
                    (
                        user["id"],
                        item["question_id"],
                        int(body.is_correct),
                        0 if body.is_correct else 1,
                        int(body.is_correct),
                    ),
                )
            else:
                # 改判只调整差量，不重复计入作答次数
                delta = int(body.is_correct) - int(was_correct)
                conn.execute(
                    "UPDATE question_progress SET"
                    " correct = MAX(0, correct + ?),"
                    " wrong = MAX(0, wrong - ?),"
                    " last_correct = ?,"
                    " mastered = CASE WHEN ? = 0 THEN 0 ELSE mastered END,"
                    " last_answered_at = datetime('now')"
                    " WHERE user_id = ? AND question_id = ?",
                    (delta, delta, int(body.is_correct), int(body.is_correct), user["id"], item["question_id"]),
                )
    return _load(conn, simulation_id, user["id"])


@router.delete("/simulations/{simulation_id}", status_code=204)
def delete_simulation(simulation_id: int, user=Depends(require_user), conn=Depends(get_db)):
    with transaction(conn):
        cur = conn.execute(
            "DELETE FROM simulations WHERE id = ? AND user_id = ?", (simulation_id, user["id"])
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="成绩不存在")
    return None
