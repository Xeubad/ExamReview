"""文件导入：上传 JSON / CSV。"""

import io

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile

from ..auth import require_admin, require_user
from ..config import UPLOAD_MAX_MB
from ..db import get_db
from ..services.importer import (
    MAX_SKIPPED_ITEMS,
    import_rows,
    import_rows_school,
    parse_csv,
    parse_json,
    parse_xlsx,
)

router = APIRouter(prefix="/api", tags=["import"], dependencies=[Depends(require_user)])


@router.post("/import", dependencies=[Depends(require_admin)])
async def import_file(
    file: UploadFile = File(...),
    subject_id: int = 0,
    term_id: int = 0,
    phase_id: int = 0,
    school_id: int = 0,
    class_id: int | None = Query(default=None, gt=0),
    conn=Depends(get_db),
):
    if class_id is not None:
        if not school_id or any((subject_id, term_id, phase_id)):
            raise HTTPException(status_code=400, detail="按班级导入必须仅指定学校与班级")
        if not conn.execute(
            "SELECT 1 FROM classes WHERE school_id=? AND id=?", (school_id, class_id)
        ).fetchone():
            raise HTTPException(status_code=404, detail="该学校下不存在此班级")
    raw = await file.read(UPLOAD_MAX_MB * 1024 * 1024 + 1)
    if len(raw) > UPLOAD_MAX_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"文件超过 {UPLOAD_MAX_MB}MB")

    name = (file.filename or "").lower()
    try:
        if name.endswith(".json"):
            rows = parse_json(raw.decode("utf-8-sig"))
        elif name.endswith(".csv"):
            rows = parse_csv(raw.decode("utf-8-sig"))
        elif name.endswith(".xlsx"):
            rows = parse_xlsx(raw)
        else:
            raise HTTPException(status_code=415, detail="仅支持 .json / .csv / .xlsx")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"解析失败: {e}")

    with_hints = [bool(row.get("_scope_hint")) for row in rows]
    created = 0
    mode = "scope"
    if school_id and rows and any(with_hints):
        if not all(with_hints):
            raise HTTPException(status_code=400, detail="文件里有的题目带分类、有的没有，无法按学校导入")
        if not conn.execute("SELECT 1 FROM schools WHERE id = ?", (school_id,)).fetchone():
            raise HTTPException(status_code=404, detail="学校不存在")
        try:
            imported, skipped, skipped_items, created = import_rows_school(conn, rows, school_id, class_id=class_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        mode = "school"
    elif school_id and not rows:
        imported, skipped, skipped_items = 0, 0, []
        mode = "school"
    elif subject_id and term_id and phase_id:
        try:
            imported, skipped, skipped_items = import_rows(conn, rows, subject_id, term_id, phase_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    elif school_id:
        raise HTTPException(
            status_code=400, detail="文件没有分类信息，导入本校需要每题带 subject / term / phase"
        )
    else:
        raise HTTPException(status_code=400, detail="必须指定 subject_id / term_id / phase_id")

    return {
        "imported": imported,
        "skipped": skipped,
        "total": len(rows),
        "skipped_items": skipped_items[:MAX_SKIPPED_ITEMS],
        "mode": mode,
        "created": created,
    }
