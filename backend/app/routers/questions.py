"""题目检索、增删改、抽题、导出与分类树。"""

import base64
import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from ..auth import require_admin, require_user
from ..config import SEARCH_LIMIT
from ..db import ensure_default_school, get_db, transaction
from ..schemas import CopyQuestionsIn, MoveNodeIn, OrderIn, QuestionIn, RenameIn, TaxonomyNodeIn
from ..services.importer import DUPLICATE_REASON, MAX_SKIPPED_ITEMS, SKIPPED_STEM_PREVIEW
from ..services.questions import (
    ALLOWED_SUBTYPES,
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
    write_question_update,
    normalize_question,
    serialize_question,
)
from ..services.question_media import read_media, validate_media_content, validate_media_references

router = APIRouter(prefix="/api", tags=["questions"], dependencies=[Depends(require_user)])

_TAXONOMY = {
    "schools": ("schools", None),
    "classes": ("classes", "school_id"),
    "years": ("years", "school_id"),
    "courses": ("courses", "year_id"),
    "branches": ("branches", "course_id"),
    "phases": ("phases", "branch_id"),
}
_KIND_TABLE = {
    "school": "schools",
    "class": "classes",
    "year": "years",
    "course": "courses",
    "branch": "branches",
    "phase": "phases",
}
_MOVABLE = {"courses", "branches", "phases"}
_ORDERABLE = {"years", "courses", "branches", "phases"}


def _like_escape(s: str) -> str:
    """转义 LIKE 通配符，防止用户输 %/_ 时意外全匹配。"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _next_order(conn, table: str, parent_column: str, parent_id: int) -> int:
    return conn.execute(
        f"SELECT COALESCE(MAX(sort_order), -1) + 1 FROM {table} WHERE {parent_column} = ?",
        (parent_id,),
    ).fetchone()[0]


def _course_school(conn, course_id: int):
    return conn.execute(
        "SELECT y.school_id, y.id AS year_id FROM courses c JOIN years y ON y.id = c.year_id"
        " WHERE c.id = ?",
        (course_id,),
    ).fetchone()


def _branch_school(conn, branch_id: int):
    return conn.execute(
        "SELECT y.school_id, b.course_id, y.id AS year_id FROM branches b"
        " JOIN courses c ON c.id = b.course_id JOIN years y ON y.id = c.year_id WHERE b.id = ?",
        (branch_id,),
    ).fetchone()


@router.get("/taxonomy")
def taxonomy(conn=Depends(get_db)):
    """返回学校、班级、学年、课程、公共题库/班级分支和阶段，前端级联下拉用。"""
    schools = [dict(r) for r in conn.execute(
        "SELECT sc.*, (SELECT COUNT(*) FROM questions q"
        " JOIN branches b ON b.id = q.branch_id"
        " JOIN courses co ON co.id = b.course_id"
        " JOIN years y ON y.id = co.year_id WHERE y.school_id = sc.id) AS question_count"
        " FROM schools sc ORDER BY sc.name"
    )]
    classes = [dict(r) for r in conn.execute(
        "SELECT c.*, (SELECT COUNT(*) FROM questions q JOIN branches b ON b.id = q.branch_id"
        " WHERE b.class_id = c.id) AS question_count FROM classes c ORDER BY c.name, c.id"
    )]
    years = [dict(r) for r in conn.execute(
        "SELECT y.*, (SELECT COUNT(*) FROM questions q WHERE q.year_id = y.id) AS question_count"
        " FROM years y ORDER BY y.school_id, y.sort_order, y.id"
    )]
    courses = [dict(r) for r in conn.execute(
        "SELECT c.*, (SELECT COUNT(*) FROM questions q JOIN branches b ON b.id = q.branch_id"
        " WHERE b.course_id = c.id) AS question_count FROM courses c"
        " ORDER BY c.year_id, c.sort_order, c.id"
    )]
    branches = [dict(r) for r in conn.execute(
        "SELECT b.*, cl.name AS class_name,"
        " (SELECT COUNT(*) FROM questions q WHERE q.branch_id = b.id) AS question_count"
        " FROM branches b LEFT JOIN classes cl ON cl.id = b.class_id"
        " ORDER BY b.course_id, b.sort_order, b.id"
    )]
    phases = [dict(r) for r in conn.execute(
        "SELECT p.*, (SELECT COUNT(*) FROM questions q WHERE q.phase_id = p.id) AS question_count"
        " FROM phases p ORDER BY p.branch_id, p.sort_order, p.id"
    )]
    return {
        "schools": schools,
        "classes": classes,
        "years": years,
        "courses": courses,
        "branches": branches,
        "phases": phases,
    }


@router.post("/taxonomy", status_code=201, dependencies=[Depends(require_admin)])
def create_taxonomy(body: TaxonomyNodeIn, conn=Depends(get_db)):
    name = body.name.strip()
    table = _KIND_TABLE.get(body.kind)
    if table is None:
        raise HTTPException(status_code=400, detail="未知分类类型")
    if body.kind != "school" and not body.parent_id:
        raise HTTPException(status_code=400, detail="缺少上级分类")
    if body.kind != "branch" and body.class_id is not None:
        raise HTTPException(status_code=400, detail="只有公共题库/班级分支可以关联班级")
    if body.kind != "branch" and not name:
        raise HTTPException(status_code=400, detail="名称不能为空")
    with transaction(conn):
        if body.kind == "school":
            conn.execute(
                "INSERT INTO schools(name) VALUES (?) ON CONFLICT(name) DO NOTHING", (name,)
            )
            row = conn.execute("SELECT id FROM schools WHERE name = ?", (name,)).fetchone()
            return {"id": row[0], "kind": body.kind, "name": name}
        if body.kind == "class":
            if not conn.execute("SELECT 1 FROM schools WHERE id = ?", (body.parent_id,)).fetchone():
                raise HTTPException(status_code=404, detail="上级分类不存在")
            row = conn.execute(
                "SELECT id FROM classes WHERE school_id = ? AND name = ?", (body.parent_id, name)
            ).fetchone()
            if row:
                class_id = row[0]
            else:
                class_id = conn.execute(
                    "INSERT INTO classes(school_id, name) VALUES (?, ?)",
                    (body.parent_id, name),
                ).lastrowid
            return {"id": class_id, "kind": body.kind, "name": name}
        if body.kind == "year":
            if not conn.execute("SELECT 1 FROM schools WHERE id = ?", (body.parent_id,)).fetchone():
                raise HTTPException(status_code=404, detail="上级分类不存在")
            row = conn.execute(
                "SELECT id FROM years WHERE school_id = ? AND name = ?", (body.parent_id, name)
            ).fetchone()
            if row:
                year_id = row[0]
            else:
                year_id = conn.execute(
                    "INSERT INTO years(school_id, name, sort_order) VALUES (?, ?, ?)",
                    (body.parent_id, name, _next_order(conn, "years", "school_id", body.parent_id)),
                ).lastrowid
            return {"id": year_id, "kind": body.kind, "name": name}
        if body.kind == "course":
            if not conn.execute("SELECT 1 FROM years WHERE id = ?", (body.parent_id,)).fetchone():
                raise HTTPException(status_code=404, detail="上级分类不存在")
            row = conn.execute(
                "SELECT id FROM courses WHERE year_id = ? AND name = ?", (body.parent_id, name)
            ).fetchone()
            if not row:
                cur = conn.execute(
                    "INSERT INTO courses(year_id, name, sort_order) VALUES (?, ?, ?)",
                    (body.parent_id, name, _next_order(conn, "courses", "year_id", body.parent_id)),
                )
                course_id = cur.lastrowid
            else:
                course_id = row[0]
            if not conn.execute(
                "SELECT 1 FROM branches WHERE course_id = ? AND class_id IS NULL", (course_id,)
            ).fetchone():
                conn.execute(
                    "INSERT INTO branches(course_id, class_id, sort_order) VALUES (?, NULL, 0)",
                    (course_id,),
                )
            return {"id": course_id, "kind": body.kind, "name": name}
        if body.kind == "branch":
            school = _course_school(conn, body.parent_id)
            if not school:
                raise HTTPException(status_code=404, detail="上级分类不存在")
            class_name = None
            if body.class_id is not None:
                class_row = conn.execute(
                    "SELECT name FROM classes WHERE id = ? AND school_id = ?",
                    (body.class_id, school["school_id"]),
                ).fetchone()
                if not class_row:
                    raise HTTPException(status_code=404, detail="该学校下不存在此班级")
                class_name = class_row[0]
            row = conn.execute(
                "SELECT id FROM branches WHERE course_id = ? AND class_id IS ?",
                (body.parent_id, body.class_id),
            ).fetchone()
            if row:
                branch_id = row[0]
            else:
                branch_id = conn.execute(
                    "INSERT INTO branches(course_id, class_id, sort_order) VALUES (?, ?, ?)",
                    (body.parent_id, body.class_id,
                     _next_order(conn, "branches", "course_id", body.parent_id)),
                ).lastrowid
            return {"id": branch_id, "kind": body.kind,
                    "name": class_name or "公共题库", "class_id": body.class_id}
        # phase
        school = _branch_school(conn, body.parent_id)
        if not school:
            raise HTTPException(status_code=404, detail="上级分类不存在")
        row = conn.execute(
            "SELECT id FROM phases WHERE branch_id = ? AND name = ?", (body.parent_id, name)
        ).fetchone()
        if not row:
            cur = conn.execute(
                "INSERT INTO phases(branch_id, name, sort_order) VALUES (?, ?, ?)",
                (body.parent_id, name, _next_order(conn, "phases", "branch_id", body.parent_id)),
            )
            phase_id = cur.lastrowid
        else:
            phase_id = row[0]
        return {"id": phase_id, "kind": body.kind, "name": name}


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
    if kind == "branches":
        raise HTTPException(status_code=400, detail="公共题库/班级分支不支持改名，请改班级名或更换分支")
    mapping = {
        "schools": ("schools", None),
        "classes": ("classes", "school_id"),
        "years": ("years", "school_id"),
        "courses": ("courses", "year_id"),
        "phases": ("phases", "branch_id"),
    }
    if kind not in mapping:
        raise HTTPException(status_code=400, detail="未知分类类型")
    table, parent = mapping[kind]
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="名称不能为空")
    row = conn.execute(
        f"SELECT {parent or 'id'} FROM {table} WHERE id = ?", (item_id,)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="分类不存在")
    if parent:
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


@router.patch("/taxonomy/{kind}/{item_id}/move", dependencies=[Depends(require_admin)])
def move_taxonomy(kind: str, item_id: int, body: MoveNodeIn, conn=Depends(get_db)):
    """换上级：课程→学年、分支→课程、阶段→分支；只允许同校内移动。"""
    if kind not in _TAXONOMY:
        raise HTTPException(status_code=400, detail="未知分类类型")
    if kind not in _MOVABLE:
        raise HTTPException(status_code=400, detail="该分类不支持移动，只能同级排序")
    with transaction(conn, immediate=True):
        if kind == "courses":
            row = conn.execute(
                "SELECT c.year_id, c.name, y.school_id FROM courses c"
                " JOIN years y ON y.id = c.year_id WHERE c.id = ?", (item_id,)
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="课程不存在")
            current_year, name, school_id = row
            target = conn.execute(
                "SELECT school_id FROM years WHERE id = ?", (body.parent_id,)
            ).fetchone()
            if not target:
                raise HTTPException(status_code=404, detail="目标学年不存在")
            if target["school_id"] != school_id:
                raise HTTPException(status_code=400, detail="不能跨学校移动")
            if body.parent_id == current_year:
                return {"id": item_id, "parent_id": body.parent_id, "moved": False}
            if conn.execute(
                "SELECT 1 FROM courses WHERE year_id = ? AND name = ?",
                (body.parent_id, name),
            ).fetchone():
                raise HTTPException(status_code=409, detail="目标学年下已有同名课程")
            conn.execute(
                "UPDATE courses SET year_id = ? WHERE id = ?", (body.parent_id, item_id)
            )
            conn.execute(
                "UPDATE questions SET year_id = ? WHERE branch_id IN"
                " (SELECT id FROM branches WHERE course_id = ?)",
                (body.parent_id, item_id),
            )
            conn.execute(
                "UPDATE simulations SET year_id = ? WHERE branch_id IN"
                " (SELECT id FROM branches WHERE course_id = ?)",
                (body.parent_id, item_id),
            )
        elif kind == "branches":
            row = conn.execute(
                "SELECT b.course_id, b.class_id, y.school_id FROM branches b"
                " JOIN courses c ON c.id = b.course_id JOIN years y ON y.id = c.year_id"
                " WHERE b.id = ?", (item_id,)
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="分类分支不存在")
            current_course, class_id, school_id = row
            target = _course_school(conn, body.parent_id)
            if not target:
                raise HTTPException(status_code=404, detail="目标课程不存在")
            if target["school_id"] != school_id:
                raise HTTPException(status_code=400, detail="不能跨学校移动")
            if body.parent_id == current_course:
                return {"id": item_id, "parent_id": body.parent_id, "moved": False}
            if conn.execute(
                "SELECT 1 FROM branches WHERE course_id = ? AND class_id IS ?",
                (body.parent_id, class_id),
            ).fetchone():
                raise HTTPException(status_code=409, detail="目标课程下已有相同班级分支")
            conn.execute(
                "UPDATE branches SET course_id = ? WHERE id = ?", (body.parent_id, item_id)
            )
            conn.execute(
                "UPDATE questions SET year_id = ? WHERE branch_id = ?",
                (target["year_id"], item_id),
            )
            conn.execute(
                "UPDATE simulations SET year_id = ? WHERE branch_id = ?",
                (target["year_id"], item_id),
            )
        else:  # phases
            row = conn.execute(
                "SELECT p.branch_id, p.name, y.school_id FROM phases p"
                " JOIN branches b ON b.id = p.branch_id"
                " JOIN courses c ON c.id = b.course_id JOIN years y ON y.id = c.year_id"
                " WHERE p.id = ?", (item_id,)
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="阶段不存在")
            current_branch, name, school_id = row
            target = _branch_school(conn, body.parent_id)
            if not target:
                raise HTTPException(status_code=404, detail="目标公共题库/班级分支不存在")
            if target["school_id"] != school_id:
                raise HTTPException(status_code=400, detail="不能跨学校移动")
            if body.parent_id == current_branch:
                return {"id": item_id, "parent_id": body.parent_id, "moved": False}
            if conn.execute(
                "SELECT 1 FROM phases WHERE branch_id = ? AND name = ?",
                (body.parent_id, name),
            ).fetchone():
                raise HTTPException(status_code=409, detail="目标分支下已有同名阶段")
            conn.execute(
                "UPDATE phases SET branch_id = ? WHERE id = ?", (body.parent_id, item_id)
            )
            conn.execute(
                "UPDATE questions SET branch_id = ?, year_id = ? WHERE phase_id = ?",
                (body.parent_id, target["year_id"], item_id),
            )
            conn.execute(
                "UPDATE simulations SET branch_id = ?, year_id = ? WHERE phase_id = ?",
                (body.parent_id, target["year_id"], item_id),
            )
    return {"id": item_id, "parent_id": body.parent_id, "moved": True}


@router.patch("/taxonomy/{kind}/{item_id}/order", dependencies=[Depends(require_admin)])
def order_taxonomy(kind: str, item_id: int, body: OrderIn, conn=Depends(get_db)):
    """同级上移/下移：持久化 sort_order。"""
    if kind not in _TAXONOMY:
        raise HTTPException(status_code=400, detail="未知分类类型")
    if kind not in _ORDERABLE:
        raise HTTPException(status_code=400, detail="该分类不支持排序")
    parent_columns = {"years": "school_id", "courses": "year_id",
                      "branches": "course_id", "phases": "branch_id"}
    table, parent_column = _TAXONOMY[kind]
    with transaction(conn, immediate=True):
        row = conn.execute(
            f"SELECT {parent_columns[kind]} FROM {table} WHERE id = ?", (item_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="分类不存在")
        siblings = conn.execute(
            f"SELECT id, sort_order FROM {table} WHERE {parent_columns[kind]} = ?"
            " ORDER BY sort_order, id", (row[0],)
        ).fetchall()
        ids = [s["id"] for s in siblings]
        index = ids.index(item_id)
        new_index = index - 1 if body.direction == "up" else index + 1
        if new_index < 0 or new_index >= len(ids):
            return {"moved": False}
        ids[index], ids[new_index] = ids[new_index], ids[index]
        for order, sibling_id in enumerate(ids):
            conn.execute(
                f"UPDATE {table} SET sort_order = ? WHERE id = ?", (order, sibling_id)
            )
    return {"moved": True}


@router.delete("/taxonomy/{kind}/{item_id}", dependencies=[Depends(require_admin)])
def delete_taxonomy(kind: str, item_id: int, force: bool = False, conn=Depends(get_db)):
    if kind not in _TAXONOMY:
        raise HTTPException(status_code=400, detail="未知分类类型")
    table, _ = _TAXONOMY[kind]
    row = conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="分类不存在")
    with transaction(conn, immediate=True):
        if kind == "classes":
            branch_count = conn.execute(
                "SELECT COUNT(*) FROM branches WHERE class_id = ?", (item_id,)
            ).fetchone()[0]
            if branch_count:
                raise HTTPException(
                    status_code=409,
                    detail=f"该班级被 {branch_count} 个课程分支引用，请先移动或删除这些分支",
                )
        if kind == "schools":
            scope = (
                "q.year_id IN (SELECT y.id FROM years y WHERE y.school_id = ?)"
            )
        elif kind == "classes":
            scope = "q.branch_id IN (SELECT b.id FROM branches b WHERE b.class_id = ?)"
        elif kind == "years":
            scope = "q.year_id = ?"
        elif kind == "courses":
            scope = "q.branch_id IN (SELECT b.id FROM branches b WHERE b.course_id = ?)"
        elif kind == "branches":
            scope = "q.branch_id = ?"
        else:  # phases
            scope = "q.phase_id = ?"
        count = conn.execute(
            f"SELECT COUNT(*) FROM questions q WHERE {scope}", (item_id,)
        ).fetchone()[0]
        if count and not force:
            raise HTTPException(
                status_code=409,
                detail=f"该分类下还有 {count} 道题目，确认删除请传入 force=true",
            )
        conn.execute(f"DELETE FROM {table} WHERE id = ?", (item_id,))
    return {"deleted_questions": count}


@router.get("/questions")
def search(
    branch_id: int = Query(..., description="公共题库/班级分支 id"),
    year_id: int = Query(..., description="学年 id"),
    phase_id: int = Query(..., description="阶段 id"),
    q: str = Query("", max_length=500, description="关键词，模糊匹配题目、答案或选项"),
    type: str = Query("", max_length=20, description="题型过滤"),
    subtype: str = Query("", max_length=40, description="细分题型过滤"),
    section: str = Query("", max_length=200, description="章节过滤"),
    limit: int = Query(SEARCH_LIMIT, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user=Depends(require_user),
    conn=Depends(get_db),
):
    sql = (
        "SELECT * FROM questions"
        " WHERE branch_id = ? AND year_id = ? AND phase_id = ?"
    )
    params: list = [branch_id, year_id, phase_id]
    if type:
        if type not in QUESTION_TYPES:
            raise HTTPException(status_code=400, detail="未知题型")
        sql += " AND type = ?"
        params.append(type)
    if subtype:
        all_subtypes = {s for subs in ALLOWED_SUBTYPES.values() for s in subs}
        clean_sub = subtype.strip().lower()
        if clean_sub not in all_subtypes:
            raise HTTPException(status_code=400, detail="未知细分题型")
        if clean_sub == "code_general":
            sql += " AND (subtype = ? OR (subtype = '' AND type = 'code'))"
            params.append(clean_sub)
        elif clean_sub == "general":
            sql += " AND (subtype = ? OR (subtype = '' AND type = 'qa'))"
            params.append(clean_sub)
        else:
            sql += " AND subtype = ?"
            params.append(clean_sub)
    if section:
        sql += " AND section = ?"
        params.append(section)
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


@router.get("/questions/sections")
def question_sections(
    branch_id: int = Query(...),
    year_id: int = Query(...),
    phase_id: int = Query(...),
    user=Depends(require_user),
    conn=Depends(get_db),
):
    rows = conn.execute(
        "SELECT section, COUNT(*) AS count FROM questions"
        " WHERE branch_id = ? AND year_id = ? AND phase_id = ? AND section <> ''"
        " GROUP BY section ORDER BY section",
        (branch_id, year_id, phase_id),
    ).fetchall()
    return {"items": [dict(row) for row in rows]}


@router.post("/questions", status_code=201, dependencies=[Depends(require_admin)])
def add_question(
    body: QuestionIn,
    branch_id: int,
    year_id: int,
    phase_id: int,
    conn=Depends(get_db),
):
    try:
        normalized = normalize_question(
            stem=body.stem,
            answer=body.answer,
            type=body.type,
            subtype=body.subtype,
            language=body.language,
            options=[o.model_dump() for o in body.options] if body.options else None,
            answer_ids=body.answer_ids,
            explanation=body.explanation,
            section=body.section,
            source_location=body.source_location,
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
            check_scope(conn, branch_id, year_id, phase_id)
            qid = insert_question(conn, normalized, branch_id, year_id, phase_id)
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
        check_scope(conn, body.branch_id, body.year_id, body.phase_id)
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
        clean_row = serialize_question(row)
        try:
            normalized = normalize_question(
                stem=row["stem"],
                answer=row["answer"],
                type=row["type"],
                subtype=clean_row["subtype"],
                language=clean_row["language"],
                options=json.loads(row["options"]) if row["options"] else None,
                explanation=row["explanation"],
                section=row["section"] or "",
                source_location=row["source_location"] or "",
                answer_ids=json.loads(row["answer_ids"]) if row["answer_ids"] else None,
                images=json.loads(row["images"]) if row["images"] else [],
                tables=json.loads(row["tables"]) if row["tables"] else [],
            )
            validate_media_references(normalized["images"])
        except QuestionError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        normalized_rows.append(normalized)
    copied = 0
    skipped_items: list[dict] = []
    with transaction(conn):
        for index, normalized in enumerate(normalized_rows, start=1):
            new_id = insert_question(conn, normalized, body.branch_id, body.year_id, body.phase_id)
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
    existing_clean = serialize_question(existing)
    existing_type = (existing_clean["type"] or "qa").strip().lower()
    new_type = (body.type or "qa").strip().lower()
    type_changed = new_type != existing_type
    if "subtype" in body.model_fields_set:
        subtype_value = body.subtype
    elif type_changed:
        subtype_value = ""
    else:
        subtype_value = existing_clean["subtype"]
    if "language" in body.model_fields_set:
        language_value = body.language
    elif type_changed:
        language_value = ""
    else:
        language_value = existing_clean["language"]
    try:
        normalized = normalize_question(
            stem=body.stem,
            answer=body.answer,
            type=body.type,
            subtype=subtype_value,
            language=language_value,
            options=[o.model_dump() for o in body.options] if body.options else None,
            answer_ids=body.answer_ids,
            explanation=body.explanation,
            section=body.section,
            source_location=body.source_location,
            images=images,
            tables=tables,
        )
        validate_media_references(normalized["images"])
        with transaction(conn):
            write_question_update(conn, question_id, normalized)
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
    branch_id: int = Query(...),
    year_id: int = Query(...),
    phase_id: int = Query(...),
    force: bool = Query(False),
    conn=Depends(get_db),
):
    try:
        check_scope(conn, branch_id, year_id, phase_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not force:
        raise HTTPException(status_code=409, detail="清空当前范围需要确认 force=true")
    with transaction(conn):
        cursor = conn.execute(
            "DELETE FROM questions WHERE branch_id=? AND year_id=? AND phase_id=?",
            (branch_id, year_id, phase_id),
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
    branch_id: int = Query(...),
    year_id: int = Query(...),
    phase_id: int = Query(...),
    types: str = Query(",".join(QUESTION_TYPES), description="逗号分隔的题型"),
    subtypes: str = Query("", max_length=400, description="逗号分隔的细分题型"),
    count: int = Query(20, ge=1, le=200),
    all_questions: bool = Query(False),
    mode: str = Query("random", description=" / ".join(QUIZ_MODES)),
    question_ids: str = Query("", max_length=4000, description="指定题目 id，逗号分隔；用于重刷本轮错题"),
    hide_answers: bool = Query(False, description="模拟考试抽题时隐藏答案、解析及其图片/表格附件"),
    available_only: bool = Query(False, description="仅统计符合条件的题量，不返回题目和答案"),
    user=Depends(require_user),
    conn=Depends(get_db),
):
    base = (
        "SELECT q.* FROM questions q"
        " WHERE q.branch_id = ? AND q.year_id = ? AND q.phase_id = ?"
    )
    params: list = [branch_id, year_id, phase_id]
    ids: list[int] = []
    selected_subtypes: list[str] = []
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
        if subtypes.strip():
            all_subtypes = {s for subs in ALLOWED_SUBTYPES.values() for s in subs}
            selected_subtypes = list(dict.fromkeys(s.strip().lower() for s in subtypes.split(",") if s.strip()))
            if any(s not in all_subtypes for s in selected_subtypes):
                raise HTTPException(status_code=400, detail="细分题型不合法")
            clauses = []
            for s in selected_subtypes:
                if s == "code_general":
                    clauses.append("(q.subtype = ? OR (q.subtype = '' AND q.type = 'code'))")
                    params.append(s)
                elif s == "general":
                    clauses.append("(q.subtype = ? OR (q.subtype = '' AND q.type = 'qa'))")
                    params.append(s)
                else:
                    clauses.append("q.subtype = ?")
                    params.append(s)
            sql += " AND (" + " OR ".join(clauses) + ")"
        if mode in _MODE_CONDITIONS:
            sql += " AND " + _MODE_CONDITIONS[mode](user["id"])
        order = " ORDER BY q.id ASC" if mode == "sequential" else " ORDER BY RANDOM()"
        limit, limit_params = ("", []) if all_questions else (" LIMIT ?", [count])
    available = conn.execute("SELECT COUNT(*) FROM (" + sql + ")", params).fetchone()[0]
    if available_only:
        return {
            "items": [],
            "available": available,
            "mode": "custom" if ids else mode,
            "types": [] if ids else selected,
            "subtypes": [] if ids else selected_subtypes,
        }
    rows = attach_progress(conn, conn.execute(sql + order + limit, params + limit_params), user["id"])
    if hide_answers:
        rows = [_redact_exam_question(item) for item in rows]
    return {
        "items": rows,
        "available": available,
        "mode": "custom" if ids else mode,
        "types": sorted({row["type"] for row in rows}) if ids else selected,
        "subtypes": sorted({row.get("subtype", "") for row in rows if row.get("subtype")}) if ids else selected_subtypes,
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
        "subtype": item.get("subtype", ""),
        "language": item.get("language", ""),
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
    item = {
        "stem": data["stem"],
        "answer": data["answer"],
        "type": data["type"],
        "subtype": data.get("subtype", ""),
        "language": data.get("language", ""),
    }
    if data.get("section"):
        item["section"] = data["section"]
    if data.get("source_location"):
        item["source_location"] = data["source_location"]
    if data["explanation"]:
        item["explanation"] = data["explanation"]
    if data["type"] in CHOICE_TYPES:
        item["options"] = data["options"]
        item["answer_ids"] = data["answer_ids"]
    item["school"] = data.get("school_name")
    item["year"] = data.get("year_name")
    item["course"] = data.get("course_name")
    item["class"] = data.get("class_name")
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
    branch_id: int | None = Query(None),
    year_id: int | None = Query(None),
    phase_id: int | None = Query(None),
    conn=Depends(get_db),
):
    provided = [v for v in (branch_id, year_id, phase_id) if v is not None]
    if class_id is not None and school_id is None:
        raise HTTPException(status_code=400, detail="按公共题库/班级分支导出时必须指定学校")
    if school_id is not None and provided:
        raise HTTPException(status_code=400, detail="按学校导出时不能再指定学年、课程、班级和阶段")
    if provided and len(provided) != 3:
        raise HTTPException(status_code=400, detail="导出范围需同时提供学年、课程、班级和阶段")

    school_name = None
    sql = (
        "SELECT q.*, y.name AS year_name, co.name AS course_name,"
        " cl.name AS class_name, p.name AS phase_name, sc.name AS school_name"
        " FROM questions q"
        " JOIN branches b ON b.id = q.branch_id"
        " JOIN courses co ON co.id = b.course_id"
        " JOIN years y ON y.id = co.year_id"
        " JOIN phases p ON p.id = q.phase_id"
        " JOIN schools sc ON sc.id = y.school_id"
        " LEFT JOIN classes cl ON cl.id = b.class_id"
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
        sql += " WHERE sc.id = ? AND b.class_id IS ?"
        params.extend((school_id, class_id))
    elif provided:
        sql += " WHERE q.branch_id = ? AND q.year_id = ? AND q.phase_id = ?"
        params = [branch_id, year_id, phase_id]
    else:
        sql += " WHERE b.class_id IS NULL"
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
