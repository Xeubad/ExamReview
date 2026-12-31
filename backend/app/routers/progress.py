"""答题记录、错题本与学习统计。"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth import require_user
from ..db import get_db, transaction
from ..schemas import AnswerIn, FlagIn, MasteredIn, ReviewIn
from ..services.questions import (
    ALLOWED_SUBTYPES,
    QUESTION_TYPES,
    check_scope,
    grade,
    infer_subtype,
    progress_dict,
    serialize_question,
)

ALL_SUBTYPES = tuple(sub for subs in ALLOWED_SUBTYPES.values() for sub in subs)


def _effective_subtype(qtype: str, subtype: str | None, section: str | None = "") -> str:
    main_type = (qtype or "qa").strip().lower()
    allowed = ALLOWED_SUBTYPES.get(main_type, ())
    if not allowed:
        return ""
    raw = (subtype or "").strip().lower() if isinstance(subtype, str) else ""
    if raw in allowed:
        return raw
    return infer_subtype(main_type, section or "")

router = APIRouter(prefix="/api", tags=["progress"], dependencies=[Depends(require_user)])


MAX_GIVEN_TEXT = 20000


@router.post("/progress")
def record_answer(body: AnswerIn, user=Depends(require_user), conn=Depends(get_db)):
    if body.given_text is not None and len(body.given_text) > MAX_GIVEN_TEXT:
        raise HTTPException(status_code=400, detail=f"作答文本不能超过 {MAX_GIVEN_TEXT} 字符")
    question = conn.execute("SELECT * FROM questions WHERE id = ?", (body.question_id,)).fetchone()
    if not question:
        raise HTTPException(status_code=404, detail="题目不存在")
    result = grade(question, body.answer_ids)
    if result is None:
        if body.is_correct is None:
            raise HTTPException(status_code=400, detail="主观题需要自评 is_correct")
        result = bool(body.is_correct)
    correct, wrong = (1, 0) if result else (0, 1)
    given_text = body.given_text
    initial_given_text = given_text if given_text is not None else ""
    with transaction(conn):
        conn.execute(
            "INSERT INTO question_progress"
            " (user_id, question_id, attempts, correct, wrong, last_correct, mastered, last_answered_at, last_given_text)"
            " VALUES (?, ?, 1, ?, ?, ?, 0, datetime('now'), ?)"
            " ON CONFLICT(user_id, question_id) DO UPDATE SET"
            " attempts = attempts + 1,"
            " correct = correct + excluded.correct,"
            " wrong = wrong + excluded.wrong,"
            " last_correct = excluded.last_correct,"
            " mastered = CASE WHEN excluded.last_correct = 0 THEN 0 ELSE mastered END,"
            " last_answered_at = excluded.last_answered_at,"
            " last_given_text = CASE WHEN ? IS NOT NULL THEN ? ELSE question_progress.last_given_text END",
            (
                user["id"],
                body.question_id,
                correct,
                wrong,
                correct,
                initial_given_text,
                given_text,
                initial_given_text,
            ),
        )
        conn.execute(
            "INSERT INTO practice_daily(user_id,day,attempts) VALUES (?,date('now'),1)"
            " ON CONFLICT(user_id,day) DO UPDATE SET attempts=attempts+1",
            (user["id"],),
        )
    row = conn.execute(
        "SELECT * FROM question_progress WHERE user_id = ? AND question_id = ?",
        (user["id"], body.question_id),
    ).fetchone()
    data = serialize_question(question)
    return {
        "is_correct": bool(result),
        "answer_ids": data["answer_ids"],
        "progress": progress_dict(row),
    }


@router.post("/review")
def record_review(body: ReviewIn, user=Depends(require_user), conn=Depends(get_db)):
    """背题自评：只写 known，不动作答统计。"""
    if not conn.execute("SELECT 1 FROM questions WHERE id = ?", (body.question_id,)).fetchone():
        raise HTTPException(status_code=404, detail="题目不存在")
    with transaction(conn):
        conn.execute(
            "INSERT INTO question_progress (user_id, question_id, known, last_reviewed_at)"
            " VALUES (?, ?, ?, datetime('now'))"
            " ON CONFLICT(user_id, question_id) DO UPDATE SET"
            " known = excluded.known, last_reviewed_at = excluded.last_reviewed_at",
            (user["id"], body.question_id, int(body.known)),
        )
    row = conn.execute(
        "SELECT * FROM question_progress WHERE user_id = ? AND question_id = ?",
        (user["id"], body.question_id),
    ).fetchone()
    return {"question_id": body.question_id, "progress": progress_dict(row)}


@router.post("/questions/{question_id}/flag")
def set_flag(question_id: int, body: FlagIn, user=Depends(require_user), conn=Depends(get_db)):
    if not conn.execute("SELECT 1 FROM questions WHERE id = ?", (question_id,)).fetchone():
        raise HTTPException(status_code=404, detail="题目不存在")
    with transaction(conn):
        conn.execute(
            "INSERT INTO question_progress (user_id, question_id, flagged) VALUES (?, ?, ?)"
            " ON CONFLICT(user_id, question_id) DO UPDATE SET flagged = excluded.flagged",
            (user["id"], question_id, 1 if body.flagged else 0),
        )
    row = conn.execute(
        "SELECT * FROM question_progress WHERE user_id = ? AND question_id = ?",
        (user["id"], question_id),
    ).fetchone()
    return {"question_id": question_id, "progress": progress_dict(row)}


@router.get("/study/overview")
def study_overview(
    branch_id: int = Query(...),
    year_id: int = Query(...),
    phase_id: int = Query(...),
    user=Depends(require_user),
    conn=Depends(get_db),
):
    """当前范围的学习状态盘点。"""
    try:
        check_scope(conn, branch_id, year_id, phase_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    scope = " WHERE q.branch_id = ? AND q.year_id = ? AND q.phase_id = ?"
    params = [branch_id, year_id, phase_id]
    wrong_open = "(COALESCE(p.wrong, 0) > 0 AND COALESCE(p.mastered, 0) = 0)"
    row = conn.execute(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(p.known IS NULL), 0) AS unreviewed,"
        " COALESCE(SUM(p.known = 1), 0) AS known,"
        " COALESCE(SUM(p.known = 0), 0) AS unknown,"
        " COALESCE(SUM(p.flagged = 1), 0) AS flagged,"
        f" COALESCE(SUM({wrong_open}), 0) AS wrong_open,"
        " COALESCE(SUM(p.correct), 0) AS correct,"
        " COALESCE(SUM(p.wrong), 0) AS wrong"
        " FROM questions q LEFT JOIN question_progress p"
        " ON p.question_id = q.id AND p.user_id = ?" + scope,
        [user["id"]] + params,
    ).fetchone()
    attempts = row["correct"] + row["wrong"]
    return {
        "total": row["total"],
        "unreviewed": row["unreviewed"],
        "known": row["known"],
        "unknown": row["unknown"],
        "flagged": row["flagged"],
        "wrong_open": row["wrong_open"],
        "attempts": attempts,
        "accuracy": round(row["correct"] * 100 / attempts, 1) if attempts else 0.0,
    }


def _summary(conn, user_id: int, where: str, params: list) -> dict:
    row = conn.execute(
        "SELECT COALESCE(SUM(p.attempts > 0), 0) AS answered, COALESCE(SUM(p.correct), 0) AS correct,"
        " COALESCE(SUM(p.wrong), 0) AS wrong, COALESCE(SUM(p.mastered), 0) AS mastered"
        " FROM question_progress p JOIN questions q ON q.id = p.question_id"
        " WHERE p.user_id = ?" + (where.replace(" WHERE", " AND", 1) if where else ""),
        [user_id] + params,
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
    branch_id: int | None = Query(None),
    year_id: int | None = Query(None),
    phase_id: int | None = Query(None),
    user=Depends(require_user),
    conn=Depends(get_db),
):
    where, params = "", []
    if any(v is not None for v in (branch_id, year_id, phase_id)):
        if not all(v is not None for v in (branch_id, year_id, phase_id)):
            raise HTTPException(status_code=400, detail="统计范围需同时提供学年、课程、班级和阶段")
        where = " WHERE q.branch_id = ? AND q.year_id = ? AND q.phase_id = ?"
        params = [branch_id, year_id, phase_id]
    overall = _summary(conn, user["id"], where, params)
    by_type = []
    for qtype in QUESTION_TYPES:
        type_where = where + (" AND" if where else " WHERE") + " q.type = ?"
        by_type.append({"type": qtype, **_summary(conn, user["id"], type_where, params + [qtype])})
    sub_rows = conn.execute(
        "SELECT q.type, q.subtype, q.section, p.attempts, p.correct, p.wrong, p.mastered"
        " FROM question_progress p JOIN questions q ON q.id = p.question_id"
        " WHERE p.user_id = ?" + (where.replace(" WHERE", " AND", 1) if where else ""),
        [user["id"]] + params,
    ).fetchall()
    sub_buckets = {
        sub: {"answered": 0, "correct": 0, "wrong": 0, "mastered": 0}
        for sub in ALL_SUBTYPES
    }
    for row in sub_rows:
        eff = _effective_subtype(row["type"], row["subtype"], row["section"])
        if not eff or eff not in sub_buckets:
            continue
        bucket = sub_buckets[eff]
        if (row["attempts"] or 0) > 0:
            bucket["answered"] += 1
        bucket["correct"] += row["correct"] or 0
        bucket["wrong"] += row["wrong"] or 0
        bucket["mastered"] += row["mastered"] or 0
    by_subtype = []
    for sub in ALL_SUBTYPES:
        b = sub_buckets[sub]
        attempts = b["correct"] + b["wrong"]
        by_subtype.append({
            "subtype": sub,
            "answered": b["answered"],
            "attempts": attempts,
            "correct": b["correct"],
            "wrong": b["wrong"],
            "mastered": b["mastered"],
            "accuracy": round(b["correct"] * 100 / attempts, 1) if attempts else 0.0,
        })
    return {"overall": overall, "by_type": by_type, "by_subtype": by_subtype}


@router.get("/wrong-questions")
def wrong_questions(
    mastered: bool = Query(False),
    branch_id: int = Query(...),
    year_id: int = Query(...),
    phase_id: int = Query(...),
    type: str = Query("", max_length=20),
    subtype: str = Query("", max_length=40),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user=Depends(require_user),
    conn=Depends(get_db),
):
    sql = (
        "SELECT q.*, p.attempts AS attempts, p.correct AS correct_count,"
        " p.wrong AS wrong_count, p.mastered AS mastered, p.last_answered_at,"
        " p.last_given_text AS last_given_text"
        " FROM questions q JOIN question_progress p ON p.question_id = q.id"
        " WHERE q.branch_id = ? AND q.year_id = ? AND q.phase_id = ?"
        " AND p.user_id = ? AND p.wrong > 0 AND p.mastered = ?"
    )
    params: list = [branch_id, year_id, phase_id, user["id"], int(mastered)]
    if type:
        sql += " AND q.type = ?"
        params.append(type)
    if subtype:
        clean_sub = subtype.strip().lower()
        if clean_sub not in ALL_SUBTYPES:
            raise HTTPException(status_code=400, detail="未知细分题型")
        if clean_sub == "code_general":
            sql += " AND (q.subtype = ? OR (q.subtype = '' AND q.type = 'code'))"
            params.append(clean_sub)
        elif clean_sub == "general":
            sql += " AND (q.subtype = ? OR (q.subtype = '' AND q.type = 'qa'))"
            params.append(clean_sub)
        else:
            sql += " AND q.subtype = ?"
            params.append(clean_sub)
    total = conn.execute("SELECT COUNT(*) FROM (" + sql + ")", params).fetchone()[0]
    rows = conn.execute(
        sql + " ORDER BY p.last_answered_at DESC, q.id DESC LIMIT ? OFFSET ?",
        params + [limit, offset],
    )
    items = []
    for row in rows:
        item = serialize_question(row)
        item["last_answered_at"] = row["last_answered_at"]
        item["last_given_text"] = row["last_given_text"] or ""
        item["wrong_count"] = row["wrong_count"]
        item["mastered"] = bool(row["mastered"])
        items.append(item)
    return {"total": total, "items": items}


@router.post("/wrong-questions/{question_id}/mastered")
def set_mastered(question_id: int, body: MasteredIn, user=Depends(require_user), conn=Depends(get_db)):
    if not conn.execute("SELECT 1 FROM questions WHERE id = ?", (question_id,)).fetchone():
        raise HTTPException(status_code=404, detail="题目不存在")
    with transaction(conn):
        conn.execute(
            "INSERT INTO question_progress (user_id, question_id, mastered) VALUES (?, ?, ?)"
            " ON CONFLICT(user_id, question_id) DO UPDATE SET mastered = excluded.mastered",
            (user["id"], question_id, 1 if body.mastered else 0),
        )
    return {"question_id": question_id, "mastered": body.mastered}


@router.get("/stats")
def stats(user=Depends(require_user), conn=Depends(get_db)):
    by_type = {
        row["type"]: row["count"]
        for row in conn.execute("SELECT type, COUNT(*) AS count FROM questions GROUP BY type")
    }
    for qtype in QUESTION_TYPES:
        by_type.setdefault(qtype, 0)
    by_subtype = {sub: 0 for sub in ALL_SUBTYPES}
    for row in conn.execute("SELECT type, subtype, section FROM questions"):
        eff = _effective_subtype(row["type"], row["subtype"], row["section"])
        if eff and eff in by_subtype:
            by_subtype[eff] += 1
    practice = _summary(conn, user["id"], "", [])
    simulations = conn.execute(
        "SELECT COUNT(*) AS count, COALESCE(AVG(score), 0) AS avg_score,"
        " COALESCE(MAX(score), 0) AS best_score FROM simulations WHERE user_id = ?",
        (user["id"],),
    ).fetchone()
    wrong_open = conn.execute(
        "SELECT COUNT(*) FROM question_progress WHERE user_id = ? AND wrong > 0 AND mastered = 0",
        (user["id"],),
    ).fetchone()[0]
    review = conn.execute(
        "SELECT COALESCE(SUM(known = 1), 0) AS known, COALESCE(SUM(known = 0), 0) AS unknown,"
        " COALESCE(SUM(flagged = 1), 0) AS flagged FROM question_progress WHERE user_id = ?",
        (user["id"],),
    ).fetchone()
    sim_by_day = {
        row["d"]: row["count"]
        for row in conn.execute(
            "SELECT substr(created_at, 1, 10) AS d, COUNT(*) AS count FROM simulations"
            " WHERE user_id = ? AND created_at >= date('now', '-6 days') GROUP BY d",
            (user["id"],),
        )
    }
    practice_by_day = {
        row["d"]: row["count"]
        for row in conn.execute(
            "SELECT day AS d, attempts AS count FROM practice_daily"
            " WHERE user_id = ? AND day >= date('now', '-6 days')",
            (user["id"],),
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
        "questions": {"total": sum(by_type.values()), "by_type": by_type, "by_subtype": by_subtype},
        "practice": practice,
        "simulations": {
            "count": simulations["count"],
            "average_score": round(simulations["avg_score"], 1),
            "best_score": simulations["best_score"],
        },
        "wrong_open": wrong_open,
        "review": {
            "reviewed": review["known"] + review["unknown"],
            "known": review["known"],
            "unknown": review["unknown"],
            "flagged": review["flagged"],
        },
        "activity": activity,
    }
