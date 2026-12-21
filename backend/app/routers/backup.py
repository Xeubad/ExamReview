"""备份与恢复。

- 备份：SQLite 在线备份 API 生成全量快照（含账号、进度、成绩），用于整体兜底。
- 恢复：只替换题库与分类（学校/班级/科目/学期/阶段/题目），按 id 对齐——
  备份里没有的题目会被删除，备份里有的题目被覆盖或新增。
  账号、学习进度、模拟成绩一律不动：题目被删掉时，进度随题目一起消失。
"""

import json
import os
import sqlite3
import tempfile
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from ..auth import require_admin, require_user
from ..config import UPLOAD_MAX_MB
from ..db import DEFAULT_SCHOOL_NAME, connect, get_db, transaction
from ..services.backup_store import create_snapshot
from ..services.importer import stem_hash
from ..services.questions import normalize_question

router = APIRouter(prefix="/api", tags=["backup"], dependencies=[Depends(require_user)])

# 基础列在所有版本的备份里都存在；v0.6/v0.8/v0.9 新增列按默认值补齐，兼容旧备份。
BASE_COLUMNS = {
    "schools": ("id", "name"),
    "classes": ("id", "school_id", "name"),
    "subjects": ("id", "name"),
    "terms": ("id", "subject_id", "name"),
    "phases": ("id", "term_id", "name"),
    "questions": (
        "id", "subject_id", "term_id", "phase_id", "stem", "answer", "stem_hash", "created_at",
    ),
}
# v0.8 之前的备份没有 schools 表，恢复时统一归入默认学校。
OPTIONAL_TABLES = {"schools", "classes"}
OPTIONAL_COLUMNS = {
    "subjects": (("school_id", None), ("class_id", None)),
    "questions": (("type", "qa"), ("options", None), ("answer_ids", None), ("explanation", ""), ("revision", None)),
}
# 先删子表再删父表，避免级联删掉备份里仍然存在的行；写入顺序相反，父表先落。
DELETE_ORDER = ("questions", "phases", "terms", "subjects", "classes", "schools")
INSERT_ORDER = ("schools", "classes", "subjects", "terms", "phases", "questions")


@router.get("/backup", dependencies=[Depends(require_admin)])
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


def _read_backup(source: sqlite3.Connection) -> tuple[dict, dict]:
    """只读题库与分类；备份里的进度、成绩、账号一律不导入。"""
    columns: dict[str, tuple[str, ...]] = {}
    data: dict[str, list[tuple]] = {}
    for table, base in BASE_COLUMNS.items():
        kind = source.execute("SELECT type FROM sqlite_master WHERE name = ?", (table,)).fetchone()
        if not kind and table in OPTIONAL_TABLES:
            columns[table] = base + tuple(dict(OPTIONAL_COLUMNS.get(table, ())))
            data[table] = []
            continue
        if not kind or kind[0] != "table":
            raise ValueError("备份缺少题库表")
        actual = {row[1] for row in source.execute(f'PRAGMA table_info("{table}")')}
        if not set(base).issubset(actual):
            raise ValueError("备份表结构不兼容")
        defaults = dict(OPTIONAL_COLUMNS.get(table, ()))
        present = tuple(name for name in defaults if name in actual)
        select = base + present
        fields = ", ".join(f'"{name}"' for name in select)
        rows = source.execute(f'SELECT {fields} FROM "{table}"').fetchall()
        if defaults:
            index = {name: i for i, name in enumerate(select)}
            rows = [
                row[: len(base)]
                + tuple(
                    row[index[name]] if name in present else defaults[name]
                    for name in defaults
                )
                for row in rows
            ]
            columns[table] = base + tuple(defaults)
        else:
            columns[table] = select
        data[table] = rows
    return columns, data


def _validate(columns: dict, data: dict) -> None:
    school_ids = {r[0] for r in data["schools"]}
    if not school_ids:
        data["schools"] = [(1, DEFAULT_SCHOOL_NAME)]
        school_ids = {1}
    school_index = columns["subjects"].index("school_id")
    class_index = columns["subjects"].index("class_id")
    class_schools = {row[0]: row[1] for row in data["classes"]}
    if any(school_id not in school_ids for school_id in class_schools.values()):
        raise ValueError("备份中的班级不属于有效学校")
    subjects = []
    for row in data["subjects"]:
        school_id = row[school_index]
        if school_id not in school_ids:
            if school_id is not None:
                raise ValueError("备份中的分类不完整")
            school_id = sorted(school_ids)[0]
            row = row[:school_index] + (school_id,) + row[school_index + 1:]
        if row[class_index] is not None and class_schools.get(row[class_index]) != school_id:
            raise ValueError("备份中的科目与班级不属于同一学校")
        subjects.append(row)
    data["subjects"] = subjects
    subject_ids = {r[0] for r in data["subjects"]}
    terms = {r[0]: r[1] for r in data["terms"]}
    phases = {r[0]: r[1] for r in data["phases"]}
    if (any(r[1] not in subject_ids for r in data["terms"])
            or any(r[1] not in terms for r in data["phases"])):
        raise ValueError("备份中的分类不完整")
    for row in data["questions"]:
        if (terms.get(row[2]) != row[1] or phases.get(row[3]) != row[2]
                or not isinstance(row[4], str) or not row[4].strip()
                or not isinstance(row[5], str) or not row[5].strip()
                or row[6] != stem_hash(row[4])):
            raise ValueError("备份中的题目或分类不完整")
    # 旧备份没有版本标识，为每道题生成独立标识；新备份保留以便草稿匹配。
    data["questions"] = [row[:-1] + (row[-1] or uuid.uuid4().hex,) for row in data["questions"]]
    for row in data["questions"]:
        question = dict(zip(columns["questions"], row))
        normalize_question(stem=question["stem"], answer=question["answer"], type=question["type"],
                           explanation=question["explanation"],
                           options=json.loads(question["options"]) if question["options"] is not None else None,
                           answer_ids=json.loads(question["answer_ids"]) if question["answer_ids"] is not None else None)


@router.post("/restore", dependencies=[Depends(require_admin)])
async def restore(file: UploadFile = File(...), conn=Depends(get_db)):
    """校验备份后事务性地替换题库与分类，不执行备份中的数据库结构。"""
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
            columns, data = _read_backup(source)
        finally:
            source.close()
        _validate(columns, data)
        # 恢复会删除备份里没有的题目，先保留一份当前数据库的一致快照。
        snapshot = create_snapshot("restore")
        try:
            with transaction(conn, immediate=True):
                removed = {
                    table: _delete_missing(conn, table, data[table])
                    for table in DELETE_ORDER
                }
                _stage_class_names(conn, data["classes"])
                for table in INSERT_ORDER:
                    _upsert(conn, table, columns[table], data[table])
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=400, detail="备份与现有题库冲突") from exc
        return {
            "restored": len(data["questions"]),
            "removed": removed["questions"],
            "snapshot": snapshot.name if snapshot else None,
        }
    except (sqlite3.DatabaseError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise HTTPException(status_code=400, detail="备份无效或不兼容") from exc
    finally:
        os.unlink(path)


def _stage_class_names(conn: sqlite3.Connection, rows: list[tuple]) -> None:
    """Free class names that will change, without replacing referenced class IDs."""
    existing = {row[0]: (row[1], row[2]) for row in conn.execute("SELECT id, school_id, name FROM classes")}
    reserved = {name for _, name in existing.values()} | {name for _, _, name in rows}
    for class_id, school_id, name in rows:
        if class_id not in existing or existing[class_id] == (school_id, name):
            continue
        temporary = f"restore:{uuid.uuid4().hex}"
        while temporary in reserved:
            temporary = f"restore:{uuid.uuid4().hex}"
        reserved.add(temporary)
        conn.execute("UPDATE classes SET name=? WHERE id=?", (temporary, class_id))


def _delete_missing(conn: sqlite3.Connection, table: str, rows: list[tuple]) -> int:
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS _restore_ids (id INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM _restore_ids")
    conn.executemany("INSERT OR IGNORE INTO _restore_ids (id) VALUES (?)", [(row[0],) for row in rows])
    return conn.execute(
        f'DELETE FROM "{table}" WHERE id NOT IN (SELECT id FROM _restore_ids)'
    ).rowcount


def _upsert(conn: sqlite3.Connection, table: str, columns: tuple[str, ...], rows: list[tuple]) -> None:
    if not rows:
        return
    fields = ", ".join(f'"{name}"' for name in columns)
    placeholders = ", ".join("?" for _ in columns)
    updates = ", ".join(f'"{name}" = excluded."{name}"' for name in columns if name != "id")
    conn.executemany(
        f'INSERT INTO "{table}" ({fields}) VALUES ({placeholders})'
        f" ON CONFLICT(id) DO UPDATE SET {updates}",
        rows,
    )
