"""Short-lived local DOCX preview stages; never persisted to the question DB."""

from __future__ import annotations

import json
import secrets
import time
from threading import Lock
from pathlib import Path

from ..config import MEDIA_ROOT

STAGE_TTL_SECONDS = 1800
_asset_lock = Lock()


def _root() -> Path:
    path = Path(MEDIA_ROOT) / "staging"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def prune_expired_stages(ttl_seconds: int = STAGE_TTL_SECONDS) -> int:
    """删除过期的 Word 预览暂存目录（含损坏或缺少 stage.json 的陈旧目录）。"""
    staging = Path(MEDIA_ROOT) / "staging"
    if not staging.is_dir():
        return 0
    now = time.time()
    removed = 0
    for child in list(staging.iterdir()):
        if not child.is_dir():
            continue
        stage_file = child / "stage.json"
        created_at = None
        if stage_file.is_file():
            try:
                data = json.loads(stage_file.read_text(encoding="utf-8"))
                raw_ts = data.get("created_at") if isinstance(data, dict) else None
                if isinstance(raw_ts, (int, float)):
                    created_at = float(raw_ts)
            except (OSError, ValueError):
                created_at = None
        if created_at is None:
            try:
                created_at = child.stat().st_mtime
            except OSError:
                continue
        if now - created_at > ttl_seconds:
            try:
                clear_stage(child.name)
                removed += 1
            except (OSError, ValueError):
                continue
    return removed


def create_stage(payload: dict) -> str:
    try:
        prune_expired_stages()
    except OSError:
        pass
    stage_id = secrets.token_urlsafe(24)
    folder = _root() / stage_id
    folder.mkdir(mode=0o700)
    entry = {"created_at": time.time(), "payload": payload}
    (folder / "stage.json").write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
    return stage_id


def read_stage(stage_id: str) -> dict:
    if not isinstance(stage_id, str) or not stage_id or len(stage_id) > 128 or any(ch not in "-_0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ" for ch in stage_id):
        raise KeyError(stage_id)
    path = _root() / stage_id / "stage.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise KeyError(stage_id) from exc
    if time.time() - data.get("created_at", 0) > STAGE_TTL_SECONDS:
        clear_stage(stage_id)
        raise KeyError(stage_id)
    return data["payload"]


def complete_stage(stage_id: str, result: dict) -> None:
    folder = _root() / stage_id
    path = folder / "stage.json"
    with _asset_lock:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["completed"] = result
        _replace_entry(path, data)


def _replace_entry(path: Path, data: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def stage_replacement(stage_id: str, index: int, issue_id: str, asset: dict) -> dict:
    with _asset_lock:
        read_stage(stage_id)
        path = _root() / stage_id / "stage.json"
        entry = json.loads(path.read_text(encoding="utf-8"))
        if "completed" in entry:
            raise ValueError("导入已完成，请重新预览")
        row = next((row for row in entry["payload"]["rows"] if row["index"] == index), None)
        issue = next((item for item in (row or {}).get("attachment_issues", []) if item["id"] == issue_id), None)
        if issue is None:
            raise ValueError("附件异常不属于本次预览题目")
        asset = {**asset, "id": f"replacement-{index}-{issue_id}", "placement": issue["placement"], "replaces": issue_id}
        row["images"] = [item for item in row["images"] if item["id"] != asset["id"]] + [asset]
        _replace_entry(path, entry)
        return asset


def completed_result(stage_id: str) -> dict | None:
    try:
        if not isinstance(stage_id, str) or not stage_id or any(ch not in "-_0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ" for ch in stage_id):
            return None
        data = json.loads((_root() / stage_id / "stage.json").read_text(encoding="utf-8"))
        if time.time() - data.get("created_at", 0) > STAGE_TTL_SECONDS:
            clear_stage(stage_id)
            return None
        return data.get("completed")
    except (OSError, ValueError):
        return None


def clear_stage(stage_id: str) -> None:
    from .question_media import delete_staged_media

    delete_staged_media(stage_id)
