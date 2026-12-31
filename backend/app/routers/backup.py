"""备份与恢复。

- 备份：SQLite 在线备份 API 生成全量快照（含账号、进度、成绩），用于整体兜底。
- 恢复：只替换题库与分类（学校/班级/学年/课程/公共题库或班级分支/阶段/题目），
  按 id 对齐——备份里没有的题目会被删除，备份里有的题目被覆盖或新增。
  账号、学习进度、模拟成绩一律不动：题目被删掉时，进度随题目一起消失。
- 兼容旧版备份（学校 → 班级/科目 → 学期 → 阶段）：读取时转换为新层级，
  数据会并入同名学年/课程/分支，题目与阶段 id 保留。
"""

import json
import os
import sqlite3
import tempfile
import uuid
from collections import defaultdict
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from ..auth import require_admin, require_user
from ..config import UPLOAD_MAX_MB
from ..db import DEFAULT_SCHOOL_NAME, connect, get_db, transaction
from ..services.backup_store import create_snapshot
from ..services.importer import stem_hash
from ..services.question_media import _path, read_media, store_media, validate_media_content
from ..services.questions import normalize_question

router = APIRouter(prefix="/api", tags=["backup"], dependencies=[Depends(require_user)])

# 新层级备份的基础列。
BASE_COLUMNS = {
    "schools": ("id", "name"),
    "classes": ("id", "school_id", "name"),
    "years": ("id", "school_id", "name"),
    "courses": ("id", "year_id", "name"),
    "branches": ("id", "course_id", "class_id"),
    "phases": ("id", "branch_id", "name"),
    "questions": (
        "id", "branch_id", "year_id", "phase_id", "stem", "answer", "stem_hash", "created_at",
    ),
}
OPTIONAL_COLUMNS = {
    "years": (("sort_order", 0),),
    "courses": (("sort_order", 0),),
    "branches": (("sort_order", 0),),
    "phases": (("sort_order", 0),),
    "questions": (
        ("type", "qa"), ("options", None), ("answer_ids", None), ("explanation", ""),
        ("revision", None), ("images", "[]"), ("tables", "[]"),
        ("section", ""), ("source_location", ""), ("subtype", ""), ("language", ""),
    ),
}
# 先删子表再删父表，避免级联删掉备份里仍然存在的行；写入顺序相反，父表先落。
DELETE_ORDER = ("questions", "phases", "branches", "courses", "years", "classes", "schools")
INSERT_ORDER = ("schools", "classes", "years", "courses", "branches", "phases", "questions")

# 旧版备份（科目 → 学期 → 阶段）的列定义，用于读取后转换为新层级。
LEGACY_BASE_COLUMNS = {
    "schools": ("id", "name"),
    "classes": ("id", "school_id", "name"),
    "subjects": ("id", "name"),
    "terms": ("id", "subject_id", "name"),
    "phases": ("id", "term_id", "name"),
    "questions": (
        "id", "subject_id", "term_id", "phase_id", "stem", "answer", "stem_hash", "created_at",
    ),
}
LEGACY_OPTIONAL_COLUMNS = {
    "subjects": (("school_id", None), ("class_id", None)),
    "questions": OPTIONAL_COLUMNS["questions"],
}
LEGACY_OPTIONAL_TABLES = {"schools", "classes"}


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
                # Media bytes are stored on disk, so embed the referenced files in
                # the portable snapshot as well. Old restore code ignores this table.
                destination.execute(
                    "CREATE TABLE media_assets (id TEXT PRIMARY KEY,"
                    " content BLOB NOT NULL, content_type TEXT NOT NULL)"
                )
                question_columns = {
                    row[1] for row in destination.execute('PRAGMA table_info("questions")')
                }
                references = set()
                if "images" in question_columns:
                    for (raw_images,) in destination.execute(
                        'SELECT images FROM "questions" WHERE images IS NOT NULL AND images != ""'
                    ):
                        try:
                            images = json.loads(raw_images)
                        except (TypeError, ValueError) as exc:
                            raise ValueError("题库中存在无效的图片引用") from exc
                        if not isinstance(images, list):
                            raise ValueError("题库中存在无效的图片引用")
                        for item in images:
                            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                                raise ValueError("题库中存在无效的图片引用")
                            references.add(item["id"])
                for media_id in sorted(references):
                    try:
                        content, content_type = read_media(media_id)
                        validate_media_content(media_id, content, content_type)
                    except (OSError, ValueError) as exc:
                        raise ValueError(f"题库引用的图片文件缺失或损坏：{media_id}") from exc
                    destination.execute(
                        "INSERT INTO media_assets (id, content, content_type) VALUES (?, ?, ?)",
                        (media_id, content, content_type),
                    )
                # Also embed media referenced only by historical simulation snapshots
                # (e.g. questions deleted after a simulation was taken). Skip unavailable
                # legacy assets gracefully instead of blocking backup creation.
                sim_item_columns = {
                    row[1] for row in destination.execute('PRAGMA table_info("simulation_items")')
                }
                if "images" in sim_item_columns:
                    sim_references = set()
                    for (raw_images,) in destination.execute(
                        'SELECT images FROM "simulation_items" WHERE images IS NOT NULL AND images != ""'
                    ):
                        try:
                            images = json.loads(raw_images)
                        except (TypeError, ValueError):
                            continue
                        if not isinstance(images, list):
                            continue
                        for item in images:
                            if isinstance(item, dict) and isinstance(item.get("id"), str):
                                sim_references.add(item["id"])
                    for media_id in sorted(sim_references - references):
                        try:
                            content, content_type = read_media(media_id)
                            validate_media_content(media_id, content, content_type)
                        except (OSError, ValueError):
                            continue
                        destination.execute(
                            "INSERT OR IGNORE INTO media_assets (id, content, content_type) VALUES (?, ?, ?)",
                            (media_id, content, content_type),
                        )
                destination.commit()
            finally:
                destination.close()
        finally:
            source.close()
    except ValueError as exc:
        os.unlink(path)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        os.unlink(path)
        raise
    return FileResponse(
        path, media_type="application/octet-stream", filename="exam-backup.db",
        background=BackgroundTask(os.unlink, path),
    )


def _table_exists(source: sqlite3.Connection, table: str) -> str | None:
    row = source.execute("SELECT type FROM sqlite_master WHERE name = ?", (table,)).fetchone()
    return row[0] if row else None


def _read_table(
    source: sqlite3.Connection,
    table: str,
    base: tuple[str, ...],
    optional: tuple[tuple[str, object], ...] = (),
    allow_missing: bool = False,
) -> tuple[tuple[str, ...], list[tuple]]:
    """读取一张表，校验基础列并按默认值补齐旧版本缺少的可选列。"""
    kind = _table_exists(source, table)
    defaults = dict(optional)
    if kind is None:
        if allow_missing:
            return base + tuple(defaults), []
        raise ValueError("备份缺少题库表")
    if kind != "table":
        raise ValueError("备份表结构不兼容")
    actual = {row[1] for row in source.execute(f'PRAGMA table_info("{table}")')}
    if not set(base).issubset(actual):
        raise ValueError("备份表结构不兼容")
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
    return base + tuple(defaults), rows


def _read_backup(source: sqlite3.Connection) -> tuple[dict, dict]:
    """只读题库与分类；备份里的进度、成绩、账号一律不导入。"""
    has_new = _table_exists(source, "years") is not None and _table_exists(source, "subjects") is None
    if has_new:
        columns: dict[str, tuple[str, ...]] = {}
        data: dict[str, list[tuple]] = {}
        for table, base in BASE_COLUMNS.items():
            cols, rows = _read_table(source, table, base, OPTIONAL_COLUMNS.get(table, ()))
            columns[table] = cols
            data[table] = rows
        return columns, data
    if _table_exists(source, "subjects") is not None:
        return _read_legacy_backup(source)
    raise ValueError("备份缺少题库表")


def _read_legacy_backup(source: sqlite3.Connection) -> tuple[dict, dict]:
    """读取旧层级备份并转换为新层级。"""
    raw_cols: dict[str, tuple[str, ...]] = {}
    raw: dict[str, list[tuple]] = {}
    for table, base in LEGACY_BASE_COLUMNS.items():
        cols, rows = _read_table(
            source, table, base, LEGACY_OPTIONAL_COLUMNS.get(table, ()),
            allow_missing=table in LEGACY_OPTIONAL_TABLES,
        )
        raw_cols[table] = cols
        raw[table] = rows

    def dicts(table: str) -> list[dict]:
        return [dict(zip(raw_cols[table], row)) for row in raw[table]]

    schools = dicts("schools")
    if not schools:
        schools = [{"id": 1, "name": DEFAULT_SCHOOL_NAME}]
    school_ids = {s["id"] for s in schools}
    classes = dicts("classes")
    class_by_id = {c["id"]: c for c in classes}
    if any(c["school_id"] not in school_ids for c in classes):
        raise ValueError("备份中的班级不属于有效学校")
    subjects = dicts("subjects")
    subject_by_id = {s["id"]: s for s in subjects}
    for subject in subjects:
        if subject.get("school_id") is None:
            subject["school_id"] = sorted(school_ids)[0]
        if subject["school_id"] not in school_ids:
            raise ValueError("备份中的分类不完整")
        class_id = subject.get("class_id")
        if class_id is not None and class_by_id.get(class_id, {}).get("school_id") != subject["school_id"]:
            raise ValueError("备份中的科目与班级不属于同一学校")
    terms = dicts("terms")
    term_by_id = {t["id"]: t for t in terms}
    terms_by_subject: dict[int, list[dict]] = defaultdict(list)
    for term in terms:
        if term["subject_id"] not in subject_by_id:
            raise ValueError("备份中的分类不完整")
        terms_by_subject[term["subject_id"]].append(term)
    phases = dicts("phases")
    for phase in phases:
        if phase["term_id"] not in term_by_id:
            raise ValueError("备份中的分类不完整")
    questions = dicts("questions")

    # 学年：旧（学校, 学期名）合并。没有学期的旧科目归入每校一个「未分类学年」。
    year_keys: set[tuple[int, str]] = set()
    term_year_key: dict[int, tuple[int, str]] = {}
    for term in terms:
        subject = subject_by_id[term["subject_id"]]
        key = (subject["school_id"], term["name"])
        term_year_key[term["id"]] = key
        year_keys.add(key)
    used_year_names: dict[int, set[str]] = defaultdict(set)
    for school_id, name in year_keys:
        used_year_names[school_id].add(name)
    unclassified_name: dict[int, str] = {}
    for subject in subjects:
        if not terms_by_subject.get(subject["id"]):
            school_id = subject["school_id"]
            if school_id not in unclassified_name:
                name = "未分类学年"
                counter = 2
                while name in used_year_names[school_id]:
                    name = f"未分类学年 ({counter})"
                    counter += 1
                unclassified_name[school_id] = name
                year_keys.add((school_id, name))
                used_year_names[school_id].add(name)
    year_ids: dict[tuple[int, str], int] = {}
    year_rows: list[dict] = []
    year_orders: dict[int, int] = defaultdict(int)
    for school_id, name in sorted(year_keys):
        year_id = len(year_rows) + 1
        year_ids[(school_id, name)] = year_id
        year_rows.append({
            "id": year_id, "school_id": school_id, "name": name,
            "sort_order": year_orders[school_id],
        })
        year_orders[school_id] += 1
    term_year = {term_id: year_ids[key] for term_id, key in term_year_key.items()}

    # 课程：旧（学年, 科目名）合并。
    course_defs: set[tuple[int, str]] = set()
    for subject in subjects:
        subject_terms = terms_by_subject.get(subject["id"], [])
        if subject_terms:
            for term in subject_terms:
                course_defs.add((term_year[term["id"]], subject["name"]))
        else:
            year_id = year_ids[(subject["school_id"], unclassified_name[subject["school_id"]])]
            course_defs.add((year_id, subject["name"]))
    course_ids: dict[tuple[int, str], int] = {}
    course_rows: list[dict] = []
    course_orders: dict[int, int] = defaultdict(int)
    for year_id, name in sorted(course_defs):
        course_id = len(course_rows) + 1
        course_ids[(year_id, name)] = course_id
        course_rows.append({
            "id": course_id, "year_id": year_id, "name": name,
            "sort_order": course_orders[year_id],
        })
        course_orders[year_id] += 1

    # 分支：旧（科目, 学期）按 class_id 落到公共题库或班级分支。
    branch_defs: set[tuple[int, int | None]] = set()
    for subject in subjects:
        subject_terms = terms_by_subject.get(subject["id"], [])
        year_list = (
            [term_year[term["id"]] for term in subject_terms]
            if subject_terms
            else [year_ids[(subject["school_id"], unclassified_name[subject["school_id"]])]]
        )
        for year_id in year_list:
            course_id = course_ids[(year_id, subject["name"])]
            branch_defs.add((course_id, subject.get("class_id")))
    branch_ids: dict[tuple[int, int | None], int] = {}
    branch_rows: list[dict] = []
    branch_orders: dict[int, int] = defaultdict(int)
    for course_id, class_id in sorted(
        branch_defs,
        key=lambda item: (
            item[0],
            item[1] is not None,
            (class_by_id.get(item[1], {}).get("name") or "") if item[1] is not None else "",
            item[1] or 0,
        ),
    ):
        branch_id = len(branch_rows) + 1
        branch_ids[(course_id, class_id)] = branch_id
        branch_rows.append({
            "id": branch_id, "course_id": course_id, "class_id": class_id,
            "sort_order": branch_orders[course_id],
        })
        branch_orders[course_id] += 1

    scope_map: dict[tuple[int, int], tuple[int, int]] = {}
    for subject in subjects:
        for term in terms_by_subject.get(subject["id"], []):
            year_id = term_year[term["id"]]
            course_id = course_ids[(year_id, subject["name"])]
            scope_map[(subject["id"], term["id"])] = (
                branch_ids[(course_id, subject.get("class_id"))], year_id,
            )

    # 阶段：旧阶段按新分支合并，id 尽量保留；旧阶段 id 也映射到合并后的 id。
    phase_rows: list[dict] = []
    phase_orders: dict[int, int] = defaultdict(int)
    phase_new_id: dict[int, int] = {}
    phase_key_to_id: dict[tuple[int, str], int] = {}
    phase_term = {phase["id"]: phase["term_id"] for phase in phases}
    for phase in sorted(phases, key=lambda item: item["id"]):
        term = term_by_id[phase["term_id"]]
        mapped = scope_map.get((term["subject_id"], term["id"]))
        if mapped is None:
            raise ValueError("备份中的分类不完整")
        branch_id = mapped[0]
        key = (branch_id, phase["name"])
        if key not in phase_key_to_id:
            phase_id = len(phase_rows) + 1
            phase_key_to_id[key] = phase_id
            phase_rows.append({
                "id": phase_id, "branch_id": branch_id, "name": phase["name"],
                "sort_order": phase_orders[branch_id],
            })
            phase_orders[branch_id] += 1
        phase_new_id[phase["id"]] = phase_key_to_id[key]

    question_rows: list[dict] = []
    for question in sorted(questions, key=lambda item: item["id"]):
        mapped = scope_map.get((question["subject_id"], question["term_id"]))
        if mapped is None or phase_term.get(question["phase_id"]) != question["term_id"]:
            raise ValueError("备份中的题目或分类不完整")
        branch_id, year_id = mapped
        new_phase_id = phase_new_id.get(question["phase_id"])
        if new_phase_id is None:
            raise ValueError("备份中的题目或分类不完整")
        question_rows.append({
            "id": question["id"], "branch_id": branch_id, "year_id": year_id,
            "phase_id": new_phase_id, "stem": question["stem"], "answer": question["answer"],
            "stem_hash": question["stem_hash"], "created_at": question["created_at"],
            "type": question["type"], "options": question["options"],
            "answer_ids": question["answer_ids"], "explanation": question["explanation"],
            "revision": question["revision"], "images": question["images"],
            "tables": question["tables"],
            "section": question["section"], "source_location": question["source_location"],
            "subtype": question["subtype"], "language": question["language"],
        })

    out_columns = {
        table: base + tuple(dict(OPTIONAL_COLUMNS.get(table, ())))
        for table, base in BASE_COLUMNS.items()
    }
    out_data = {
        "schools": [(row["id"], row["name"]) for row in schools],
        "classes": [(row["id"], row["school_id"], row["name"]) for row in classes],
        "years": [tuple(row[name] for name in out_columns["years"]) for row in year_rows],
        "courses": [tuple(row[name] for name in out_columns["courses"]) for row in course_rows],
        "branches": [tuple(row[name] for name in out_columns["branches"]) for row in branch_rows],
        "phases": [tuple(row[name] for name in out_columns["phases"]) for row in phase_rows],
        "questions": [tuple(row[name] for name in out_columns["questions"]) for row in question_rows],
    }
    return out_columns, out_data


def _read_backup_media(source: sqlite3.Connection) -> dict[str, tuple[bytes, str]]:
    """Read and verify media embedded in a newer backup snapshot."""
    table = _table_exists(source, "media_assets")
    if table is None:
        return {}
    if table != "table":
        raise ValueError("备份媒体表结构不兼容")
    columns = {row[1] for row in source.execute('PRAGMA table_info("media_assets")')}
    if not {"id", "content", "content_type"}.issubset(columns):
        raise ValueError("备份媒体表结构不兼容")
    assets: dict[str, tuple[bytes, str]] = {}
    for media_id, content, content_type in source.execute(
        'SELECT id, content, content_type FROM "media_assets"'
    ):
        if not isinstance(content, (bytes, bytearray)):
            raise ValueError("备份中的图片内容无效")
        detected = validate_media_content(media_id, bytes(content), content_type)
        if media_id in assets:
            raise ValueError("备份中存在重复的图片")
        assets[media_id] = (bytes(content), detected)
    return assets


def _validate(
    columns: dict,
    data: dict,
    media_assets: dict[str, tuple[bytes, str]] | None = None,
) -> None:
    school_ids = {r[0] for r in data["schools"]}
    if not school_ids:
        data["schools"] = [(1, DEFAULT_SCHOOL_NAME)]
        school_ids = {1}
    class_schools = {row[0]: row[1] for row in data["classes"]}
    if any(school_id not in school_ids for school_id in class_schools.values()):
        raise ValueError("备份中的班级不属于有效学校")
    year_schools = {row[0]: row[1] for row in data["years"]}
    if any(school_id not in school_ids for school_id in year_schools.values()):
        raise ValueError("备份中的学年不属于有效学校")
    course_years = {row[0]: row[1] for row in data["courses"]}
    if any(year_id not in year_schools for year_id in course_years.values()):
        raise ValueError("备份中的课程不属于有效学年")
    branch_courses = {row[0]: row[1] for row in data["branches"]}
    branch_classes = {row[0]: row[2] for row in data["branches"]}
    for branch_id, course_id in branch_courses.items():
        if course_id not in course_years:
            raise ValueError("备份中的分类不完整")
        class_id = branch_classes[branch_id]
        if class_id is not None:
            school_id = year_schools[course_years[course_id]]
            if class_schools.get(class_id) != school_id:
                raise ValueError("备份中的课程分支与班级不属于同一学校")
    phase_branches = {row[0]: row[1] for row in data["phases"]}
    if any(branch_id not in branch_courses for branch_id in phase_branches.values()):
        raise ValueError("备份中的分类不完整")
    for row in data["questions"]:
        question = dict(zip(columns["questions"], row))
        branch_id = question["branch_id"]
        year_id = question["year_id"]
        phase_id = question["phase_id"]
        if (
            branch_id not in branch_courses
            or year_id not in year_schools
            or phase_id not in phase_branches
            or phase_branches[phase_id] != branch_id
            or course_years[branch_courses[branch_id]] != year_id
            or not isinstance(question["stem"], str)
            or not question["stem"].strip()
            or not isinstance(question["answer"], str)
            or not question["answer"].strip()
            or question["stem_hash"] != stem_hash(question["stem"])
        ):
            raise ValueError("备份中的题目或分类不完整")
    # 旧备份没有版本标识，为每道题生成独立标识；新备份保留以便草稿匹配。
    revision_index = columns["questions"].index("revision")
    data["questions"] = [
        row[:revision_index]
        + (row[revision_index] or uuid.uuid4().hex,)
        + row[revision_index + 1:]
        for row in data["questions"]
    ]
    validated_questions = []
    images_index = columns["questions"].index("images")
    tables_index = columns["questions"].index("tables")
    section_index = columns["questions"].index("section")
    source_location_index = columns["questions"].index("source_location")
    subtype_index = columns["questions"].index("subtype")
    language_index = columns["questions"].index("language")
    for row in data["questions"]:
        question = dict(zip(columns["questions"], row))
        raw_images = question.get("images")
        raw_tables = question.get("tables")
        images = json.loads(raw_images) if raw_images is not None else None
        tables = json.loads(raw_tables) if raw_tables is not None else None
        normalized = normalize_question(
            stem=question["stem"], answer=question["answer"], type=question["type"],
            explanation=question["explanation"],
            options=json.loads(question["options"]) if question["options"] is not None else None,
            answer_ids=json.loads(question["answer_ids"]) if question["answer_ids"] is not None else None,
            section=question.get("section") or "",
            source_location=question.get("source_location") or "",
            subtype=question.get("subtype") or "",
            language=question.get("language") or "",
            images=images, tables=tables,
        )
        for image in normalized["images"]:
            if media_assets is None or image["id"] not in media_assets:
                raise ValueError("备份缺少题目图片附件")
        updated = list(row)
        updated[images_index] = json.dumps(normalized["images"], ensure_ascii=False)
        updated[tables_index] = json.dumps(normalized["tables"], ensure_ascii=False)
        updated[section_index] = normalized["section"]
        updated[source_location_index] = normalized["source_location"]
        updated[subtype_index] = normalized["subtype"]
        updated[language_index] = normalized["language"]
        validated_questions.append(tuple(updated))
    data["questions"] = validated_questions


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
            media_assets = _read_backup_media(source)
        finally:
            source.close()
        _validate(columns, data, media_assets)
        written_media: list[str] = []
        for media_id, (content, _) in media_assets.items():
            if not _path(media_id).exists():
                store_media(content, media_id)
                written_media.append(media_id)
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
        for media_id in locals().get("written_media", []):
            _path(media_id).unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="备份无效或不兼容") from exc
    except Exception:
        for media_id in locals().get("written_media", []):
            _path(media_id).unlink(missing_ok=True)
        raise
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
