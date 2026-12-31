"""文件导入：上传 JSON / CSV。"""

import asyncio
import io
import base64
import hashlib
import json
import sqlite3

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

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
    stem_hash,
    stem_match_key,
    strip_json_fence,
)
from ..services.docx_importer import parse_docx
from ..services.import_analyzer import (
    analyze_tabular_or_json,
    build_docx_analysis,
    detect_import_scope,
    resolve_or_create_scope,
)
from ..services.import_stages import clear_stage, complete_stage, completed_result, create_stage, read_stage, stage_replacement
from ..services.question_media import normalize_media
from ..services.question_media import _path, store_media, validate_media_content
from ..services.questions import check_scope, insert_question, normalize_images, normalize_question, normalize_tables, write_question_update
from ..db import transaction

router = APIRouter(prefix="/api", tags=["import"], dependencies=[Depends(require_user)])


class DocxRowIn(BaseModel):
    index: int = Field(ge=0)
    stem: str = Field(min_length=1, max_length=5000)
    answer: str = Field(default="", max_length=5000)
    type: str = "qa"
    subtype: str | None = Field(default=None, max_length=40)
    language: str | None = Field(default=None, max_length=20)
    branch_id: int | None = Field(default=None, gt=0)
    year_id: int | None = Field(default=None, gt=0)
    phase_id: int | None = Field(default=None, gt=0)
    options: list[dict] = Field(default_factory=list)
    answer_ids: list[str] = Field(default_factory=list)
    explanation: str = ""
    section: str | None = Field(default=None, max_length=200)
    source_location: str | None = Field(default=None, max_length=300)
    images: list[dict] | None = None
    tables: list | None = None


class DuplicateActionIn(BaseModel):
    question_id: int
    action: str
    images: list[dict] | None = None
    tables: list | None = None
    index: int | None = Field(default=None, ge=0)
    row: DocxRowIn | None = None


class AutoCreateScopeIn(BaseModel):
    school_id: int | None = Field(default=None, gt=0)
    year_name: str = Field(min_length=1, max_length=100)
    course_name: str = Field(min_length=1, max_length=100)
    class_name: str = Field(default="", max_length=100)
    phase_name: str = Field(default="期末", max_length=100)


class DocxConfirmIn(BaseModel):
    stage_id: str
    rows: list[DocxRowIn] = Field(default_factory=list)
    duplicate_actions: list[DuplicateActionIn] = Field(default_factory=list)
    auto_create_scope: AutoCreateScopeIn | None = None


def _scope_or_400(conn, branch_id: int, year_id: int, phase_id: int) -> None:
    try:
        check_scope(conn, branch_id, year_id, phase_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _public_image(asset: dict) -> dict:
    return {key: value for key, value in asset.items() if key != "content"}


def _resolve_images(refs: list[dict] | None, source_assets: list[dict]) -> list[dict]:
    """Resolve preview image references into (metadata, bytes) pairs."""
    if refs is None:
        refs = [{"id": item["id"]} for item in source_assets]
    resolved = []
    for ref in refs:
        if not isinstance(ref, dict):
            raise ValueError("图片附件格式不正确")
        asset = next((item for item in source_assets if item["id"] == ref.get("id")), None)
        if not asset:
            raise ValueError("附件不属于本次预览")
        content = base64.b64decode(asset["content"], validate=True)
        media_id = hashlib.sha256(content).hexdigest()
        placement = ref.get("placement", asset["placement"])
        option_id = ref.get("option_id", asset.get("option_id"))
        metadata = {
            "id": media_id,
            "placement": placement,
            "alt": ref.get("alt", asset.get("alt", "")),
        }
        if option_id:
            metadata["option_id"] = option_id
        resolved.append((metadata, content, media_id))
    return resolved


def _resolve_tables(tables: list | None, source_tables: list) -> list:
    return normalize_tables(source_tables if tables is None else tables)


def _parse_json_package(raw: bytes) -> tuple[list[dict], dict[str, tuple[bytes, str]]]:
    """Parse a JSON question package and validate its portable media payload."""
    text = raw.decode("utf-8-sig")
    data = json.loads(strip_json_fence(text))
    rows = parse_json(text)
    media: dict[str, tuple[bytes, str]] = {}
    if isinstance(data, dict) and "media" in data:
        entries = data["media"]
        if not isinstance(entries, list):
            raise ValueError("media 必须是数组")
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                raise ValueError("图片附件格式不正确")
            media_id = entry["id"]
            encoded = entry.get("content")
            content_type = entry.get("content_type")
            if not isinstance(encoded, str) or content_type not in ("image/png", "image/jpeg"):
                raise ValueError("图片附件格式不正确")
            try:
                content = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError) as exc:
                raise ValueError("图片附件内容无效") from exc
            detected = validate_media_content(media_id, content, content_type)
            if media_id in media and media[media_id][0] != content:
                raise ValueError("题包中存在重复的图片")
            media[media_id] = (content, detected)
    for row in rows:
        for image in row.get("images", []):
            media_id = image.get("id")
            if media_id not in media and not _path(media_id).exists():
                raise ValueError("题包缺少图片附件")
    return rows, media


@router.post("/import/docx/preview", dependencies=[Depends(require_admin)])
async def preview_docx(
    file: UploadFile = File(...),
    branch_id: int = Form(0),
    year_id: int = Form(0),
    phase_id: int = Form(0),
    school_id: int = Form(0),
    conn=Depends(get_db),
):
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(status_code=415, detail="仅支持 .docx")
    fallback_scope = None
    if branch_id > 0 and year_id > 0 and phase_id > 0:
        _scope_or_400(conn, branch_id, year_id, phase_id)
        fallback_scope = (branch_id, year_id, phase_id)
    elif not school_id:
        raise HTTPException(status_code=400, detail="请指定有效范围或目标学校")
    raw = await file.read(UPLOAD_MAX_MB * 1024 * 1024 + 1)
    if len(raw) > UPLOAD_MAX_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"文件超过 {UPLOAD_MAX_MB}MB")
    try:
        preview = await asyncio.to_thread(parse_docx, raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    scope_detection = detect_import_scope(
        conn,
        filename=file.filename or "",
        header_lines=preview.header_lines,
        explicit_meta=preview.explicit_meta,
        parser_mode=preview.parser_mode,
        school_id=school_id,
        fallback_scope=fallback_scope,
    )
    matched = scope_detection["matched_scope"]
    if scope_detection["is_full_match"]:
        effective_scope = (matched["branch_id"], matched["year_id"], matched["phase_id"])
    else:
        effective_scope = fallback_scope or (0, 0, 0)
    eff_branch, eff_year, eff_phase = effective_scope
    staged_rows = []
    duplicates = []
    existing_rows = (
        conn.execute(
            "SELECT id, stem, stem_hash, revision FROM questions WHERE branch_id=? AND year_id=? AND phase_id=? ORDER BY id",
            (eff_branch, eff_year, eff_phase),
        ).fetchall()
        if eff_branch and eff_year and eff_phase
        else []
    )
    exact = {item["stem_hash"]: item for item in existing_rows}
    similar = {}
    for item in existing_rows:
        similar.setdefault(stem_match_key(item["stem"]), []).append(item)
    for index, row in enumerate(preview.rows):
        assets = []
        for asset in row.images:
            assets.append({
                "id": asset.id,
                "content": base64.b64encode(asset.content).decode("ascii"),
                "content_type": asset.content_type,
                "placement": asset.placement,
                "alt": asset.alt,
                "rotation": asset.rotation,
                "crop": asset.crop,
                "confidence": asset.confidence,
                "option_id": asset.option_id,
            })
        staged_rows.append({
            "index": index,
            "stem": row.stem,
            "answer": row.answer,
            "type_guess": row.type_guess,
            "subtype": row.subtype,
            "language": row.language,
            "options": row.options,
            "answer_ids": row.answer_ids,
            "explanation": row.explanation,
            "role_guess": row.role_guess,
            "confidence": row.confidence,
            "images": assets,
            "tables": [
                {"markdown": table.markdown, "placement": table.placement, "confidence": table.confidence}
                for table in row.tables
            ],
            "warnings": row.warnings,
            "section": row.section,
            "source_location": row.source_location,
            "original_number": row.original_number,
            "answer_source": row.answer_source,
            "blocking_issues": row.blocking_issues,
            "attachment_issues": row.attachment_issues,
        })
        if not row.stem:
            continue
        existing = exact.get(stem_hash(row.stem))
        key = stem_match_key(row.stem)
        matches = [existing] if existing else similar.get(key, []) if key else []
        for match in matches:
            duplicates.append({
                "index": index,
                "question_id": match["id"],
                "stem": match["stem"],
                "match_type": "exact" if existing else "normalized",
                "revision": match["revision"],
                "assets": [_public_image(a) for a in assets],
            })
    stage_id = create_stage({
        "scope": [eff_branch, eff_year, eff_phase],
        "scope_detection": scope_detection,
        "rows": staged_rows,
        "duplicates": duplicates,
    })
    public_rows = [{**row, "images": [_public_image(asset) for asset in row["images"]]} for row in staged_rows]
    analysis = build_docx_analysis(public_rows, duplicates, parser_mode=preview.parser_mode)
    return {
        "stage_id": stage_id,
        "rows": public_rows,
        "duplicates": duplicates,
        "warnings": preview.warnings,
        "image_count": preview.image_count,
        "table_count": preview.table_count,
        "scope_detection": scope_detection,
        "analysis": analysis,
    }


@router.get("/import/docx/stage/{stage_id}/asset/{asset_id}", dependencies=[Depends(require_admin)])
def staged_asset(stage_id: str, asset_id: str):
    try:
        stage = read_stage(stage_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="导入预览已过期或不存在") from exc
    for row in stage["rows"]:
        for asset in row["images"]:
            if asset["id"] == asset_id:
                try:
                    content = base64.b64decode(asset["content"], validate=True)
                except (ValueError, TypeError):
                    break
                return Response(
                    content=content,
                    media_type=asset["content_type"],
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
                )
    raise HTTPException(status_code=404, detail="预览图片不存在")


@router.post("/import/docx/stage/{stage_id}/row/{index}/attachment/{issue_id}", dependencies=[Depends(require_admin)])
async def replace_staged_attachment(stage_id: str, index: int, issue_id: str, file: UploadFile = File(...)):
    content_type = (file.content_type or "").lower()
    if content_type not in {"image/png", "image/jpeg"}:
        raise HTTPException(status_code=415, detail="补图仅支持 PNG 或 JPEG")
    raw = await file.read(10 * 1024 * 1024 + 1)
    try:
        normalized = normalize_media(raw, content_type)
        asset = stage_replacement(stage_id, index, issue_id, {
            "content": base64.b64encode(normalized.content).decode("ascii"),
            "content_type": normalized.content_type,
        })
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="导入预览已过期或不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _public_image(asset)


@router.post("/import/docx/confirm", dependencies=[Depends(require_admin)])
def confirm_docx(body: DocxConfirmIn, conn=Depends(get_db)):
    replay = completed_result(body.stage_id)
    if replay is not None:
        return replay
    try:
        stage = read_stage(body.stage_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="导入预览已过期或不存在") from exc
    branch_id, year_id, phase_id = stage["scope"]
    created_scopes = 0
    try:
        if body.auto_create_scope is not None:
            with transaction(conn, immediate=True):
                branch_id, year_id, phase_id, created_scopes = resolve_or_create_scope(
                    conn,
                    school_id=body.auto_create_scope.school_id,
                    year_name=body.auto_create_scope.year_name,
                    course_name=body.auto_create_scope.course_name,
                    class_name=body.auto_create_scope.class_name,
                    phase_name=body.auto_create_scope.phase_name,
                )
        elif branch_id and year_id and phase_id:
            check_scope(conn, branch_id, year_id, phase_id)
        elif body.rows and all(r.branch_id and r.year_id and r.phase_id for r in body.rows):
            pass
        else:
            raise ValueError("缺少有效导入范围")
        row_assets = {item["index"]: item["images"] for item in stage["rows"]}
        stage_rows = {item["index"]: item for item in stage["rows"]}
        duplicate_ids = {item["question_id"] for item in stage["duplicates"]}
        duplicate_row_indexes = {item["index"] for item in stage["duplicates"]}
        requested_duplicate_ids = [action.question_id for action in body.duplicate_actions]
        if len(requested_duplicate_ids) != len(set(requested_duplicate_ids)) or any(qid not in duplicate_ids for qid in requested_duplicate_ids):
            raise ValueError("重复题附件操作不属于本次预览")
        normalized_rows = []
        resolved_by_index = {}
        seen_indexes = set()
        for row in body.rows:
            label = f"候选 #{row.index + 1}"
            if row.index not in stage_rows or row.index in seen_indexes:
                raise ValueError(f"{label}：题目预览序号无效或重复")
            if row.index in duplicate_row_indexes:
                raise ValueError(f"{label}：重复题请通过附件操作处理，不能重复导入")
            seen_indexes.add(row.index)
            provided_scope = (row.branch_id, row.year_id, row.phase_id)
            if any(value is not None for value in provided_scope) and not all(value is not None for value in provided_scope):
                raise ValueError(f"{label}：题目范围必须同时提供学年、课程、班级和阶段")
            row_scope = (
                row.branch_id if row.branch_id is not None else branch_id,
                row.year_id if row.year_id is not None else year_id,
                row.phase_id if row.phase_id is not None else phase_id,
            )
            _scope_or_400(conn, *row_scope)
            source = stage_rows[row.index]
            supplied = row.images if row.images is not None else source["images"]
            supplied_ids = {ref.get("id") for ref in supplied if isinstance(ref, dict)}
            replaced = {item["replaces"] for item in source["images"] if item.get("replaces") and item["id"] in supplied_ids}
            missing_issues = [issue["message"] for issue in source.get("attachment_issues", []) if issue["id"] not in replaced]
            if missing_issues:
                raise ValueError(f"{label}：{missing_issues[0]}")
            try:
                resolved_images = _resolve_images(row.images, source["images"])
                chosen_tables = _resolve_tables(row.tables, source["tables"])
                row_section = row.section if row.section is not None else source.get("section", "")
                row_source_location = row.source_location if row.source_location is not None else source.get("source_location", "")
                if row.subtype is not None:
                    row_subtype = row.subtype
                elif row.type == source.get("type_guess"):
                    row_subtype = source.get("subtype", "")
                else:
                    row_subtype = ""
                if row.language is not None:
                    row_language = row.language
                elif row.type == source.get("type_guess"):
                    row_language = source.get("language", "")
                else:
                    row_language = ""
                normalized = normalize_question(
                    row.stem, row.answer, row.type,
                    [item if isinstance(item, dict) else {} for item in row.options] or None,
                    row.answer_ids or None, row.explanation,
                    section=row_section,
                    source_location=row_source_location,
                    subtype=row_subtype,
                    language=row_language,
                    images=[item[0] for item in resolved_images],
                    tables=chosen_tables,
                )
            except ValueError as exc:
                raise ValueError(f"{label}：{exc}") from exc
            if row_scope != (branch_id, year_id, phase_id):
                existing = conn.execute(
                    "SELECT id FROM questions WHERE stem_hash=? AND branch_id=? AND year_id=? AND phase_id=?",
                    (stem_hash(normalized["stem"]), *row_scope),
                ).fetchone()
                if existing:
                    raise ValueError(f"{label}：目标范围内已存在相同题干，请先在该范围预览并处理重复题")
            normalized_rows.append((row, normalized, row_scope))
            resolved_by_index[row.index] = resolved_images
        media_files = {}
        for row, normalized, _ in normalized_rows:
            for metadata, content, media_id in resolved_by_index.get(row.index, []):
                media_files[media_id] = content
        duplicate_updates = []
        for action in body.duplicate_actions:
            if action.action not in {"skip", "attach", "replace", "update"}:
                raise ValueError("重复题只允许跳过、补充或替换附件、原位更新")
            if action.action == "skip":
                continue
            index = action.row.index if action.action == "update" and action.row else action.index
            matches = [item for item in stage["duplicates"] if item["question_id"] == action.question_id
                       and (index is None or item["index"] == index)]
            if len(matches) != 1:
                raise ValueError("请选择与原题匹配的本次预览候选")
            match = matches[0]
            source = stage_rows[match["index"]]
            row = action.row if action.action == "update" else None
            if action.action == "update" and (row is None or not match.get("revision")):
                raise ValueError("原位更新需要有效的预览与候选内容，请重新预览")
            if row and (row.branch_id, row.year_id, row.phase_id) not in {(None, None, None), (branch_id, year_id, phase_id)}:
                raise ValueError("原位更新不能更改题目范围")
            resolved_images = _resolve_images(row.images if row else action.images, source["images"])
            chosen_tables = _resolve_tables(row.tables if row else action.tables, source["tables"])
            images = normalize_images([item[0] for item in resolved_images])
            normalized = None
            if row:
                selected = None if row.images is None else {item.get("id") for item in row.images}
                replaced = {item.get("replaces") for item in source["images"]
                            if selected is None or item["id"] in selected}
                for issue in source.get("attachment_issues", []):
                    if issue["id"] not in replaced:
                        raise ValueError(issue["message"])
                row_section = row.section if row.section is not None else source.get("section", "")
                row_source_location = row.source_location if row.source_location is not None else source.get("source_location", "")
                if row.subtype is not None:
                    row_subtype = row.subtype
                elif row.type == source.get("type_guess"):
                    row_subtype = source.get("subtype", "")
                else:
                    row_subtype = ""
                if row.language is not None:
                    row_language = row.language
                elif row.type == source.get("type_guess"):
                    row_language = source.get("language", "")
                else:
                    row_language = ""
                normalized = normalize_question(
                    row.stem, row.answer, row.type, row.options or None, row.answer_ids or None, row.explanation,
                    section=row_section,
                    source_location=row_source_location,
                    subtype=row_subtype,
                    language=row_language,
                    images=images, tables=chosen_tables,
                )
            for _, content, media_id in resolved_images:
                media_files[media_id] = content
            duplicate_updates.append((action, images, chosen_tables, normalized, match))
        imported_ids = []
        updated = 0
        newly_written = []
        with transaction(conn, immediate=True):
            for media_id, content in media_files.items():
                from ..services.question_media import _path

                existed = _path(media_id).exists()
                store_media(content, media_id)
                if not existed:
                    newly_written.append(media_id)
            for row, normalized, row_scope in normalized_rows:
                qid = insert_question(conn, normalized, *row_scope)
                if qid:
                    imported_ids.append(qid)
            for action, images, tables, normalized, match in duplicate_updates:
                record = conn.execute(
                    "SELECT images, tables, branch_id, year_id, phase_id, revision FROM questions WHERE id=?",
                    (action.question_id,),
                ).fetchone()
                if not record or (record["branch_id"], record["year_id"], record["phase_id"]) != (branch_id, year_id, phase_id):
                    raise ValueError("重复题已不存在")
                if normalized is not None:
                    if record["revision"] != match["revision"]:
                        raise ValueError("原题已修改，请重新预览")
                    try:
                        write_question_update(conn, action.question_id, normalized)
                    except sqlite3.IntegrityError as exc:
                        raise ValueError("原位更新后的题干与同范围其他题重复") from exc
                    updated += 1
                    continue
                if action.action == "replace":
                    current = images
                    current_tables = tables
                else:
                    current = json.loads(record["images"] or "[]")
                    seen = {(item["id"], item["placement"], item.get("option_id")) for item in current}
                    for image in images:
                        key = (image["id"], image["placement"], image.get("option_id"))
                        if key not in seen:
                            current.append(image)
                            seen.add(key)
                    current_tables = normalize_tables(json.loads(record["tables"] or "[]"))
                    known_tables = {(item["markdown"], item["placement"]) for item in current_tables}
                    for table in tables:
                        key = (table["markdown"], table["placement"])
                        if key not in known_tables:
                            current_tables.append(table)
                            known_tables.add(key)
                conn.execute("UPDATE questions SET images=?, tables=? WHERE id=?", (json.dumps(current, ensure_ascii=False), json.dumps(current_tables, ensure_ascii=False), action.question_id))
                updated += 1
    except (ValueError, TypeError, KeyError) as exc:
        for media_id in locals().get("newly_written", []):
            from ..services.question_media import _path

            _path(media_id).unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        for media_id in locals().get("newly_written", []):
            from ..services.question_media import _path

            _path(media_id).unlink(missing_ok=True)
        raise
    result = {
        "imported": len(imported_ids),
        "imported_ids": imported_ids,
        "skipped": len(stage["rows"]) - len(imported_ids),
        "updated": updated,
        "created_scopes": created_scopes,
        "target_scope": {"branch_id": branch_id, "year_id": year_id, "phase_id": phase_id},
    }
    complete_stage(body.stage_id, result)
    return result


@router.post("/import/analyze", dependencies=[Depends(require_admin)])
async def analyze_import(
    file: UploadFile = File(...),
    branch_id: int = 0,
    year_id: int = 0,
    phase_id: int = 0,
    school_id: int = 0,
    class_id: int | None = Query(default=None, gt=0),
    conn=Depends(get_db),
):
    raw = await file.read(UPLOAD_MAX_MB * 1024 * 1024 + 1)
    if len(raw) > UPLOAD_MAX_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"文件超过 {UPLOAD_MAX_MB}MB")
    filename = file.filename or ""
    if not filename.lower().endswith((".json", ".csv", ".xlsx")):
        raise HTTPException(status_code=415, detail="仅支持 .json / .csv / .xlsx")
    try:
        return await asyncio.to_thread(
            analyze_tabular_or_json,
            conn,
            filename,
            raw,
            school_id=school_id,
            class_id=class_id,
            branch_id=branch_id,
            year_id=year_id,
            phase_id=phase_id,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"分析失败: {exc}") from exc


@router.post("/import", dependencies=[Depends(require_admin)])
async def import_file(
    file: UploadFile = File(...),
    branch_id: int = 0,
    year_id: int = 0,
    phase_id: int = 0,
    school_id: int = 0,
    class_id: int | None = Query(default=None, gt=0),
    auto_course: str = Query(default="", max_length=100),
    auto_class: str = Query(default="", max_length=100),
    auto_year: str = Query(default="", max_length=100),
    auto_phase: str = Query(default="", max_length=100),
    conn=Depends(get_db),
):
    if class_id is not None:
        if not school_id or any((branch_id, year_id, phase_id)):
            raise HTTPException(status_code=400, detail="按班级导入必须仅指定学校与班级")
        if not conn.execute(
            "SELECT 1 FROM classes WHERE school_id=? AND id=?", (school_id, class_id)
        ).fetchone():
            raise HTTPException(status_code=404, detail="该学校下不存在此班级")
    raw = await file.read(UPLOAD_MAX_MB * 1024 * 1024 + 1)
    if len(raw) > UPLOAD_MAX_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"文件超过 {UPLOAD_MAX_MB}MB")

    name = (file.filename or "").lower()
    package_media: dict[str, tuple[bytes, str]] = {}
    try:
        if name.endswith(".json"):
            rows, package_media = await asyncio.to_thread(_parse_json_package, raw)
        elif name.endswith(".csv"):
            rows = await asyncio.to_thread(parse_csv, raw.decode("utf-8-sig"))
        elif name.endswith(".xlsx"):
            rows = await asyncio.to_thread(parse_xlsx, raw)
        else:
            raise HTTPException(status_code=415, detail="仅支持 .json / .csv / .xlsx")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"解析失败: {e}")

    written_media: list[str] = []
    try:
        for media_id, (content, _) in package_media.items():
            if not _path(media_id).exists():
                store_media(content, media_id)
                written_media.append(media_id)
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
        elif branch_id and year_id and phase_id:
            try:
                imported, skipped, skipped_items = import_rows(conn, rows, branch_id, year_id, phase_id)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
        elif auto_course.strip():
            try:
                with transaction(conn, immediate=True):
                    res_b, res_y, res_p, created = resolve_or_create_scope(
                        conn,
                        school_id=school_id or None,
                        year_name=auto_year.strip(),
                        course_name=auto_course.strip(),
                        class_name=auto_class.strip(),
                        phase_name=auto_phase.strip() or "期末",
                    )
                imported, skipped, skipped_items = import_rows(conn, rows, res_b, res_y, res_p)
                branch_id, year_id, phase_id = res_b, res_y, res_p
                mode = "auto_scope"
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
        elif school_id:
            raise HTTPException(
                status_code=400, detail="文件没有分类信息，导入本校需要每题带 year / course / phase"
            )
        else:
            raise HTTPException(status_code=400, detail="必须指定 branch_id / year_id / phase_id")
    except Exception:
        for media_id in written_media:
            _path(media_id).unlink(missing_ok=True)
        raise

    return {
        "imported": imported,
        "skipped": skipped,
        "total": len(rows),
        "skipped_items": skipped_items[:MAX_SKIPPED_ITEMS],
        "mode": mode,
        "created": created,
    }
