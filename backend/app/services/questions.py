"""题目规范化、校验、序列化与入库。

所有写入路径（手工新增、编辑、导入）都经过 normalize_question，
保证 type / options / answer_ids / answer 四者一致。
"""

import json
import re
import sqlite3

QUESTION_TYPES = ("qa", "single", "multiple", "judgment", "fill", "code")
CHOICE_TYPES = ("single", "multiple", "judgment")
ALLOWED_SUBTYPES: dict[str, tuple[str, ...]] = {
    "code": ("program_reading", "programming", "code_general"),
    "qa": ("sql_query", "calculation", "application", "short_answer", "general"),
    "single": (),
    "multiple": (),
    "judgment": (),
    "fill": (),
}
ALLOWED_LANGUAGES: tuple[str, ...] = ("c", "sql", "html", "css", "text")
MAX_OPTIONS = 8
MAX_OPTION_TEXT = 500
MAX_STEM = 5000


class QuestionError(ValueError):
    """题目数据不合法，路由层转为 400。"""


def infer_subtype(qtype: str, section: str = "") -> str:
    """按明确章节名称推断细分题型；不做题干正文模糊匹配。"""
    main_type = (qtype or "qa").strip().lower()
    sec = (section or "").strip()
    if main_type == "code":
        if "程序阅读" in sec:
            return "program_reading"
        if "编程" in sec:
            return "programming"
        return "code_general"
    if main_type == "qa":
        if "查询分析" in sec or "sql" in sec.lower():
            return "sql_query"
        if "计算" in sec:
            return "calculation"
        if "应用" in sec or "综合" in sec:
            return "application"
        if "简答" in sec:
            return "short_answer"
        return "general"
    return ""


def infer_language(qtype: str, subtype: str = "", section: str = "") -> str:
    """推断默认语言提示；sql_query 默认 sql，其他无明确语言提示时按 text。"""
    if (subtype or "").strip().lower() == "sql_query":
        return "sql"
    return "text"


def normalize_subtype_language(
    qtype: str,
    subtype: str | None = None,
    language: str | None = None,
    section: str = "",
) -> tuple[str, str]:
    """校验并归一化 subtype 与 language；非法值抛 QuestionError（400）。"""
    main_type = (qtype or "qa").strip().lower()
    if subtype is None:
        raw_sub = ""
    elif not isinstance(subtype, str):
        raise QuestionError("细分题型必须是文本")
    else:
        raw_sub = subtype.strip().lower()

    if not raw_sub:
        clean_sub = infer_subtype(main_type, section)
    else:
        allowed = ALLOWED_SUBTYPES.get(main_type, ())
        if raw_sub not in allowed:
            if not allowed:
                raise QuestionError(f"题型 {main_type} 不能设置细分题型 {raw_sub}")
            raise QuestionError(f"细分题型 {raw_sub} 与主题型 {main_type} 不匹配")
        clean_sub = raw_sub

    if language is None:
        raw_lang = ""
    elif not isinstance(language, str):
        raise QuestionError("语言必须是文本")
    else:
        raw_lang = language.strip().lower()

    if not raw_lang:
        clean_lang = infer_language(main_type, clean_sub, section)
    else:
        if raw_lang not in ALLOWED_LANGUAGES:
            raise QuestionError(f"不支持的语言：{raw_lang}")
        clean_lang = raw_lang

    return clean_sub, clean_lang


def _clean_option(raw, index: int) -> tuple[str, str]:
    if not isinstance(raw, dict):
        raise QuestionError("每个选项必须是 {id, text} 对象")
    oid = raw.get("id")
    text = raw.get("text")
    if not isinstance(oid, str) or not oid.strip():
        raise QuestionError(f"第 {index + 1} 个选项缺少 id")
    oid = oid.strip().upper()
    if len(oid) > 4:
        raise QuestionError("选项 id 最多 4 个字符")
    if not isinstance(text, str) or not text.strip():
        raise QuestionError(f"第 {index + 1} 个选项缺少文本")
    text = text.strip()
    if len(text) > MAX_OPTION_TEXT:
        raise QuestionError(f"选项文本不能超过 {MAX_OPTION_TEXT} 字符")
    return oid, text


def _clean_options(raw) -> list[dict]:
    if not isinstance(raw, list):
        raise QuestionError("选项必须是数组")
    if not 2 <= len(raw) <= MAX_OPTIONS:
        raise QuestionError(f"选项数量必须为 2–{MAX_OPTIONS} 个")
    options: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        oid, text = _clean_option(item, index)
        if oid in seen:
            raise QuestionError(f"选项 id 重复：{oid}")
        seen.add(oid)
        options.append({"id": oid, "text": text})
    return options


def _clean_answer_ids(raw, option_ids: list[str], qtype: str) -> list[str]:
    if raw is None:
        raise QuestionError("选择题必须提供正确答案 answer_ids")
    if not isinstance(raw, (list, tuple)):
        raise QuestionError("answer_ids 必须是数组")
    cleaned: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise QuestionError("answer_ids 必须是非空字符串数组")
        oid = item.strip().upper()
        if oid not in option_ids:
            raise QuestionError(f"正确答案 {oid} 不在选项中")
        if oid in cleaned:
            raise QuestionError(f"正确答案重复：{oid}")
        cleaned.append(oid)
    if not cleaned:
        raise QuestionError("选择题必须至少有一个正确答案")
    if qtype in ("single", "judgment") and len(cleaned) != 1:
        raise QuestionError("单选题和判断题只能有一个正确答案")
    return cleaned


def normalize_question(
    stem: str,
    answer: str = "",
    type: str = "qa",
    options: list[dict] | None = None,
    answer_ids: list[str] | None = None,
    explanation: str = "",
    section: str = "",
    source_location: str = "",
    images: list[dict] | None = None,
    tables: list | None = None,
    subtype: str = "",
    language: str = "",
) -> dict:
    """校验并返回可直接写库的字段，answer 由服务端派生。"""
    if not isinstance(stem, str) or not stem.strip():
        raise QuestionError("题目不能为空")
    stem = stem.strip()
    if len(stem) > MAX_STEM:
        raise QuestionError(f"题目不能超过 {MAX_STEM} 字符")
    clean_images = normalize_images(images)
    clean_tables = normalize_tables(tables)
    qtype = (type or "qa").strip().lower()
    if qtype not in QUESTION_TYPES:
        raise QuestionError("未知题型")
    if not isinstance(explanation, str):
        raise QuestionError("解析必须是文本")
    clean_section = (section or "").strip()
    clean_source_location = (source_location or "").strip()
    clean_subtype, clean_language = normalize_subtype_language(
        qtype, subtype, language, clean_section
    )
    if qtype not in CHOICE_TYPES:
        if options or answer_ids:
            raise QuestionError("主观题不能带选项")
        has_answer_media = any(
            image["placement"] in {"answer", "explanation"} for image in clean_images
        ) or any(table["placement"] in {"answer", "explanation"} for table in clean_tables)
        has_explanation = isinstance(explanation, str) and bool(explanation.strip())
        if (not isinstance(answer, str) or not answer.strip()) and not has_answer_media and not has_explanation:
            raise QuestionError("主观题必须提供答案或解析")
        return {
            "stem": stem,
            "answer": (answer or "").strip(),
            "type": qtype,
            "subtype": clean_subtype,
            "language": clean_language,
            "explanation": explanation.strip(),
            "section": clean_section,
            "source_location": clean_source_location,
            "options": None,
            "answer_ids": None,
            "stem_hash": None,  # 由调用方填
            "images": clean_images,
            "tables": clean_tables,
        }

    if qtype == "judgment" and not options:
        options = [{"id": "A", "text": "对"}, {"id": "B", "text": "错"}]
    elif not options:
        raise QuestionError("选择题必须提供选项")
    cleaned_options = _clean_options(options)
    option_ids = [item["id"] for item in cleaned_options]
    cleaned_answers = _clean_answer_ids(answer_ids, option_ids, qtype)
    text_by_id = {item["id"]: item["text"] for item in cleaned_options}
    derived = "；".join(f"{oid}. {text_by_id[oid]}" for oid in cleaned_answers)
    return {
        "stem": stem,
        "answer": derived,
        "explanation": explanation.strip(),
        "section": clean_section,
        "source_location": clean_source_location,
        "type": qtype,
        "subtype": clean_subtype,
        "language": clean_language,
        "options": json.dumps(cleaned_options, ensure_ascii=False),
        "answer_ids": json.dumps(cleaned_answers, ensure_ascii=False),
        "stem_hash": None,
        "images": clean_images,
        "tables": clean_tables,
    }


def normalize_images(images: list[dict] | None) -> list[dict]:
    if images is None:
        return []
    if not isinstance(images, list) or len(images) > 100:
        raise QuestionError("图片附件格式不正确")
    normalized = []
    seen = set()
    for item in images:
        if not isinstance(item, dict):
            raise QuestionError("图片附件格式不正确")
        media_id = item.get("id")
        placement = item.get("placement")
        alt = item.get("alt", "")
        option_id = item.get("option_id")
        if not isinstance(media_id, str) or not re.fullmatch(r"[a-f0-9]{64}", media_id):
            raise QuestionError("图片标识无效")
        if placement not in {"stem", "option", "answer", "explanation"}:
            raise QuestionError("图片位置无效")
        if not isinstance(alt, str) or len(alt) > 300:
            raise QuestionError("图片说明无效")
        if placement == "option" and (not isinstance(option_id, str) or not option_id):
            raise QuestionError("选项图片必须指定 option_id")
        if placement != "option" and option_id is not None:
            raise QuestionError("非选项图片不能指定 option_id")
        key = (media_id, placement, option_id)
        if key in seen:
            continue
        seen.add(key)
        normalized.append({"id": media_id, "placement": placement, "alt": alt, **({"option_id": option_id} if option_id else {})})
    return normalized


def normalize_tables(tables: list | None) -> list[dict]:
    if tables is None:
        return []
    if not isinstance(tables, list) or len(tables) > 50:
        raise QuestionError("题目表格附件格式不正确")
    normalized = []
    for table in tables:
        if isinstance(table, str):
            markdown, placement = table, "stem"
        elif isinstance(table, dict):
            markdown = table.get("markdown", table.get("text"))
            placement = table.get("placement", "stem")
            if placement not in {"stem", "answer", "explanation"}:
                raise QuestionError("表格位置无效")
        else:
            raise QuestionError("题目表格附件格式不正确")
        if not isinstance(markdown, str) or len(markdown) > 20000:
            raise QuestionError("题目表格附件内容无效")
        if markdown.strip():
            normalized.append({"markdown": markdown, "placement": placement})
    return normalized


def serialize_question(row) -> dict:
    data = dict(row)
    raw_options = data.get("options")
    raw_answers = data.get("answer_ids")
    data["type"] = data.get("type") or "qa"
    raw_images = data.get("images")
    try:
        data["images"] = json.loads(raw_images) if raw_images else []
    except (TypeError, ValueError):
        data["images"] = []
    raw_tables = data.get("tables")
    try:
        data["tables"] = json.loads(raw_tables) if raw_tables else []
    except (TypeError, ValueError):
        data["tables"] = []
    try:
        data["options"] = json.loads(raw_options) if raw_options else []
    except (TypeError, ValueError):
        data["options"] = []
    try:
        data["answer_ids"] = json.loads(raw_answers) if raw_answers else []
    except (TypeError, ValueError):
        data["answer_ids"] = []
    if not data["type"]:
        data["type"] = "qa"
    qtype = (data["type"] or "qa").strip().lower()
    section = data.get("section") or ""
    raw_subtype = data.get("subtype")
    sub = raw_subtype.strip().lower() if isinstance(raw_subtype, str) else ""
    allowed = ALLOWED_SUBTYPES.get(qtype, ())
    if not allowed:
        data["subtype"] = ""
    elif sub not in allowed:
        data["subtype"] = infer_subtype(qtype, section)
    else:
        data["subtype"] = sub
    raw_language = data.get("language")
    lang = raw_language.strip().lower() if isinstance(raw_language, str) else ""
    if lang not in ALLOWED_LANGUAGES:
        data["language"] = infer_language(qtype, data["subtype"], section)
    else:
        data["language"] = lang
    return data


def answer_id_set(row) -> set[str]:
    data = serialize_question(row)
    return {str(i).upper() for i in data["answer_ids"]}


def grade(row, given) -> bool | None:
    """选择题按库内答案判分；主观题返回 None 表示需自评。"""
    data = serialize_question(row)
    if data["type"] not in CHOICE_TYPES:
        return None
    if isinstance(given, str):
        given = [given]
    submitted = {str(i).strip().upper() for i in (given or []) if str(i).strip()}
    return submitted == set(data["answer_ids"])


def check_scope(conn: sqlite3.Connection, branch_id: int, year_id: int, phase_id: int) -> None:
    row = conn.execute(
        "SELECT 1 FROM phases p JOIN branches b ON p.branch_id = b.id "
        "JOIN courses c ON b.course_id = c.id "
        "WHERE p.id = ? AND b.id = ? AND c.year_id = ?",
        (phase_id, branch_id, year_id),
    ).fetchone()
    if not row:
        raise ValueError("学年、课程、班级和阶段不匹配")


def progress_dict(row=None) -> dict:
    """学习状态统一口径；无进度行时给出「没背过、没答过」的默认值。"""
    data = {
        "attempts": 0,
        "correct": 0,
        "wrong": 0,
        "last_correct": None,
        "mastered": False,
        "known": None,
        "flagged": False,
        "last_answered_at": None,
        "last_reviewed_at": None,
        "last_given_text": "",
    }
    if row is None:
        return data
    data["attempts"] = row["attempts"] or 0
    data["correct"] = row["correct"] or 0
    data["wrong"] = row["wrong"] or 0
    data["last_correct"] = None if row["last_correct"] is None else bool(row["last_correct"])
    data["mastered"] = bool(row["mastered"])
    data["known"] = None if row["known"] is None else bool(row["known"])
    data["flagged"] = bool(row["flagged"])
    data["last_answered_at"] = row["last_answered_at"]
    data["last_reviewed_at"] = row["last_reviewed_at"]
    data["last_given_text"] = row["last_given_text"] if "last_given_text" in row.keys() and row["last_given_text"] else ""
    return data


def cond_wrong_open(user_id: int) -> str:
    return (
        "EXISTS (SELECT 1 FROM question_progress p WHERE p.question_id = q.id"
        f" AND p.user_id = {int(user_id)} AND p.wrong > 0 AND p.mastered = 0)"
    )


def cond_unknown(user_id: int) -> str:
    return (
        "EXISTS (SELECT 1 FROM question_progress p WHERE p.question_id = q.id"
        f" AND p.user_id = {int(user_id)} AND p.known = 0)"
    )


def cond_unreviewed(user_id: int) -> str:
    return (
        "NOT EXISTS (SELECT 1 FROM question_progress p WHERE p.question_id = q.id"
        f" AND p.user_id = {int(user_id)} AND p.known IS NOT NULL)"
    )


def cond_flagged(user_id: int) -> str:
    return (
        "EXISTS (SELECT 1 FROM question_progress p WHERE p.question_id = q.id"
        f" AND p.user_id = {int(user_id)} AND p.flagged = 1)"
    )


def cond_unseen(user_id: int) -> str:
    return (
        "NOT EXISTS (SELECT 1 FROM question_progress p WHERE p.question_id = q.id"
        f" AND p.user_id = {int(user_id)} AND p.attempts > 0)"
    )


def attach_progress(conn: sqlite3.Connection, rows, user_id: int) -> list[dict]:
    """序列化题目并挂上该用户自己的 state，供刷题/背题/查找共用。"""
    items = [serialize_question(row) for row in rows]
    if not items:
        return items
    placeholders = ",".join("?" for _ in items)
    states = {
        row["question_id"]: progress_dict(row)
        for row in conn.execute(
            f"SELECT * FROM question_progress WHERE user_id = ? AND question_id IN ({placeholders})",
            [user_id] + [item["id"] for item in items],
        )
    }
    for item in items:
        item["state"] = states.get(item["id"], progress_dict())
    return items


def write_question_update(conn: sqlite3.Connection, question_id: int, normalized: dict) -> None:
    """Update content in place inside the caller's transaction."""
    from .importer import stem_hash

    conn.execute(
        "UPDATE questions SET stem=?, answer=?, type=?, subtype=?, language=?, options=?, answer_ids=?, explanation=?,"
        " stem_hash=?, images=?, tables=?, section=?, source_location=?,"
        " revision=lower(hex(randomblob(16))) WHERE id=?",
        (normalized["stem"], normalized["answer"], normalized["type"],
         normalized.get("subtype", ""), normalized.get("language", ""),
         normalized["options"],
         normalized["answer_ids"], normalized["explanation"], stem_hash(normalized["stem"]),
         json.dumps(normalized["images"], ensure_ascii=False),
         json.dumps(normalized["tables"], ensure_ascii=False), normalized["section"],
         normalized["source_location"], question_id),
    )


def insert_question(
    conn: sqlite3.Connection, normalized: dict, branch_id: int, year_id: int, phase_id: int
) -> int | None:
    """写入一条已归一化的题目；同一范围内题干重复返回 None（不报错）。"""
    from .importer import stem_hash

    cur = conn.execute(
        "INSERT INTO questions"
        " (branch_id, year_id, phase_id, stem, answer, type, subtype, language, options, answer_ids, explanation, stem_hash, revision, images, tables, section, source_location)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, lower(hex(randomblob(16))), ?, ?, ?, ?)"
        " ON CONFLICT(stem_hash, branch_id, year_id, phase_id) DO NOTHING",
        (
            branch_id,
            year_id,
            phase_id,
            normalized["stem"],
            normalized["answer"],
            normalized["type"],
            normalized.get("subtype", ""),
            normalized.get("language", ""),
            normalized["options"],
            normalized["answer_ids"],
            normalized["explanation"],
            stem_hash(normalized["stem"]),
            normalized.get("images") if isinstance(normalized.get("images"), str)
            else json.dumps(normalized.get("images", []), ensure_ascii=False),
            json.dumps(normalized.get("tables", []), ensure_ascii=False),
            normalized.get("section", ""),
            normalized.get("source_location", ""),
        ),
    )
    return cur.lastrowid if cur.rowcount else None
