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


def _p(text, color=None):
    run = f'<w:r><w:rPr><w:color w:val="{color}"/></w:rPr><w:t>{text}</w:t></w:r>' if color else f'<w:r><w:t>{text}</w:t></w:r>'
    return f'<w:p>{run}</w:p>'


def test_c_language_structured_sections_keep_types_and_unanswered_rows_blocked():
    body = "".join(_p(x) for x in [
        "一、单选题", "1. 第一题（ ）。", "A. 甲", "B. 乙", "C. 丙", "D. 丁",
        "二、多选题", "1. 哪些正确？", "A. 甲", "B. 乙", "C. 丙", "D. 丁",
        "三、判断题", "1. 这是一个判断。", "四、填空题", "1. 程序入口是____。",
        "五、程序阅读题", "1. 已知代码：", "printf(\"%d\", 1);", "请写出输出。",
        "六、编程题", "要求：写出源代码。", "第 1 题：", "输入整数并输出。",
    ])
    preview = parse_docx(_xml(body))
    assert [(r.section, r.type_guess, r.original_number) for r in preview.rows] == [
        ("单选题", "single", "1"), ("多选题", "multiple", "1"), ("判断题", "judgment", "1"),
        ("填空题", "fill", "1"), ("程序阅读题", "code", "1"), ("编程题", "code", "1"),
    ]
    assert preview.rows[0].stem == "第一题（ ）。"
    assert preview.rows[0].options[0] == {"id": "A", "text": "甲"}
    assert all(row.blocking_issues for row in preview.rows)
    assert "第 1 题" not in preview.rows[-1].stem
    assert "输入整数并输出" in preview.rows[-1].stem


def test_database_packed_choice_table_fill_and_cases():
    body = (
        _p("（一）单项选择题（共 50 题）")
        + _p("1.下列描述正确的是（　）。A．甲　B．乙　C．丙　D．丁　【答案】B（乙正确）")
        + _p("（二）填空题（共 37 空，每空 1 分）")
        + '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>序号</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>题目</w:t></w:r></w:p></w:tc></w:tr>'
        + '<w:tr><w:tc><w:p><w:r><w:t>1</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>删除数据的语句是 ____ 。</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        + _p("（三）简答题（每题 5 分）") + _p("1.简述区别。") + _p("【参考答案】第一点；第二点。")
        + _p("（四）查询分析题（共 63 分）") + _p("某预约系统包含 Room 与 Booking。")
        + _p("1.请完成要求。") + _p("1）查询房间。【答案】πRno(Room)")
    )
    preview = parse_docx(_xml(body))
    assert [r.type_guess for r in preview.rows] == ["single", "fill", "qa", "qa"]
    choice = preview.rows[0]
    assert choice.answer_ids == ["B"]
    assert choice.options[1] == {"id": "B", "text": "乙"}
    assert "乙正确" in choice.explanation
    assert "【答案】" not in choice.stem
    assert preview.rows[1].blocking_issues and preview.rows[1].answer == ""
    assert preview.rows[1].source_location.startswith("（二）填空题")
    assert "Room" in preview.rows[3].stem and "πRno(Room)" in preview.rows[3].answer
    assert "（四）查询分析题" not in preview.rows[3].stem


def test_computer_red_choice_answer_and_ole_blocks_confirmation():
    body = (
        _p("一、单项选择题") + _p("1. 运算器与控制器合称为（ ）")
        + _p("A. 主机", "212121") + _p("B. 中央处理器", "C00000") + _p("C. 外设") + _p("D. 总线控制器")
        + _p("二、填空题") + _p("1. 存储器按存取方式分为____。") + _p("答案：随机存取存储器；只读存储器")
        + _p("三、简答题") + _p("1. 为什么刷新？") + _p("答：补充电荷。")
        + _p("四、计算题") + _p("1. 计算 A+B。") + _p("答：结果为 0。")
        + _p("五、应用题") + _p("1. 画出电路图。") + _p("答：如下所示。")
        + '<w:p><w:r><w:object/></w:r></w:p>'
    )
    preview = parse_docx(_xml(body))
    assert len(preview.rows) == 5
    assert preview.rows[0].answer_ids == ["B"] and preview.rows[0].answer_source == "Word 红色标注"
    assert preview.rows[1].type_guess == "fill" and preview.rows[1].answer == "随机存取存储器；只读存储器"
    assert preview.rows[2].type_guess == "qa" and "补充电荷" in preview.rows[2].answer
    assert preview.rows[4].blocking_issues and "嵌入对象" in preview.rows[4].blocking_issues[0]
