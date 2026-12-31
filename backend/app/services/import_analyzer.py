"""Shared automatic subject/scope recognition and non-mutating pre-import analysis.

Used by both DOCX preview/confirm and JSON/CSV/XLSX analyze/import endpoints so
scope detection, duplicate counting, and validation rules never drift.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

from .importer import (
    MAX_SKIPPED_ITEMS,
    SKIPPED_STEM_PREVIEW,
    coerce_row,
    parse_csv,
    parse_json,
    parse_xlsx,
    stem_hash,
    stem_match_key,
    strip_json_fence,
)
from .question_media import _path
from .questions import ALLOWED_SUBTYPES, QuestionError, infer_subtype, normalize_question

# Curated academic alias groups: any member in a group is treated as equivalent
# when matching a detected course name against existing taxonomy courses.
_COURSE_ALIAS_GROUPS: tuple[tuple[str, ...], ...] = (
    ("c语言程序设计", "c语言", "c程序设计", "c编程"),
    ("数据库原理及应用", "数据库原理", "数据库系统", "数据库系统原理", "数据库"),
    ("计算机组成原理", "计组", "组成原理"),
    ("计算机网络", "计网", "网络原理"),
    ("高等数学", "高数"),
    ("线性代数", "线代"),
    ("大学英语", "大英"),
    ("操作系统", "os", "计算机操作系统"),
    ("数据结构", "数据结构与算法"),
    ("软件工程", "软工"),
    ("离散数学", "离散"),
    ("概率论与数理统计", "概率论", "概率统计"),
    ("python程序设计", "python", "python语言"),
    ("java程序设计", "java", "java语言"),
    ("web前端开发", "前端开发", "htmlcss", "网页设计"),
)

_PARSER_COURSE_HINTS: dict[str, str] = {
    "structured_c": "C语言程序设计",
    "structured_db": "数据库原理及应用",
    "structured_computer": "计算机组成原理",
}

_NOISE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[（(]\s*\d+\s*学时\s*[）)]"),
    re.compile(r"[（(]\s*含\s*(?:参考)?\s*答案\s*[）)]"),
    re.compile(r"[（(]\s*(?:参考)?\s*答案版?\s*[）)]"),
    re.compile(r"[（(]\s*\d+\s*[）)]\s*$"),
    re.compile(r"(?:期末|期中)?复习(?:题库|材料|资料|提纲|总结)"),
    re.compile(r"(?:题库源数据|期末题库|期中题库|试题库|练习题库|题库)"),
    re.compile(r"(?<!\d)\d{2,4}\s*[-—–_]\s*\d{2,4}(?:\s*[-—–_]\s*[12])?(?!\d)"),
    re.compile(r"(?<!\w)v?\d+\.\d+(?:\.\d+)?(?!\w)", re.I),
    re.compile(r"【标准题库】V\d+", re.I),
)

_IGNORE_HEADER_RE = re.compile(
    r"^(?:EXAM\s*REVIEW|QUESTION\s*BANK|题量分布|标准题库|含参考答案|含答案|按题型|可直接导入|本大题共|第\s*\d+\s*题|【题目开始】|【标准题库】)",
    re.I,
)
_CLASS_RE = re.compile(r"\d{2,4}\s*级[^\s\-—·,/，。；;]{1,30}?(?:班|专业)")
_YEAR_FULL_RE = re.compile(r"(20\d{2})\s*[-—–/]\s*(20\d{2})(?:\s*[-—–]\s*([12]))?")
_YEAR_SHORT_RE = re.compile(r"(?<!\d)(\d{2})\s*[-—–]\s*(\d{2})\s*[-—–]\s*([12])(?!\d)")
_PHASE_RE = re.compile(r"(期末|期中|模拟|随堂|章测|月考|总复习|真题|补考)")
_SECTION_HEAD_RE = re.compile(r"^(?:[（(]?[一二三四五六七八九十]+[）)、.．]|单项选择题|多项选择题|判断题|填空题|简答题|计算题|应用题|程序阅读题|编程题|查询分析题|综合题)")
_COURSE_SPLIT_RE = re.compile(r"[-—_·|]+")


def _norm_key(value: str | None) -> str:
    text = (value or "").strip().lower()
    text = text.replace("（", "(").replace("）", ")")
    return re.sub(r"[\s_\-—–·/\\:：,，.。;；!！?？'\"“”‘’()（）\[\]【】]", "", text)


def _clean_course_candidate(text: str) -> str:
    value = (text or "").strip()
    if not value:
        return ""
    for pat in _NOISE_PATTERNS:
        value = pat.sub("", value)
    value = re.sub(r"^(?:课程|科目|学科)\s*[:：]\s*", "", value)
    value = re.sub(r"(?:期末|期中)\s*$", "", value)
    value = re.sub(r"^[-—–·\s]+|[-—–·\s]+$", "", value)
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) < 2 or len(value) > 40:
        return ""
    if _CLASS_RE.fullmatch(value):
        return ""
    if _PHASE_RE.fullmatch(value):
        return ""
    if _YEAR_FULL_RE.fullmatch(value) or _YEAR_SHORT_RE.fullmatch(value):
        return ""
    if _IGNORE_HEADER_RE.search(value):
        return ""
    if re.fullmatch(r"[\d\s.\-—/]+", value):
        return ""
    return value


def _extract_year(text: str) -> str:
    m = _YEAR_FULL_RE.search(text or "")
    if m:
        y1, y2, sem = m.groups()
        return f"{y1}-{y2}-{sem}" if sem else f"{y1}-{y2}"
    m2 = _YEAR_SHORT_RE.search(text or "")
    if m2:
        y1, y2, sem = m2.groups()
        return f"20{y1}-20{y2}-{sem}"
    return ""


def _extract_phase(text: str) -> str:
    m = _PHASE_RE.search(text or "")
    if not m:
        return ""
    token = m.group(1)
    if token == "总复习":
        return "期末"
    return token


def _extract_class(text: str) -> str:
    m = _CLASS_RE.search(text or "")
    return m.group(0).strip() if m else ""


def _alias_group_index(norm_name: str) -> int | None:
    for idx, group in enumerate(_COURSE_ALIAS_GROUPS):
        if norm_name in group:
            return idx
    return None


def _course_match_score(detected: str, existing: str) -> int:
    """Return match score (>0 means match; higher is better)."""
    nd = _norm_key(detected)
    ne = _norm_key(existing)
    if not nd or not ne:
        return 0
    if nd == ne:
        return 1000
    gd = _alias_group_index(nd)
    ge = _alias_group_index(ne)
    if gd is not None and gd == ge:
        return 800
    # Containment fallback (min 2 chars to avoid single-char false matches)
    if len(ne) >= 2 and ne in nd:
        return 500 + len(ne)
    if len(nd) >= 2 and nd in ne:
        return 400 + len(nd)
    return 0


def _effective_subtype(qtype: str, subtype: str | None, section: str = "") -> str:
    main_type = (qtype or "qa").strip().lower()
    allowed = ALLOWED_SUBTYPES.get(main_type, ())
    if not allowed:
        return ""
    raw = (subtype or "").strip().lower() if isinstance(subtype, str) else ""
    if raw in allowed:
        return raw
    return infer_subtype(main_type, section or "")


def extract_scope_hints(
    filename: str = "",
    header_lines: list[str] | tuple[str, ...] = (),
    explicit_meta: dict | None = None,
    parser_mode: str = "",
) -> dict:
    """Extract course, class_name, year, and phase with provenance."""
    meta = explicit_meta or {}
    detected = {"course": "", "class_name": "", "year": "", "phase": ""}
    sources = {"course": "", "class_name": "", "year": "", "phase": ""}

    def set_field(field: str, value: str, source: str) -> None:
        clean = (value or "").strip()
        if clean and not detected[field]:
            detected[field] = clean
            sources[field] = source

    # 1. Explicit metadata (highest priority)
    set_field("course", _clean_course_candidate(str(meta.get("course") or meta.get("subject") or "")), "explicit")
    set_field("class_name", str(meta.get("class_name") or meta.get("class") or "").strip(), "explicit")
    set_field("year", _extract_year(str(meta.get("year") or "")) or str(meta.get("year") or "").strip(), "explicit")
    set_field("phase", str(meta.get("phase") or "").strip(), "explicit")

    # 2. Document header / cover lines (before first section heading or question)
    for raw_line in header_lines:
        line = (raw_line or "").strip()
        if not line:
            continue
        if _SECTION_HEAD_RE.match(line):
            break
        if _IGNORE_HEADER_RE.search(line) and "学年" not in line and "级" not in line:
            continue
        if "·" in line:
            parts = [p.strip() for p in line.split("·") if p.strip()]
            for part in parts:
                if not detected["year"]:
                    yr = _extract_year(part)
                    if yr:
                        set_field("year", yr, "document_title")
                if not detected["phase"]:
                    ph = _extract_phase(part)
                    if ph:
                        set_field("phase", ph, "document_title")
                if not detected["class_name"]:
                    cl = _extract_class(part)
                    if cl:
                        set_field("class_name", cl, "document_title")
            continue
        if not detected["class_name"]:
            cl = _extract_class(line)
            if cl:
                set_field("class_name", cl, "document_title")
                if _norm_key(line) == _norm_key(cl):
                    continue
        if not detected["year"]:
            yr = _extract_year(line)
            if yr:
                set_field("year", yr, "document_title")
        if not detected["phase"]:
            ph = _extract_phase(line)
            if ph:
                set_field("phase", ph, "document_title")
        if not detected["course"]:
            # Skip lines that are pure slogans/metadata
            if any(tok in line for tok in ("参考答案", "按题型", "可直接导入", "EXAM REVIEW")):
                continue
            cand = _clean_course_candidate(line)
            if cand:
                set_field("course", cand, "document_title")

    # 3. Filename segments
    stem = Path(filename or "").stem
    if stem:
        if not detected["year"]:
            yr = _extract_year(stem)
            if yr:
                set_field("year", yr, "filename")
        if not detected["phase"]:
            ph = _extract_phase(stem)
            if ph:
                set_field("phase", ph, "filename")
        if not detected["class_name"]:
            cl = _extract_class(stem)
            if cl:
                set_field("class_name", cl, "filename")
        if not detected["course"]:
            # Strip full year/semester patterns BEFORE splitting on '-', so e.g.
            # "计算机组成原理期末题库26-27-1" never leaves a trailing "26".
            cleaned_stem = stem
            for pat in _NOISE_PATTERNS:
                cleaned_stem = pat.sub("", cleaned_stem)
            segments = [seg.strip() for seg in _COURSE_SPLIT_RE.split(cleaned_stem) if seg.strip()]
            for seg in segments:
                if _extract_class(seg) and _norm_key(seg) == _norm_key(_extract_class(seg)):
                    continue
                if _PHASE_RE.fullmatch(seg) or _extract_year(seg):
                    cand = _clean_course_candidate(seg)
                    if cand:
                        set_field("course", cand, "filename")
                        break
                    continue
                cand = _clean_course_candidate(seg)
                if cand:
                    set_field("course", cand, "filename")
                    break

    # 4. Parser-mode fallback (low confidence)
    if not detected["course"] and parser_mode in _PARSER_COURSE_HINTS:
        set_field("course", _PARSER_COURSE_HINTS[parser_mode], "parser_hint")

    return {"detected": detected, "sources": sources}


def _match_year(years: list[sqlite3.Row], detected_year: str) -> sqlite3.Row | None:
    if not years or not detected_year:
        return None
    target = _norm_key(detected_year)
    for row in years:
        if _norm_key(row["name"]) == target:
            return row
    # Prefix match e.g. "2026-2027" -> "2026-2027-1"
    prefix_matches = [row for row in years if _norm_key(row["name"]).startswith(target)]
    if prefix_matches:
        return prefix_matches[0]
    return None


def match_taxonomy_scope(
    conn: sqlite3.Connection,
    hints: dict,
    *,
    school_id: int = 0,
    fallback_scope: tuple[int, int, int] | None = None,
) -> dict:
    """Match extracted scope hints against the live SQLite taxonomy."""
    detected = hints["detected"]
    sources = hints["sources"]

    resolved_school_id = school_id or None
    if not resolved_school_id and fallback_scope:
        fb_year_id = fallback_scope[1]
        yrow = conn.execute("SELECT school_id FROM years WHERE id = ?", (fb_year_id,)).fetchone()
        if yrow:
            resolved_school_id = yrow["school_id"]
    if not resolved_school_id:
        srow = conn.execute("SELECT id FROM schools ORDER BY id ASC LIMIT 1").fetchone()
        if srow:
            resolved_school_id = srow["id"]

    years = (
        conn.execute("SELECT id, name FROM years WHERE school_id = ? ORDER BY sort_order, id", (resolved_school_id,)).fetchall()
        if resolved_school_id
        else []
    )
    classes = (
        conn.execute("SELECT id, name FROM classes WHERE school_id = ? ORDER BY id", (resolved_school_id,)).fetchall()
        if resolved_school_id
        else []
    )

    matched_year = _match_year(years, detected["year"])
    if not matched_year and fallback_scope:
        matched_year = next((y for y in years if y["id"] == fallback_scope[1]), None)

    # Search courses across all years in school if year wasn't matched or preferred year lacks it
    all_courses = (
        conn.execute(
            "SELECT c.id, c.year_id, c.name, y.name AS year_name FROM courses c"
            " JOIN years y ON y.id = c.year_id WHERE y.school_id = ? ORDER BY y.sort_order, c.sort_order, c.id",
            (resolved_school_id,),
        ).fetchall()
        if resolved_school_id
        else []
    )

    best_course = None
    best_score = 0
    if detected["course"]:
        for c in all_courses:
            score = _course_match_score(detected["course"], c["name"])
            if score <= 0:
                continue
            # Prefer course inside matched_year when scores tie
            if matched_year and c["year_id"] == matched_year["id"]:
                score += 10
            if score > best_score:
                best_score = score
                best_course = c
        if best_course and (not matched_year or matched_year["id"] != best_course["year_id"]):
            # If user had no explicit year match, adopt the matched course's year
            if not detected["year"] or _norm_key(detected["year"]) in _norm_key(best_course["year_name"]):
                matched_year = next((y for y in years if y["id"] == best_course["year_id"]), matched_year)

    matched_class = None
    if detected["class_name"]:
        nc = _norm_key(detected["class_name"])
        matched_class = next((cl for cl in classes if _norm_key(cl["name"]) == nc), None)

    matched_branch = None
    if best_course:
        branches = conn.execute(
            "SELECT id, class_id FROM branches WHERE course_id = ? ORDER BY sort_order, id",
            (best_course["id"],),
        ).fetchall()
        if matched_class:
            matched_branch = next((b for b in branches if b["class_id"] == matched_class["id"]), None)
        elif not detected["class_name"]:
            matched_branch = next((b for b in branches if b["class_id"] is None), None) or (branches[0] if branches else None)

    matched_phase = None
    if matched_branch:
        phases = conn.execute(
            "SELECT id, name FROM phases WHERE branch_id = ? ORDER BY sort_order, id",
            (matched_branch["id"],),
        ).fetchall()
        if detected["phase"]:
            np = _norm_key(detected["phase"])
            matched_phase = next((p for p in phases if _norm_key(p["name"]) == np), None)
        elif phases:
            matched_phase = phases[0]

    missing_nodes: list[str] = []
    if detected["year"] and not matched_year:
        missing_nodes.append(f"学年：{detected['year']}")
    elif not matched_year:
        missing_nodes.append("学年：未识别")
    if detected["course"] and not best_course:
        missing_nodes.append(f"课程：{detected['course']}")
    if detected["class_name"] and not matched_class:
        missing_nodes.append(f"班级：{detected['class_name']}")
    elif best_course and detected["class_name"] and not matched_branch:
        missing_nodes.append(f"班级分支：{detected['class_name']}")
    if best_course and matched_branch and detected["phase"] and not matched_phase:
        missing_nodes.append(f"阶段：{detected['phase']}")

    is_full_match = bool(matched_year and best_course and matched_branch and matched_phase)

    course_src = sources["course"]
    if not detected["course"]:
        confidence = "none"
    elif is_full_match and course_src in ("explicit", "document_title") and best_score >= 800:
        confidence = "high"
    elif course_src in ("explicit", "document_title", "filename") and (best_score >= 400 or detected["course"]):
        confidence = "medium" if not is_full_match or best_score < 800 else "high"
    else:
        confidence = "low"

    suggested_year = matched_year["name"] if matched_year else (detected["year"] or (years[0]["name"] if years else ""))
    suggested_course = best_course["name"] if best_course else detected["course"]
    suggested_phase = matched_phase["name"] if matched_phase else (detected["phase"] or "期末")

    return {
        "detected": detected,
        "sources": sources,
        "confidence": confidence,
        "matched_scope": {
            "school_id": resolved_school_id,
            "year_id": matched_year["id"] if matched_year else None,
            "course_id": best_course["id"] if best_course else None,
            "branch_id": matched_branch["id"] if matched_branch else None,
            "phase_id": matched_phase["id"] if matched_phase else None,
        },
        "matched_names": {
            "year": matched_year["name"] if matched_year else "",
            "course": best_course["name"] if best_course else "",
            "branch": matched_class["name"] if (matched_branch and matched_class) else ("公共题库" if matched_branch else ""),
            "phase": matched_phase["name"] if matched_phase else "",
        },
        "is_full_match": is_full_match,
        "missing_nodes": missing_nodes,
        "suggested_create": {
            "school_id": resolved_school_id,
            "year_name": suggested_year,
            "course_name": suggested_course,
            "class_name": detected["class_name"],
            "phase_name": suggested_phase,
        },
    }


def detect_import_scope(
    conn: sqlite3.Connection,
    *,
    filename: str = "",
    header_lines: list[str] | tuple[str, ...] = (),
    explicit_meta: dict | None = None,
    parser_mode: str = "",
    school_id: int = 0,
    fallback_scope: tuple[int, int, int] | None = None,
) -> dict:
    hints = extract_scope_hints(
        filename=filename,
        header_lines=header_lines,
        explicit_meta=explicit_meta,
        parser_mode=parser_mode,
    )
    return match_taxonomy_scope(
        conn,
        hints,
        school_id=school_id,
        fallback_scope=fallback_scope,
    )


def resolve_or_create_scope(
    conn: sqlite3.Connection,
    *,
    school_id: int | None,
    year_name: str,
    course_name: str,
    class_name: str = "",
    phase_name: str = "期末",
) -> tuple[int, int, int, int]:
    """Idempotently find or create year -> course -> (class) -> branch -> phase.

    Must be called inside the caller's ``transaction(conn, immediate=True)``.
    Returns ``(branch_id, year_id, phase_id, created_count)``.
    """
    clean_course = (course_name or "").strip()
    clean_year = (year_name or "").strip()
    clean_class = (class_name or "").strip()
    clean_phase = (phase_name or "期末").strip() or "期末"
    if not clean_course:
        raise ValueError("自动建分类缺少课程名称")

    if not school_id:
        row = conn.execute("SELECT id FROM schools ORDER BY id ASC LIMIT 1").fetchone()
        if not row:
            raise ValueError("缺少目标学校")
        school_id = row["id"]
    elif not conn.execute("SELECT 1 FROM schools WHERE id = ?", (school_id,)).fetchone():
        raise ValueError("目标学校不存在")

    created = 0
    years = conn.execute("SELECT id, name FROM years WHERE school_id = ? ORDER BY sort_order, id", (school_id,)).fetchall()
    year_row = _match_year(years, clean_year) if clean_year else (years[0] if years else None)
    if not year_row:
        if not clean_year:
            raise ValueError("自动建分类缺少学年名称")
        order = conn.execute("SELECT COALESCE(MAX(sort_order) + 1, 0) FROM years WHERE school_id = ?", (school_id,)).fetchone()[0]
        year_id = conn.execute(
            "INSERT INTO years(school_id, name, sort_order) VALUES (?, ?, ?)",
            (school_id, clean_year, order),
        ).lastrowid
        created += 1
    else:
        year_id = year_row["id"]

    courses = conn.execute("SELECT id, name FROM courses WHERE year_id = ? ORDER BY sort_order, id", (year_id,)).fetchall()
    best_course = None
    best_score = 0
    for c in courses:
        score = _course_match_score(clean_course, c["name"])
        if score >= 800 and score > best_score:
            best_score = score
            best_course = c
    if not best_course:
        order = conn.execute("SELECT COALESCE(MAX(sort_order) + 1, 0) FROM courses WHERE year_id = ?", (year_id,)).fetchone()[0]
        course_id = conn.execute(
            "INSERT INTO courses(year_id, name, sort_order) VALUES (?, ?, ?)",
            (year_id, clean_course, order),
        ).lastrowid
        created += 1
    else:
        course_id = best_course["id"]

    class_id = None
    if clean_class:
        classes = conn.execute("SELECT id, name FROM classes WHERE school_id = ?", (school_id,)).fetchall()
        cl_row = next((cl for cl in classes if _norm_key(cl["name"]) == _norm_key(clean_class)), None)
        if not cl_row:
            class_id = conn.execute(
                "INSERT INTO classes(school_id, name) VALUES (?, ?)",
                (school_id, clean_class),
            ).lastrowid
            created += 1
        else:
            class_id = cl_row["id"]

    if class_id is None:
        br_row = conn.execute(
            "SELECT id FROM branches WHERE course_id = ? AND class_id IS NULL", (course_id,)
        ).fetchone()
    else:
        br_row = conn.execute(
            "SELECT id FROM branches WHERE course_id = ? AND class_id = ?", (course_id, class_id)
        ).fetchone()
    if not br_row:
        order = conn.execute("SELECT COALESCE(MAX(sort_order) + 1, 0) FROM branches WHERE course_id = ?", (course_id,)).fetchone()[0]
        branch_id = conn.execute(
            "INSERT INTO branches(course_id, class_id, sort_order) VALUES (?, ?, ?)",
            (course_id, class_id, order),
        ).lastrowid
        created += 1
    else:
        branch_id = br_row["id"]

    ph_row = conn.execute(
        "SELECT id FROM phases WHERE branch_id = ? AND name = ?", (branch_id, clean_phase)
    ).fetchone()
    if not ph_row:
        order = conn.execute("SELECT COALESCE(MAX(sort_order) + 1, 0) FROM phases WHERE branch_id = ?", (branch_id,)).fetchone()[0]
        phase_id = conn.execute(
            "INSERT INTO phases(branch_id, name, sort_order) VALUES (?, ?, ?)",
            (branch_id, clean_phase, order),
        ).lastrowid
        created += 1
    else:
        phase_id = ph_row["id"]

    return branch_id, year_id, phase_id, created


def build_docx_analysis(rows: list[dict], duplicates: list[dict], parser_mode: str = "legacy") -> dict:
    """Summarize parsed DOCX rows for the pre-import analysis header."""
    dup_by_index: dict[int, set[str]] = {}
    for item in duplicates:
        dup_by_index.setdefault(item["index"], set()).add(item.get("match_type") or "exact")

    by_type: Counter[str] = Counter()
    by_subtype: Counter[str] = Counter()
    by_language: Counter[str] = Counter()
    seen_hashes: set[str] = set()
    intra_duplicates = 0
    blocked_count = 0
    warning_count = 0
    missing_answer_count = 0
    attachment_issue_count = 0
    ready_count = 0

    for row in rows:
        qtype = (row.get("type_guess") or "qa").strip().lower()
        sub = _effective_subtype(qtype, row.get("subtype"), row.get("section") or "")
        lang = (row.get("language") or "text").strip().lower() or "text"
        by_type[qtype] += 1
        if sub:
            by_subtype[sub] += 1
        by_language[lang] += 1
        blocking = row.get("blocking_issues") or []
        if blocking:
            blocked_count += 1
        elif row["index"] not in dup_by_index:
            ready_count += 1
        if row.get("warnings"):
            warning_count += 1
        if qtype in ("fill", "qa", "code") and not (row.get("answer") or "").strip():
            missing_answer_count += 1
        elif qtype in ("single", "multiple", "judgment") and not (row.get("answer_ids") or []):
            missing_answer_count += 1
        if row.get("attachment_issues"):
            attachment_issue_count += 1
        stem = (row.get("stem") or "").strip()
        if stem:
            h = stem_hash(stem)
            if h in seen_hashes:
                intra_duplicates += 1
            else:
                seen_hashes.add(h)

    duplicate_exact_count = sum(1 for types in dup_by_index.values() if "exact" in types)
    duplicate_similar_count = sum(1 for types in dup_by_index.values() if "exact" not in types)
    return {
        "parser_mode": parser_mode,
        "total_rows": len(rows),
        "ready_count": ready_count,
        "blocked_count": blocked_count,
        "duplicate_exact_count": duplicate_exact_count,
        "duplicate_similar_count": duplicate_similar_count,
        "intra_duplicate_count": intra_duplicates,
        "warning_count": warning_count,
        "missing_answer_count": missing_answer_count,
        "attachment_issue_count": attachment_issue_count,
        "by_type": dict(by_type),
        "by_subtype": dict(by_subtype),
        "by_language": dict(by_language),
    }


def analyze_tabular_or_json(
    conn: sqlite3.Connection,
    filename: str,
    raw: bytes,
    *,
    school_id: int = 0,
    class_id: int | None = None,
    branch_id: int = 0,
    year_id: int = 0,
    phase_id: int = 0,
) -> dict:
    """Non-mutating pre-import analysis for JSON / CSV / XLSX files."""
    name = (filename or "").lower()
    explicit_meta: dict[str, str] = {}
    media_ids_in_package: set[str] = set()

    if name.endswith(".json"):
        text = raw.decode("utf-8-sig")
        data = json.loads(strip_json_fence(text))
        if isinstance(data, dict):
            for key in ("subject", "course", "class_name", "class", "year", "phase"):
                val = data.get(key)
                if isinstance(val, str) and val.strip():
                    explicit_meta[key] = val.strip()
            if isinstance(data.get("media"), list):
                for entry in data["media"]:
                    if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                        media_ids_in_package.add(entry["id"])
            raw_rows = data.get("questions") if isinstance(data.get("questions"), list) else []
            if not raw_rows and "questions" not in data:
                raw_rows = parse_json(text)
        elif isinstance(data, list):
            raw_rows = data
        else:
            raw_rows = parse_json(text)
    elif name.endswith(".csv"):
        raw_rows = parse_csv(raw.decode("utf-8-sig"))
    elif name.endswith(".xlsx"):
        raw_rows = parse_xlsx(raw)
    else:
        raise ValueError("仅支持 .json / .csv / .xlsx")

    fallback_scope = (branch_id, year_id, phase_id) if (branch_id and year_id and phase_id) else None
    scope_detection = detect_import_scope(
        conn,
        filename=filename,
        explicit_meta=explicit_meta,
        parser_mode="package",
        school_id=school_id,
        fallback_scope=fallback_scope,
    )

    # Determine duplicate-check scope
    matched = scope_detection["matched_scope"]
    check_scope_tuple = None
    if scope_detection["is_full_match"]:
        check_scope_tuple = (matched["branch_id"], matched["year_id"], matched["phase_id"])
    elif fallback_scope:
        check_scope_tuple = fallback_scope

    existing_hashes: set[str] = set()
    existing_keys: set[str] = set()
    if check_scope_tuple:
        for row in conn.execute(
            "SELECT stem, stem_hash FROM questions WHERE branch_id=? AND year_id=? AND phase_id=?",
            check_scope_tuple,
        ):
            if row["stem_hash"]:
                existing_hashes.add(row["stem_hash"])
            existing_keys.add(stem_match_key(row["stem"]))

    by_type: Counter[str] = Counter()
    by_subtype: Counter[str] = Counter()
    by_language: Counter[str] = Counter()
    errors: list[dict] = []
    warnings: list[str] = []
    samples: list[dict] = []
    seen_hashes: set[str] = set()
    valid_count = 0
    invalid_count = 0
    intra_duplicate_count = 0
    duplicate_count = 0
    new_count = 0
    with_hints = 0

    for idx, raw_row in enumerate(raw_rows, 1):
        stem_preview = ""
        if isinstance(raw_row, dict):
            stem_preview = str(raw_row.get("stem") or raw_row.get("content") or raw_row.get("题目") or "")[:SKIPPED_STEM_PREVIEW]
        try:
            coerced = raw_row if (isinstance(raw_row, dict) and "stem_hash" in raw_row) else coerce_row(raw_row)
            if coerced.get("_scope_hint"):
                with_hints += 1
            for img in coerced.get("images") or []:
                mid = img.get("id")
                if mid and mid not in media_ids_in_package and not _path(mid).exists():
                    raise QuestionError("题包缺少图片附件")
            valid_count += 1
            qtype = coerced.get("type") or "qa"
            sub = _effective_subtype(qtype, coerced.get("subtype"), coerced.get("section") or "")
            lang = coerced.get("language") or "text"
            by_type[qtype] += 1
            if sub:
                by_subtype[sub] += 1
            by_language[lang] += 1
            h = coerced.get("stem_hash") or stem_hash(coerced["stem"])
            if h in seen_hashes:
                intra_duplicate_count += 1
            else:
                seen_hashes.add(h)
                if h in existing_hashes or stem_match_key(coerced["stem"]) in existing_keys:
                    duplicate_count += 1
                else:
                    new_count += 1
            if len(samples) < 8:
                samples.append({
                    "index": idx,
                    "type": qtype,
                    "subtype": sub,
                    "language": lang,
                    "stem": (coerced.get("stem") or "")[:80],
                })
        except (QuestionError, ValueError, KeyError, TypeError) as exc:
            invalid_count += 1
            if len(errors) < MAX_SKIPPED_ITEMS:
                errors.append({"index": idx, "stem": stem_preview, "message": str(exc)})

    if with_hints and with_hints < valid_count:
        warnings.append("文件里部分题目带分类、部分不带，按学校分类导入可能失败")
    if invalid_count:
        warnings.append(f"共发现 {invalid_count} 条校验异常记录，确认导入前建议核对")

    return {
        "filename": filename,
        "total_rows": len(raw_rows),
        "valid_count": valid_count,
        "invalid_count": invalid_count,
        "new_count": new_count,
        "duplicate_count": duplicate_count,
        "intra_duplicate_count": intra_duplicate_count,
        "has_row_scope_hints": bool(valid_count and with_hints == valid_count),
        "by_type": dict(by_type),
        "by_subtype": dict(by_subtype),
        "by_language": dict(by_language),
        "errors": errors,
        "warnings": warnings,
        "samples": samples,
        "scope_detection": scope_detection,
    }
