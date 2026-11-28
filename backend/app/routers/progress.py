"""答题记录、错题本与学习统计。"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth import require_token
from ..db import get_db
from ..schemas import AnswerIn, MasteredIn
from ..services.questions import grade, serialize_question

router = APIRouter(prefix="/api", tags=["progress"], dependencies=[Depends(require_token)])


def _progress_dict(row) -> dict:
    return {
        "attempts": row["attempts"],
        "correct": row["correct"],
        "wrong": row["wrong"],
        "last_correct": None if row["last_correct"] is None else bool(row["last_correct"]),
        "mastered": bool(row["mastered"]),
        "last_answered_at": row["last_answered_at"],
    }


@router.post("/progress")
def record_answer(body: AnswerIn, conn=Depends(get_db)):
    question = conn.execute("SELECT * FROM questions WHERE id = ?", (body.question_id,)).fetchone()
    if not question:
        raise HTTPException(status_code=404, detail="题目不存在")
    result = grade(question, body.answer_ids)
    if result is None:
        if body.is_correct is None:
            raise HTTPException(status_code=400, detail="问答题需要自评 is_correct")
        result = bool(body.is_correct)
    correct, wrong = (1, 0) if result else (0, 1)
    try:
        conn.execute(
            "INSERT INTO question_progress"
            " (question_id, attempts, correct, wrong, last_correct, mastered, last_answered_at)"
            " VALUES (?, 1, ?, ?, ?, 0, datetime('now'))"
            " ON CONFLICT(question_id) DO UPDATE SET"
            " attempts = attempts + 1,"
            " correct = correct + excluded.correct,"
            " wrong = wrong + excluded.wrong,"
            " last_correct = excluded.last_correct,"
            " mastered = CASE WHEN excluded.last_correct = 0 THEN 0 ELSE mastered END,"
            " last_answered_at = excluded.last_answered_at",
            (body.question_id, correct, wrong, correct),
        )
        conn.execute("INSERT INTO practice_daily(day,attempts) VALUES (date('now'),1) ON CONFLICT(day) DO UPDATE SET attempts=attempts+1")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    row = conn.execute(
        "SELECT * FROM question_progress WHERE question_id = ?", (body.question_id,)
    ).fetchone()
    data = serialize_question(question)
    return {
        "is_correct": bool(result),
        "answer_ids": data["answer_ids"],
        "progress": _progress_dict(row),
    }


def _summary(conn, where: str, params: list) -> dict:
    row = conn.execute(
        "SELECT COALESCE(SUM(p.attempts > 0), 0) AS answered, COALESCE(SUM(p.correct), 0) AS correct,"
        " COALESCE(SUM(p.wrong), 0) AS wrong, COALESCE(SUM(p.mastered), 0) AS mastered"
        " FROM question_progress p JOIN questions q ON q.id = p.question_id" + where,
        params,
    ).fetchone()
    attempts = row["correct"] + row["wrong"]
    return {
        "answered": row["answered"],
        "attempts": attempts,
        "correct": row["correct"],
        "wrong": row["wrong"],
        "mastered": row["mastered"],
        "accuracy": round(row["correct"] * 100 / attempts, 1) if attempts else 0.0,
    }


@router.get("/progress/summary")
def progress_summary(
    subject_id: int | None = Query(None),
    term_id: int | None = Query(None),
    phase_id: int | None = Query(None),
    conn=Depends(get_db),
):
    where, params = "", []
    if any(v is not None for v in (subject_id, term_id, phase_id)):
        if not all(v is not None for v in (subject_id, term_id, phase_id)):
            raise HTTPException(status_code=400, detail="统计范围需同时提供科目、学期和阶段")
        where = " WHERE q.subject_id = ? AND q.term_id = ? AND q.phase_id = ?"
        params = [subject_id, term_id, phase_id]
    overall = _summary(conn, where, params)
    by_type = []
    for qtype in ("qa", "single", "multiple", "judgment"):
        type_where = where + (" AND" if where else " WHERE") + " q.type = ?"
        by_type.append({"type": qtype, **_summary(conn, type_where, params + [qtype])})
    return {"overall": overall, "by_type": by_type}


@router.get("/wrong-questions")
def wrong_questions(
    mastered: bool = Query(False),
    subject_id: int = Query(...),
    term_id: int = Query(...),
    phase_id: int = Query(...),
    type: str = Query("", max_length=20),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    conn=Depends(get_db),
):
    sql = (
        "SELECT q.*, p.attempts AS attempts, p.correct AS correct_count,"
        " p.wrong AS wrong_count, p.mastered AS mastered, p.last_answered_at"
        " FROM questions q JOIN question_progress p ON p.question_id = q.id"
        " WHERE q.subject_id = ? AND q.term_id = ? AND q.phase_id = ?"
        " AND p.wrong > 0 AND p.mastered = ?"
    )
    params: list = [subject_id, term_id, phase_id, int(mastered)]
    if type:
        sql += " AND q.type = ?"
        params.append(type)
    total = conn.execute("SELECT COUNT(*) FROM (" + sql + ")", params).fetchone()[0]
    rows = conn.execute(
        sql + " ORDER BY p.last_answered_at DESC, q.id DESC LIMIT ? OFFSET ?",
        params + [limit, offset],
    )
    items = []
    for row in rows:
        item = serialize_question(row)
        item["last_answered_at"] = row["last_answered_at"]
        item["wrong_count"] = row["wrong_count"]
        item["mastered"] = bool(row["mastered"])
        items.append(item)
    return {"total": total, "items": items}


@router.post("/wrong-questions/{question_id}/mastered")
def set_mastered(question_id: int, body: MasteredIn, conn=Depends(get_db)):
    if not conn.execute("SELECT 1 FROM questions WHERE id = ?", (question_id,)).fetchone():
        raise HTTPException(status_code=404, detail="题目不存在")
    try:
        conn.execute(
            "INSERT INTO question_progress (question_id, mastered) VALUES (?, ?)"
            " ON CONFLICT(question_id) DO UPDATE SET mastered = excluded.mastered",
            (question_id, 1 if body.mastered else 0),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"question_id": question_id, "mastered": body.mastered}


@router.get("/stats")
def stats(conn=Depends(get_db)):
    by_type = {
        row["type"]: row["count"]
        for row in conn.execute("SELECT type, COUNT(*) AS count FROM questions GROUP BY type")
    }
    for qtype in ("qa", "single", "multiple", "judgment"):
        by_type.setdefault(qtype, 0)
    practice = _summary(conn, "", [])
    simulations = conn.execute(
        "SELECT COUNT(*) AS count, COALESCE(AVG(score), 0) AS avg_score,"
        " COALESCE(MAX(score), 0) AS best_score FROM simulations"
    ).fetchone()
    wrong_open = conn.execute(
        "SELECT COUNT(*) FROM question_progress WHERE wrong > 0 AND mastered = 0"
    ).fetchone()[0]
    sim_by_day = {
        row["d"]: row["count"]
        for row in conn.execute(
            "SELECT substr(created_at, 1, 10) AS d, COUNT(*) AS count FROM simulations"
            " WHERE created_at >= date('now', '-6 days') GROUP BY d"
        )
    }
    practice_by_day = {
        row["d"]: row["count"]
        for row in conn.execute(
            "SELECT day AS d, attempts AS count FROM practice_daily WHERE day >= date('now', '-6 days')"
        )
    }
    today = datetime.now(timezone.utc).date()
    activity = []
    for delta in range(6, -1, -1):
        day = (today - timedelta(days=delta)).isoformat()
        activity.append(
            {"date": day, "practice": practice_by_day.get(day, 0), "simulations": sim_by_day.get(day, 0)}
        )
    return {
        "questions": {"total": sum(by_type.values()), "by_type": by_type},
        "practice": practice,
        "simulations": {
            "count": simulations["count"],
            "average_score": round(simulations["avg_score"], 1),
            "best_score": simulations["best_score"],
        },
        "wrong_open": wrong_open,
        "activity": activity,
    }
