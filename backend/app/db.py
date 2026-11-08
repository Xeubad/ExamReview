"""SQLite 连接与建表。

检索用 LIKE 而不是 FTS5——实测（2026-11-03）：SQLite trigram 分词器对 2 字中文
（如「细胞」）匹配不到，必须 ≥3 字；而 LIKE '%关键词%' 扫 2 万行 <1ms。
中文题库场景下 LIKE 更准、更简单、够快，故不引入 FTS5。
"""

import sqlite3

from .config import DATABASE_PATH

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS subjects (
  id   INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL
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
  stem_hash  TEXT UNIQUE,
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_scope ON questions(subject_id, term_id, phase_id);
"""


def connect() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        seed_defaults(conn)
        conn.commit()
    finally:
        conn.close()


# 开箱即用的默认分类（可在 scripts/seed.py 或 API 里增删）
DEFAULT_SUBJECTS = ["计算机网络", "高等数学", "大学英语", "线性代数", "数据库原理"]
DEFAULT_TERMS = ["2026-2027-1", "2026-2027-2"]
DEFAULT_PHASES = ["期中", "期末"]


def seed_defaults(conn: sqlite3.Connection) -> None:
    """首次启动插入默认科目/学期/阶段；已有数据则跳过。"""
    if conn.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]:
        return
    for subj in DEFAULT_SUBJECTS:
        sid = conn.execute("INSERT INTO subjects(name) VALUES (?)", (subj,)).lastrowid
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
