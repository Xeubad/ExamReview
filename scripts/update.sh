#!/usr/bin/env bash
# VPS 更新脚本：备份数据库 → 拉取代码 → 拉取/构建镜像 → 重启 → 健康检查，失败自动回滚上一镜像。
# 用法：scripts/update.sh [--build] [--no-git] [--help]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_DIR="$ROOT/docker"
ENV_FILE="$COMPOSE_DIR/.env"
USE_BUILD=0
SKIP_GIT=0
WAIT_SECONDS="${UPDATE_WAIT_SECONDS:-120}"

usage() {
  cat <<'EOF'
用法：scripts/update.sh [选项]

  --build    在服务器本地构建镜像（不拉取 GHCR），适合离线或自定义代码
  --no-git   跳过 git pull，只重建/重启容器
  --help     显示帮助

环境变量：
  UPDATE_WAIT_SECONDS  等待容器健康的最多秒数（默认 120）
  COMPOSE_PROJECT_NAME 可选，docker compose 项目名
EOF
}

for arg in "$@"; do
  case "$arg" in
    --build) USE_BUILD=1 ;;
    --no-git) SKIP_GIT=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数：$arg" >&2; usage >&2; exit 2 ;;
  esac
done

die() { echo "错误：$*" >&2; exit 1; }
info() { echo "==> $*"; }

command -v git >/dev/null 2>&1 || die "缺少 git"
command -v docker >/dev/null 2>&1 || die "缺少 docker"
docker compose version >/dev/null 2>&1 || die "需要 Docker Compose v2（docker compose）"

compose() { (cd "$COMPOSE_DIR" && docker compose "$@"); }

env_value() {
  local key="$1" default="$2"
  if [[ -f "$ENV_FILE" ]]; then
    local value
    value="$(awk -F= -v key="$key" '$1 == key { sub(/^[^=]*=/, ""); print; exit }' "$ENV_FILE")"
    if [[ -n "$value" ]]; then printf '%s' "$value"; return; fi
  fi
  printf '%s' "$default"
}

# 首次部署：生成 docker/.env，数据目录与账号文件仍需按 README 准备
if [[ ! -f "$ENV_FILE" ]]; then
  cp "$COMPOSE_DIR/.env.example" "$ENV_FILE"
  info "已生成 docker/.env（可按需修改端口、镜像和备份保留策略）"
fi
mkdir -p "$COMPOSE_DIR/data"
if [[ ! -f "$COMPOSE_DIR/data/users.json" ]]; then
  echo "提示：未找到 docker/data/users.json；首次部署请先按 README 创建账号文件。" >&2
fi

if [[ "$SKIP_GIT" -eq 0 ]]; then
  command -v git >/dev/null 2>&1 || die "缺少 git"
  [[ -d "$ROOT/.git" ]] || die "$ROOT 不是 git 仓库；可改用 --no-git"
  if [[ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]]; then
    die "工作区有未提交的已跟踪改动，请先处理（git status）再更新"
  fi
fi

# 更新前在容器内用 SQLite 在线备份 API 生成一致快照，并清理旧快照
backup_database() {
  if ! compose ps --status running -q exam | grep -q .; then
    info "未发现运行中的容器，跳过更新前备份"
    return 0
  fi
  info "更新前备份数据库"
  compose exec -T exam python - "$(env_value BACKUP_KEEP_COUNT 10)" "$(env_value BACKUP_MAX_AGE_DAYS 30)" <<'PY'
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

keep_count = max(1, int(sys.argv[1]))
max_age_days = max(1, int(sys.argv[2]))
database = Path(os.environ.get("DATABASE_PATH", "/app/data/exam.db"))
if not database.exists():
    print("数据库尚未创建，跳过备份")
    raise SystemExit(0)
folder = database.parent / "backups"
folder.mkdir(parents=True, exist_ok=True)
stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
target = folder / f"pre-update-{stamp}.db"
suffix = 1
while target.exists():
    target = folder / f"pre-update-{stamp}-{suffix}.db"
    suffix += 1
source = sqlite3.connect(database)
try:
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
    finally:
        destination.close()
finally:
    source.close()
print(f"已备份到 {target}")
cutoff = time.time() - max_age_days * 86400
files = sorted(
    (p for p in folder.iterdir() if p.is_file() and p.name.startswith("pre-update-") and p.suffix == ".db"),
    key=lambda p: (p.stat().st_mtime, p.name),
    reverse=True,
)
for index, path in enumerate(files):
    if index == 0:
        continue
    if index >= keep_count or path.stat().st_mtime < cutoff:
        path.unlink(missing_ok=True)
        print(f"已清理旧备份 {path.name}")
PY
}

# 先记住当前运行容器的镜像，供 git pull 改写 compose 配置后回滚使用
old_container="$(compose ps -q exam 2>/dev/null || true)"
previous_id=""
if [[ -n "$old_container" ]]; then
  previous_id="$(docker inspect --format '{{.Image}}' "$old_container" 2>/dev/null || true)"
fi
image=""
rollback_tag=""
had_previous=0

rollback() {
  echo "更新失败。" >&2
  if [[ "$had_previous" -eq 1 ]]; then
    echo "==> 尝试回滚到上一镜像" >&2
    if docker tag "$rollback_tag" "$image" && compose up -d --remove-orphans --force-recreate; then
      echo "已回滚到上一版本，请检查日志后重试。" >&2
    else
      echo "回滚失败，请手动执行：docker tag $rollback_tag $image && docker compose up -d" >&2
    fi
  fi
  exit 1
}

if [[ "$SKIP_GIT" -eq 0 ]]; then
  backup_database
  info "拉取代码"
  git -C "$ROOT" fetch --prune origin
  git -C "$ROOT" pull --ff-only || die "git pull --ff-only 失败（可能有本地提交或冲突），更新已中止"
else
  backup_database
fi

image="$(compose config --images 2>/dev/null | head -n 1 | tr -d '\r')"
[[ -n "$image" ]] || die "无法从 compose 配置读取镜像名"
previous_config_id="$(docker image inspect --format '{{.Id}}' "$image" 2>/dev/null || true)"
if [[ -z "$previous_id" ]]; then
  previous_id="$previous_config_id"
fi
rollback_tag="${image%:*}:rollback"
if [[ -n "$previous_id" ]]; then
  had_previous=1
  docker tag "$previous_id" "$rollback_tag"
fi

if [[ "$USE_BUILD" -eq 1 ]]; then
  info "本地构建镜像 $image"
  docker build --pull -t "$image" -f "$ROOT/docker/Dockerfile" \
    --build-arg "PIP_INDEX_URL=$(env_value PIP_INDEX_URL https://pypi.org/simple)" \
    "$ROOT" || rollback
else
  info "拉取镜像 $image"
  if ! compose pull; then
    [[ "$had_previous" -eq 1 ]] && docker tag "$rollback_tag" "$image" || true
    die "镜像拉取失败（若是私有包，请先 docker login ghcr.io，或改用 --build）"
  fi
fi

info "启动新版本"
compose up -d --remove-orphans || rollback

info "等待健康检查"
container_id="$(compose ps -q exam)"
healthy=0
for ((i = 0; i < WAIT_SECONDS; i += 2)); do
  if [[ -z "$container_id" ]]; then
    break
  fi
  status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container_id" 2>/dev/null || echo missing)"
  case "$status" in
    healthy) healthy=1; break ;;
    unhealthy|exited|dead|missing) break ;;
  esac
  sleep 2
done

if [[ "$healthy" -ne 1 ]]; then
  echo "容器未通过健康检查（当前状态：${status:-unknown}）。最近日志：" >&2
  compose logs --tail 80 exam >&2 || true
  rollback
fi

if [[ "$had_previous" -eq 1 ]]; then
  docker image rm "$rollback_tag" >/dev/null 2>&1 || true
fi
info "更新完成，当前镜像：$(docker inspect --format '{{.Config.Image}}' "$container_id" 2>/dev/null || echo "$image")"
