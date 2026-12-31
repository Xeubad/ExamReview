"""鉴权读取题目图片。"""

import hashlib

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile

from ..auth import require_admin, require_user
from ..services.question_media import normalize_media, read_media, store_media

router = APIRouter(prefix="/api", tags=["media"], dependencies=[Depends(require_user)])


@router.post("/media/upload", dependencies=[Depends(require_admin)])
async def upload_question_media(file: UploadFile = File(...)):
    content_type = (file.content_type or "").lower()
    if content_type not in {"image/png", "image/jpeg"}:
        raise HTTPException(status_code=415, detail="仅支持 PNG 或 JPEG 图片")
    raw = await file.read(10 * 1024 * 1024 + 1)
    try:
        normalized = normalize_media(raw, content_type)
        media_id = hashlib.sha256(normalized.content).hexdigest()
        store_media(normalized.content, media_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": media_id, "content_type": normalized.content_type}


@router.get("/media/{media_id}")
def get_media(media_id: str):
    try:
        content, content_type = read_media(media_id)
    except (ValueError, OSError):
        raise HTTPException(status_code=404, detail="图片不存在")
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )
