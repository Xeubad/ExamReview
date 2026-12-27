"""鉴权读取题目图片。"""

from fastapi import APIRouter, Depends, HTTPException, Response

from ..auth import require_user
from ..services.question_media import read_media

router = APIRouter(prefix="/api", tags=["media"], dependencies=[Depends(require_user)])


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
