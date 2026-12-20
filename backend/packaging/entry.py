"""独立可执行文件入口。

启动前把数据目录定在可执行文件旁边，并在首次运行时生成账号文件；
源码开发仍用 `uvicorn app.main:app`，不经过这里。
"""

import json
import os
import secrets
import sys
from pathlib import Path

USAGE = """用法：ExamReview [--port 8000]

  --port, -port, -p <端口>   监听端口，默认 8000；也可用 PORT 环境变量
  -h, --help                 显示这段说明

其他环境变量：HOST（默认 127.0.0.1）、DATABASE_PATH（数据库位置）、ADMIN_NAME。
"""


def parse_port(argv: list[str]) -> int:
    raw = os.getenv("PORT", "8000")
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in ("-h", "--help"):
            print(USAGE)
            raise SystemExit(0)
        if arg in ("--port", "-port", "-p"):
            if index + 1 >= len(argv):
                raise SystemExit(f"{arg} 后面缺少端口\n{USAGE}")
            raw = argv[index + 1]
            index += 2
            continue
        if arg.startswith("--port="):
            raw = arg.split("=", 1)[1]
            index += 1
            continue
        raise SystemExit(f"未知参数 {arg}\n{USAGE}")
    try:
        port = int(raw)
    except ValueError:
        raise SystemExit(f"端口必须是整数，收到 {raw!r}")
    if not 1 <= port <= 65535:
        raise SystemExit(f"端口需在 1–65535 之间，收到 {port}")
    return port


def data_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data"
    return Path(__file__).resolve().parent.parent / "data"


def ensure_accounts(users_file: Path) -> str | None:
    """首次运行生成管理员账号，返回明文密码用于打印一次。"""
    if users_file.exists():
        return None
    admin = os.getenv("ADMIN_NAME", "admin").strip() or "admin"
    password = secrets.token_urlsafe(18)
    users_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(users_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {"users": [{"name": admin, "password": password}]},
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    return f"账号 {admin} · 密码 {password}"


def main() -> None:
    port = parse_port(sys.argv[1:])
    host = os.getenv("HOST", "127.0.0.1")

    override = os.getenv("DATABASE_PATH")
    database = Path(override) if override else data_dir() / "exam.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    os.environ["DATABASE_PATH"] = str(database)

    print(f"数据目录：{database.parent}")
    created = ensure_accounts(database.parent / "users.json")
    if created:
        print(f"首次启动已生成账号文件 {database.parent / 'users.json'}")
        print(f"  管理员{created}")
        print("  密码只显示这一次，之后改密码直接编辑 users.json。")
    else:
        print(f"账号文件：{database.parent / 'users.json'}")

    from app.main import app  # 环境变量定好后再导入，配置才会读到 DATABASE_PATH
    import uvicorn

    print(f"打开 http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
