"""通过 SQLite 在线备份 API 生成一致性快照。"""

import os
import sqlite3
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from ..auth import require_token
from ..config import UPLOAD_MAX_MB
from ..db import connect, get_db
from ..services.importer import stem_hash

router = APIRouter(prefix="/api", tags=["backup"], dependencies=[Depends(require_token)])


@router.get("/backup")
def backup():
    fd, path = tempfile.mkstemp(prefix="exam-backup-", suffix=".db")
    os.close(fd)
    try:
        source = connect()
        try:
            destination = sqlite3.connect(path)
            try:
                source.backup(destination)
            finally:
                destination.close()
        finally:
            source.close()
    except Exception:
        os.unlink(path)
        raise
    return FileResponse(
        path, media_type="application/octet-stream", filename="exam-backup.db",
        background=BackgroundTask(os.unlink, path),
    )


@router.post("/restore")
async def restore(file: UploadFile = File(...), conn=Depends(get_db)):
    """验证备份后事务性恢复数据，不执行备份中的数据库结构。"""
    raw = await file.read(UPLOAD_MAX_MB * 1024 * 1024 + 1)
    if len(raw) > UPLOAD_MAX_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"文件超过 {UPLOAD_MAX_MB}MB")
    if not raw.startswith(b"SQLite format 3\x00"):
        raise HTTPException(status_code=400, detail="不是 SQLite 备份文件")
    fd, path = tempfile.mkstemp(prefix="exam-restore-", suffix=".db")
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(raw)
        source = sqlite3.connect(Path(path).as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            source.execute("PRAGMA trusted_schema = OFF")
            if source.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("数据库完整性检查失败")
            columns = {
                "subjects": ("id", "name"),
                "terms": ("id", "subject_id", "name"),
                "phases": ("id", "term_id", "name"),
                "questions": ("id", "subject_id", "term_id", "phase_id", "stem", "answer", "stem_hash", "created_at"),
            }
            data = {}
            for table, names in columns.items():
                kind = source.execute("SELECT type FROM sqlite_master WHERE name = ?", (table,)).fetchone()
                if not kind or kind[0] != "table":
                    raise ValueError("备份缺少题库表")
                actual = {row[1] for row in source.execute(f'PRAGMA table_info("{table}")')}
                if not set(names).issubset(actual):
                    raise ValueError("备份表结构不兼容")
                fields = ", ".join(f'"{name}"' for name in names)
                data[table] = source.execute(f'SELECT {fields} FROM "{table}"').fetchall()
        finally:
            source.close()
        subject_ids = {r[0] for r in data["subjects"]}
        terms = {r[0]: r[1] for r in data["terms"]}
        phases = {r[0]: r[1] for r in data["phases"]}
        if (any(r[1] not in subject_ids for r in data["terms"])
                or any(r[1] not in terms for r in data["phases"])
                or any(terms.get(r[2]) != r[1] or phases.get(r[3]) != r[2]
                       or not isinstance(r[4], str) or not r[4].strip()
                       or not isinstance(r[5], str) or not r[5].strip()
                       or r[6] != stem_hash(r[4]) for r in data["questions"])):
            raise ValueError("备份中的题目或分类不完整")
        try:
            conn.execute("BEGIN IMMEDIATE")
            for table in reversed(columns):
                conn.execute(f'DELETE FROM "{table}"')
            for table, names in columns.items():
                fields = ", ".join(f'"{name}"' for name in names)
                placeholders = ", ".join("?" for _ in names)
                conn.executemany(f'INSERT INTO "{table}" ({fields}) VALUES ({placeholders})', data[table])
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return {"restored": len(data["questions"])}
    except (sqlite3.DatabaseError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(status_code=400, detail="备份无效或不兼容") from exc
    finally:
        os.unlink(path)
