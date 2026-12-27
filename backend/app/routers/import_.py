"""文件导入：上传 JSON / CSV。"""

import io
import base64
import hashlib
import json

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
from ..services.import_stages import clear_stage, complete_stage, completed_result, create_stage, read_stage
from ..services.question_media import _path, store_media, validate_media_content
from ..services.questions import check_scope, insert_question, normalize_images, normalize_question, normalize_tables
from ..db import transaction

router = APIRouter(prefix="/api", tags=["import"], dependencies=[Depends(require_user)])


class DocxRowIn(BaseModel):
    index: int = Field(ge=0)
    stem: str = Field(min_length=1, max_length=5000)
    answer: str = Field(default="", max_length=5000)
    type: str = "qa"
    subject_id: int | None = Field(default=None, gt=0)
    term_id: int | None = Field(default=None, gt=0)
    phase_id: int | None = Field(default=None, gt=0)
    options: list[dict] = Field(default_factory=list)
    answer_ids: list[str] = Field(default_factory=list)
    explanation: str = ""
    images: list[dict] | None = None
    tables: list | None = None


class DuplicateActionIn(BaseModel):
    question_id: int
    action: str
    images: list[dict] | None = None
    tables: list | None = None


class DocxConfirmIn(BaseModel):
    stage_id: str
    rows: list[DocxRowIn] = Field(default_factory=list)
    duplicate_actions: list[DuplicateActionIn] = Field(default_factory=list)


def _scope_or_400(conn, subject_id: int, term_id: int, phase_id: int) -> None:
    try:
        check_scope(conn, subject_id, term_id, phase_id)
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
    subject_id: int = Form(..., gt=0),
    term_id: int = Form(..., gt=0),
    phase_id: int = Form(..., gt=0),
    conn=Depends(get_db),
):
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(status_code=415, detail="仅支持 .docx")
    _scope_or_400(conn, subject_id, term_id, phase_id)
    raw = await file.read(UPLOAD_MAX_MB * 1024 * 1024 + 1)
    if len(raw) > UPLOAD_MAX_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"文件超过 {UPLOAD_MAX_MB}MB")
    try:
        preview = parse_docx(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    staged_rows = []
    duplicates = []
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
        })
        if not row.stem:
            continue
        existing = conn.execute(
            "SELECT id, stem FROM questions WHERE stem_hash=? AND subject_id=? AND term_id=? AND phase_id=?",
            (stem_hash(row.stem), subject_id, term_id, phase_id),
        ).fetchone()
        if existing:
            duplicates.append({
                "index": index,
                "question_id": existing["id"],
                "stem": existing["stem"],
                "match_type": "exact",
                "assets": [_public_image(a) for a in assets],
            })
            continue
        # 跨来源题干比对：忽略来源标签、编号、空括号与教材出处。
        all_existing = conn.execute(
            "SELECT id, stem FROM questions WHERE subject_id=? AND term_id=? AND phase_id=?",
            (subject_id, term_id, phase_id),
        ).fetchall()
        match = next((item for item in all_existing if stem_match_key(item["stem"]) == stem_match_key(row.stem)), None)
        if match:
            duplicates.append({
                "index": index,
                "question_id": match["id"],
                "stem": match["stem"],
                "match_type": "normalized",
                "assets": [_public_image(a) for a in assets],
            })
    stage_id = create_stage({"scope": [subject_id, term_id, phase_id], "rows": staged_rows, "duplicates": duplicates})
    return {
        "stage_id": stage_id,
        "rows": [{**row, "images": [_public_image(asset) for asset in row["images"]]} for row in staged_rows],
        "duplicates": duplicates,
        "warnings": preview.warnings,
        "image_count": preview.image_count,
        "table_count": preview.table_count,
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


@router.post("/import/docx/confirm", dependencies=[Depends(require_admin)])
def confirm_docx(body: DocxConfirmIn, conn=Depends(get_db)):
    replay = completed_result(body.stage_id)
    if replay is not None:
        return replay
    try:
        stage = read_stage(body.stage_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="导入预览已过期或不存在") from exc
    subject_id, term_id, phase_id = stage["scope"]
    try:
        check_scope(conn, subject_id, term_id, phase_id)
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
            provided_scope = (row.subject_id, row.term_id, row.phase_id)
            if any(value is not None for value in provided_scope) and not all(value is not None for value in provided_scope):
                raise ValueError(f"{label}：题目范围必须同时提供科目、学期和阶段")
            row_scope = (
                row.subject_id if row.subject_id is not None else subject_id,
                row.term_id if row.term_id is not None else term_id,
                row.phase_id if row.phase_id is not None else phase_id,
            )
            _scope_or_400(conn, *row_scope)
            source = stage_rows[row.index]
            try:
                resolved_images = _resolve_images(row.images, source["images"])
                chosen_tables = _resolve_tables(row.tables, source["tables"])
                normalized = normalize_question(
                    row.stem, row.answer, row.type,
                    [item if isinstance(item, dict) else {} for item in row.options] or None,
                    row.answer_ids or None, row.explanation,
                    images=[item[0] for item in resolved_images],
                    tables=chosen_tables,
                )
            except ValueError as exc:
                raise ValueError(f"{label}：{exc}") from exc
            if row_scope != (subject_id, term_id, phase_id):
                existing = conn.execute(
                    "SELECT id FROM questions WHERE stem_hash=? AND subject_id=? AND term_id=? AND phase_id=?",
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
            if action.action not in {"skip", "attach", "replace"}:
                raise ValueError("重复题只允许跳过、补充或替换附件")
            if action.action == "skip":
                continue
            match = next(item for item in stage["duplicates"] if item["question_id"] == action.question_id)
            source = stage_rows[match["index"]]
            resolved_images = _resolve_images(action.images, source["images"])
            chosen_tables = _resolve_tables(action.tables, source["tables"])
            images = normalize_images([item[0] for item in resolved_images])
            for _, content, media_id in resolved_images:
                media_files[media_id] = content
            duplicate_updates.append((action, images, chosen_tables))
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
            for action, images, tables in duplicate_updates:
                record = conn.execute(
                    "SELECT images, tables, subject_id, term_id, phase_id FROM questions WHERE id=?",
                    (action.question_id,),
                ).fetchone()
                if not record or (record["subject_id"], record["term_id"], record["phase_id"]) != (subject_id, term_id, phase_id):
                    raise ValueError("重复题已不存在")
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
    result = {"imported": len(imported_ids), "imported_ids": imported_ids, "skipped": len(stage["rows"]) - len(imported_ids), "updated": updated}
    complete_stage(body.stage_id, result)
    return result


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
    package_media: dict[str, tuple[bytes, str]] = {}
    try:
        if name.endswith(".json"):
            rows, package_media = _parse_json_package(raw)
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
