"""题目检索与分类树。"""

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth import require_token
from ..config import SEARCH_LIMIT
from ..db import get_db
from ..schemas import QuestionIn, TaxonomyIn

router = APIRouter(prefix="/api", tags=["questions"], dependencies=[Depends(require_token)])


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
def create_taxonomy(body: TaxonomyIn, conn=Depends(get_db)):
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


@router.get("/questions")
def search(
    subject_id: int = Query(..., description="科目 id"),
    term_id: int = Query(..., description="学期 id"),
    phase_id: int = Query(..., description="阶段 id"),
    q: str = Query("", max_length=500, description="关键词，模糊匹配题目或答案"),
    limit: int = Query(SEARCH_LIMIT, ge=1, le=200),
    offset: int = Query(0, ge=0),
    conn=Depends(get_db),
):
    sql = (
        "SELECT * FROM questions"
        " WHERE subject_id = ? AND term_id = ? AND phase_id = ?"
    )
    params: list = [subject_id, term_id, phase_id]
    words = q.split()
    if len(words) > 20:
        raise HTTPException(status_code=400, detail="关键词最多 20 个")
    for word in words:
        pat = f"%{_like_escape(word)}%"
        sql += " AND (stem LIKE ? ESCAPE '\\' OR answer LIKE ? ESCAPE '\\')"
        params += [pat, pat]
    total = conn.execute(
        "SELECT COUNT(*) FROM (" + sql + ")", params
    ).fetchone()[0]
    sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
    params += [limit, offset]
    rows = [dict(r) for r in conn.execute(sql, params)]
    return {"total": total, "items": rows}


@router.post("/questions", status_code=201)
def add_question(body: QuestionIn, subject_id: int, term_id: int, phase_id: int, conn=Depends(get_db)):
    from ..services.importer import import_rows

    if not body.stem.strip() or not body.answer.strip():
        raise HTTPException(status_code=400, detail="题目和答案不能为空")
    try:
        imported, skipped = import_rows(
            conn, [{"stem": body.stem.strip(), "answer": body.answer.strip()}], subject_id, term_id, phase_id
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if skipped:
        raise HTTPException(status_code=409, detail="题干已存在（去重命中）")
    return {"imported": imported, "skipped": skipped}


@router.delete("/questions/{question_id}", status_code=204)
def delete_question(question_id: int, conn=Depends(get_db)):
    cur = conn.execute("DELETE FROM questions WHERE id = ?", (question_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="题目不存在")
    return None
