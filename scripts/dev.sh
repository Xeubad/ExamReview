#!/usr/bin/env bash
# 本地前后端启动器：Ctrl+C 同时停止两个服务。
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$PROJECT_DIR/backend/.venv/bin/python"
VITE="$PROJECT_DIR/frontend/node_modules/.bin/vite"
ENV_FILE="$PROJECT_DIR/.env"
BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  trap - EXIT INT TERM
  for pid in "$FRONTEND_PID" "$BACKEND_PID"; do
    if [[ -n "$pid" ]]; then
      kill "$pid" 2>/dev/null || true
    fi
  done
  for pid in "$FRONTEND_PID" "$BACKEND_PID"; do
    if [[ -n "$pid" ]]; then
      wait "$pid" 2>/dev/null || true
    fi
  done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ ! -x "$PYTHON" ]]; then
  printf '缺少 Python 虚拟环境。请先执行：\n  python3 -m venv backend/.venv\n  backend/.venv/bin/python -m pip install -r backend/requirements-dev.txt\n' >&2
  exit 1
fi
if ! "$PYTHON" -c 'import fastapi, uvicorn, multipart, openpyxl, dotenv' 2>/dev/null; then
  printf '缺少后端依赖。请执行：\n  backend/.venv/bin/python -m pip install -r backend/requirements-dev.txt\n' >&2
  exit 1
fi
if ! command -v node >/dev/null 2>&1 || [[ ! -f "$VITE" ]]; then
  printf '缺少 Node.js 或前端依赖。安装 Node.js 后执行：\n  cd frontend && npm ci\n' >&2
  exit 1
fi

if [[ ! -f "$ENV_FILE" ]]; then
  "$PYTHON" - "$PROJECT_DIR/.env.example" "$ENV_FILE" <<'PY'
import os
import secrets
import sys
from pathlib import Path

content = Path(sys.argv[1]).read_text(encoding="utf-8")
fd = os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as output:
    output.write(content)
PY
  printf '已生成本地配置 .env。\n'
fi

# 账号文件是程序唯一的账号来源，缺了起不来：首次启动放一份模板，之后请自己编辑
# DATABASE_PATH 可能是相对路径，先切到项目根再算账号文件位置
cd "$PROJECT_DIR"
USERS_FILE_PATH="$("$PYTHON" - "$PROJECT_DIR" "$ENV_FILE" <<'PY'
import os
import sys
from pathlib import Path

project_dir, env_file = sys.argv[1], sys.argv[2]
sys.path.insert(0, project_dir)
from dotenv import load_dotenv

load_dotenv(env_file)
from backend.app.config import ADMIN_NAME, USERS_FILE

if not USERS_FILE.exists():
    USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    password = secrets.token_urlsafe(18)
    fd = os.open(USERS_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        output.write(
            '{\n  "users": [\n'
            f'    {{ "name": "{ADMIN_NAME}", "password": "{password}" }}\n'
            '  ]\n}\n'
        )
    print(
        f"已生成账号文件 {USERS_FILE}（账号 {ADMIN_NAME}，初始密码 {password}）。"
        "密码只显示这一次，请立即保存。",
        file=sys.stderr,
    )
print(USERS_FILE)
PY
)"

"$PYTHON" - <<'PY'
import socket
import sys
for host, port in (("127.0.0.1", 8000), ("0.0.0.0", 5173)):
    with socket.socket() as sock:
        # 必须带 SO_REUSEADDR：否则上次退出留下的 TIME_WAIT / FIN_WAIT 连接会让预检误报端口被占
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            print(f"端口 {port} 不可用，请先停止占用该端口的程序。", file=sys.stderr)
            sys.exit(1)
PY

"$PYTHON" -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --env-file "$ENV_FILE" &
BACKEND_PID=$!
(cd "$PROJECT_DIR/frontend" && exec node "$VITE" --host 0.0.0.0 --port 5173 --strictPort) &
FRONTEND_PID=$!

printf '\n本机：http://127.0.0.1:5173\n局域网访问地址请查看下方 Vite 输出的 Network 地址。\n账号密码在 %s（明文，程序只读，改完保存即生效）\n按 Ctrl+C 停止服务。\n\n' "$USERS_FILE_PATH"

while kill -0 "$BACKEND_PID" 2>/dev/null && kill -0 "$FRONTEND_PID" 2>/dev/null; do
  sleep 1
done
printf '\n服务已退出，正在停止其余服务。\n' >&2
exit 1
