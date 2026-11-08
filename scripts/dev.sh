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

template = Path(sys.argv[1]).read_text(encoding="utf-8")
content = template.replace("APP_TOKEN=\n", "APP_TOKEN=" + secrets.token_hex(32) + "\n", 1)
fd = os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as output:
    output.write(content)
PY
  printf '已生成本地配置 .env，登录 token 保存在该文件中。\n'
fi

# dotenv 不执行 shell 表达式；启动前确认存在有效 token，且与 uvicorn 相同地尊重环境变量优先级。
if ! "$PYTHON" - "$ENV_FILE" <<'PY'
import os
import sys
from dotenv import dotenv_values
config = dotenv_values(sys.argv[1])
if not (os.environ.get("APP_TOKEN", config.get("APP_TOKEN")) or "").strip():
    print("请在项目根目录 .env 中填写 APP_TOKEN，或通过环境变量提供。", file=sys.stderr)
    sys.exit(1)
PY
then
  exit 1
fi

"$PYTHON" - <<'PY'
import socket
import sys
for host, port in (("127.0.0.1", 8000), ("0.0.0.0", 5173)):
    with socket.socket() as sock:
        try:
            sock.bind((host, port))
        except OSError:
            print(f"端口 {port} 不可用，请先停止占用该端口的程序。", file=sys.stderr)
            sys.exit(1)
PY

cd "$PROJECT_DIR"
"$PYTHON" -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --env-file "$ENV_FILE" &
BACKEND_PID=$!
(cd "$PROJECT_DIR/frontend" && exec node "$VITE" --host 0.0.0.0 --port 5173 --strictPort) &
FRONTEND_PID=$!

printf '\n本机：http://127.0.0.1:5173\n局域网访问地址请查看下方 Vite 输出的 Network 地址。\n登录 token：项目根目录 .env 中的 APP_TOKEN（或当前环境变量）\n按 Ctrl+C 停止服务。\n\n'

while kill -0 "$BACKEND_PID" 2>/dev/null && kill -0 "$FRONTEND_PID" 2>/dev/null; do
  sleep 1
done
printf '\n服务已退出，正在停止其余服务。\n' >&2
exit 1
