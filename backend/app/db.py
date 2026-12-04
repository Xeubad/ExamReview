"""SQLite 连接与建表。

检索用 LIKE 而不是 FTS5——实测（2026-11-03）：SQLite trigram 分词器对 2 字中文
（如「细胞」）匹配不到，必须 ≥3 字；而 LIKE '%关键词%' 扫 2 万行 <1ms。
中文题库场景下 LIKE 更准、更简单、够快，故不引入 FTS5。

题型（2026-11-17 融合 QuizMaster）：
- qa        问答，只有题目 + 答案（存量 200 题）
- single    单选，options 至少 2 个，answer_ids 恰好 1 个
- multiple  多选，answer_ids ≥1
- judgment  判断，默认选项 A=对 / B=错，answer_ids 恰好 1 个

options / answer_ids 存 JSON 文本，校验集中在 services/questions.py。
"""

import sqlite3

from .config import DATABASE_PATH

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schools (
  id   INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS subjects (
  id        INTEGER PRIMARY KEY,
  name      TEXT NOT NULL,
  school_id INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
  UNIQUE(school_id, name)
);

CREATE TABLE IF NOT EXISTS terms (
  id         INTEGER PRIMARY KEY,
  subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
  name       TEXT NOT NULL,
  UNIQUE(subject_id, name)
);

CREATE TABLE IF NOT EXISTS phases (
  id      INTEGER PRIMARY KEY,
  term_id INTEGER NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
  name    TEXT NOT NULL,
  UNIQUE(term_id, name)
);

CREATE TABLE IF NOT EXISTS questions (
  id         INTEGER PRIMARY KEY,
  subject_id INTEGER NOT NULL,
  term_id    INTEGER NOT NULL,
  phase_id   INTEGER NOT NULL,
  stem       TEXT NOT NULL,
  answer     TEXT NOT NULL,
  type       TEXT NOT NULL DEFAULT 'qa',
  options    TEXT,
  answer_ids TEXT,
  stem_hash  TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_scope ON questions(subject_id, term_id, phase_id);

CREATE TABLE IF NOT EXISTS question_progress (
  question_id      INTEGER PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
  attempts         INTEGER NOT NULL DEFAULT 0,
  correct          INTEGER NOT NULL DEFAULT 0,
  wrong            INTEGER NOT NULL DEFAULT 0,
  last_correct     INTEGER,
  mastered         INTEGER NOT NULL DEFAULT 0,
  last_answered_at TEXT,
  known            INTEGER,
  flagged          INTEGER NOT NULL DEFAULT 0,
  last_reviewed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_progress_wrong ON question_progress(wrong, mastered);

CREATE TABLE IF NOT EXISTS simulations (
  id               INTEGER PRIMARY KEY,
  subject_id       INTEGER NOT NULL,
  term_id          INTEGER NOT NULL,
  phase_id         INTEGER NOT NULL,
  total            INTEGER NOT NULL,
  correct_count    INTEGER NOT NULL,
  score            INTEGER NOT NULL,
  duration_seconds INTEGER NOT NULL,
  created_at       TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS practice_daily (
  day TEXT PRIMARY KEY,
  attempts INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS simulation_items (
  id              INTEGER PRIMARY KEY,
  simulation_id   INTEGER NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
  question_id     INTEGER REFERENCES questions(id) ON DELETE SET NULL,
  stem            TEXT NOT NULL,
  type            TEXT NOT NULL DEFAULT 'qa',
  options         TEXT,
  answer_ids      TEXT,
  answer_ids_given TEXT,
  is_correct      INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sim_items ON simulation_items(simulation_id);
"""

# 旧库升级：CREATE TABLE IF NOT EXISTS 不会补列，逐列 ALTER，幂等。
QUESTION_EXTRA_COLUMNS = (
    ("type", "TEXT NOT NULL DEFAULT 'qa'"),
    ("options", "TEXT"),
    ("answer_ids", "TEXT"),
)

# 学校维度：旧库 subjects.name 全局唯一，且无 school_id。
_SUBJECTS_REBUILD = """
CREATE TABLE subjects_new (
  id        INTEGER PRIMARY KEY,
  name      TEXT NOT NULL,
  school_id INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
  UNIQUE(school_id, name)
)
"""

DEFAULT_SCHOOL_NAME = "默认学校"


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
    return "school_id" in {row[1] for row in conn.execute("PRAGMA table_info(subjects)")}


def _rebuild_subjects_for_school(conn: sqlite3.Connection) -> None:
    """把旧 subjects 表重建为 (school_id, name) 唯一，并把存量科目归入默认学校。

    必须在关闭外键后 DROP，否则 terms 的 ON DELETE CASCADE 会清空学期与阶段。
    """
    if _has_school_dimension(conn):
        return
    school_id = ensure_default_school(conn)
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        conn.execute(_SUBJECTS_REBUILD)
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


# 范围级去重：同一题干允许出现在不同科目/学期/阶段，只有同范围才唯一。
_QUESTIONS_REBUILD = """
CREATE TABLE questions_new (
  id         INTEGER PRIMARY KEY,
  subject_id INTEGER NOT NULL,
  term_id    INTEGER NOT NULL,
  phase_id   INTEGER NOT NULL,
  stem       TEXT NOT NULL,
  answer     TEXT NOT NULL,
  type       TEXT NOT NULL DEFAULT 'qa',
  options    TEXT,
  answer_ids TEXT,
  stem_hash  TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  revision   TEXT
)
"""


def _has_global_stem_unique(conn: sqlite3.Connection) -> bool:
    for row in conn.execute("PRAGMA index_list(questions)"):
        if not row[2]:
            continue
        name = str(row[1]).replace('"', '""')
        columns = [info[2] for info in conn.execute(f'PRAGMA index_info("{name}")')]
        if columns == ["stem_hash"]:
            return True
    return False


def _rebuild_questions_for_scoped_unique(conn: sqlite3.Connection) -> None:
    """SQLite 不能删列级 UNIQUE，只能按 12 步流程重建 questions 表。"""
    if not _has_global_stem_unique(conn):
        return
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        conn.execute(_QUESTIONS_REBUILD)
        conn.execute(
            "INSERT INTO questions_new (id, subject_id, term_id, phase_id, stem, answer,"
            " type, options, answer_ids, stem_hash, created_at, revision)"
            " SELECT id, subject_id, term_id, phase_id, stem, answer,"
            " type, options, answer_ids, stem_hash, created_at, revision FROM questions"
        )
        conn.execute("DROP TABLE questions")
        conn.execute("ALTER TABLE questions_new RENAME TO questions")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_scope ON questions(subject_id, term_id, phase_id)")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_question_scope_stem"
            " ON questions(stem_hash, subject_id, term_id, phase_id)"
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


def connect() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


PROGRESS_EXTRA_COLUMNS = (
    ("known", "INTEGER"),
    ("flagged", "INTEGER NOT NULL DEFAULT 0"),
    ("last_reviewed_at", "TEXT"),
)


def _migrate(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(questions)")}
    for name, ddl in QUESTION_EXTRA_COLUMNS:
        if name not in columns:
            conn.execute(f"ALTER TABLE questions ADD COLUMN {name} {ddl}")
    if "revision" not in columns:
        conn.execute("ALTER TABLE questions ADD COLUMN revision TEXT")
    _rebuild_questions_for_scoped_unique(conn)
    _rebuild_subjects_for_school(conn)
    conn.execute("UPDATE questions SET revision=lower(hex(randomblob(16))) WHERE revision IS NULL OR revision=''")
    sim_columns = {row[1] for row in conn.execute("PRAGMA table_info(simulations)")}
    if "submission_id" not in sim_columns:
        conn.execute("ALTER TABLE simulations ADD COLUMN submission_id TEXT")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sim_submission ON simulations(submission_id)")
    # 依赖新列的索引必须等 ALTER 之后再建，否则旧库启动即报 no such column: type
    conn.execute("CREATE INDEX IF NOT EXISTS idx_question_type ON questions(type)")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_question_scope_stem"
        " ON questions(stem_hash, subject_id, term_id, phase_id)"
    )
    progress_columns = {row[1] for row in conn.execute("PRAGMA table_info(question_progress)")}
    for name, ddl in PROGRESS_EXTRA_COLUMNS:
        if name not in progress_columns:
            conn.execute(f"ALTER TABLE question_progress ADD COLUMN {name} {ddl}")


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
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
    """首次启动插入默认学校/科目/学期/阶段；已有数据则跳过。"""
    if conn.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]:
        return
    school_id = ensure_default_school(conn)
    for subj in DEFAULT_SUBJECTS:
        sid = conn.execute(
            "INSERT INTO subjects(school_id, name) VALUES (?, ?)", (school_id, subj)
        ).lastrowid
        for term in DEFAULT_TERMS:
            tid = conn.execute(
                "INSERT INTO terms(subject_id, name) VALUES (?, ?)", (sid, term)
            ).lastrowid
            for phase in DEFAULT_PHASES:
                conn.execute(
                    "INSERT INTO phases(term_id, name) VALUES (?, ?)", (tid, phase)
                )


def get_db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
