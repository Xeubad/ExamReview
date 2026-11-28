"""题目检索、增删改、抽题、导出与分类树。"""

import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from ..auth import require_token
from ..config import SEARCH_LIMIT
from ..db import get_db
from ..schemas import CopyQuestionsIn, QuestionIn, TaxonomyIn, TaxonomyNodeIn
from ..services.importer import DUPLICATE_REASON, MAX_SKIPPED_ITEMS, SKIPPED_STEM_PREVIEW
from ..services.questions import (
    QUESTION_TYPES,
    QuestionError,
    check_scope,
    insert_question,
    normalize_question,
    serialize_question,
)

router = APIRouter(prefix="/api", tags=["questions"], dependencies=[Depends(require_token)])

_TAXONOMY = {
    "subjects": ("subjects", "subject_id"),
    "terms": ("terms", "term_id"),
    "phases": ("phases", "phase_id"),
}


def _like_escape(s: str) -> str:
    """转义 LIKE 通配符，防止用户输 %/_ 时意外全匹配。"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/taxonomy")
def taxonomy(conn=Depends(get_db)):
    """返回 科目 → 学期 → 阶段 树，前端级联下拉用。"""
    subjects = [dict(r) for r in conn.execute("SELECT s.*, (SELECT COUNT(*) FROM questions q WHERE q.subject_id = s.id) AS question_count FROM subjects s ORDER BY s.name")]
    terms = [dict(r) for r in conn.execute("SELECT t.*, (SELECT COUNT(*) FROM questions q WHERE q.term_id = t.id) AS question_count FROM terms t ORDER BY t.name")]
    phases = [dict(r) for r in conn.execute("SELECT p.*, (SELECT COUNT(*) FROM questions q WHERE q.phase_id = p.id) AS question_count FROM phases p ORDER BY p.name")]
    return {"subjects": subjects, "terms": terms, "phases": phases}


@router.post("/taxonomy", status_code=201)
def create_taxonomy(body: TaxonomyIn | TaxonomyNodeIn, conn=Depends(get_db)):
    if isinstance(body, TaxonomyNodeIn):
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="名称不能为空")
        table = {"subject": "subjects", "term": "terms", "phase": "phases"}[body.kind]
        if body.kind == "subject":
            conn.execute("INSERT INTO subjects(name) VALUES (?) ON CONFLICT(name) DO NOTHING", (name,))
            row = conn.execute("SELECT id FROM subjects WHERE name=?", (name,)).fetchone()
        else:
            parent_table, parent_column = {"term": ("subjects", "subject_id"), "phase": ("terms", "term_id")}[body.kind]
            if not conn.execute(f"SELECT 1 FROM {parent_table} WHERE id=?", (body.parent_id,)).fetchone():
                raise HTTPException(status_code=404, detail="上级分类不存在")
            conn.execute(f"INSERT INTO {table}({parent_column},name) VALUES (?,?) ON CONFLICT({parent_column},name) DO NOTHING", (body.parent_id, name))
            row = conn.execute(f"SELECT id FROM {table} WHERE {parent_column}=? AND name=?", (body.parent_id, name)).fetchone()
        conn.commit()
        return {"id": row[0], "kind": body.kind, "name": name}
    subject, term, phase = (body.subject.strip(), body.term.strip(), body.phase.strip())
    if not all((subject, term, phase)):
        raise HTTPException(status_code=400, detail="科目、学期和阶段不能为空")
    try:
        conn.execute("INSERT INTO subjects(name) VALUES (?) ON CONFLICT(name) DO NOTHING", (subject,))
        sid = conn.execute("SELECT id FROM subjects WHERE name = ?", (subject,)).fetchone()[0]
        conn.execute("INSERT INTO terms(subject_id, name) VALUES (?, ?) ON CONFLICT(subject_id, name) DO NOTHING", (sid, term))
        tid = conn.execute("SELECT id FROM terms WHERE subject_id = ? AND name = ?", (sid, term)).fetchone()[0]
        conn.execute("INSERT INTO phases(term_id, name) VALUES (?, ?) ON CONFLICT(term_id, name) DO NOTHING", (tid, phase))
        pid = conn.execute("SELECT id FROM phases WHERE term_id = ? AND name = ?", (tid, phase)).fetchone()[0]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"subject_id": sid, "term_id": tid, "phase_id": pid}


@router.delete("/taxonomy/{kind}/{item_id}")
def delete_taxonomy(kind: str, item_id: int, force: bool = False, conn=Depends(get_db)):
    if kind not in _TAXONOMY:
        raise HTTPException(status_code=400, detail="未知分类类型")
    table, column = _TAXONOMY[kind]
    row = conn.execute(f"SELECT name FROM {table} WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="分类不存在")
    count = conn.execute(
        f"SELECT COUNT(*) FROM questions WHERE {column} = ?", (item_id,)
    ).fetchone()[0]
    if count and not force:
        raise HTTPException(
            status_code=409,
            detail=f"该分类下还有 {count} 道题目，确认删除请传入 force=true",
        )
    try:
        conn.execute(f"DELETE FROM questions WHERE {column} = ?", (item_id,))
        conn.execute(f"DELETE FROM {table} WHERE id = ?", (item_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"deleted_questions": count}


@router.get("/questions")
def search(
    subject_id: int = Query(..., description="科目 id"),
    term_id: int = Query(..., description="学期 id"),
    phase_id: int = Query(..., description="阶段 id"),
    q: str = Query("", max_length=500, description="关键词，模糊匹配题目、答案或选项"),
    type: str = Query("", max_length=20, description="题型过滤"),
    limit: int = Query(SEARCH_LIMIT, ge=1, le=200),
    offset: int = Query(0, ge=0),
    conn=Depends(get_db),
):
    sql = (
        "SELECT * FROM questions"
        " WHERE subject_id = ? AND term_id = ? AND phase_id = ?"
    )
    params: list = [subject_id, term_id, phase_id]
    if type:
        if type not in QUESTION_TYPES:
            raise HTTPException(status_code=400, detail="未知题型")
        sql += " AND type = ?"
        params.append(type)
    words = q.split()
    if len(words) > 20:
        raise HTTPException(status_code=400, detail="关键词最多 20 个")
    for word in words:
        pat = f"%{_like_escape(word)}%"
        sql += (
            " AND (stem LIKE ? ESCAPE '\\' OR answer LIKE ? ESCAPE '\\'"
            " OR options LIKE ? ESCAPE '\\')"
        )
        params += [pat, pat, pat]
    total = conn.execute(
        "SELECT COUNT(*) FROM (" + sql + ")", params
    ).fetchone()[0]
    sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
    params += [limit, offset]
    rows = [serialize_question(r) for r in conn.execute(sql, params)]
    return {"total": total, "items": rows}


@router.post("/questions", status_code=201)
def add_question(
    body: QuestionIn,
    subject_id: int,
    term_id: int,
    phase_id: int,
    conn=Depends(get_db),
):
    try:
        normalized = normalize_question(
            stem=body.stem,
            answer=body.answer,
            type=body.type,
            options=[o.model_dump() for o in body.options] if body.options else None,
            answer_ids=body.answer_ids,
        )
    except QuestionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        check_scope(conn, subject_id, term_id, phase_id)
        qid = insert_question(conn, normalized, subject_id, term_id, phase_id)
        conn.commit()
    except ValueError as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail="题干已存在（去重命中）") from exc
    if qid is None:
        raise HTTPException(status_code=409, detail="题干已存在（去重命中）")
    row = conn.execute("SELECT * FROM questions WHERE id = ?", (qid,)).fetchone()
    return serialize_question(row)


@router.post("/questions/copy")
def copy_questions(body: CopyQuestionsIn, conn=Depends(get_db)):
    """把若干题目复制到目标范围；复制出的题目不带进度、错题和模拟记录。"""
    ids = list(dict.fromkeys(body.question_ids))
    try:
        check_scope(conn, body.subject_id, body.term_id, body.phase_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    placeholders = ",".join("?" for _ in ids)
    rows = {
        row["id"]: row
        for row in conn.execute(
            f"SELECT * FROM questions WHERE id IN ({placeholders})", ids
        )
    }
    missing = [qid for qid in ids if qid not in rows]
    if missing:
        preview = "、".join(str(qid) for qid in missing[:5])
        raise HTTPException(status_code=404, detail=f"题目不存在：{preview}")
    copied = 0
    skipped_items: list[dict] = []
    for index, qid in enumerate(ids, start=1):
        row = rows[qid]
        normalized = normalize_question(
            stem=row["stem"],
            answer=row["answer"],
            type=row["type"],
            options=json.loads(row["options"]) if row["options"] else None,
            answer_ids=json.loads(row["answer_ids"]) if row["answer_ids"] else None,
        )
        new_id = insert_question(conn, normalized, body.subject_id, body.term_id, body.phase_id)
        if new_id is None:
            skipped_items.append(
                {
                    "index": index,
                    "stem": normalized["stem"][:SKIPPED_STEM_PREVIEW],
                    "reason": DUPLICATE_REASON,
                }
            )
        else:
            copied += 1
    conn.commit()
    return {
        "copied": copied,
        "skipped": len(ids) - copied,
        "skipped_items": skipped_items[:MAX_SKIPPED_ITEMS],
    }


@router.patch("/questions/{question_id}")
def update_question(question_id: int, body: QuestionIn, conn=Depends(get_db)):
    existing = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="题目不存在")
    try:
        normalized = normalize_question(
            stem=body.stem,
            answer=body.answer,
            type=body.type,
            options=[o.model_dump() for o in body.options] if body.options else None,
            answer_ids=body.answer_ids,
        )
        from ..services.importer import stem_hash

        conn.execute(
            "UPDATE questions SET stem = ?, answer = ?, type = ?, options = ?,"
            " answer_ids = ?, stem_hash = ?, revision = lower(hex(randomblob(16))) WHERE id = ?",
            (
                normalized["stem"],
                normalized["answer"],
                normalized["type"],
                normalized["options"],
                normalized["answer_ids"],
                stem_hash(normalized["stem"]),
                question_id,
            ),
        )
        conn.commit()
    except QuestionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail="题干已存在（去重命中）") from exc
    row = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    return serialize_question(row)


@router.delete("/questions")
def clear_questions(
    subject_id: int = Query(...),
    term_id: int = Query(...),
    phase_id: int = Query(...),
    force: bool = Query(False),
    conn=Depends(get_db),
):
    try:
        check_scope(conn, subject_id, term_id, phase_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not force:
        raise HTTPException(status_code=409, detail="清空当前范围需要确认 force=true")
    with conn:
        cursor = conn.execute(
            "DELETE FROM questions WHERE subject_id=? AND term_id=? AND phase_id=?",
            (subject_id, term_id, phase_id),
        )
    return {"deleted_questions": cursor.rowcount}


@router.delete("/questions/{question_id}", status_code=204)
def delete_question(question_id: int, conn=Depends(get_db)):
    cur = conn.execute("DELETE FROM questions WHERE id = ?", (question_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="题目不存在")
    return None


@router.get("/quiz")
def quiz(
    subject_id: int = Query(...),
    term_id: int = Query(...),
    phase_id: int = Query(...),
    types: str = Query(",".join(QUESTION_TYPES), description="逗号分隔的题型"),
    count: int = Query(20, ge=1, le=200),
    mode: str = Query("random", description="random / sequential / wrong / unseen"),
    conn=Depends(get_db),
):
    selected = [t.strip() for t in types.split(",") if t.strip()]
    if not selected or any(t not in QUESTION_TYPES for t in selected):
        raise HTTPException(status_code=400, detail="题型不合法")
    if mode not in ("random", "sequential", "wrong", "unseen"):
        raise HTTPException(status_code=400, detail="抽题模式不合法")
    placeholders = ",".join("?" for _ in selected)
    sql = (
        "SELECT q.* FROM questions q"
        f" WHERE q.subject_id = ? AND q.term_id = ? AND q.phase_id = ? AND q.type IN ({placeholders})"
    )
    params: list = [subject_id, term_id, phase_id, *selected]
    if mode == "wrong":
        sql += (
            " AND EXISTS (SELECT 1 FROM question_progress p WHERE p.question_id = q.id"
            " AND p.wrong > 0 AND p.mastered = 0)"
        )
    elif mode == "unseen":
        sql += (
            " AND NOT EXISTS (SELECT 1 FROM question_progress p WHERE p.question_id = q.id"
            " AND p.attempts > 0)"
        )
    available = conn.execute("SELECT COUNT(*) FROM (" + sql + ")", params).fetchone()[0]
    order = " ORDER BY q.id ASC" if mode == "sequential" else " ORDER BY RANDOM()"
    rows = [serialize_question(r) for r in conn.execute(sql + order + " LIMIT ?", params + [count])]
    return {"items": rows, "available": available, "mode": mode, "types": selected}


def _export_row(row) -> dict:
    data = serialize_question(row)
    item = {"stem": data["stem"], "answer": data["answer"], "type": data["type"]}
    if data["type"] != "qa":
        item["options"] = data["options"]
        item["answer_ids"] = data["answer_ids"]
    return item


@router.get("/export")
def export_questions(
    subject_id: int | None = Query(None),
    term_id: int | None = Query(None),
    phase_id: int | None = Query(None),
    conn=Depends(get_db),
):
    provided = [v for v in (subject_id, term_id, phase_id) if v is not None]
    if provided and len(provided) != 3:
        raise HTTPException(status_code=400, detail="导出范围需同时提供科目、学期和阶段")
    sql, params = "SELECT * FROM questions", []
    if provided:
        sql += " WHERE subject_id = ? AND term_id = ? AND phase_id = ?"
        params = [subject_id, term_id, phase_id]
    sql += " ORDER BY id ASC"
    payload = {"questions": [_export_row(r) for r in conn.execute(sql, params)]}
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="exam-questions.json"'},
    )
