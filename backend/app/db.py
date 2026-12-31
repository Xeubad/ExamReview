"""SQLite 连接与建表。

分类模型（2026-12-27）：
- 学校 → 学年 → 课程 → 公共题库/班级（branches）→ 期中/期末（phases）
- 题目/模拟记录通过 branch_id + year_id + phase_id 关联到具体考试范围。
- 每层节点保存 sort_order，用于同级排序。

检索用 LIKE 而不是 FTS5——实测（2026-11-03）：SQLite trigram 分词器对 2 字中文
（如「细胞」）匹配不到，必须 ≥3 字；而 LIKE '%关键词%' 扫 2 万行 <1ms。
中文题库场景下 LIKE 更准、更简单、够快，故不引入 FTS5。

题型（2026-11-17 融合 QuizMaster）：
- qa / fill / code  问答、填空、编程与操作，按参考答案自评
- single    单选，options 至少 2 个，answer_ids 恰好 1 个
- multiple  多选，answer_ids ≥1
- judgment  判断，默认选项 A=对 / B=错，answer_ids 恰好 1 个

options / answer_ids 存 JSON 文本，校验集中在 services/questions.py。
"""

import sqlite3
from collections import defaultdict
from contextlib import contextmanager

from .config import DATABASE_PATH, SEED_DEFAULT_TAXONOMY


def _questions_ddl(table: str = "questions") -> str:
    return f"""
CREATE TABLE IF NOT EXISTS {table} (
  id         INTEGER PRIMARY KEY,
  branch_id  INTEGER NOT NULL REFERENCES branches(id) ON DELETE CASCADE,
  year_id    INTEGER NOT NULL REFERENCES years(id) ON DELETE CASCADE,
  phase_id   INTEGER NOT NULL REFERENCES phases(id) ON DELETE CASCADE,
  stem       TEXT NOT NULL,
  answer     TEXT NOT NULL,
  type       TEXT NOT NULL DEFAULT 'qa',
  subtype    TEXT NOT NULL DEFAULT '',
  language   TEXT NOT NULL DEFAULT '',
  options    TEXT,
  answer_ids TEXT,
  explanation TEXT NOT NULL DEFAULT '',
  section     TEXT NOT NULL DEFAULT '',
  source_location TEXT NOT NULL DEFAULT '',
  images     TEXT NOT NULL DEFAULT '[]',
  tables     TEXT NOT NULL DEFAULT '[]',
  stem_hash  TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  revision   TEXT
);
"""


def _phases_ddl(table: str = "phases") -> str:
    return f"""
CREATE TABLE IF NOT EXISTS {table} (
  id         INTEGER PRIMARY KEY,
  branch_id  INTEGER NOT NULL REFERENCES branches(id) ON DELETE CASCADE,
  name       TEXT NOT NULL,
  sort_order INTEGER NOT NULL DEFAULT 0,
  UNIQUE(branch_id, name)
);
"""


def _simulations_ddl(table: str = "simulations") -> str:
    return f"""
CREATE TABLE IF NOT EXISTS {table} (
  id               INTEGER PRIMARY KEY,
  user_id          INTEGER REFERENCES users(id) ON DELETE CASCADE,
  branch_id        INTEGER NOT NULL,
  year_id          INTEGER NOT NULL,
  phase_id         INTEGER NOT NULL,
  total            INTEGER NOT NULL,
  correct_count    INTEGER NOT NULL,
  score            INTEGER NOT NULL,
  duration_seconds INTEGER NOT NULL,
  created_at       TEXT DEFAULT (datetime('now')),
  submission_id    TEXT
);
"""


SCHEMA = (
    """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
  id            INTEGER PRIMARY KEY,
  name          TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,  -- 保留列：密码以 data/users.json 为准，这里恒为空串
  role          TEXT NOT NULL DEFAULT 'member',
  disabled      INTEGER NOT NULL DEFAULT 0,
  created_at    TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at TEXT NOT NULL,
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

CREATE TABLE IF NOT EXISTS schools (
  id   INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS classes (
  id        INTEGER PRIMARY KEY,
  school_id INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
  name      TEXT NOT NULL,
  UNIQUE(school_id, name),
  UNIQUE(school_id, id)
);

CREATE TABLE IF NOT EXISTS years (
  id         INTEGER PRIMARY KEY,
  school_id  INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
  name       TEXT NOT NULL,
  sort_order INTEGER NOT NULL DEFAULT 0,
  UNIQUE(school_id, name)
);

CREATE TABLE IF NOT EXISTS courses (
  id         INTEGER PRIMARY KEY,
  year_id    INTEGER NOT NULL REFERENCES years(id) ON DELETE CASCADE,
  name       TEXT NOT NULL,
  sort_order INTEGER NOT NULL DEFAULT 0,
  UNIQUE(year_id, name)
);

CREATE TABLE IF NOT EXISTS branches (
  id         INTEGER PRIMARY KEY,
  course_id  INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
  class_id   INTEGER REFERENCES classes(id) ON DELETE CASCADE,
  sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_branch_public ON branches(course_id) WHERE class_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_branch_class ON branches(course_id, class_id) WHERE class_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS question_progress (
  user_id          INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  question_id      INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
  attempts         INTEGER NOT NULL DEFAULT 0,
  correct          INTEGER NOT NULL DEFAULT 0,
  wrong            INTEGER NOT NULL DEFAULT 0,
  last_correct     INTEGER,
  mastered         INTEGER NOT NULL DEFAULT 0,
  last_answered_at TEXT,
  known            INTEGER,
  flagged          INTEGER NOT NULL DEFAULT 0,
  last_reviewed_at TEXT,
  last_given_text  TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (user_id, question_id)
);

CREATE TABLE IF NOT EXISTS practice_daily (
  user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  day      TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, day)
);

CREATE TABLE IF NOT EXISTS simulation_items (
  id              INTEGER PRIMARY KEY,
  simulation_id   INTEGER NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
  question_id     INTEGER REFERENCES questions(id) ON DELETE SET NULL,
  stem            TEXT NOT NULL,
  type            TEXT NOT NULL DEFAULT 'qa',
  subtype         TEXT NOT NULL DEFAULT '',
  language        TEXT NOT NULL DEFAULT '',
  options         TEXT,
  answer_ids      TEXT,
  answer_ids_given TEXT,
  answer          TEXT,
  given_text      TEXT,
  explanation     TEXT NOT NULL DEFAULT '',
  images          TEXT NOT NULL DEFAULT '[]',
  tables          TEXT NOT NULL DEFAULT '[]',
  self_graded     INTEGER,
  is_correct      INTEGER NOT NULL
);
"""
    + _questions_ddl("questions")
    + _phases_ddl("phases")
    + _simulations_ddl("simulations")
    + "CREATE INDEX IF NOT EXISTS idx_sim_items ON simulation_items(simulation_id);"
)

# 旧库升级：CREATE TABLE IF NOT EXISTS 不会补列，逐列 ALTER，幂等。
QUESTION_EXTRA_COLUMNS = (
    ("type", "TEXT NOT NULL DEFAULT 'qa'"),
    ("subtype", "TEXT NOT NULL DEFAULT ''"),
    ("language", "TEXT NOT NULL DEFAULT ''"),
    ("options", "TEXT"),
    ("answer_ids", "TEXT"),
    ("explanation", "TEXT NOT NULL DEFAULT ''"),
    ("section", "TEXT NOT NULL DEFAULT ''"),
    ("source_location", "TEXT NOT NULL DEFAULT ''"),
    ("images", "TEXT NOT NULL DEFAULT '[]'"),
    ("tables", "TEXT NOT NULL DEFAULT '[]'"),
)

# 模拟测试加入填空/问答自评：主观题需要快照参考答案与用户作答文本。
SIMULATION_ITEM_EXTRA_COLUMNS = (
    ("subtype", "TEXT NOT NULL DEFAULT ''"),
    ("language", "TEXT NOT NULL DEFAULT ''"),
    ("answer", "TEXT"),
    ("given_text", "TEXT"),
    ("self_graded", "INTEGER"),
    ("explanation", "TEXT NOT NULL DEFAULT ''"),
    ("images", "TEXT NOT NULL DEFAULT '[]'"),
    ("tables", "TEXT NOT NULL DEFAULT '[]'"),
)

DEFAULT_SCHOOL_NAME = "默认学校"
UNCLASSIFIED_YEAR_NAME = "未分类学年"


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def ensure_default_school(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT id FROM schools WHERE name = ?", (DEFAULT_SCHOOL_NAME,)
    ).fetchone()
    if row:
        return row[0]
    return conn.execute(
        "INSERT INTO schools(name) VALUES (?)", (DEFAULT_SCHOOL_NAME,)
    ).lastrowid


def _has_school_dimension(conn: sqlite3.Connection) -> bool:
    return "school_id" in _columns(conn, "subjects")


def _rebuild_subjects_for_school(conn: sqlite3.Connection) -> None:
    """把旧 subjects 表重建为 (school_id, name) 唯一，并把存量科目归入默认学校。

    必须在关闭外键后 DROP，否则 terms 的 ON DELETE CASCADE 会清空学期与阶段。
    仅用于迁移旧库（v0.5 之前没有 school_id）。
    """
    if _has_school_dimension(conn):
        return
    school_id = ensure_default_school(conn)
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        conn.execute("""
            CREATE TABLE subjects_new (
              id        INTEGER PRIMARY KEY,
              name      TEXT NOT NULL,
              school_id INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
              UNIQUE(school_id, name)
            )
        """)
        conn.execute(
            "INSERT INTO subjects_new (id, name, school_id)"
            " SELECT id, name, ? FROM subjects",
            (school_id,),
        )
        conn.execute("DROP TABLE subjects")
        conn.execute("ALTER TABLE subjects_new RENAME TO subjects")
        problems = conn.execute("PRAGMA foreign_key_check").fetchall()
        if problems:
            raise sqlite3.IntegrityError(f"重建后外键检查失败：{problems[:3]}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _rebuild_subjects_for_classes(conn: sqlite3.Connection) -> None:
    if "class_id" in _columns(conn, "subjects"):
        return
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        conn.execute("""
            CREATE TABLE subjects_new (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                school_id INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
                class_id INTEGER,
                FOREIGN KEY (school_id, class_id) REFERENCES classes(school_id, id) DEFERRABLE INITIALLY DEFERRED
            )
        """)
        conn.execute("INSERT INTO subjects_new(id, name, school_id) SELECT id, name, school_id FROM subjects")
        conn.execute("DROP TABLE subjects")
        conn.execute("ALTER TABLE subjects_new RENAME TO subjects")
        conn.execute("CREATE UNIQUE INDEX uq_subject_public ON subjects(school_id, name) WHERE class_id IS NULL")
        conn.execute("CREATE UNIQUE INDEX uq_subject_class ON subjects(class_id, name) WHERE class_id IS NOT NULL")
        problems = conn.execute("PRAGMA foreign_key_check").fetchall()
        if problems:
            raise sqlite3.IntegrityError(f"重建后外键检查失败：{problems[:3]}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _pick_unclassified_year(school_id: int, used: set[str]) -> str:
    candidate = UNCLASSIFIED_YEAR_NAME
    index = 1
    while candidate in used:
        candidate = f"{UNCLASSIFIED_YEAR_NAME}（{index}）"
        index += 1
    used.add(candidate)
    return candidate


def _migrate_taxonomy(conn: sqlite3.Connection) -> None:
    """把旧模型（科目 → 学期 → 阶段）迁移为（学年 → 课程 → 分支 → 阶段）。

    - 旧（学校, 学期名）合并成一个学年；旧（学年, 科目名）合并成一门课程；
    - 旧（科目, 学期）按 class_id 落到对应分支（公共或某班）；
    - 没有学期的旧科目归入每校一个「未分类学年」；
    - 题目 id、图片、进度保留，题目和已知模拟范围按映射改到新节点；
    - 旧阶段 id 尽量保留，便于已有题目/模拟记录继续引用。
    整个转换在一个事务里完成，失败整体回滚。
    """
    if not _table_exists(conn, "subjects"):
        return
    subjects = [dict(row) for row in conn.execute(
        "SELECT id, name, school_id, class_id FROM subjects ORDER BY id"
    )]
    terms = [dict(row) for row in conn.execute(
        "SELECT id, subject_id, name FROM terms ORDER BY id"
    )]
    phases = [dict(row) for row in conn.execute(
        "SELECT id, term_id, name FROM phases ORDER BY id"
    )]
    class_names = {
        row["id"]: row["name"]
        for row in conn.execute("SELECT id, name FROM classes")
    }
    terms_by_subject: dict[int, list[dict]] = defaultdict(list)
    term_by_id: dict[int, dict] = {}
    for term in terms:
        terms_by_subject[term["subject_id"]].append(term)
        term_by_id[term["id"]] = term

    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        # 新表在旧库首次启动时由 SCHEMA 建好且应为空；清掉任何残留，保证幂等。
        conn.execute("DELETE FROM branches")
        conn.execute("DELETE FROM courses")
        conn.execute("DELETE FROM years")

        used_year_names: dict[int, set[str]] = defaultdict(set)
        term_year_key: dict[int, tuple[int, str]] = {}
        for subject in subjects:
            for term in terms_by_subject.get(subject["id"], []):
                key = (subject["school_id"], term["name"])
                term_year_key[term["id"]] = key
                used_year_names[subject["school_id"]].add(term["name"])
        unclassified_year: dict[int, str] = {}
        year_defs: set[tuple[int, str]] = set(term_year_key.values())
        for subject in subjects:
            if not terms_by_subject.get(subject["id"]):
                school_id = subject["school_id"]
                if school_id not in unclassified_year:
                    unclassified_year[school_id] = _pick_unclassified_year(
                        school_id, used_year_names[school_id]
                    )
                year_defs.add((school_id, unclassified_year[school_id]))

        year_ids: dict[tuple[int, str], int] = {}
        year_orders: dict[int, int] = defaultdict(int)
        for school_id, name in sorted(year_defs):
            order = year_orders[school_id]
            year_orders[school_id] += 1
            year_ids[(school_id, name)] = conn.execute(
                "INSERT INTO years(school_id, name, sort_order) VALUES (?, ?, ?)",
                (school_id, name, order),
            ).lastrowid
        term_year: dict[int, int] = {
            term_id: year_ids[key] for term_id, key in term_year_key.items()
        }

        course_defs: set[tuple[int, str]] = set()
        for subject in subjects:
            subject_terms = terms_by_subject.get(subject["id"], [])
            if subject_terms:
                for term in subject_terms:
                    course_defs.add((term_year[term["id"]], subject["name"]))
            else:
                year_id = year_ids[(subject["school_id"], unclassified_year[subject["school_id"]])]
                course_defs.add((year_id, subject["name"]))
        course_ids: dict[tuple[int, str], int] = {}
        course_orders: dict[int, int] = defaultdict(int)
        for year_id, name in sorted(course_defs):
            order = course_orders[year_id]
            course_orders[year_id] += 1
            course_ids[(year_id, name)] = conn.execute(
                "INSERT INTO courses(year_id, name, sort_order) VALUES (?, ?, ?)",
                (year_id, name, order),
            ).lastrowid

        branch_classes: dict[int, set[int | None]] = defaultdict(set)
        for subject in subjects:
            subject_terms = terms_by_subject.get(subject["id"], [])
            year_list = (
                [term_year[term["id"]] for term in subject_terms]
                if subject_terms
                else [year_ids[(subject["school_id"], unclassified_year[subject["school_id"]])]]
            )
            for year_id in year_list:
                branch_classes[course_ids[(year_id, subject["name"])]].add(subject["class_id"])
        branch_ids: dict[tuple[int, int | None], int] = {}
        for course_id in sorted(branch_classes):
            ordered_classes = sorted(
                branch_classes[course_id],
                key=lambda cid: (cid is not None, class_names.get(cid, ""), cid or 0),
            )
            for order, class_id in enumerate(ordered_classes):
                branch_ids[(course_id, class_id)] = conn.execute(
                    "INSERT INTO branches(course_id, class_id, sort_order) VALUES (?, ?, ?)",
                    (course_id, class_id, order),
                ).lastrowid

        scope_map: dict[tuple[int, int], tuple[int, int]] = {}
        for subject in subjects:
            for term in terms_by_subject.get(subject["id"], []):
                year_id = term_year[term["id"]]
                course_id = course_ids[(year_id, subject["name"])]
                scope_map[(subject["id"], term["id"])] = (
                    branch_ids[(course_id, subject["class_id"])],
                    year_id,
                )

        conn.execute("DROP TABLE IF EXISTS phases_new")
        conn.execute(_phases_ddl("phases_new"))
        phase_term = {phase["id"]: phase["term_id"] for phase in phases}
        phase_groups: dict[int, list[tuple[str, int]]] = defaultdict(list)
        for phase in phases:
            term = term_by_id.get(phase["term_id"])
            mapped = scope_map.get((term["subject_id"], term["id"])) if term else None
            if mapped is None:
                raise sqlite3.IntegrityError("旧阶段缺少所属科目/学期，无法升级")
            phase_groups[mapped[0]].append((phase["name"], phase["id"]))
        for branch_id, items in phase_groups.items():
            for order, (name, old_id) in enumerate(sorted(items)):
                conn.execute(
                    "INSERT INTO phases_new(id, branch_id, name, sort_order) VALUES (?, ?, ?, ?)",
                    (old_id, branch_id, name, order),
                )

        conn.execute("DROP TABLE IF EXISTS questions_new")
        conn.execute(_questions_ddl("questions_new"))
        old_questions = conn.execute(
            "SELECT id, subject_id, term_id, phase_id, stem, answer, type, subtype, language, options,"
            " answer_ids, explanation, section, source_location, images, tables, stem_hash, created_at, revision"
            " FROM questions ORDER BY id"
        ).fetchall()
        for row in old_questions:
            mapped = scope_map.get((row["subject_id"], row["term_id"]))
            if mapped is None or phase_term.get(row["phase_id"]) != row["term_id"]:
                raise sqlite3.IntegrityError(f"题目 {row['id']} 的分类引用不完整，无法升级")
            conn.execute(
                "INSERT INTO questions_new"
                " (id, branch_id, year_id, phase_id, stem, answer, type, subtype, language, options,"
                " answer_ids, explanation, section, source_location, images, tables, stem_hash, created_at, revision)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"], mapped[0], mapped[1], row["phase_id"], row["stem"],
                    row["answer"], row["type"], row["subtype"], row["language"],
                    row["options"], row["answer_ids"],
                    row["explanation"], row["section"], row["source_location"],
                    row["images"], row["tables"], row["stem_hash"],
                    row["created_at"], row["revision"],
                ),
            )

        conn.execute("DROP TABLE IF EXISTS simulations_new")
        conn.execute(_simulations_ddl("simulations_new"))
        old_simulations = conn.execute(
            "SELECT id, user_id, subject_id, term_id, phase_id, total, correct_count,"
            " score, duration_seconds, created_at, submission_id FROM simulations ORDER BY id"
        ).fetchall()
        for row in old_simulations:
            mapped = scope_map.get((row["subject_id"], row["term_id"]))
            branch_id, year_id = mapped if mapped else (-1, -1)
            conn.execute(
                "INSERT INTO simulations_new"
                " (id, user_id, branch_id, year_id, phase_id, total, correct_count, score,"
                " duration_seconds, created_at, submission_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"], row["user_id"], branch_id, year_id, row["phase_id"],
                    row["total"], row["correct_count"], row["score"],
                    row["duration_seconds"], row["created_at"], row["submission_id"],
                ),
            )

        conn.execute("DROP TABLE phases")
        conn.execute("ALTER TABLE phases_new RENAME TO phases")
        conn.execute("DROP TABLE questions")
        conn.execute("ALTER TABLE questions_new RENAME TO questions")
        conn.execute("DROP TABLE simulations")
        conn.execute("ALTER TABLE simulations_new RENAME TO simulations")
        conn.execute("DROP TABLE terms")
        conn.execute("DROP TABLE subjects")
        problems = conn.execute("PRAGMA foreign_key_check").fetchall()
        if problems:
            raise sqlite3.IntegrityError(f"分类升级后外键检查失败：{problems[:3]}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def connect() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection, immediate: bool = False):
    """显式事务：正常结束才提交，任何异常都完整回滚。

    调用方不能在连接已有事务时嵌套调用；需要嵌套时把逻辑拆成一个
    顶层事务，所有写入共用一个连接与一个提交点。
    """
    if conn.in_transaction:
        raise RuntimeError("连接已有未结束的事务")
    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


PROGRESS_EXTRA_COLUMNS = (
    ("known", "INTEGER"),
    ("flagged", "INTEGER NOT NULL DEFAULT 0"),
    ("last_reviewed_at", "TEXT"),
    ("last_given_text", "TEXT NOT NULL DEFAULT ''"),
)

# 多用户：进度、每日统计改为按人，模拟成绩补 user_id。
# SQLite 不能改主键，只能重建表；存量数据全部归管理员。
_PROGRESS_REBUILD = """
CREATE TABLE question_progress_new (
  user_id          INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  question_id      INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
  attempts         INTEGER NOT NULL DEFAULT 0,
  correct          INTEGER NOT NULL DEFAULT 0,
  wrong            INTEGER NOT NULL DEFAULT 0,
  last_correct     INTEGER,
  mastered         INTEGER NOT NULL DEFAULT 0,
  last_answered_at TEXT,
  known            INTEGER,
  flagged          INTEGER NOT NULL DEFAULT 0,
  last_reviewed_at TEXT,
  last_given_text  TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (user_id, question_id)
)
"""

_PRACTICE_REBUILD = """
CREATE TABLE practice_daily_new (
  user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  day      TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, day)
)
"""


def admin_user_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM users WHERE role = 'admin' ORDER BY id LIMIT 1").fetchone()
    if not row:
        raise sqlite3.IntegrityError("缺少管理员账号，无法迁移进度数据")
    return row[0]


def _rebuild_progress_for_user(conn: sqlite3.Connection) -> None:
    if "user_id" in _columns(conn, "question_progress"):
        return
    admin_id = admin_user_id(conn)
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        conn.execute(_PROGRESS_REBUILD)
        conn.execute(
            "INSERT INTO question_progress_new"
            " (user_id, question_id, attempts, correct, wrong, last_correct, mastered,"
            " last_answered_at, known, flagged, last_reviewed_at)"
            " SELECT ?, question_id, attempts, correct, wrong, last_correct, mastered,"
            " last_answered_at, known, flagged, last_reviewed_at FROM question_progress",
            (admin_id,),
        )
        conn.execute("DROP TABLE question_progress")
        conn.execute("ALTER TABLE question_progress_new RENAME TO question_progress")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_progress_wrong"
            " ON question_progress(user_id, wrong, mastered)"
        )
        problems = conn.execute("PRAGMA foreign_key_check").fetchall()
        if problems:
            raise sqlite3.IntegrityError(f"重建后外键检查失败：{problems[:3]}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _rebuild_practice_daily_for_user(conn: sqlite3.Connection) -> None:
    if "user_id" in _columns(conn, "practice_daily"):
        return
    admin_id = admin_user_id(conn)
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        conn.execute(_PRACTICE_REBUILD)
        conn.execute(
            "INSERT INTO practice_daily_new (user_id, day, attempts)"
            " SELECT ?, day, attempts FROM practice_daily",
            (admin_id,),
        )
        conn.execute("DROP TABLE practice_daily")
        conn.execute("ALTER TABLE practice_daily_new RENAME TO practice_daily")
        problems = conn.execute("PRAGMA foreign_key_check").fetchall()
        if problems:
            raise sqlite3.IntegrityError(f"重建后外键检查失败：{problems[:3]}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _backfill_subtype_language(conn: sqlite3.Connection) -> None:
    """幂等回填 questions 与 simulation_items 的缺失 subtype/language。

    - questions：只填缺失列（空串或 NULL），绝不覆盖人工设置；仅按明确章节推断。
    - simulation_items：仅按快照自身字段（type/subtype/language）回退，绝不回读实时 questions 表。
    """
    from .services.questions import infer_language, infer_subtype

    rows = conn.execute(
        "SELECT id, type, subtype, language, section FROM questions"
        " WHERE subtype IS NULL OR TRIM(subtype) = '' OR language IS NULL OR TRIM(language) = ''"
    ).fetchall()
    for row in rows:
        qtype = (row["type"] or "qa").strip().lower()
        section = row["section"] or ""
        cur_sub = (row["subtype"] or "").strip()
        cur_lang = (row["language"] or "").strip()
        new_sub = cur_sub if cur_sub else infer_subtype(qtype, section)
        new_lang = cur_lang if cur_lang else infer_language(qtype, new_sub, section)
        if new_sub != (row["subtype"] or "") or new_lang != (row["language"] or ""):
            conn.execute(
                "UPDATE questions SET subtype = ?, language = ? WHERE id = ?",
                (new_sub, new_lang, row["id"]),
            )

    sim_rows = conn.execute(
        "SELECT id, type, subtype, language FROM simulation_items"
        " WHERE subtype IS NULL OR TRIM(subtype) = '' OR language IS NULL OR TRIM(language) = ''"
    ).fetchall()
    for row in sim_rows:
        qtype = (row["type"] or "qa").strip().lower()
        cur_sub = (row["subtype"] or "").strip()
        cur_lang = (row["language"] or "").strip()
        new_sub = cur_sub if cur_sub else infer_subtype(qtype, "")
        new_lang = cur_lang if cur_lang else infer_language(qtype, new_sub, "")
        if new_sub != (row["subtype"] or "") or new_lang != (row["language"] or ""):
            conn.execute(
                "UPDATE simulation_items SET subtype = ?, language = ? WHERE id = ?",
                (new_sub, new_lang, row["id"]),
            )


def _migrate(conn: sqlite3.Connection) -> None:
    columns = _columns(conn, "questions")
    for name, ddl in QUESTION_EXTRA_COLUMNS:
        if name not in columns:
            conn.execute(f"ALTER TABLE questions ADD COLUMN {name} {ddl}")
    if "revision" not in columns:
        conn.execute("ALTER TABLE questions ADD COLUMN revision TEXT")

    old_taxonomy = _table_exists(conn, "subjects")
    if old_taxonomy:
        _rebuild_subjects_for_school(conn)
        _rebuild_subjects_for_classes(conn)

    sim_columns = _columns(conn, "simulations")
    if "submission_id" not in sim_columns:
        conn.execute("ALTER TABLE simulations ADD COLUMN submission_id TEXT")
    if "user_id" not in sim_columns:
        # 带 REFERENCES 的新列默认值必须是 NULL，随后回填给管理员
        conn.execute("ALTER TABLE simulations ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE")
    conn.execute("UPDATE simulations SET user_id = ? WHERE user_id IS NULL", (admin_user_id(conn),))

    if old_taxonomy:
        _migrate_taxonomy(conn)

    conn.execute(
        "UPDATE questions SET revision=lower(hex(randomblob(16)))"
        " WHERE revision IS NULL OR revision=''"
    )
    conn.execute("DROP INDEX IF EXISTS idx_sim_submission")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_sim_submission ON simulations(user_id, submission_id)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_simulations_user ON simulations(user_id)")
    sim_item_columns = _columns(conn, "simulation_items")
    for name, ddl in SIMULATION_ITEM_EXTRA_COLUMNS:
        if name not in sim_item_columns:
            conn.execute(f"ALTER TABLE simulation_items ADD COLUMN {name} {ddl}")
    _backfill_subtype_language(conn)
    # 依赖新列的索引必须等 ALTER/重建之后再建，否则旧库启动即报 no such column
    conn.execute("CREATE INDEX IF NOT EXISTS idx_question_type ON questions(type)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_scope ON questions(branch_id, year_id, phase_id)"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_question_scope_stem"
        " ON questions(stem_hash, branch_id, year_id, phase_id)"
    )
    progress_columns = _columns(conn, "question_progress")
    for name, ddl in PROGRESS_EXTRA_COLUMNS:
        if name not in progress_columns:
            conn.execute(f"ALTER TABLE question_progress ADD COLUMN {name} {ddl}")
    _rebuild_progress_for_user(conn)
    _rebuild_practice_daily_for_user(conn)
    # 依赖 user_id 的索引必须等重建/ALTER 之后再建，旧库启动时列还不存在
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_progress_wrong"
        " ON question_progress(user_id, wrong, mastered)"
    )


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        # 延迟导入：auth 依赖本模块的 get_db
        from .auth import sync_users

        # 进度迁移要把存量数据归给管理员，所以账号文件里的账号必须先落库
        sync_users(conn)
        _migrate(conn)
        seed_defaults(conn)
        conn.commit()
    finally:
        conn.close()


# 开箱即用的默认分类（可在题库管理页或 API 里增删）
DEFAULT_SUBJECTS = ["计算机网络", "高等数学", "大学英语", "线性代数", "数据库原理"]
DEFAULT_TERMS = ["2026-2027-1", "2026-2027-2"]
DEFAULT_PHASES = ["期中", "期末"]


def seed_defaults(conn: sqlite3.Connection) -> None:
    """空库首次启动：默认只建默认学校；示例分类需显式开启。"""
    if conn.execute("SELECT COUNT(*) FROM years").fetchone()[0]:
        return
    school_id = ensure_default_school(conn)
    if not SEED_DEFAULT_TAXONOMY:
        return
    for year_order, year_name in enumerate(DEFAULT_TERMS):
        year_id = conn.execute(
            "INSERT INTO years(school_id, name, sort_order) VALUES (?, ?, ?)",
            (school_id, year_name, year_order),
        ).lastrowid
        for course_order, course_name in enumerate(DEFAULT_SUBJECTS):
            course_id = conn.execute(
                "INSERT INTO courses(year_id, name, sort_order) VALUES (?, ?, ?)",
                (year_id, course_name, course_order),
            ).lastrowid
            branch_id = conn.execute(
                "INSERT INTO branches(course_id, class_id, sort_order) VALUES (?, NULL, 0)",
                (course_id,),
            ).lastrowid
            for phase_order, phase_name in enumerate(DEFAULT_PHASES):
                conn.execute(
                    "INSERT INTO phases(branch_id, name, sort_order) VALUES (?, ?, ?)",
                    (branch_id, phase_name, phase_order),
                )


def get_db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
