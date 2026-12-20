"""将带分类的 JSON 题包批量导入指定学校。"""

import argparse
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.db import connect, init_db
from app.services.importer import import_rows_school, parse_json


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--school-id", type=int, required=True, help="目标学校 ID")
    parser.add_argument("files", nargs="+", type=Path, help="一个或多个 JSON 题包")
    args = parser.parse_args()
    rows = []
    for path in args.files:
        try:
            rows.extend(parse_json(path.read_bytes()))
        except (OSError, ValueError) as exc:
            parser.error(f"{path} 导入失败，{exc}")
    init_db()
    with closing(connect()) as conn:
        try:
            imported, skipped, details, created = import_rows_school(conn, rows, args.school_id)
        except ValueError as exc:
            parser.error(str(exc))
    print(f"导入 {imported} 题，跳过 {skipped} 题，新建 {created} 个分类节点")
    for item in details[:5]:
        print(f"第 {item['index']} 题 {item['reason']}，{item['stem']}")


if __name__ == "__main__":
    main()
