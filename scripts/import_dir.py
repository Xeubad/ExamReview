#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描 题库源/ 目录，导入所有 题库.json。

目录结构：题库源/<学期>/<科目>/<阶段>/题库.json
目录路径自动映射为 科目 / 学期 / 阶段，缺的分类自动创建。

用法（项目根目录）：
    python scripts/import_dir.py
    python scripts/import_dir.py --root 题库源
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.db import connect, init_db  # noqa: E402
from app.services.importer import import_rows, parse_json  # noqa: E402


def ensure_subject(conn, name: str) -> int:
    row = conn.execute("SELECT id FROM subjects WHERE name = ?", (name,)).fetchone()
    return row["id"] if row else conn.execute(
        "INSERT INTO subjects(name) VALUES (?)", (name,)
    ).lastrowid


def ensure_term(conn, subject_id: int, name: str) -> int:
    row = conn.execute(
        "SELECT id FROM terms WHERE subject_id = ? AND name = ?", (subject_id, name)
    ).fetchone()
    return row["id"] if row else conn.execute(
        "INSERT INTO terms(subject_id, name) VALUES (?, ?)", (subject_id, name)
    ).lastrowid


def ensure_phase(conn, term_id: int, name: str) -> int:
    row = conn.execute(
        "SELECT id FROM phases WHERE term_id = ? AND name = ?", (term_id, name)
    ).fetchone()
    return row["id"] if row else conn.execute(
        "INSERT INTO phases(term_id, name) VALUES (?, ?)", (term_id, name)
    ).lastrowid


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT / "题库源"))
    args = ap.parse_args()

    source = Path(args.root)
    if not source.exists():
        print(f"目录不存在：{source}")
        sys.exit(1)

    init_db()
    conn = connect()
    total_imported = total_skipped = 0

    for jf in sorted(source.rglob("题库.json")):
        rel = jf.relative_to(source).parts
        if len(rel) < 4:
            print(f"[跳过] 路径层级不足（需 <学期>/<科目>/<阶段>/题库.json）：{jf}")
            continue
        term_name, subject_name, phase_name = rel[0], rel[1], rel[2]

        sid = ensure_subject(conn, subject_name)
        tid = ensure_term(conn, sid, term_name)
        pid = ensure_phase(conn, tid, phase_name)

        try:
            rows = parse_json(jf.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[失败] {jf}: {e}")
            continue

        imported, skipped, skipped_items = import_rows(conn, rows, sid, tid, pid)
        total_imported += imported
        total_skipped += skipped
        print(f"[OK] {jf.relative_to(source)} → 导入 {imported}，跳过 {skipped}")
        for item in skipped_items[:5]:
            print(f"    - 第 {item['index']} 题：{item['reason']}：{item['stem']}")

    conn.close()
    print(f"\n合计：导入 {total_imported} 条，跳过重复 {total_skipped} 条")


if __name__ == "__main__":
    main()
