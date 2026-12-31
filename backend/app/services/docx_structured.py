"""Layout-aware extraction for the three question-bank DOCX families.

This runs before the permissive legacy parser and only handles explicitly
recognised section headings. Anything else falls back to the legacy parser.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from .docx_importer import (
    R, W, _NS, _MAX_ROWS, _geometry, _paragraph_text,
    _split_options, _table_markdown, DraftRow, DocxPreview, ImageAsset, TableAsset,
)
from .question_media import normalize_media
from .questions import infer_language, infer_subtype

_NUM = re.compile(r"^\s*(\d{1,4})\s*[.、．)]\s*")
_C_HEADING = re.compile(r"^[一二三四五六七八九十]+\s*[、.．]\s*(单选题|多选题|判断题|填空题|程序阅读题|编程题)\s*$")
_DB_HEADING = re.compile(r"^[（(]\s*[一二三四五六七八九十]+\s*[）)]\s*(单项选择题|填空题|简答题|查询分析题|综合题)[^。]{0,40}$")
_COMP_HEADING = re.compile(r"^[一二三四五六七八九十]+\s*[、.．]\s*(单项选择题|填空题|简答题|计算题|应用题)\s*[：:]?\s*$")
_ANSWER_LINE = re.compile(r"^\s*(?:答案|参考答案|答|解)\s*[:：]\s*")
_ANSWER_BRACKET = re.compile(r"【(?:参考)?答案】")
_CASE_ANSWER = re.compile(r"(E-R图答案略|CREATE\s+TABLE|主键\s*[:：])", re.I)
_SQL_ANSWER = re.compile(r"。\s*((?:SELECT|UPDATE|CREATE|DELETE|INSERT)\b.*)$", re.I | re.S)
_DB_END = re.compile(r"^[一二三四五六七八九十]+、核心考点速记")

# A self-describing, human-readable layout used by reviewed question banks.
# One field marker starts a line and 【续行】 preserves line breaks (including
# indentation in code answers) without asking the importer to guess boundaries.
_STANDARD_MAGIC = "【标准题库】V1"
_STANDARD_FIELD = re.compile(r"^【([^】]+)】(.*)$", re.S)
_STANDARD_FIELDS = {
    "题型", "小节", "题号", "语言", "细分题型", "题干", "选项", "答案",
    "解析", "答案来源", "来源位置", "原题号", "续行", "标签",
    "课程", "科目", "班级", "学年", "阶段",
}
_STANDARD_TYPES = {
    "单项选择题": "single", "单选": "single", "single": "single",
    "多项选择题": "multiple", "多选题": "multiple", "multiple": "multiple",
    "判断题": "judgment", "判断": "judgment", "judgment": "judgment",
    "填空题": "fill", "填空": "fill", "fill": "fill",
    "简答题": "qa", "计算题": "qa", "应用题": "qa", "综合题": "qa",
    "问答题": "qa", "qa": "qa",
    "程序阅读题": "code", "编程题": "code", "code": "code",
}


@dataclass
class _Block:
    pos: int
    kind: str
    number: int
    text: str = ""
    red_runs: list[str] = field(default_factory=list)
    drawings: list = field(default_factory=list)
    images: list[ImageAsset] = field(default_factory=list)
    image_failures: list[str] = field(default_factory=list)
    objects: int = 0
    table_rows: list[list[str]] = field(default_factory=list)
    markdown: str = ""


def _red_options(paragraph: ET.Element) -> list[str]:
    values = []
    for run in paragraph.iter(f"{{{W}}}r"):
        color = run.find(f".//{{{W}}}color")
        if color is None or color.attrib.get(f"{{{W}}}val", "").upper() != "C00000":
            continue
        text = "".join(node.text or "" for node in run.iter(f"{{{W}}}t")).strip()
        if text:
            values.append(text)
    return values


def _table_rows(node: ET.Element) -> list[list[str]]:
    rows = []
    for row in node.findall("w:tr", _NS):
        cells = []
        for cell in row.findall("w:tc", _NS):
            parts = [_paragraph_text(p) for p in cell.findall("w:p", _NS)]
            cells.append(" ".join(part for part in parts if part).strip())
        if cells:
            rows.append(cells)
    return rows


def _headings(blocks: list[_Block], mode: str):
    pattern = {"c": _C_HEADING, "db": _DB_HEADING, "computer": _COMP_HEADING}[mode]
    result = []
    for i, block in enumerate(blocks):
        if block.kind != "p":
            continue
        match = pattern.match(block.text.strip())
        if match:
            result.append((i, block.text.strip(), match.group(1)))
    return result


def _detect(body: ET.Element) -> str | None:
    texts = ["".join(n.text or "" for n in p.iter(f"{{{W}}}t")).strip() for p in body.findall("w:p", _NS)]
    if any(_DB_HEADING.match(t) and "单项选择题" in t for t in texts):
        return "db"
    if {"一、单项选择题", "四、计算题"}.issubset(texts) and any(
        t in {"五、应用题", "五、应用题："} for t in texts
    ):
        return "computer"
    if any(_C_HEADING.match(t) for t in texts) and any(t in {"五、程序阅读题", "六、编程题"} for t in texts):
        return "c"
    return None


def _standard_paragraphs(body: ET.Element) -> list[str]:
    return [
        "".join(node.text or "" for node in paragraph.iter(f"{{{W}}}t"))
        for paragraph in body.findall("w:p", _NS)
    ]


def _parse_standard(body: ET.Element, warnings: list[str]) -> DocxPreview | None:
    """Parse the explicit ``【标准题库】V1`` field-marker layout.

    Every question is bounded by 【题目开始】 / 【题目结束】. The parser only
    accepts answers that are already present in the document, so a reviewed
    standard bank can be imported without red-colour or PDF-wrap heuristics.
    """
    paragraphs = _standard_paragraphs(body)
    if not any(text.strip() == _STANDARD_MAGIC for text in paragraphs):
        return None

    rows: list[DraftRow] = []
    fields: dict[str, list[str]] | None = None
    options_text: list[str] = []
    current_key: str | None = None
    malformed = 0

    def text_of(key: str, *, strip: bool = False) -> str:
        if not fields or key not in fields:
            return ""
        value = "\n".join(fields[key])
        return value.strip() if strip else value.strip("\n")

    def finish_question() -> None:
        nonlocal fields, options_text, current_key, malformed
        if fields is None:
            return
        raw_type = text_of("题型", strip=True)
        qtype = _STANDARD_TYPES.get(raw_type, "")
        section = text_of("小节", strip=True) or raw_type
        number = text_of("题号", strip=True)
        original_number = text_of("原题号", strip=True) or number
        stem = text_of("题干").strip()
        answer = text_of("答案")
        explanation = text_of("解析").strip()
        answer_source = text_of("答案来源", strip=True)
        source_location = text_of("来源位置", strip=True) or section
        if number:
            source_location = f"{source_location} 第{number}题" if source_location else f"第{number}题"
        options: list[dict] = []
        answer_ids: list[str] = []
        blocking: list[str] = []
        for raw_option in options_text:
            match = re.match(r"^\s*([A-H])\s*[.．、:：]\s*(.*)$", raw_option, re.S)
            if match and match.group(2).strip():
                options.append({"id": match.group(1), "text": match.group(2).strip()})
        if not qtype:
            blocking.append(f"未识别题型：{raw_type or '（空）'}")
            qtype = "qa"
        if not stem:
            blocking.append("题干为空，请管理员补录后再导入")
        if qtype in {"single", "multiple", "judgment"}:
            if qtype == "judgment" and not options:
                options = [{"id": "A", "text": "对"}, {"id": "B", "text": "错"}]
            compact_answer = answer.strip()
            if qtype == "judgment":
                if compact_answer.upper() == "A" or compact_answer in {"对", "正确", "√", "T"}:
                    answer_ids = ["A"]
                elif compact_answer.upper() == "B" or compact_answer in {"错", "错误", "×", "F"}:
                    answer_ids = ["B"]
            else:
                answer_ids = list(dict.fromkeys(re.findall(r"[A-H]", compact_answer.upper())))
            option_ids = {item["id"] for item in options}
            if not options:
                blocking.append("缺少选项，请管理员补录后再导入")
            if not answer_ids or any(item not in option_ids for item in answer_ids):
                blocking.append("未识别到与选项匹配的答案，请管理员核对后再导入")
            if qtype in {"single", "judgment"} and len(answer_ids) != 1:
                blocking.append("单选/判断题只能有一个正确选项，请管理员核对后再导入")
            if qtype == "multiple" and len(answer_ids) < 2:
                blocking.append("多项选择题答案不足两项，请管理员核对后再导入")
            if not answer_ids:
                answer_ids = []
        elif qtype in {"fill", "qa", "code"} and not answer.strip():
            blocking.append("未识别到参考答案，请管理员补录后再导入")
        subtype = text_of("细分题型", strip=True) or infer_subtype(qtype, section)
        language = text_of("语言", strip=True) or (
            "c" if qtype == "code" else infer_language(qtype, subtype, section)
        )
        processed_options = []
        for item in options:
            value = item["text"]
            # Code options in a standard bank never need line breaks; flatten
            # any accidental soft wrap so option matching stays predictable.
            processed_options.append({"id": item["id"], "text": value})
        row = DraftRow(
            stem=stem, type_guess=qtype, subtype=subtype, language=language,
            section=section, source_location=source_location,
            original_number=original_number, answer=answer,
            options=processed_options, answer_ids=answer_ids,
            explanation=explanation, answer_source=answer_source or "标准题库答案",
            warnings=[], blocking_issues=blocking,
        )
        row.include = not bool(blocking)
        rows.append(row)
        fields = None
        options_text = []
        current_key = None

    header_lines: list[str] = []
    explicit_meta: dict[str, str] = {}
    seen_first_question = False
    for raw in paragraphs:
        line = raw.rstrip("\r\n")
        stripped = line.strip()
        if not seen_first_question and stripped:
            if stripped == "【题目开始】":
                seen_first_question = True
            else:
                meta_match = _STANDARD_FIELD.match(stripped)
                if meta_match and meta_match.group(1) in {"课程", "科目", "班级", "学年", "阶段"}:
                    mkey, mval = meta_match.groups()
                    mapped = {"课程": "course", "科目": "subject", "班级": "class_name", "学年": "year", "阶段": "phase"}[mkey]
                    if mval.strip():
                        explicit_meta[mapped] = mval.strip()
                elif len(header_lines) < 16:
                    header_lines.append(stripped)
        if stripped == "【题目开始】":
            seen_first_question = True
            if fields is not None:
                malformed += 1
                finish_question()
            fields = {}
            options_text = []
            current_key = None
            continue
        if fields is None:
            continue
        if stripped == "【题目结束】":
            finish_question()
            continue
        if stripped == _STANDARD_MAGIC:
            continue
        match = _STANDARD_FIELD.match(line)
        if match and match.group(1) in _STANDARD_FIELDS:
            key, value = match.groups()
            # A display-only label (for example 「参考答案」) sits between
            # fields for readability but never becomes part of a field value.
            if key == "标签":
                continue
            if key == "续行":
                if current_key:
                    fields.setdefault(current_key, []).append(value)
                else:
                    malformed += 1
                continue
            if key == "选项":
                options_text.append(value)
                current_key = None
                continue
            fields[key] = [value]
            current_key = key
            continue
        # Any non-marker text inside a question is appended to the current
        # field. This keeps documents tolerant of manually wrapped paragraphs.
        if stripped:
            if current_key:
                fields.setdefault(current_key, []).append(line)
            else:
                malformed += 1
    if fields is not None:
        malformed += 1
        finish_question()
    if malformed:
        warnings.append(f"标准题库结构提示：{malformed} 处字段或题目边界需核对")
    if len(rows) > _MAX_ROWS:
        warnings.append("候选题目超过上限，已截断")
    return DocxPreview(
        rows[:_MAX_ROWS],
        warnings,
        0,
        0,
        parser_mode="standard_v1",
        header_lines=header_lines,
        explicit_meta=explicit_meta,
    )


def parse_structured(body, archive, relationships, names, warnings) -> DocxPreview | None:
    standard = _parse_standard(body, warnings)
    if standard is not None:
        return standard
    mode = _detect(body)
    if not mode:
        return None
    blocks: list[_Block] = []
    image_count = 0
    table_count = 0
    asset_number = 0
    paragraph_number = 0
    for child in body:
        if child.tag == f"{{{W}}}p":
            paragraph_number += 1
            drawings = list(child.findall(".//w:drawing", _NS))
            objects = len(list(child.findall(".//w:object", _NS)))
            block = _Block(len(blocks), "p", paragraph_number, _paragraph_text(child), _red_options(child), drawings, objects=objects)
            blocks.append(block)
        elif child.tag == f"{{{W}}}tbl":
            table_count += 1
            rows = _table_rows(child)
            blocks.append(_Block(len(blocks), "tbl", paragraph_number, table_rows=rows, markdown=_table_markdown(child)))
    # Load drawings once and attach them to their paragraph block.
    for block in blocks:
        if block.kind != "p":
            continue
        for drawing in block.drawings:
            image_count += 1
            asset_number += 1
            blip = drawing.find(".//a:blip", _NS)
            rel_id = blip.attrib.get(f"{{{R}}}embed", "") if blip is not None else ""
            target = relationships.get(rel_id)
            if not target:
                block.image_failures.append("图片关系缺失")
                continue
            if target == "!unsafe":
                block.image_failures.append("图片关系路径不安全")
                continue
            if target not in names:
                block.image_failures.append("图片文件缺失")
                continue
            suffix = target.rsplit(".", 1)[-1].lower() if "." in target else ""
            content_type = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}.get(suffix)
            if not content_type:
                block.image_failures.append("图片格式不支持")
                continue
            rotation, crop = _geometry(drawing)
            try:
                normalized = normalize_media(archive.read(target), content_type, crop=crop, rotation=rotation)
            except ValueError as exc:
                block.image_failures.append(f"图片处理失败（{exc}）")
                continue
            block.images.append(ImageAsset(f"docx-{asset_number}", normalized.content, normalized.content_type, "stem", "", rotation, crop))

    headings = _headings(blocks, mode)
    if not headings:
        return None
    sections = []
    for i, (start, title, kind) in enumerate(headings):
        end = headings[i + 1][0] if i + 1 < len(headings) else len(blocks)
        if mode == "db":
            end = next((block.pos for block in blocks[start + 1:end] if _DB_END.match(block.text)), end)
        sections.append((start, end, title, kind))

    rows: list[DraftRow] = []

    def append_media(row: DraftRow, start: int, end: int, answer_pos: int | None):
        for block in blocks[start:end]:
            if block.kind == "p":
                for image in block.images:
                    placement = "answer" if answer_pos is not None and block.pos >= answer_pos else "stem"
                    image.placement = placement
                    row.images.append(image)
            elif block.kind == "tbl" and block.markdown:
                placement = "answer" if answer_pos is not None and block.pos >= answer_pos else "stem"
                row.tables.append(TableAsset(block.markdown, placement, "review"))

    def add_attachment_issues(row: DraftRow, start: int, end: int, answer_pos: int | None = None):
        for block in blocks[start:end]:
            issues = ["嵌入对象（公式/图形）无法转换"] * block.objects + block.image_failures
            for index, issue in enumerate(issues, start=1):
                description = f"段落 {block.number} 附件 {index}：{issue}，请补图"
                placement = "answer" if answer_pos is not None and block.pos >= answer_pos else "stem"
                row.blocking_issues.append(description)
                row.attachment_issues.append({"id": f"p{block.number}-{index}", "message": description, "placement": placement})

    def numbered_groups(start: int, end: int):
        groups = []
        current = None
        for block in blocks[start:end]:
            if block.kind != "p":
                continue
            match = _NUM.match(block.text)
            if match:
                if current is not None:
                    groups.append(current)
                current = {"number": match.group(1), "start": block.pos, "blocks": [block]}
            elif current is not None:
                current["blocks"].append(block)
        if current is not None:
            groups.append(current)
        return groups

    def base_row(*, stem: str, qtype: str, section: str, location: str, number: str,
                 answer: str = "", options=None, answer_ids=None, explanation: str = "",
                 answer_source: str = "") -> DraftRow:
        subtype = infer_subtype(qtype, section)
        language = "c" if mode == "c" and qtype == "code" else infer_language(qtype, subtype, section)
        return DraftRow(
            stem=stem.strip(), type_guess=qtype, subtype=subtype, language=language,
            section=section, source_location=location,
            original_number=number, answer=answer.strip(), options=options or [],
            answer_ids=answer_ids or [], explanation=explanation.strip(), answer_source=answer_source,
            warnings=[], blocking_issues=[],
        )

    if mode == "c":
        for start, end, title, kind in sections:
            if kind == "编程题":
                groups = []
                current = None
                for block in blocks[start + 1:end]:
                    if block.kind != "p":
                        continue
                    match = re.match(r"^\s*第\s*(\d+)\s*题\s*[:：]?\s*(.*)$", block.text)
                    if match:
                        if current:
                            groups.append(current)
                        current = {"number": match.group(1), "start": block.pos, "blocks": [block], "first": match.group(2)}
                    elif current is not None:
                        current["blocks"].append(block)
                if current:
                    groups.append(current)
            else:
                groups = numbered_groups(start + 1, end)
            for index, group in enumerate(groups):
                next_start = groups[index + 1]["start"] if index + 1 < len(groups) else end
                texts = [b.text for b in group["blocks"] if b.text and not re.fullmatch(r"第\s*\d+\s*页", b.text)]
                location = f"{title} 第{group['number']}题"
                first_text = group.get("first")
                if first_text is not None:
                    texts = ([first_text] if first_text else []) + texts[1:]
                    stem = "\n".join(texts)
                else:
                    stem = "\n".join(texts)
                    stem = _NUM.sub("", stem, count=1).strip()
                if kind in {"单选题", "多选题"}:
                    stem_lines, options = _split_options(texts)
                    if first_text is not None:
                        stem = "\n".join(stem_lines)
                    else:
                        stem = _NUM.sub("", "\n".join(stem_lines), count=1).strip()
                    row = base_row(stem=stem, qtype="single" if kind == "单选题" else "multiple", section=kind,
                                   location=location, number=group["number"], options=options, answer_source="缺失")
                    row.blocking_issues.append("原稿未提供参考答案，请管理员补录后再导入")
                else:
                    qtype = "judgment" if kind == "判断题" else "fill" if kind == "填空题" else "code"
                    options = [{"id": "A", "text": "对"}, {"id": "B", "text": "错"}] if qtype == "judgment" else []
                    row = base_row(stem=stem, qtype=qtype, section=kind, location=location,
                                   number=group["number"], options=options, answer_source="缺失")
                    row.blocking_issues.append("原稿未提供参考答案，请管理员补录后再导入")
                append_media(row, group["start"], next_start, None)
                add_attachment_issues(row, group["start"], next_start)
                rows.append(row)

    elif mode == "db":
        for start, end, title, kind in sections:
            if kind == "单项选择题":
                groups = numbered_groups(start + 1, end)
                for group in groups:
                    text = "\n".join(b.text for b in group["blocks"] if b.text)
                    row = _parse_packed_choice(text, title, group["number"])
                    row.source_location = f"{title} 第{group['number']}题"
                    rows.append(row)
            elif kind == "填空题":
                table = next((b for b in blocks[start:end] if b.kind == "tbl"), None)
                if table:
                    for cells in table.table_rows:
                        if len(cells) < 2 or cells[0].strip() in {"序号", "题号"}:
                            continue
                        number = cells[0].strip()
                        stem = cells[1].strip()
                        row = base_row(stem=stem, qtype="fill", section=title, location=f"{title} 表行 {number}",
                                       number=number, answer_source="缺失")
                        row.blocking_issues.append("原稿未提供参考答案，请管理员按实际空位补录后再导入")
                        rows.append(row)
            elif kind == "简答题":
                groups = numbered_groups(start + 1, end)
                for group in groups:
                    texts = [b.text for b in group["blocks"] if b.text]
                    stem_lines, answer_lines = [], []
                    in_answer = False
                    for line in texts:
                        if _ANSWER_BRACKET.search(line) or line.startswith("【参考答案】"):
                            in_answer = True
                            answer_lines.append(_ANSWER_BRACKET.sub("", line, count=1).strip())
                        elif in_answer:
                            answer_lines.append(line)
                        else:
                            stem_lines.append(line)
                    stem = _NUM.sub("", "\n".join(stem_lines), count=1).strip()
                    row = base_row(stem=stem, qtype="qa", section=title, location=f"{title} 第{group['number']}题",
                                   number=group["number"], answer="\n".join(answer_lines), answer_source="原稿【参考答案】")
                    if not row.answer:
                        row.blocking_issues.append("未识别到参考答案，请管理员补录后再导入")
                    rows.append(row)
            elif kind == "查询分析题":
                rows.extend(_database_case_rows(blocks, start, end, title, base_row))
            elif kind == "综合题":
                rows.extend(_database_case_rows(blocks, start, end, title, base_row, comprehensive=True))

    elif mode == "computer":
        for start, end, title, kind in sections:
            groups = numbered_groups(start + 1, end)
            for index, group in enumerate(groups):
                texts = [b.text for b in group["blocks"] if b.text]
                joined = "\n".join(texts)
                next_start = groups[index + 1]["start"] if index + 1 < len(groups) else end
                location = f"{title} 第{group['number']}题"
                if kind == "单项选择题":
                    stem, options = _parse_compact_options(joined)
                    stem = _NUM.sub("", stem, count=1).strip()
                    red_letters = []
                    for block in group["blocks"]:
                        for value in block.red_runs:
                            match = re.match(r"^\s*([A-H])(?:\s*[.．、]|\s*$)", value)
                            if match:
                                red_letters.append(match.group(1))
                    red_letters = sorted(set(red_letters))
                    answer_ids = red_letters if len(red_letters) == 1 and red_letters[0] in {o["id"] for o in options} else []
                    row = base_row(stem=stem, qtype="single", section=title, location=location, number=group["number"],
                                   options=options, answer_ids=answer_ids,
                                   answer_source="Word 红色标注" if answer_ids else "未确认")
                    if not answer_ids:
                        row.blocking_issues.append("未确认唯一红字答案，请管理员核对后选择正确答案")
                else:
                    qtype = "fill" if kind == "填空题" else "qa"
                    stem_lines, answer_lines = [], []
                    in_answer = False
                    answer_pos = None
                    for block in group["blocks"]:
                        line = block.text
                        if not line:
                            continue
                        if not in_answer and _ANSWER_LINE.match(line):
                            in_answer = True
                            answer_pos = block.pos
                            answer_lines.append(_ANSWER_LINE.sub("", line, count=1).strip())
                        elif in_answer:
                            answer_lines.append(line)
                        else:
                            stem_lines.append(line)
                    stem = _NUM.sub("", "\n".join(stem_lines), count=1).strip()
                    row = base_row(stem=stem, qtype=qtype, section=title, location=location, number=group["number"],
                                   answer="\n".join(answer_lines), answer_source="原稿答案" if answer_lines else "缺失")
                    append_media(row, group["start"], next_start, answer_pos)
                    add_attachment_issues(row, group["start"], next_start, answer_pos)
                    if not row.answer and not any(image.placement == "answer" for image in row.images) and not any(t.placement == "answer" for t in row.tables):
                        row.blocking_issues.append("未识别到参考答案，请管理员补录后再导入")
                    rows.append(row)
                    continue
                append_media(row, group["start"], next_start, None)
                add_attachment_issues(row, group["start"], next_start)
                rows.append(row)

    for row in rows:
        if not row.stem:
            row.stem = "（未识别题干）"
        row.include = not bool(row.blocking_issues)
    if len(rows) > _MAX_ROWS:
        warnings.append("候选题目超过上限，已截断")
    struct_headers: list[str] = []
    for block in blocks:
        if block.kind != "p":
            continue
        txt = block.text.strip()
        if not txt:
            continue
        if _C_HEADING.match(txt) or _DB_HEADING.match(txt) or _COMP_HEADING.match(txt) or _NUM.match(txt):
            break
        struct_headers.append(txt)
        if len(struct_headers) >= 12:
            break
    return DocxPreview(
        rows[:_MAX_ROWS],
        warnings,
        image_count,
        table_count,
        parser_mode=f"structured_{mode}",
        header_lines=struct_headers,
    )


def _parse_packed_choice(text: str, title: str, number: str) -> DraftRow:
    answer_match = _ANSWER_BRACKET.search(text)
    answer_part = ""
    before = text
    if answer_match:
        before = text[:answer_match.start()]
        answer_part = text[answer_match.end():].strip()
    answer_match2 = re.match(r"([A-H])(?=\s|[（(。]|$)\s*", answer_part)
    letters = answer_match2.group(1) if answer_match2 else ""
    explanation = answer_part[answer_match2.end():].strip() if answer_match2 else answer_part
    if explanation.startswith("（") and explanation.endswith("）"):
        explanation = explanation[1:-1].strip()
    # Locate the option sequence A, B, C... in the stem; the first A marker starts options.
    first_a = re.search(r"(?<![A-Za-z])A\s*[．.、]\s*", before)
    stem = before
    options = []
    if first_a:
        stem = before[:first_a.start()].strip()
        tail = before[first_a.start():]
        matches = list(re.finditer(r"(?<![A-Za-z])([A-H])\s*[．.、]\s*", tail))
        for i, match in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(tail)
            value = tail[match.end():end].strip()
            if value:
                options.append({"id": match.group(1), "text": value})
    # Fall back to the shared parser for unusual punctuation/layout.
    if not options:
        stem_lines, options = _split_options(text.splitlines())
        stem = _NUM.sub("", "\n".join(stem_lines), count=1).strip()
        if answer_match:
            stem = _ANSWER_BRACKET.sub("", stem, count=1).strip()
    stem = _NUM.sub("", stem, count=1).strip()
    row = DraftRow(stem=stem, type_guess="single", subtype="", language="text",
                   section=title, original_number=number,
                   options=options, answer_ids=[letters] if letters else [], answer=letters,
                   explanation=explanation, answer_source="原稿【答案】" if letters else "未确认")
    if not letters or letters not in {option['id'] for option in options}:
        row.answer_ids = []
        row.blocking_issues.append("未识别到选择题答案，请管理员核对后再导入")
    return row


def _parse_compact_options(text: str):
    first_a = re.search(r"(?<![A-Za-z])A\s*[.．、]\s*", text)
    if not first_a:
        return text, []
    stem = text[:first_a.start()].strip()
    tail = text[first_a.start():]
    matches = list(re.finditer(r"(?<![A-Za-z])([A-H])\s*[.．、]\s*", tail))
    options = []
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(tail)
        value = tail[match.end():end].strip()
        if value:
            options.append({"id": match.group(1), "text": value})
    return stem, options


def _database_case_rows(blocks, start, end, title, base_row, comprehensive=False):
    texts = [b.text.strip() for b in blocks[start + 1:end] if b.kind == "p" and b.text.strip()]
    if not texts:
        return []
    # Shared scenario/introduction before the first numbered case.
    first = next((i for i, line in enumerate(texts) if _NUM.match(line)), len(texts))
    prefix = texts[:first]
    groups = []
    current = None
    for line in texts[first:]:
        if _NUM.match(line):
            if current:
                groups.append(current)
            current = {"number": _NUM.match(line).group(1), "lines": [line]}
        elif current:
            current["lines"].append(line)
    if current:
        groups.append(current)
    if not groups:
        groups = [{"number": "1", "lines": texts}]
    rows = []
    for group in groups:
        # A new, self-contained scenario must not inherit the preceding case's schema.
        stem_lines = list(prefix) if comprehensive or not re.match(r"^\d+[.．、]\s*某", group["lines"][0]) else []
        answer_lines = []
        if comprehensive:
            # One row per case; answer begins at the first explicit answer marker.
            joined = "\n".join(group["lines"])
            match = _CASE_ANSWER.search(joined)
            if match:
                stem_lines.append(joined[:match.start()].strip())
                answer_lines.append(joined[match.start():].strip())
            else:
                stem_lines.append(joined)
        else:
            for line in group["lines"]:
                if line.startswith("【答案】"):
                    answer_lines.append(line[len("【答案】"):].strip())
                    continue
                match = _ANSWER_BRACKET.search(line)
                if match:
                    stem_lines.append(line[:match.start()].strip())
                    answer_lines.append(line[match.end():].strip())
                    continue
                sql = _SQL_ANSWER.search(line)
                if sql:
                    stem_lines.append(line[:sql.start(1)].rstrip())
                    answer_lines.append(sql.group(1).strip())
                    continue
                # A bare answer line following an earlier 【答案】 marker.
                if answer_lines and not re.search(r"[？?]\s*$", line) and re.match(r"^(?:SELECT|UPDATE|CREATE|DELETE|INSERT|π|\(\s*σ)", line, re.I):
                    answer_lines.append(line)
                    continue
                stem_lines.append(line)
        stem = "\n".join(part for part in stem_lines if part).strip()
        answer = "\n".join(part for part in answer_lines if part).strip()
        row = base_row(stem=stem, qtype="qa", section=title, location=f"{title} 案例{group['number']}",
                       number=group["number"], answer=answer, answer_source="原稿参考作答" if answer else "缺失")
        row.explanation = "案例题保留公共背景、子题与参考作答，按整题核对。"
        if not answer:
            row.blocking_issues.append("未识别到参考作答，请管理员补录后再导入")
        rows.append(row)
    return rows
