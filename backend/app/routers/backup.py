"""通过 SQLite 在线备份 API 生成一致性快照。"""

import json
import os
import sqlite3
import tempfile
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from ..auth import require_token
from ..config import UPLOAD_MAX_MB
from ..db import DEFAULT_SCHOOL_NAME, connect, get_db
from ..services.importer import stem_hash
from ..services.questions import normalize_question

router = APIRouter(prefix="/api", tags=["backup"], dependencies=[Depends(require_token)])

# 基础列在所有版本的备份里都存在；v0.6/v0.8/v0.9 新增列按默认值补齐，兼容旧备份。
BASE_COLUMNS = {
    "schools": ("id", "name"),
    "subjects": ("id", "name"),
    "terms": ("id", "subject_id", "name"),
    "phases": ("id", "term_id", "name"),
    "questions": (
        "id", "subject_id", "term_id", "phase_id", "stem", "answer", "stem_hash", "created_at",
    ),
}
# v0.8 之前的备份没有 schools 表，恢复时统一归入默认学校。
OPTIONAL_TABLES = {"schools"}
OPTIONAL_COLUMNS = {
    "subjects": (("school_id", None),),
    "questions": (("type", "qa"), ("options", None), ("answer_ids", None), ("revision", None)),
}
# 恢复时先清掉依赖题目 id 的附属数据，避免错位
EXTRA_COLUMNS = {
    "question_progress": ("question_id", "attempts", "correct", "wrong", "last_correct", "mastered", "last_answered_at"),
    "simulations": ("id", "subject_id", "term_id", "phase_id", "total", "correct_count", "score", "duration_seconds", "created_at"),
    "simulation_items": ("id", "simulation_id", "question_id", "stem", "type", "options", "answer_ids", "answer_ids_given", "is_correct"),
    "practice_daily": ("day", "attempts"),
}
OPTIONAL_COLUMNS["simulations"] = (("submission_id", None),)
OPTIONAL_COLUMNS["question_progress"] = (
    ("known", None),
    ("flagged", 0),
    ("last_reviewed_at", None),
)
ALL_COLUMNS = {**BASE_COLUMNS, **EXTRA_COLUMNS}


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
            columns: dict[str, tuple[str, ...]] = {}
            data = {}
            for table, base in ALL_COLUMNS.items():
                kind = source.execute("SELECT type FROM sqlite_master WHERE name = ?", (table,)).fetchone()
                if not kind and (table in EXTRA_COLUMNS or table in OPTIONAL_TABLES):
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
        finally:
            source.close()
        school_ids = {r[0] for r in data["schools"]}
        if not school_ids:
            data["schools"] = [(1, DEFAULT_SCHOOL_NAME)]
            school_ids = {1}
        school_index = columns["subjects"].index("school_id")
        subjects = []
        for row in data["subjects"]:
            school_id = row[school_index]
            if school_id not in school_ids:
                if school_id is not None:
                    raise ValueError("备份中的分类不完整")
                school_id = sorted(school_ids)[0]
                row = row[:school_index] + (school_id,) + row[school_index + 1:]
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
                               options=json.loads(question["options"]) if question["options"] is not None else None,
                               answer_ids=json.loads(question["answer_ids"]) if question["answer_ids"] is not None else None)
        question_ids = {r[0] for r in data["questions"]}
        sim_ids = {r[0] for r in data["simulations"]}
        progress_index = {name: i for i, name in enumerate(columns["question_progress"])}
        for row in data["question_progress"]:
            qid = row[progress_index["question_id"]]
            attempts = row[progress_index["attempts"]]
            correct = row[progress_index["correct"]]
            wrong = row[progress_index["wrong"]]
            last = row[progress_index["last_correct"]]
            mastered = row[progress_index["mastered"]]
            known = row[progress_index["known"]]
            flagged = row[progress_index["flagged"]]
            if (qid not in question_ids or min(attempts, correct, wrong) < 0
                    or attempts != correct + wrong or last not in (None, 0, 1)
                    or mastered not in (0, 1) or known not in (None, 0, 1) or flagged not in (0, 1)):
                raise ValueError("进度数据不合法")
        for row in data["simulations"]:
            if row[4] < 1 or not 0 <= row[5] <= row[4] or not 0 <= row[6] <= 100 or not 0 <= row[7] <= 86400:
                raise ValueError("模拟成绩不合法")
        for row in data["simulation_items"]:
            if row[1] not in sim_ids or (row[2] is not None and row[2] not in question_ids) or row[8] not in (0, 1):
                raise ValueError("模拟快照引用不合法")
            normalize_question(stem=row[3], type=row[4], options=json.loads(row[5]), answer_ids=json.loads(row[6]))
            given = json.loads(row[7])
            if not isinstance(given, list) or any(not isinstance(v, str) for v in given):
                raise ValueError("模拟答案不合法")
        for day, attempts in data["practice_daily"]:
            from datetime import date
            date.fromisoformat(day)
            if not isinstance(attempts, int) or attempts < 0:
                raise ValueError("每日统计不合法")
        try:
            conn.execute("BEGIN IMMEDIATE")
            for table in reversed(ALL_COLUMNS):
                conn.execute(f'DELETE FROM "{table}"')
            for table in ALL_COLUMNS:
                fields = ", ".join(f'"{name}"' for name in columns[table])
                placeholders = ", ".join("?" for _ in columns[table])
                conn.executemany(
                    f'INSERT INTO "{table}" ({fields}) VALUES ({placeholders})', data[table]
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return {"restored": len(data["questions"])}
    except (sqlite3.DatabaseError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise HTTPException(status_code=400, detail="备份无效或不兼容") from exc
    finally:
        os.unlink(path)
