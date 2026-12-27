"""Short-lived local DOCX preview stages; never persisted to the question DB."""

from __future__ import annotations

import json
import secrets
import time
from pathlib import Path

from ..config import MEDIA_ROOT

STAGE_TTL_SECONDS = 1800


def _root() -> Path:
    path = Path(MEDIA_ROOT) / "staging"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def create_stage(payload: dict) -> str:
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
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = result
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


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
