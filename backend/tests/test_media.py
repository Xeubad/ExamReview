import io
from PIL import Image

from app.services.question_media import NormalizedMedia, delete_staged_media, normalize_media, read_media, store_media


def _image_bytes(format="PNG", size=(12, 8)):
    output = io.BytesIO()
    Image.new("RGB", size, (40, 80, 120)).save(output, format=format)
    return output.getvalue()


def test_normalize_media_rejects_content_type_or_format_mismatch():
    try:
        normalize_media(_image_bytes("PNG"), "image/jpeg")
    except ValueError as exc:
        assert str(exc) == "图片格式与声明的类型不一致"
    else:
        raise AssertionError("expected content type mismatch")


def test_normalize_media_rejects_unsupported_and_oversized_images():
    for payload, content_type, expected in [
        (b"<svg><script/></svg>", "image/svg+xml", "仅支持 PNG、JPEG、GIF、WEBP 图片"),
        (_image_bytes("PNG", size=(64, 64)), "image/png", "图片像素超过安全限制"),
    ]:
        try:
            normalize_media(payload, content_type, max_pixels=1000)
        except ValueError as exc:
            assert str(exc) == expected
        else:
            raise AssertionError("expected image rejection")


def test_normalize_media_crops_and_rotates_pixels():
    result = normalize_media(_image_bytes(), "image/png", crop=(0.25, 0, 0.25, 0), rotation=90)
    assert isinstance(result, NormalizedMedia)
    image = Image.open(io.BytesIO(result.content))
    assert image.format == "PNG"
    assert image.size == (8, 6)
    assert result.content_type == "image/png"


def test_media_store_read_and_stage_cleanup_are_contained(tmp_path, monkeypatch):
    # Isolate the storage root for this test; no project or real media directory is touched.
    import app.services.question_media as media

    monkeypatch.setattr(media, "MEDIA_ROOT", tmp_path)
    content = _image_bytes()
    store_media(content, "a" * 64)
    assert read_media("a" * 64) == (content, "image/png")
    staged = tmp_path / "staging" / "stage-1"
    staged.mkdir(parents=True)
    (staged / "asset").write_bytes(content)
    delete_staged_media("stage-1")
    assert not staged.exists()
    try:
        read_media("../outside")
    except ValueError as exc:
        assert str(exc) == "无效的图片标识"
    else:
        raise AssertionError("expected invalid media id rejection")
