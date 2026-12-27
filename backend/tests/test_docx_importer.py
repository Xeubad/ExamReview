import io
import zipfile

from PIL import Image

from app.services.docx_importer import parse_docx


def _png_bytes(color=(255, 0, 0), size=(12, 8)):
    image = Image.new("RGB", size, color)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _docx(entries):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return output.getvalue()


def _xml(body, rels=None):
    rels = rels or ""
    return _docx({
        "[Content_Types].xml": b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "word/document.xml": (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            f'<w:body>{body}</w:body></w:document>'
        ).encode(),
        "word/_rels/document.xml.rels": (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{rels}</Relationships>'
        ).encode(),
        "word/media/image1.png": _png_bytes(),
    })


def _drawing(kind="inline", rel="rId1", transform=""):
    return (
        f'<w:drawing><wp:{kind}><wp:extent cx="914400" cy="609600"/>'
        '<a:graphic><a:graphicData><pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:blipFill><a:blip r:embed="{rel}"/>{transform}</pic:blipFill>'
        '</pic:pic></a:graphicData></a:graphic></wp:' + kind + '></w:drawing>'
    )


def test_docx_preview_preserves_order_image_and_table_ownership():
    body = (
        '<w:p><w:r><w:t>1. First question</w:t></w:r></w:p>'
        f'<w:p><w:r>{_drawing()}</w:r></w:p>'
        f'<w:p><w:r>{_drawing("anchor")}</w:r></w:p>'
        '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>stem table</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        '<w:p><w:r><w:t>2. Second question</w:t></w:r></w:p>'
    )
    rels = '<Relationship Id="rId1" Type="image" Target="media/image1.png"/>'
    preview = parse_docx(_xml(body, rels))
    assert [row.stem for row in preview.rows] == ["First question", "Second question"]
    assert len(preview.rows[0].images) == 2
    assert preview.rows[0].images[0].placement == "stem"
    assert [(table.markdown, table.placement) for table in preview.rows[0].tables] == [("stem table", "stem")]
    assert preview.rows[1].images == []
    assert preview.warnings == []


def test_docx_preview_marks_missing_relationship_as_warning():
    body = '<w:p><w:r><w:t>1. Question</w:t></w:r></w:p>' + f'<w:p><w:r>{_drawing(rel="missing")}</w:r></w:p>'
    preview = parse_docx(_xml(body))
    assert len(preview.rows) == 1
    assert preview.rows[0].images == []
    assert preview.warnings == ["段落 2：图片关系缺失，需人工核对"]


def test_docx_preview_rejects_unsafe_relationship_target():
    body = '<w:p><w:r><w:t>1. Question</w:t></w:r></w:p>' + f'<w:p><w:r>{_drawing()}</w:r></w:p>'
    rels = '<Relationship Id="rId1" Type="image" Target="../../outside.png"/>'
    preview = parse_docx(_xml(body, rels))
    assert preview.rows[0].images == []
    assert "图片关系路径不安全" in preview.warnings[0]


def test_docx_preview_rejects_expanded_archive_limit():
    data = _docx({"word/document.xml": b"x" * (1024 * 1024 + 1)})
    try:
        parse_docx(data, max_expanded_bytes=1024 * 1024)
    except ValueError as exc:
        assert str(exc) == "DOCX 解压后超过安全限制"
    else:
        raise AssertionError("expected expanded-size rejection")


def test_docx_preview_applies_rotation_and_crop_to_image_pixels():
    transform = '<a:srcRect l="25000" r="25000" t="0" b="0"/><a:stretch><a:fillRect/></a:stretch>'
    body = '<w:p><w:r><w:t>1. Question</w:t></w:r></w:p>' + f'<w:p><w:r>{_drawing(transform=transform)}</w:r></w:p>'
    # Package fixture image is 12x8; DrawingML rotation is expressed in 1/60000 degrees.
    xml_body = body.replace(
        '</pic:pic>', '<pic:spPr><a:xfrm rot="5400000"/></pic:spPr></pic:pic>'
    )
    rels = '<Relationship Id="rId1" Type="image" Target="media/image1.png"/>'
    preview = parse_docx(_xml(xml_body, rels))
    asset = preview.rows[0].images[0]
    image = Image.open(io.BytesIO(asset.content))
    assert (image.width, image.height) == (8, 6)
    assert asset.rotation == 90
    assert asset.crop == (0.25, 0.0, 0.25, 0.0)


def test_docx_preview_textbook_ref_statement_with_image_is_qa_without_options():
    body = (
        '<w:p><w:r><w:t>UDP传送数据之前不需要建立连接。（书本157页 5.1.2传输层的两个协议）</w:t></w:r></w:p>'
        f'<w:p><w:r>{_drawing()}</w:r></w:p>'
    )
    rels = '<Relationship Id="rId1" Type="image" Target="media/image1.png"/>'
    preview = parse_docx(_xml(body, rels))
    assert len(preview.rows) == 1
    row = preview.rows[0]
    assert row.type_guess == "qa"
    assert row.options == []
    assert row.answer_ids == []
    assert row.images[0].placement == "answer"
    assert "教材157页" in row.explanation
    assert "请确认判断题答案" not in row.warnings


def test_docx_preview_explicit_judgment_section_keeps_true_false_options():
    body = (
        '<w:p><w:r><w:t>判断题</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>1. TCP是面向连接的协议。</w:t></w:r></w:p>'
    )
    preview = parse_docx(_xml(body))
    assert len(preview.rows) == 1
    row = preview.rows[0]
    assert row.type_guess == "judgment"
    assert row.options == [{"id": "A", "text": "对"}, {"id": "B", "text": "错"}]


def test_docx_preview_textbook_ref_without_image_allows_later_answer_supplement():
    body = (
        '<w:p><w:r><w:t>6. RIP是基于距离向量的协议。（书本123页 4.4因特网的路由选择协议）</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>看书上。</w:t></w:r></w:p>'
    )
    preview = parse_docx(_xml(body))
    assert len(preview.rows) == 1
    row = preview.rows[0]
    assert row.type_guess == "qa"
    assert row.options == []
    assert "未识别到答案，可导入后补充" in row.warnings
