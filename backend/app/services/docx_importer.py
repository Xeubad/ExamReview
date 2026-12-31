"""Bounded DOCX text/table/image extraction for an editable import preview."""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Tuple
from xml.etree import ElementTree as ET

from ..config import DOCX_MAX_EXPANDED_MB
from .question_media import normalize_media
from .questions import infer_language, infer_subtype

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS = {"w": W, "r": R, "wp": WP, "a": A}
_QUESTION_START = re.compile(r"^\s*(?:(?:第\s*)?\d{1,4}\s*[.、．)]|[一二三四五六七八九十百]+[、.．)])\s*")
_OPTION_LINE = re.compile(r"^\s*[A-H]\s*[.、．)]\s*")
_OPTION_MARK = re.compile(r"(?:^|(?<=[\s)）]))([A-H])\s*[.、．)]\s*")
_ANSWER_MARKER = re.compile(r"^\s*(?:参考答?案|答\s*案|解答|答)\s*[:：]\s*")
_CONTINUATION_MARKER = re.compile(
    r"^\s*(?:[A-H]\s*[.、．)]|答\s*案?\s*[:：]|解答\s*[:：]?|参考答?案\s*[:：]|解\s*[:：]|看书上|例如|如图|如表|表\s*\d|说明|解析|解释|[●•·\-*]|[（(]\s*\d+\s*[）)]|[①-⑳]|图\s*[A-Za-z0-9])"
)
_INTERROGATIVE = re.compile(r"(?:为什么|为何|如何|怎样|怎么|什么|哪|几|是否|简述|试述|试说明|试比较|比较|论述|谈谈|列举|请|说明|解释|试给出|试求)")
_HEADING = re.compile(
    r"^\s*(?:[一二三四五六七八九十]+\s*[、.．)]\s*)?"
    r"(选择题|单项选择题|多项选择题|单选题|多选题|判断题|简答题|问答题|名词解释|综合题|计算题|应用题|分析题|论述题|填空题|程序阅读题|编程题|查询分析题)"
    r"(?:\s*[（(][^）)]*[）)])*\s*$"
)
_SECTION_BY_HEADING = {
    "选择题": "mcq", "单项选择题": "mcq", "多项选择题": "mcq", "单选题": "mcq", "多选题": "mcq",
    "判断题": "judgment", "简答题": "short", "问答题": "short", "名词解释": "glossary",
    "综合题": "composite", "计算题": "composite", "应用题": "composite",
    "分析题": "composite", "论述题": "composite", "填空题": "fill",
    "程序阅读题": "short", "编程题": "short", "查询分析题": "composite",
}
_TEACHER_REF_LINE = re.compile(r"[（(]\s*(?:书本|教材)\s*[^）)]*[）)]\s*$")
_TEACHER_REF = re.compile(r"[（(]\s*(?:书本|教材)\s*\d+\s*页?")
_PAGE_REF = re.compile(r"P\s*\d+\s*页", re.IGNORECASE)
_COMPOSITE_ITEM_HINT = re.compile(r"^\s*(?:例\s*[:：]|第\s*\d+\s*题)")
_GLOSSARY_LINE = re.compile(r"^\s*(?:第\s*)?\d{1,4}\s*[.、．)]\s*([^：:。？！?，,]{1,40})\s*([：:])\s*(.+)$")
_MAX_ENTRIES = 4096
_MAX_ROWS = 2000


@dataclass
class ImageAsset:
    id: str
    content: bytes
    content_type: str
    placement: str = "stem"
    alt: str = ""
    rotation: int = 0
    crop: tuple[float, float, float, float] = (0, 0, 0, 0)
    confidence: str = "review"
    option_id: str | None = None
    from_heading: bool = False


@dataclass
class TableAsset:
    markdown: str
    placement: str = "stem"
    confidence: str = "review"


@dataclass
class DraftRow:
    stem: str
    images: list[ImageAsset] = field(default_factory=list)
    tables: list[TableAsset] = field(default_factory=list)
    role_guess: str = "stem"
    confidence: str = "review"
    warnings: list[str] = field(default_factory=list)
    answer: str = ""
    type_guess: str = "qa"
    subtype: str = ""
    language: str = ""
    options: list[dict] = field(default_factory=list)
    answer_ids: list[str] = field(default_factory=list)
    explanation: str = ""
    section: str = ""
    source_location: str = ""
    original_number: str = ""
    answer_source: str = ""
    blocking_issues: list[str] = field(default_factory=list)
    attachment_issues: list[dict] = field(default_factory=list)
    include: bool = True


@dataclass
class DocxPreview:
    rows: list[DraftRow]
    warnings: list[str]
    image_count: int
    table_count: int
    parser_mode: str = "legacy"
    header_lines: list[str] = field(default_factory=list)
    explicit_meta: dict[str, str] = field(default_factory=dict)


@dataclass
class _Paragraph:
    number: int
    text: str
    drawings: list[ET.Element]


def _safe_xml(raw: bytes, name: str) -> ET.Element:
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError(f"{name} 包含不安全的 XML 声明")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"{name} XML 无效") from exc


def _relationship_map(archive: zipfile.ZipFile) -> dict[str, str]:
    try:
        root = _safe_xml(archive.read("word/_rels/document.xml.rels"), "DOCX 关系")
    except KeyError:
        return {}
    result = {}
    for relation in root:
        if not relation.tag.endswith("Relationship"):
            continue
        relation_id = relation.attrib.get("Id", "")
        target = relation.attrib.get("Target", "")
        if relation.attrib.get("TargetMode") == "External":
            result[relation_id] = ""
            continue
        resolved = posixpath.normpath(posixpath.join("word", target))
        if resolved.startswith("../") or resolved.startswith("/") or "\\" in target or ".." in PurePosixPath(target).parts:
            result[relation_id] = "!unsafe"
        else:
            result[relation_id] = resolved
    return result


def _paragraph_text(node: ET.Element) -> str:
    return "".join(item.text or "" for item in node.iter(f"{{{W}}}t")).strip()


def _table_markdown(node: ET.Element) -> str:
    rows: list[list[str]] = []
    for row in node.findall("w:tr", _NS):
        cells: list[str] = []
        for cell in row.findall("w:tc", _NS):
            parts = [_paragraph_text(p) for p in cell.findall("w:p", _NS)]
            text = " ".join(part for part in parts if part)
            cells.append(text.replace("|", "\\|").replace("\n", " "))
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    normalized = [row + [""] * (width - len(row)) for row in rows]
    if width <= 1:
        return "\n".join(row[0] for row in normalized).strip()
    lines = ["| " + " | ".join(normalized[0]) + " |", "| " + " | ".join("---" for _ in range(width)) + " |"]
    lines.extend("| " + " | ".join(row) + " |" for row in normalized[1:])
    return "\n".join(lines).strip()


def _geometry(drawing: ET.Element) -> tuple[int, tuple[float, float, float, float]]:
    transform = drawing.find(".//a:xfrm", _NS)
    rotation = 0
    if transform is not None:
        try:
            rotation = round(int(transform.attrib.get("rot", "0")) / 60000) % 360
        except ValueError:
            rotation = 0
    crop_node = drawing.find(".//a:srcRect", _NS)
    crop = (0.0, 0.0, 0.0, 0.0)
    if crop_node is not None:
        crop = tuple(int(crop_node.attrib.get(key, "0")) / 100000 for key in ("l", "t", "r", "b"))
    return rotation, crop


def _split_options(lines: list[str]) -> tuple[list[str], list[dict]]:
    """Split option lines (possibly packed A/B on one line) from question lines."""
    option_lines: list[str] = []
    stems: list[str] = []
    for line in lines:
        if _OPTION_LINE.match(line):
            option_lines.append(line)
        else:
            stems.append(line)
    options: list[dict] = []
    raw = "\n".join(option_lines)
    matches = list(_OPTION_MARK.finditer(raw))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(raw)
        text = raw[match.end():end].strip()
        if text:
            options.append({"id": match.group(1), "text": text})
    return stems, options


def _extract_mcq_answer(stem: str) -> tuple[str, str]:
    match = re.search(r"[（(]\s*([A-H])\s*[）)]", stem)
    if not match:
        return stem, ""
    letter = match.group(1)
    return stem[:match.start()] + "（ ）" + stem[match.end():], letter


def _clean_stem_lines(lines: list[str]) -> str:
    cleaned = []
    for index, line in enumerate(lines):
        text = line.strip()
        if index == 0:
            text = _QUESTION_START.sub("", text, count=1)
        if text:
            cleaned.append(text)
    return "\n".join(cleaned).strip()


def _question_like(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if stripped.endswith("?") or stripped.endswith("？"):
        return True
    return bool(_INTERROGATIVE.search(stripped)) and not _ANSWER_MARKER.match(stripped)


def _expand_answer_ref(text: str) -> str:
    match = _TEACHER_REF_LINE.search(text)
    if not match:
        return ""
    ref = match.group(0).strip("（）() ").replace("书本", "教材", 1)
    if ref and not ref.endswith(("。", ".")):
        ref += "。"
    return ref


def _strip_teacher_ref(text: str) -> str:
    return _TEACHER_REF_LINE.sub("", text).strip()


def _section_from_heading(text: str) -> str | None:
    match = _HEADING.match(text)
    if not match:
        return None
    return _SECTION_BY_HEADING.get(match.group(1))


def parse_docx(raw: bytes, *, max_expanded_bytes: int | None = None) -> DocxPreview:
    """Extract ordered question-like blocks and visible embedded pictures/tables."""
    if not isinstance(raw, bytes) or not raw:
        raise ValueError("DOCX 文件为空")
    limit = max_expanded_bytes if max_expanded_bytes is not None else DOCX_MAX_EXPANDED_MB * 1024 * 1024
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ValueError("DOCX 压缩包无效") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > _MAX_ENTRIES or sum(item.file_size for item in infos) > limit:
            raise ValueError("DOCX 解压后超过安全限制")
        names = {item.filename for item in infos}
        if "word/document.xml" not in names:
            raise ValueError("DOCX 缺少主文档")
        relationships = _relationship_map(archive)
        root = _safe_xml(archive.read("word/document.xml"), "DOCX 主文档")
        body = root.find("w:body", _NS)
        if body is None:
            raise ValueError("DOCX 主文档缺少正文")

        warnings: list[str] = []
        from .docx_structured import parse_structured
        structured = parse_structured(body, archive, relationships, names, warnings)
        if structured is not None:
            return structured
        image_count = 0
        table_count = 0
        asset_number = 0
        blocks: list[tuple[str, object]] = []
        legacy_headers: list[str] = []
        saw_content = False
        paragraph_number = 0
        for child in body:
            if child.tag == f"{{{W}}}p":
                paragraph_number += 1
                ptext = _paragraph_text(child)
                drawings = list(child.findall(".//w:drawing", _NS))
                if not saw_content and ptext.strip():
                    if _HEADING.match(ptext.strip()) or _QUESTION_START.match(ptext.strip()):
                        saw_content = True
                    elif len(legacy_headers) < 16:
                        legacy_headers.append(ptext.strip())
                blocks.append(("p", _Paragraph(paragraph_number, ptext, drawings)))
            elif child.tag == f"{{{W}}}tbl":
                table_count += 1
                if not saw_content and len(legacy_headers) < 16:
                    for pnode in child.iter(f"{{{W}}}p"):
                        cell_txt = _paragraph_text(pnode).strip()
                        if cell_txt and len(legacy_headers) < 16:
                            legacy_headers.append(cell_txt)
                blocks.append(("tbl", _table_markdown(child)))

        def load_drawing(drawing: ET.Element, paragraph_no: int) -> ImageAsset | None:
            nonlocal image_count, asset_number
            image_count += 1
            asset_number += 1
            blip = drawing.find(".//a:blip", _NS)
            rel_id = blip.attrib.get(f"{{{R}}}embed", "") if blip is not None else ""
            target = relationships.get(rel_id)
            if not target:
                warnings.append(f"段落 {paragraph_no}：图片关系缺失，需人工核对")
                return None
            if target == "!unsafe":
                warnings.append(f"段落 {paragraph_no}：图片关系路径不安全")
                return None
            if target not in names:
                warnings.append(f"段落 {paragraph_no}：图片文件缺失，需人工核对")
                return None
            suffix = PurePosixPath(target).suffix.lower()
            content_type = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}.get(suffix)
            if not content_type:
                warnings.append(f"段落 {paragraph_no}：图片格式不支持，需人工核对")
                return None
            rotation, crop = _geometry(drawing)
            try:
                normalized = normalize_media(archive.read(target), content_type, crop=crop, rotation=rotation)
            except ValueError as exc:
                warnings.append(f"段落 {paragraph_no}：图片处理失败（{exc}）")
                return None
            return ImageAsset(f"docx-{asset_number}", normalized.content, normalized.content_type, "stem", "", rotation, crop)

        @dataclass
        class _Draft:
            section: str
            section_title: str = ""
            entries: list[tuple[int, str, object]] = field(default_factory=list)
            heading_images: list[ImageAsset] = field(default_factory=list)

            def has_answer(self) -> bool:
                text_index = 0
                for _, kind, payload in self.entries:
                    if kind in {"answer", "answer_marker"}:
                        return True
                    if kind == "text" and isinstance(payload, str):
                        text = payload.strip()
                        if _ANSWER_MARKER.match(text) or text.startswith("看书上"):
                            return True
                        if text_index > 0 and text.startswith(("例如", "例:")):
                            return True
                        text_index += 1
                return False

            def text_lines(self) -> list[tuple[int, str]]:
                return [(num, payload) for num, kind, payload in self.entries if kind in {"text", "answer"}]

        drafts: list[_Draft] = []
        current: _Draft | None = None
        section = "auto"
        section_title = ""
        pending_heading_images: list[ImageAsset] = []

        def start_draft(section_name: str, title: str = "") -> _Draft:
            nonlocal current, pending_heading_images
            draft = _Draft(section_name, title)
            if pending_heading_images:
                draft.heading_images.extend(pending_heading_images)
                pending_heading_images = []
            drafts.append(draft)
            current = draft
            return draft

        for index, (kind, payload) in enumerate(blocks):
            if kind == "tbl":
                if current is not None:
                    current.entries.append((paragraph_number_placeholder(index, blocks), "table", payload))
                continue
            paragraph = payload
            assert isinstance(paragraph, _Paragraph)
            text = paragraph.text
            assets: list[ImageAsset] = []
            for drawing in paragraph.drawings:
                asset = load_drawing(drawing, paragraph.number)
                if asset is not None:
                    assets.append(asset)

            heading_section = _section_from_heading(text) if text else None
            if heading_section is not None:
                section = heading_section
                section_title = text.strip()
                pending_heading_images.extend(assets)
                continue

            numbered = bool(text) and bool(_QUESTION_START.match(text))
            stripped = text.strip()
            continuation = (not text) or bool(_CONTINUATION_MARKER.match(stripped))
            next_texts = []
            for next_kind, next_payload in blocks[index + 1:]:
                if next_kind == "p" and isinstance(next_payload, _Paragraph) and next_payload.text:
                    next_texts.append(next_payload.text)
                    if len(next_texts) >= 2:
                        break
            next_text = next_texts[0] if next_texts else ""

            is_new = False
            if text:
                if numbered:
                    is_new = True
                elif section == "composite":
                    if _PAGE_REF.search(stripped) or _COMPOSITE_ITEM_HINT.match(stripped):
                        is_new = True
                    elif stripped.endswith("，") and current is not None:
                        is_new = True
                elif _question_like(stripped) and not continuation:
                    is_new = True
                elif current is not None and current.has_answer() and not continuation:
                    if _question_like(stripped) or _TEACHER_REF.search(stripped):
                        is_new = True
                elif current is not None and not continuation and _ANSWER_MARKER.match(next_text):
                    is_new = True
                elif current is None:
                    is_new = True

            if is_new:
                start_draft(section, section_title)
            elif current is None:
                start_draft(section, section_title)

            # Fallback: an unmarked answer paragraph immediately after a standalone question.
            fallback_answer = False
            if text and current is not None and not is_new and not numbered and not continuation:
                lines = current.text_lines()
                if (
                    lines
                    and not current.has_answer()
                    and one_text_line(lines)
                    and _question_like(lines[0][1])
                    and not _question_like(stripped)
                    and not _ANSWER_MARKER.match(stripped)
                ):
                    fallback_answer = True

            if text:
                if _ANSWER_MARKER.match(stripped) or stripped.startswith("看书上"):
                    current.entries.append((paragraph.number, "text", text))
                elif fallback_answer:
                    current.entries.append((paragraph.number, "answer", _ANSWER_MARKER.sub("", text)))
                else:
                    current.entries.append((paragraph.number, "text", text))
            for asset in assets:
                current.entries.append((paragraph.number, "image", asset))

        rows: list[DraftRow] = []
        for draft in drafts:
            lines: list[tuple[int, str]] = draft.text_lines()
            assets: list[tuple[int, ImageAsset]] = [(num, payload) for num, kind, payload in draft.entries if kind == "image"]
            tables: list[tuple[int, str]] = [(num, payload) for num, kind, payload in draft.entries if kind == "table"]
            assets = [(num, ImageAsset(**{**asset.__dict__, "from_heading": True})) for asset in draft.heading_images for num in [0]] + assets

            all_lines = [text for _, text in lines]
            expanded_lines = [sub for text in all_lines for sub in text.splitlines() if sub.strip()]
            first_text = all_lines[0] if all_lines else ""
            has_options = any(_OPTION_LINE.match(text) for text in expanded_lines)
            glossary_match = _GLOSSARY_LINE.match(first_text) if first_text else None
            glossary = (draft.section == "glossary") or (
                draft.section == "auto" and not has_options and glossary_match is not None and len(lines) == 1
            )

            answer_boundary: int | None = None
            for position, (number, text) in enumerate(lines):
                if _ANSWER_MARKER.match(text) or text.strip().startswith("看书上"):
                    answer_boundary = number
                    break
                if position > 0 and (text.strip().startswith("例如") or re.match(r"^\s*例\s*[:：]", text)):
                    answer_boundary = number
                    break
            answer_entries = [number for number, kind, _ in draft.entries if kind == "answer"]
            if answer_entries and (answer_boundary is None or min(answer_entries) < answer_boundary):
                answer_boundary = min(answer_entries)

            stem_lines: list[Tuple[int, str]] = []
            answer_lines: list[Tuple[int, str]] = []
            options: list[dict] = []
            stem_text = ""
            answer_text = ""
            answer_ids: list[str] = []
            type_guess = "qa"
            explanation = ""

            if glossary:
                term = glossary_match.group(1).strip() if glossary_match else first_text
                definition = glossary_match.group(3).strip() if glossary_match else ""
                stem_text = term
                answer_text = definition
                if len(lines) > 1:
                    answer_text = "\n".join(part for part in [definition] + all_lines[1:] if part).strip()
                type_guess = "qa"
            elif has_options and not glossary:
                stem_parts = [sub for text in expanded_lines if not _OPTION_LINE.match(text) and not _ANSWER_MARKER.match(text) for sub in [text]]
                _, options = _split_options(expanded_lines)
                stem_text = _clean_stem_lines(stem_parts)
                option_ids = {item["id"] for item in options}
                raw_ans = ""
                for raw in all_lines:
                    match = _ANSWER_MARKER.match(raw)
                    if match and raw[match.end():].strip():
                        raw_ans = raw[match.end():].strip()
                        break
                if draft.section == "judgment":
                    type_guess = "judgment"
                    compact = raw_ans.strip().upper()
                    if compact in {"A", "对", "正确", "√", "✓", "T", "TRUE", "是"}:
                        answer_ids = ["A"]
                        answer_text = "A"
                    elif compact in {"B", "错", "错误", "×", "✗", "F", "FALSE", "否"}:
                        answer_ids = ["B"]
                        answer_text = "B"
                    else:
                        stem_text, letter = _extract_mcq_answer(stem_text)
                        if letter in {"A", "B"}:
                            answer_ids = [letter]
                            answer_text = letter
                    if not options:
                        options = [{"id": "A", "text": "对"}, {"id": "B", "text": "错"}]
                else:
                    if raw_ans:
                        extracted = [
                            ch for ch in dict.fromkeys(re.findall(r"[A-H]", raw_ans.upper()))
                            if ch in option_ids
                        ]
                        if extracted:
                            answer_ids = extracted
                            answer_text = "".join(extracted)
                    if not answer_ids:
                        stem_text, letter = _extract_mcq_answer(stem_text)
                        if letter and letter in option_ids:
                            answer_ids = [letter]
                            answer_text = letter
                    if not options:
                        type_guess = "qa"
                    elif "多选" in draft.section_title or len(answer_ids) > 1:
                        type_guess = "multiple"
                    else:
                        type_guess = "single"
            else:
                if answer_boundary is not None:
                    stem_lines = [(num, text) for num, text in lines if num < answer_boundary]
                    answer_lines = [(num, text) for num, text in lines if num >= answer_boundary]
                else:
                    stem_lines = lines
                stem_text = _clean_stem_lines([text for _, text in stem_lines])
                if answer_boundary is not None:
                    cleaned_answer: list[str] = []
                    for number, text in answer_lines:
                        if number == answer_boundary and _ANSWER_MARKER.match(text):
                            text = _ANSWER_MARKER.sub("", text)
                        cleaned_answer.append(text.strip())
                    answer_text = "\n".join(part for part in cleaned_answer if part).strip()
                if draft.section == "fill":
                    type_guess = "fill"
                elif "程序阅读" in draft.section_title or "编程" in draft.section_title:
                    type_guess = "code"
                else:
                    type_guess = "qa"

            # Only an explicit 判断题 section is treated as true/false choice.
            # Textbook-reference/topical statements are image/reading answers with no options.
            is_judgment = not has_options and not glossary and draft.section == "judgment"
            is_topical = not has_options and not glossary and (
                draft.section == "topical"
                or (draft.section == "auto" and bool(_TEACHER_REF.search(first_text)))
            )
            if is_judgment or is_topical:
                ref = _expand_answer_ref(stem_text)
                if ref:
                    if not explanation:
                        explanation = ref
                    stem_text = _strip_teacher_ref(stem_text)
                if answer_text.strip() == "看书上。":
                    answer_text = ""
                if is_judgment:
                    type_guess = "judgment"
                    if not options:
                        options = [{"id": "A", "text": "对"}, {"id": "B", "text": "错"}]
                    if not answer_ids:
                        answer_text = ""
                else:
                    type_guess = "qa"
                    options = []
                    answer_ids = []

            if not stem_text:
                stem_text = "\n".join(all_lines).strip()

            # Option images: a drawing inside an option line belongs to that option.
            def placement_for(number: int) -> str:
                if is_judgment or is_topical:
                    return "answer"
                if answer_boundary is not None and number >= answer_boundary:
                    return "answer"
                if draft.section == "composite":
                    if _PAGE_REF.search(first_text) and not re.search(r"第\s*\d+\s*题", first_text) and not re.match(r"^\s*例\s*[:：]", first_text):
                        return "answer"
                # Heading-anchored images follow the same explicit answer rule where present.
                return "stem"

            effective_section = draft.section_title or draft.section
            row_subtype = infer_subtype(type_guess, effective_section)
            row_language = infer_language(type_guess, row_subtype, effective_section)
            if type_guess == "code" and row_language == "text":
                joined_headers = " ".join(legacy_headers)
                if "C语言" in joined_headers or "c语言" in joined_headers or any(
                    tok in stem_text for tok in ("#include", "printf(", "scanf(", "int main")
                ):
                    row_language = "c"
            row = DraftRow(
                stem=stem_text,
                role_guess="stem",
                confidence="review",
                answer=answer_text,
                type_guess=type_guess,
                subtype=row_subtype,
                language=row_language,
                options=options,
                answer_ids=answer_ids,
                explanation=explanation,
                section=effective_section,
            )
            row_has_media = bool(assets or tables)
            boundary_number = answer_boundary
            for number, asset in assets:
                if asset.from_heading:
                    placement = "answer"
                else:
                    placement = placement_for(number)
                if not asset.from_heading:
                    raw_line = next((raw for num, raw in lines if num == number and _OPTION_LINE.match(raw)), "")
                    if raw_line and has_options:
                        mark = _OPTION_MARK.search(raw_line)
                        if mark:
                            placement = "option"
                            asset.option_id = mark.group(1)
                asset.placement = placement
                asset.confidence = "review"
                row.images.append(asset)
            for number, markdown in tables:
                placement = placement_for(number)
                row.tables.append(TableAsset(markdown=markdown, placement=placement, confidence="review"))
            if row_has_media:
                row.warnings.append("图片/表格归属为预览猜测，请确认")
            has_answer_media = any(asset.placement in {"answer", "explanation"} for asset in row.images) or any(
                table.placement in {"answer", "explanation"} for table in row.tables
            )
            if type_guess == "qa" and not answer_text.strip() and not has_answer_media:
                row.warnings.append("未识别到答案，可导入后补充" if explanation.strip() else "未识别到答案，请填写")
            elif type_guess == "judgment" and not answer_text.strip() and not has_answer_media:
                row.warnings.append("未识别到答案，请填写")
            if type_guess == "single" and not answer_ids:
                row.warnings.append("未识别到选择题答案，请确认")
            if type_guess == "judgment" and not answer_ids:
                row.warnings.append("请确认判断题答案")
            rows.append(row)

            if len(rows) > _MAX_ROWS:
                warnings.append("候选题目超过上限，已截断")
                break

        return DocxPreview(rows, warnings, image_count, table_count, parser_mode="legacy", header_lines=legacy_headers)


def one_text_line(lines: list[tuple[int, str]]) -> bool:
    return len(lines) == 1


def paragraph_number_placeholder(index: int, blocks: list[tuple[str, object]]) -> int:
    """Use the preceding paragraph number as a stable table anchor."""
    for position in range(index - 1, -1, -1):
        kind, payload = blocks[position]
        if kind == "p" and isinstance(payload, _Paragraph):
            return payload.number
    return 0
