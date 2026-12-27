"""题目检索、增删改、抽题、导出与分类树。"""

import base64
import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from ..auth import require_admin, require_user
from ..config import SEARCH_LIMIT
from ..db import ensure_default_school, ensure_subject, get_db, transaction
from ..schemas import CopyQuestionsIn, MoveSubjectIn, QuestionIn, RenameIn, TaxonomyIn, TaxonomyNodeIn
from ..services.importer import DUPLICATE_REASON, MAX_SKIPPED_ITEMS, SKIPPED_STEM_PREVIEW
from ..services.questions import (
    CHOICE_TYPES,
    QUESTION_TYPES,
    QuestionError,
    attach_progress,
    check_scope,
    cond_flagged,
    cond_unknown,
    cond_unreviewed,
    cond_unseen,
    cond_wrong_open,
    insert_question,
    normalize_question,
    serialize_question,
)
from ..services.question_media import read_media, validate_media_content, validate_media_references

router = APIRouter(prefix="/api", tags=["questions"], dependencies=[Depends(require_user)])

_TAXONOMY = {
    "schools": ("schools", None),
    "classes": ("classes", None),
    "subjects": ("subjects", "subject_id"),
    "terms": ("terms", "term_id"),
    "phases": ("phases", "phase_id"),
}


def _like_escape(s: str) -> str:
    """转义 LIKE 通配符，防止用户输 %/_ 时意外全匹配。"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/taxonomy")
def taxonomy(conn=Depends(get_db)):
    """返回学校、班级和科目/学期/阶段，前端级联下拉用。"""
    schools = [dict(r) for r in conn.execute(
        "SELECT sc.*, (SELECT COUNT(*) FROM questions q JOIN subjects s ON q.subject_id = s.id"
        " WHERE s.school_id = sc.id) AS question_count FROM schools sc ORDER BY sc.name"
    )]
    classes = [dict(r) for r in conn.execute(
        "SELECT c.*, (SELECT COUNT(*) FROM questions q JOIN subjects s ON q.subject_id=s.id"
        " WHERE s.class_id=c.id) AS question_count FROM classes c ORDER BY c.name, c.id"
    )]
    subjects = [dict(r) for r in conn.execute("SELECT s.*, (SELECT COUNT(*) FROM questions q WHERE q.subject_id = s.id) AS question_count FROM subjects s ORDER BY s.name")]
    terms = [dict(r) for r in conn.execute("SELECT t.*, (SELECT COUNT(*) FROM questions q WHERE q.term_id = t.id) AS question_count FROM terms t ORDER BY t.name")]
    phases = [dict(r) for r in conn.execute("SELECT p.*, (SELECT COUNT(*) FROM questions q WHERE q.phase_id = p.id) AS question_count FROM phases p ORDER BY p.name")]
    return {"schools": schools, "classes": classes, "subjects": subjects, "terms": terms, "phases": phases}


@router.post("/taxonomy", status_code=201, dependencies=[Depends(require_admin)])
def create_taxonomy(body: TaxonomyIn | TaxonomyNodeIn, conn=Depends(get_db)):
    if isinstance(body, TaxonomyNodeIn):
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="名称不能为空")
        table = {"school": "schools", "class": "classes", "subject": "subjects", "term": "terms", "phase": "phases"}[body.kind]
        if body.class_id is not None and (body.kind != "subject" or not body.parent_id):
            raise HTTPException(status_code=400, detail="关联班级时必须指定科目所属学校")
        with transaction(conn):
            if body.kind == "school":
                conn.execute(
                    "INSERT INTO schools(name) VALUES (?) ON CONFLICT(name) DO NOTHING", (name,)
                )
                row = conn.execute("SELECT id FROM schools WHERE name=?", (name,)).fetchone()
            elif body.kind == "subject":
                school_id = body.parent_id or ensure_default_school(conn)
                if body.parent_id and not conn.execute(
                    "SELECT 1 FROM schools WHERE id=?", (body.parent_id,)
                ).fetchone():
                    raise HTTPException(status_code=404, detail="上级分类不存在")
                if body.class_id is not None and not conn.execute(
                    "SELECT 1 FROM classes WHERE id=? AND school_id=?", (body.class_id, school_id)
                ).fetchone():
                    raise HTTPException(status_code=404, detail="该学校下不存在此班级")
                row = ensure_subject(conn, school_id, name, body.class_id)
            else:
                parent_table, parent_column = {"class": ("schools", "school_id"), "term": ("subjects", "subject_id"), "phase": ("terms", "term_id")}[body.kind]
                if not conn.execute(f"SELECT 1 FROM {parent_table} WHERE id=?", (body.parent_id,)).fetchone():
                    raise HTTPException(status_code=404, detail="上级分类不存在")
                conn.execute(f"INSERT INTO {table}({parent_column},name) VALUES (?,?) ON CONFLICT({parent_column},name) DO NOTHING", (body.parent_id, name))
                row = conn.execute(f"SELECT id FROM {table} WHERE {parent_column}=? AND name=?", (body.parent_id, name)).fetchone()
        return {"id": row[0], "kind": body.kind, "name": name}
    school = (body.school or "").strip()
    subject, term, phase = (body.subject.strip(), body.term.strip(), body.phase.strip())
    if not all((subject, term, phase)):
        raise HTTPException(status_code=400, detail="科目、学期和阶段不能为空")
    with transaction(conn):
        if school:
            conn.execute(
                "INSERT INTO schools(name) VALUES (?) ON CONFLICT(name) DO NOTHING", (school,)
            )
            school_id = conn.execute("SELECT id FROM schools WHERE name = ?", (school,)).fetchone()[0]
        else:
            school_id = ensure_default_school(conn)
        sid, _ = ensure_subject(conn, school_id, subject)
        conn.execute("INSERT INTO terms(subject_id, name) VALUES (?, ?) ON CONFLICT(subject_id, name) DO NOTHING", (sid, term))
        tid = conn.execute("SELECT id FROM terms WHERE subject_id = ? AND name = ?", (sid, term)).fetchone()[0]
        conn.execute("INSERT INTO phases(term_id, name) VALUES (?, ?) ON CONFLICT(term_id, name) DO NOTHING", (tid, phase))
        pid = conn.execute("SELECT id FROM phases WHERE term_id = ? AND name = ?", (tid, phase)).fetchone()[0]
    return {"subject_id": sid, "term_id": tid, "phase_id": pid}


@router.patch("/taxonomy/schools/{school_id}", dependencies=[Depends(require_admin)])
def rename_school(school_id: int, body: RenameIn, conn=Depends(get_db)):
    """改学校名；题目和进度都挂在 id 上，改名不动任何归属。"""
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="名称不能为空")
    if not conn.execute("SELECT 1 FROM schools WHERE id = ?", (school_id,)).fetchone():
        raise HTTPException(status_code=404, detail="学校不存在")
    if conn.execute(
        "SELECT 1 FROM schools WHERE name = ? AND id != ?", (name, school_id)
    ).fetchone():
        raise HTTPException(status_code=409, detail="学校名已存在")
    with transaction(conn):
        conn.execute("UPDATE schools SET name = ? WHERE id = ?", (name, school_id))
    return {"id": school_id, "name": name}


@router.patch("/taxonomy/{kind}/{item_id}", dependencies=[Depends(require_admin)])
def rename_taxonomy(kind: str, item_id: int, body: RenameIn, conn=Depends(get_db)):
    """改分类名；题目和进度都挂在 id 上，改名不动任何归属。"""
    mapping = {
        "schools": ("schools", None),
        "classes": ("classes", "school_id"),
        "subjects": ("subjects", "school_id"),
        "terms": ("terms", "subject_id"),
        "phases": ("phases", "term_id"),
    }
    if kind not in mapping:
        raise HTTPException(status_code=400, detail="未知分类类型")
    table, parent = mapping[kind]
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="名称不能为空")
    selected = "school_id, class_id" if kind == "subjects" else parent or "id"
    row = conn.execute(
        f"SELECT {selected} FROM {table} WHERE id = ?", (item_id,)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="分类不存在")
    if kind == "subjects":
        duplicate = conn.execute(
            "SELECT 1 FROM subjects WHERE school_id=? AND class_id IS ? AND name=? AND id != ?",
            (row[0], row[1], name, item_id),
        ).fetchone()
    elif parent:
        duplicate = conn.execute(
            f"SELECT 1 FROM {table} WHERE {parent} = ? AND name = ? AND id != ?",
            (row[0], name, item_id),
        ).fetchone()
    else:
        duplicate = conn.execute(
            "SELECT 1 FROM schools WHERE name = ? AND id != ?", (name, item_id)
        ).fetchone()
    if duplicate:
        raise HTTPException(status_code=409, detail="名称已存在")
    with transaction(conn):
        conn.execute(f"UPDATE {table} SET name = ? WHERE id = ?", (name, item_id))
    return {"id": item_id, "name": name}


@router.patch("/taxonomy/subjects/{subject_id}/move", dependencies=[Depends(require_admin)])
def move_subject(subject_id: int, body: MoveSubjectIn, conn=Depends(get_db)):
    with transaction(conn, immediate=True):
        subject = conn.execute(
            "SELECT school_id, class_id, name FROM subjects WHERE id = ?", (subject_id,)
        ).fetchone()
        if subject is None:
            raise HTTPException(status_code=404, detail="科目不存在")
        school_id, current_class, name = subject
        if current_class != body.class_id:
            if body.class_id is not None and not conn.execute(
                "SELECT 1 FROM classes WHERE school_id = ? AND id = ?", (school_id, body.class_id)
            ).fetchone():
                raise HTTPException(status_code=404, detail="该学校下不存在此班级")
            if conn.execute(
                "SELECT 1 FROM subjects WHERE school_id = ? AND class_id IS ? AND name = ?",
                (school_id, body.class_id, name),
            ).fetchone():
                raise HTTPException(status_code=409, detail="目标已有同名科目，请先改名再移动")
            conn.execute("UPDATE subjects SET class_id = ? WHERE id = ?", (body.class_id, subject_id))
    return {"id": subject_id, "class_id": body.class_id}


@router.delete("/taxonomy/{kind}/{item_id}", dependencies=[Depends(require_admin)])
def delete_taxonomy(kind: str, item_id: int, force: bool = False, conn=Depends(get_db)):
    if kind not in _TAXONOMY:
        raise HTTPException(status_code=400, detail="未知分类类型")
    table, column = _TAXONOMY[kind]
    row = conn.execute(f"SELECT name FROM {table} WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="分类不存在")
    if kind in ("schools", "classes"):
        parent = "school_id" if kind == "schools" else "class_id"
        question_scope = f"subject_id IN (SELECT id FROM subjects WHERE {parent} = ?)"
    else:
        question_scope = f"{column} = ?"
    with transaction(conn, immediate=True):
        count = conn.execute(f"SELECT COUNT(*) FROM questions WHERE {question_scope}", (item_id,)).fetchone()[0]
        if count and not force:
            raise HTTPException(
                status_code=409,
                detail=f"该分类下还有 {count} 道题目，确认删除请传入 force=true",
            )
        conn.execute(f"DELETE FROM questions WHERE {question_scope}", (item_id,))
        if kind == "classes":
            conn.execute("DELETE FROM subjects WHERE class_id = ?", (item_id,))
        conn.execute(f"DELETE FROM {table} WHERE id = ?", (item_id,))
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
    user=Depends(require_user),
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
    rows = attach_progress(conn, conn.execute(sql, params), user["id"])
    return {"total": total, "items": rows}


@router.post("/questions", status_code=201, dependencies=[Depends(require_admin)])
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
            explanation=body.explanation,
            images=body.images,
            tables=body.tables,
        )
        validate_media_references(normalized["images"])
    except QuestionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        with transaction(conn):
            check_scope(conn, subject_id, term_id, phase_id)
            qid = insert_question(conn, normalized, subject_id, term_id, phase_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="题干已存在（去重命中）") from exc
    if qid is None:
        raise HTTPException(status_code=409, detail="题干已存在（去重命中）")
    row = conn.execute("SELECT * FROM questions WHERE id = ?", (qid,)).fetchone()
    return serialize_question(row)


@router.post("/questions/copy", dependencies=[Depends(require_admin)])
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
    normalized_rows = []
    for qid in ids:
        row = rows[qid]
        normalized = normalize_question(
                stem=row["stem"],
                answer=row["answer"],
                type=row["type"],
                options=json.loads(row["options"]) if row["options"] else None,
                explanation=row["explanation"],
                answer_ids=json.loads(row["answer_ids"]) if row["answer_ids"] else None,
                images=json.loads(row["images"]) if row["images"] else [],
                tables=json.loads(row["tables"]) if row["tables"] else [],
            )
        try:
            validate_media_references(normalized["images"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        normalized_rows.append(normalized)
    copied = 0
    skipped_items: list[dict] = []
    with transaction(conn):
        for index, normalized in enumerate(normalized_rows, start=1):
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
    return {
        "copied": copied,
        "skipped": len(ids) - copied,
        "skipped_items": skipped_items[:MAX_SKIPPED_ITEMS],
    }


@router.patch("/questions/{question_id}", dependencies=[Depends(require_admin)])
def update_question(question_id: int, body: QuestionIn, conn=Depends(get_db)):
    existing = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="题目不存在")
    def _existing_list(raw: str | None) -> list:
        try:
            value = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return []
        return value if isinstance(value, list) else []
    images = _existing_list(existing["images"]) if body.images is None else body.images
    tables = _existing_list(existing["tables"]) if body.tables is None else body.tables
    try:
        normalized = normalize_question(
            stem=body.stem,
            answer=body.answer,
            type=body.type,
            options=[o.model_dump() for o in body.options] if body.options else None,
            answer_ids=body.answer_ids,
            explanation=body.explanation,
            images=images,
            tables=tables,
        )
        validate_media_references(normalized["images"])
        from ..services.importer import stem_hash

        with transaction(conn):
            conn.execute(
                "UPDATE questions SET stem = ?, answer = ?, type = ?, options = ?,"
                " answer_ids = ?, explanation = ?, stem_hash = ?, images = ?, tables = ?, revision = lower(hex(randomblob(16))) WHERE id = ?",
                (
                    normalized["stem"],
                    normalized["answer"],
                    normalized["type"],
                    normalized["options"],
                    normalized["answer_ids"],
                    normalized["explanation"],
                    stem_hash(normalized["stem"]),
                    json.dumps(normalized["images"], ensure_ascii=False),
                    json.dumps(normalized["tables"], ensure_ascii=False),
                    question_id,
                ),
            )
    except QuestionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="题干已存在（去重命中）") from exc
    row = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    return serialize_question(row)


@router.delete("/questions", dependencies=[Depends(require_admin)])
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
    with transaction(conn):
        cursor = conn.execute(
            "DELETE FROM questions WHERE subject_id=? AND term_id=? AND phase_id=?",
            (subject_id, term_id, phase_id),
        )
    return {"deleted_questions": cursor.rowcount}


@router.delete("/questions/{question_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_question(question_id: int, conn=Depends(get_db)):
    with transaction(conn):
        cur = conn.execute("DELETE FROM questions WHERE id = ?", (question_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="题目不存在")
    return None


QUIZ_MODES = ("random", "sequential", "wrong", "unseen", "unreviewed", "unknown", "flagged")

_MODE_CONDITIONS = {
    "wrong": cond_wrong_open,
    "unseen": cond_unseen,
    "unreviewed": cond_unreviewed,
    "unknown": cond_unknown,
    "flagged": cond_flagged,
}


@router.get("/quiz")
def quiz(
    subject_id: int = Query(...),
    term_id: int = Query(...),
    phase_id: int = Query(...),
    types: str = Query(",".join(QUESTION_TYPES), description="逗号分隔的题型"),
    count: int = Query(20, ge=1, le=200),
    all_questions: bool = Query(False),
    mode: str = Query("random", description=" / ".join(QUIZ_MODES)),
    question_ids: str = Query("", max_length=4000, description="指定题目 id，逗号分隔；用于重刷本轮错题"),
    hide_answers: bool = Query(False, description="模拟考试抽题时隐藏答案、解析及其图片/表格附件"),
    user=Depends(require_user),
    conn=Depends(get_db),
):
    base = (
        "SELECT q.* FROM questions q"
        " WHERE q.subject_id = ? AND q.term_id = ? AND q.phase_id = ?"
    )
    params: list = [subject_id, term_id, phase_id]
    ids: list[int] = []
    if question_ids.strip():
        try:
            ids = [int(part) for part in question_ids.split(",") if part.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail="题目 id 不合法")
        if not ids or len(ids) > 200:
            raise HTTPException(status_code=400, detail="指定题目数量需为 1–200")
        sql = base + f" AND q.id IN ({','.join('?' for _ in ids)})"
        params += ids
        order, limit, limit_params = " ORDER BY q.id ASC", "", []
    else:
        selected = [t.strip() for t in types.split(",") if t.strip()]
        if not selected or any(t not in QUESTION_TYPES for t in selected):
            raise HTTPException(status_code=400, detail="题型不合法")
        if mode not in QUIZ_MODES:
            raise HTTPException(status_code=400, detail="抽题模式不合法")
        sql = base + f" AND q.type IN ({','.join('?' for _ in selected)})"
        params += selected
        if mode in _MODE_CONDITIONS:
            sql += " AND " + _MODE_CONDITIONS[mode](user["id"])
        order = " ORDER BY q.id ASC" if mode == "sequential" else " ORDER BY RANDOM()"
        limit, limit_params = ("", []) if all_questions else (" LIMIT ?", [count])
    available = conn.execute("SELECT COUNT(*) FROM (" + sql + ")", params).fetchone()[0]
    rows = attach_progress(conn, conn.execute(sql + order + limit, params + limit_params), user["id"])
    if hide_answers:
        rows = [_redact_exam_question(item) for item in rows]
    return {
        "items": rows,
        "available": available,
        "mode": "custom" if ids else mode,
        "types": sorted({row["type"] for row in rows}) if ids else selected,
    }


def _redact_exam_question(item: dict) -> dict:
    """模拟考试开考响应只保留题干/选项及其附件，答案媒体不提前下发。"""
    options = item.get("options") if isinstance(item.get("options"), list) else []
    option_ids = {option.get("id") for option in options if isinstance(option, dict)}
    images = []
    for image in item.get("images") or []:
        if not isinstance(image, dict):
            continue
        placement = image.get("placement")
        if placement == "stem" or (placement == "option" and image.get("option_id") in option_ids):
            images.append(image)
    tables = [
        table for table in (item.get("tables") or [])
        if isinstance(table, dict) and table.get("placement") == "stem"
    ]
    data = {
        "id": item.get("id"),
        "revision": item.get("revision"),
        "type": item.get("type"),
        "stem": item.get("stem", ""),
        "options": options,
        "images": images,
        "tables": tables,
    }
    if "state" in item:
        data["state"] = item["state"]
    return data


def _export_row(row) -> dict:
    data = serialize_question(row)
    item = {"stem": data["stem"], "answer": data["answer"], "type": data["type"]}
    if data["explanation"]:
        item["explanation"] = data["explanation"]
    if data["type"] in CHOICE_TYPES:
        item["options"] = data["options"]
        item["answer_ids"] = data["answer_ids"]
    item["school"] = data.get("school_name")
    item["subject"] = data.get("subject_name")
    item["term"] = data.get("term_name")
    item["phase"] = data.get("phase_name")
    if data["images"]:
        item["images"] = data["images"]
    if data["tables"]:
        item["tables"] = data["tables"]
    return item


@router.get("/export", dependencies=[Depends(require_admin)])
def export_questions(
    school_id: int | None = Query(None, ge=1),
    class_id: int | None = Query(None, ge=1),
    subject_id: int | None = Query(None),
    term_id: int | None = Query(None),
    phase_id: int | None = Query(None),
    conn=Depends(get_db),
):
    provided = [v for v in (subject_id, term_id, phase_id) if v is not None]
    if class_id is not None and school_id is None:
        raise HTTPException(status_code=400, detail="按分支导出时必须指定学校")
    if school_id is not None and provided:
        raise HTTPException(status_code=400, detail="按学校导出时不能再指定科目、学期和阶段")
    if provided and len(provided) != 3:
        raise HTTPException(status_code=400, detail="导出范围需同时提供科目、学期和阶段")

    school_name = None
    sql = (
        "SELECT q.*, s.name AS subject_name, t.name AS term_name,"
        " p.name AS phase_name, sc.name AS school_name"
        " FROM questions q"
        " JOIN subjects s ON s.id = q.subject_id"
        " JOIN terms t ON t.id = q.term_id"
        " JOIN phases p ON p.id = q.phase_id"
        " JOIN schools sc ON sc.id = s.school_id"
    )
    params: list = []
    if school_id is not None:
        row = conn.execute("SELECT name FROM schools WHERE id = ?", (school_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="学校不存在")
        if class_id is not None and not conn.execute(
            "SELECT 1 FROM classes WHERE school_id=? AND id=?", (school_id, class_id)
        ).fetchone():
            raise HTTPException(status_code=404, detail="该学校下不存在此班级")
        school_name = row[0]
        sql += " WHERE sc.id = ? AND s.class_id IS ?"
        params.extend((school_id, class_id))
    elif provided:
        sql += " WHERE q.subject_id = ? AND q.term_id = ? AND q.phase_id = ?"
        params = [subject_id, term_id, phase_id]
    else:
        sql += " WHERE s.class_id IS NULL"
    sql += " ORDER BY q.id ASC"
    questions = [_export_row(r) for r in conn.execute(sql, params)]
    media: dict[str, dict] = {}
    for item in questions:
        for image in item.get("images", []):
            media_id = image["id"]
            if media_id in media:
                continue
            try:
                content, content_type = read_media(media_id)
                detected = validate_media_content(media_id, content, content_type)
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=409, detail=f"题库引用的图片文件缺失或损坏：{media_id}") from exc
            media[media_id] = {
                "id": media_id,
                "content": base64.b64encode(content).decode("ascii"),
                "content_type": detected,
            }
    payload = {"questions": questions}
    if media:
        payload["media"] = list(media.values())
    if school_name is not None:
        payload["school"] = school_name
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="exam-questions.json"'},
    )
