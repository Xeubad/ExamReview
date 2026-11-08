"""题库导入：JSON / CSV → 去重入库。

JSON 标准格式：
    {"questions": [{"stem": "...", "answer": "..."}, ...]}
也接受顶层直接是数组：
    [{"stem": "...", "answer": "..."}, ...]

CSV 格式：表头必须含 stem/answer（或中文 题目/答案 两列）。
"""

import csv
import hashlib
import io
import json
import re
import sqlite3
import zipfile

from openpyxl import load_workbook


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


def parse_json(text: str) -> list[dict]:
    data = json.loads(text)
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict) and "questions" in data:
        rows = data["questions"]
    else:
        raise ValueError("JSON 格式不对：应为 {questions: [...]} 或顶层数组")
    if not isinstance(rows, list):
        raise ValueError("questions 必须是数组")
    out = []
    for r in rows:
        if not isinstance(r, dict) or not isinstance(r.get("stem"), str) or not isinstance(r.get("answer"), str):
            raise ValueError("每条题目必须包含字符串类型的 stem 和 answer")
        stem = r["stem"].strip()
        answer = r["answer"].strip()
        if stem and answer:
            out.append({"stem": stem, "answer": answer})
    return out


def parse_csv(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text))
    out = []
    for r in reader:
        stem = (r.get("stem") or r.get("题目") or "").strip()
        answer = (r.get("answer") or r.get("答案") or "").strip()
        if stem and answer:
            out.append({"stem": stem, "answer": answer})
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
        stem_col = next((i for i, v in enumerate(headers) if v in ("stem", "题目")), None)
        answer_col = next((i for i, v in enumerate(headers) if v in ("answer", "答案")), None)
        if stem_col is None or answer_col is None:
            raise ValueError("Excel 表头必须包含 stem/answer 或 题目/答案")
        result = []
        for row in rows:
            stem = row[stem_col] if stem_col < len(row) else None
            answer = row[answer_col] if answer_col < len(row) else None
            if stem is not None and answer is not None:
                stem, answer = str(stem).strip(), str(answer).strip()
                if stem and answer:
                    result.append({"stem": stem, "answer": answer})
        return result
    finally:
        workbook.close()

def import_rows(
    conn: sqlite3.Connection, rows: list[dict], subject_id: int, term_id: int, phase_id: int
) -> tuple[int, int]:
    """返回 (imported, skipped)。重复题干跳过，不报错。"""
    scope = conn.execute(
        "SELECT 1 FROM phases p JOIN terms t ON p.term_id = t.id "
        "WHERE p.id = ? AND t.id = ? AND t.subject_id = ?",
        (phase_id, term_id, subject_id),
    ).fetchone()
    if not scope:
        raise ValueError("科目、学期和阶段不匹配")
    imported = skipped = 0
    for r in rows:
        try:
            cur = conn.execute(
                "INSERT INTO questions (subject_id, term_id, phase_id, stem, answer, stem_hash)"
                " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(stem_hash) DO NOTHING",
                (subject_id, term_id, phase_id, r["stem"], r["answer"], stem_hash(r["stem"])),
            )
            imported += cur.rowcount
            skipped += 1 - cur.rowcount
        except sqlite3.IntegrityError:
            conn.rollback()
            raise
    conn.commit()
    return imported, skipped
