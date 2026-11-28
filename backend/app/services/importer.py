"""题库导入：JSON / CSV / XLSX → 校验去重入库。

支持的 JSON 形态：
1. 本平台格式
   {"questions": [{"stem": "...", "answer": "...", "type": "single",
                   "options": [{"id": "A", "text": "..."}], "answer_ids": ["A"]}]}
2. QuizMaster 导出 / 演示数据
   [{"content": "...", "type": "single",
     "options": [{"option_id": "A", "text": "...", "is_correct": 1}],
     "answerText": "...", "answerOptionIds": ["A"]}]
3. 旧版问答二列（只有 stem/answer 或 题目/答案）

CSV 表头必须含 stem/answer（或 中文 题目/答案），可选 type/题型、options/选项、
answer_ids/答案ID（单元格内为 JSON 文本）。XLSX 规则相同。
"""

import csv
import hashlib
import io
import json
import re
import sqlite3
import zipfile

from openpyxl import load_workbook

from .questions import QuestionError, check_scope, insert_question, normalize_question

MAX_IMPORT_ROWS = 20000
MAX_SKIPPED_ITEMS = 50
SKIPPED_STEM_PREVIEW = 80
DUPLICATE_REASON = "同一范围内已存在相同题干"

_PUNCT = str.maketrans("", "", "，。？！、；：\u201c\u201d\u2018\u2019（）【】《》.,?!;:\"'()[]<>")


def normalize_stem(stem: str) -> str:
    """题干归一化：全角转半角、去空白、去标点，用于去重。"""
    s = stem.strip()
    s = "".join(
        chr(ord(c) - 0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in s
    )
    s = re.sub(r"\s+", "", s)
    s = s.translate(_PUNCT)
    return s


def stem_hash(stem: str) -> str:
    return hashlib.sha256(normalize_stem(stem).encode("utf-8")).hexdigest()


_TYPE_ALIASES = {
    "single": "single", "单选": "single", "单选题": "single", "单项选择": "single",
    "multiple": "multiple", "多选": "multiple", "多选题": "multiple", "多项选择": "multiple",
    "judgment": "judgment", "judge": "judgment", "判断": "judgment", "判断题": "judgment",
    "qa": "qa", "问答": "qa", "问答题": "qa", "简答": "qa", "简答题": "qa",
}

_JUDGMENT_TRUE_WORDS = {"对", "正确", "√", "✓", "T", "TRUE", "是"}
_JUDGMENT_FALSE_WORDS = {"错", "错误", "×", "✗", "F", "FALSE", "否"}
_JUDGMENT_TRUE_TEXTS = {"对", "正确", "是"}
_JUDGMENT_FALSE_TEXTS = {"错", "错误", "否"}
_ANSWER_PREFIX_RE = re.compile(r"^(?:选\s*)?[（(]?([A-Za-z])[)）]?\s*[.、．:：]?\s*(.*)$")


def _first(mapping: dict, *keys):
    for key in keys:
        value = mapping.get(key)
        if value is not None and value != "":
            return value
    return None


def _coerce_type(value, options: list, answer_ids: list) -> str:
    if value is not None:
        key = str(value).strip().lower()
        if key in _TYPE_ALIASES:
            return _TYPE_ALIASES[key]
        raise QuestionError(f"未知题型：{value}")
    if options:
        return "multiple" if len(answer_ids) > 1 else "single"
    return "qa"


def _parse_options(raw) -> tuple[list[dict], list[str]]:
    if isinstance(raw, str):
        raw = json.loads(raw) if raw.strip() else None
    if not raw:
        return [], []
    if not isinstance(raw, list):
        raise QuestionError("options 必须是数组")
    options: list[dict] = []
    marked: list[str] = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            oid, text = chr(65 + index), item
        elif isinstance(item, dict):
            oid = _first(item, "id", "option_id", "label", "key") or chr(65 + index)
            text = _first(item, "text", "content", "label") or ""
            if item.get("is_correct") in (1, True, "1", "true", "True"):
                marked.append(str(oid))
        else:
            raise QuestionError("选项格式不正确")
        options.append({"id": str(oid), "text": str(text)})
    return options, marked


def _parse_answer_ids(raw) -> list[str] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        if text.startswith("["):
            raw = json.loads(text)
        else:
            return [part for part in re.split(r"[,\s、，;；]+", text) if part]
    if not isinstance(raw, (list, tuple)):
        raise QuestionError("answer_ids 必须是数组")
    return [str(item) for item in raw]


def _normalized_text(value) -> str:
    return re.sub(r"\s+", "", str(value))


def _match_option_text(text: str, options: list[dict]) -> list[str]:
    """按「完全相等 → 答案包含选项文本 → 选项文本包含答案」匹配；多命中报错。"""
    target = _normalized_text(text)
    if not target:
        return []
    candidates = [(str(item["id"]).strip().upper(), _normalized_text(item["text"])) for item in options]
    for predicate in (
        lambda option: option == target,
        lambda option: option in target,
        lambda option: target in option,
    ):
        hits = [oid for oid, option in candidates if option and predicate(option)]
        if len(hits) == 1:
            return hits
        if len(hits) > 1:
            raise QuestionError(f"答案「{text}」同时匹配多个选项，请使用 answer_ids")
    return []


def _match_answer_token(token: str, options: list[dict], qtype: str) -> list[str]:
    text = token.strip()
    if not text:
        return []
    option_ids = [str(item["id"]).strip().upper() for item in options]
    upper = text.upper()
    if upper in option_ids:
        return [upper]
    if len(upper) > 1 and all(letter in option_ids for letter in upper):
        return list(upper)
    if qtype == "judgment":
        if not options and upper in ("A", "B"):
            return [upper]
        key = text.rstrip("。.！!？? \t").upper()
        if key in _JUDGMENT_TRUE_WORDS or key in _JUDGMENT_FALSE_WORDS:
            truthy = key in _JUDGMENT_TRUE_WORDS
            texts = _JUDGMENT_TRUE_TEXTS if truthy else _JUDGMENT_FALSE_TEXTS
            for item in options:
                if str(item["text"]).strip() in texts:
                    return [str(item["id"]).strip().upper()]
            return ["A"] if truthy else ["B"]
    prefix = _ANSWER_PREFIX_RE.match(text)
    if prefix:
        letter, rest = prefix.group(1).upper(), prefix.group(2).strip()
        if letter in option_ids:
            if not rest:
                return [letter]
            hits = _match_option_text(rest, options)
            if hits:
                return hits
    return _match_option_text(text, options)


def _answer_to_ids(raw, options: list[dict], qtype: str) -> list[str]:
    """把答案列文本（正确、传输层、A. 传输层、A、C）归一为选项 id。"""
    tokens = _parse_answer_ids(raw) or []
    ids: list[str] = []
    for token in tokens:
        matched = _match_answer_token(str(token), options, qtype)
        if not matched:
            raise QuestionError(f"无法将答案「{raw}」映射到选项，请核对选项文本或改用 answer_ids")
        for oid in matched:
            if oid not in ids:
                ids.append(oid)
    return ids


def coerce_row(mapping: dict) -> dict:
    """把任意受支持格式的一条题目转成归一化字段。"""
    stem = _first(mapping, "stem", "content", "题目")
    if not isinstance(stem, str) or not stem.strip():
        raise QuestionError("题目缺少题干（stem/content/题目）")
    options, marked = _parse_options(_first(mapping, "options", "option_list", "选项"))
    answer_ids = _parse_answer_ids(
        _first(mapping, "answer_ids", "answerOptionIds", "answer_options", "答案ID", "correct")
    )
    if answer_ids is None:
        answer_ids = marked
    answer = _first(mapping, "answer", "answerText", "答案") or ""
    qtype = _coerce_type(_first(mapping, "type", "题型"), options, answer_ids)
    if qtype != "qa" and not answer_ids:
        # 答案列可能写文本（"传输层"、"正确"）而非 id，统一映射到选项 id
        answer_ids = _answer_to_ids(_first(mapping, "answerText", "answer", "答案"), options, qtype)
    return normalize_question(
        stem=stem,
        answer=str(answer),
        type=qtype,
        options=options or None,
        answer_ids=answer_ids or None,
    )


_FENCE_RE = re.compile(r"^```[^\r\n`]*\r?\n([\s\S]*?)\r?\n?```$")


def strip_json_fence(text: str) -> str:
    """剥离整段包裹的 Markdown 代码围栏；AI 常把 JSON 放在 ```json 里。"""
    source = text.strip()
    match = _FENCE_RE.match(source)
    return match.group(1).strip() if match else source


def parse_json(text: str | bytes) -> list[dict]:
    if isinstance(text, bytes):
        text = text.decode("utf-8-sig")
    data = json.loads(strip_json_fence(text))
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict) and "questions" in data:
        rows = data["questions"]
    else:
        raise ValueError("JSON 格式不对：应为 {questions: [...]} 或顶层数组")
    if not isinstance(rows, list):
        raise ValueError("questions 必须是数组")
    out = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError("每条题目必须是对象")
        stem = _first(row, "stem", "content", "题目")
        if not isinstance(stem, str) or not stem.strip():
            raise QuestionError(f"第 {index} 条题目缺少有效题干")
        try:
            out.append(coerce_row(row))
        except (ValueError, TypeError) as exc:
            raise QuestionError(f"第 {index} 条题目无效：{exc}") from exc
    return out


def _parse_csv_row(row: dict) -> dict | None:
    if not any(str(v).strip() for v in row.values() if v is not None):
        return None
    stem = (row.get("stem") or row.get("题目") or "").strip()
    if not stem:
        raise QuestionError("存在缺少题干的非空行")
    structured = any(
        key in row for key in ("type", "题型", "options", "选项", "answer_ids", "答案ID", "answerOptionIds")
    )
    answer = (row.get("answer") or row.get("答案") or "").strip()
    if not structured and not answer:
        raise QuestionError("问答题缺少答案")
    cleaned = {k: v for k, v in row.items() if k is not None and v not in (None, "")}
    return coerce_row(cleaned)


def parse_csv(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text))
    out = []
    for row in reader:
        parsed = _parse_csv_row(row)
        if parsed:
            out.append(parsed)
    return out


def parse_xlsx(raw: bytes) -> list[dict]:
    """读取首个工作表，限制解压体积以避免过大的压缩文件。"""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if sum(item.file_size for item in archive.infolist()) > 50 * 1024 * 1024:
            raise ValueError("Excel 解压后超过 50MB")
    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        rows = workbook.worksheets[0].iter_rows(values_only=True)
        headers = next(rows, ())
        headers = [str(value).strip() if value is not None else "" for value in headers]
        aliases = {
            "stem": ("stem", "题目"),
            "answer": ("answer", "答案"),
            "type": ("type", "题型"),
            "options": ("options", "选项"),
            "answer_ids": ("answer_ids", "答案ID", "answerOptionIds"),
        }
        index = {}
        for key, names in aliases.items():
            found = next((i for i, value in enumerate(headers) if value in names), None)
            if found is not None:
                index[key] = found
        if "stem" not in index or not {"answer", "type", "options", "answer_ids"} & set(index):
            raise ValueError("Excel 表头必须包含 stem/answer 或 题目/答案")
        result = []
        for row in rows:
            mapping = {
                key: row[col] for key, col in index.items() if col < len(row) and row[col] is not None
            }
            if "stem" in mapping:
                mapping.setdefault("answer", "")
            parsed = _parse_csv_row({k: str(v).strip() for k, v in mapping.items()})
            if parsed:
                result.append(parsed)
        return result
    finally:
        workbook.close()


def import_rows(
    conn: sqlite3.Connection, rows: list[dict], subject_id: int, term_id: int, phase_id: int
) -> tuple[int, int, list[dict]]:
    """返回 (imported, skipped, skipped_items)。同范围重复题干跳过，不报错；非法题目整批失败。"""
    if len(rows) > MAX_IMPORT_ROWS:
        raise ValueError(f"单次导入不能超过 {MAX_IMPORT_ROWS} 条")
    check_scope(conn, subject_id, term_id, phase_id)
    normalized = []
    for row in rows:
        normalized.append(row if "stem_hash" in row else coerce_row(row))
    imported = skipped = 0
    skipped_items: list[dict] = []
    try:
        for index, row in enumerate(normalized, 1):
            qid = insert_question(conn, row, subject_id, term_id, phase_id)
            if qid is None:
                skipped += 1
                skipped_items.append(
                    {
                        "index": index,
                        "stem": row["stem"][:SKIPPED_STEM_PREVIEW],
                        "reason": DUPLICATE_REASON,
                    }
                )
            else:
                imported += 1
    except sqlite3.IntegrityError:
        conn.rollback()
        raise
    conn.commit()
    return imported, skipped, skipped_items
