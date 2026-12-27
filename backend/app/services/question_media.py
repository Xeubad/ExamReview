"""Private, validated raster media storage for question attachments."""

from __future__ import annotations

import hashlib
import io
import re
import warnings
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from ..config import MEDIA_MAX_MB, MEDIA_MAX_PIXELS, MEDIA_ROOT

_MEDIA_ID = re.compile(r"^[a-f0-9]{64}$")
_FORMATS = {
    "image/png": "PNG",
    "image/jpeg": "JPEG",
    "image/gif": "GIF",
    "image/webp": "WEBP",
}


@dataclass(frozen=True)
class NormalizedMedia:
    content: bytes
    content_type: str
    width: int
    height: int


def normalize_media(
    raw: bytes,
    content_type: str,
    *,
    crop: tuple[float, float, float, float] = (0, 0, 0, 0),
    rotation: int = 0,
    max_pixels: int = MEDIA_MAX_PIXELS,
) -> NormalizedMedia:
    """Validate a raster image, crop percentages, rotate clockwise, and re-encode."""
    expected = _FORMATS.get(content_type)
    if expected is None:
        raise ValueError("仅支持 PNG、JPEG、GIF、WEBP 图片")
    if not raw or len(raw) > MEDIA_MAX_MB * 1024 * 1024:
        raise ValueError("图片文件大小不符合安全限制")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw), formats=tuple(_FORMATS.values())) as source:
                if source.format != expected:
                    raise ValueError("图片格式与声明的类型不一致")
                if source.width * source.height > max_pixels:
                    raise ValueError("图片像素超过安全限制")
                source.load()
                image = ImageOps.exif_transpose(source).convert("RGBA" if source.mode in ("RGBA", "LA") else "RGB")
    except ValueError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError("图片无法解码或超过安全限制") from exc

    if len(crop) != 4 or any(not isinstance(value, (float, int)) or value < 0 or value >= 1 for value in crop):
        raise ValueError("图片裁剪区域无效")
    left, top, right, bottom = crop
    box = (
        int(image.width * left), int(image.height * top),
        int(image.width * (1 - right)), int(image.height * (1 - bottom)),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        raise ValueError("图片裁剪区域为空")
    if crop != (0, 0, 0, 0):
        image = image.crop(box)
    if not isinstance(rotation, int) or rotation % 90:
        raise ValueError("图片旋转角度无效")
    if rotation % 360:
        image = image.rotate(-rotation, expand=True)

    output = io.BytesIO()
    output_format = "PNG" if image.mode == "RGBA" or expected in ("PNG", "GIF", "WEBP") else "JPEG"
    image.save(output, format=output_format, optimize=True)
    return NormalizedMedia(output.getvalue(), "image/png" if output_format == "PNG" else "image/jpeg", image.width, image.height)


def _path(media_id: str) -> Path:
    if not isinstance(media_id, str) or not _MEDIA_ID.fullmatch(media_id):
        raise ValueError("无效的图片标识")
    return Path(MEDIA_ROOT) / media_id[:2] / media_id


def store_media(content: bytes, media_id: str) -> None:
    destination = _path(media_id)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if destination.exists():
        return
    temp = destination.with_suffix(".tmp")
    try:
        with temp.open("xb") as output:
            output.write(content)
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)


def validate_media_content(media_id: str, content: bytes, content_type: str | None = None) -> str:
    """Validate portable/stored media bytes and return the detected content type."""
    _path(media_id)
    if not isinstance(content, (bytes, bytearray)) or not content or len(content) > MEDIA_MAX_MB * 1024 * 1024:
        raise ValueError("图片文件大小不符合安全限制")
    if hashlib.sha256(content).hexdigest() != media_id:
        raise ValueError("图片内容与标识不一致")
    if content_type is not None and content_type not in ("image/png", "image/jpeg"):
        raise ValueError("仅支持 PNG、JPEG 图片附件")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content), formats=("PNG", "JPEG")) as image:
                if content_type is not None and content_type != f"image/{(image.format or '').lower()}":
                    raise ValueError("图片格式与声明的类型不一致")
                if image.width * image.height > MEDIA_MAX_PIXELS:
                    raise ValueError("图片像素超过安全限制")
                image.load()
                return "image/png" if image.format == "PNG" else "image/jpeg"
    except ValueError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError("图片无法解码或超过安全限制") from exc


def read_media(media_id: str) -> tuple[bytes, str]:
    path = _path(media_id)
    content = path.read_bytes()
    with Image.open(io.BytesIO(content), formats=("PNG", "JPEG")) as image:
        content_type = "image/png" if image.format == "PNG" else "image/jpeg"
    return content, content_type


def validate_media_references(images: list[dict]) -> None:
    """Ensure every image referenced by a question exists and is intact."""
    for image in images:
        media_id = image.get("id") if isinstance(image, dict) else None
        try:
            content, content_type = read_media(media_id)
            validate_media_content(media_id, content, content_type)
        except (OSError, ValueError) as exc:
            raise ValueError("题目引用的图片附件缺失或损坏") from exc


def delete_staged_media(stage_id: str) -> None:
    if not isinstance(stage_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", stage_id):
        raise ValueError("无效的暂存标识")
    root = Path(MEDIA_ROOT) / "staging" / stage_id
    if root.exists():
        for path in root.iterdir():
            if path.is_file() or path.is_symlink():
                path.unlink()
            elif path.is_dir():
                import shutil

                shutil.rmtree(path)
        root.rmdir()
