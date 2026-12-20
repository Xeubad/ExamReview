#!/usr/bin/env bash
# ExamReview 一键安装脚本（Linux / VPS）
#
# 首次运行会在 INSTALL_DIR（默认 /opt/examreview）中：
#   1. 检测并安装 Docker Engine 与 Docker Compose v2；
#   2. 刷新 compose.yaml，下载宿主机更新脚本，创建 .env（已有则保留）；
#   3. 生成管理员账号与随机密码（已有 data/users.json 则保留）；
#   4. 拉取 GHCR 主应用镜像并启动 exam，移除旧版 updater 容器；
#   5. 如果目标端口被占用，自动改用下一个空闲端口并写回 .env；
#   6. 安装并启用宿主机 systemd 服务 examreview-updater；
#   7. 等待健康检查通过并打印访问地址与初始账号。
#
# 用法：
#   sudo bash scripts/install.sh
#   sudo INSTALL_DIR=/opt/examreview EXAM_PORT=8080 bash scripts/install.sh
#
# 可选环境变量：
#   INSTALL_DIR          部署目录，默认 /opt/examreview
#   EXAM_PORT            优先使用的宿主机端口；被占用时自动顺延
#   EXAM_IMAGE_TAG       首次写入 .env 的镜像标签，默认使用 .env.example 的值
#   EXAMREVIEW_RAW_BASE  未在源码仓库内运行时下载配置的地址前缀
#   DOCKER_INSTALL_URL   安装 Docker 时使用的脚本地址（默认 https://get.docker.com）
#
set -Eeuo pipefail

DEFAULT_INSTALL_DIR="/opt/examreview"
DEFAULT_PORT="8080"
RAW_BASE="${EXAMREVIEW_RAW_BASE:-https://raw.githubusercontent.com/Xeubad/ExamReview/main}"
INSTALL_DIR="${INSTALL_DIR:-$DEFAULT_INSTALL_DIR}"
IMAGE_TAG_OVERRIDE="${EXAM_IMAGE_TAG:-}"
PORT_OVERRIDE="${EXAM_PORT:-}"
SOURCE_ROOT=""
ACTIVE_PORT=""
NEW_PASSWORD=""
PYTHON_BIN=""
UPDATER_DIR=""
UPDATER_SCRIPT=""
UNIT_DIR="${EXAMREVIEW_SYSTEMD_DIR:-/etc/systemd/system}"
UNIT_NAME="examreview-updater.service"

log() { printf '\n[ExamReview] %s\n' "$*"; }
warn() { printf '[ExamReview] 提示：%s\n' "$*" >&2; }
die() { printf '[ExamReview] 错误：%s\n' "$*" >&2; exit 1; }

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    die "该脚本需要 root 权限。请使用：sudo bash $0"
  fi
}

validate_paths() {
  case "$INSTALL_DIR" in
    /*) ;;
    *) die "INSTALL_DIR 必须是绝对路径：$INSTALL_DIR" ;;
  esac
  case "$INSTALL_DIR" in
    *" "*) die "INSTALL_DIR 不能包含空格：$INSTALL_DIR" ;;
  esac
  INSTALL_DIR="$(printf '%s' "$INSTALL_DIR" | sed 's:/*$::')"
  [ -n "$INSTALL_DIR" ] || die "INSTALL_DIR 不能是根目录"
  DEPLOY_DIR="$INSTALL_DIR/docker"
  ENV_FILE="$DEPLOY_DIR/.env"
  COMPOSE_FILE="$DEPLOY_DIR/compose.yaml"
  DATA_DIR="$DEPLOY_DIR/data"
  UPDATER_DIR="$INSTALL_DIR/updater"
  UPDATER_SCRIPT="$UPDATER_DIR/host_updater.py"
}

determine_source_root() {
  local src="${BASH_SOURCE[0]:-}" dir
  [ -n "$src" ] && [ -f "$src" ] || return 0
  dir="$(cd "$(dirname "$src")" && pwd)"
  if [ -f "$dir/../docker/compose.yaml" ]; then
    SOURCE_ROOT="$(cd "$dir/.." && pwd)"
  fi
}

install_curl() {
  log "未检测到 curl，先安装 curl 与 CA 证书..."
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update -y || die "apt-get update 失败"
    DEBIAN_FRONTEND=noninteractive apt-get install -y curl ca-certificates || die "安装 curl 失败"
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y curl ca-certificates || die "安装 curl 失败"
  elif command -v yum >/dev/null 2>&1; then
    yum install -y curl ca-certificates || die "安装 curl 失败"
  elif command -v apk >/dev/null 2>&1; then
    apk add --no-cache curl ca-certificates || die "安装 curl 失败"
  else
    die "未找到可用的包管理器，无法安装 curl，请先手动安装 curl"
  fi
  command -v curl >/dev/null 2>&1 || die "curl 安装后仍不可用"
}

ensure_curl() {
  command -v curl >/dev/null 2>&1 || install_curl
}

install_compose_plugin() {
  local arch dst
  case "$(uname -m)" in
    x86_64 | amd64) arch="x86_64" ;;
    aarch64 | arm64) arch="aarch64" ;;
    armv7l | armv6l) arch="armv7" ;;
    *) die "不支持的 CPU 架构：$(uname -m)，请手动安装 Docker Compose v2" ;;
  esac
  dst="/usr/local/lib/docker/cli-plugins"
  log "安装 Docker Compose 插件..."
  mkdir -p "$dst"
  curl -fsSL "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-${arch}" \
    -o "$dst/docker-compose" || die "下载 Docker Compose 插件失败"
  chmod 755 "$dst/docker-compose"
}

ensure_docker() {
  local tmp
  if ! command -v docker >/dev/null 2>&1; then
    log "未检测到 Docker，使用官方脚本安装 Docker Engine 与 Compose 插件..."
    tmp="$(mktemp)"
    curl -fsSL "${DOCKER_INSTALL_URL:-https://get.docker.com}" -o "$tmp" || {
      rm -f "$tmp"
      die "下载 Docker 安装脚本失败，请检查网络"
    }
    sh "$tmp" || {
      rm -f "$tmp"
      die "Docker 安装失败，请检查系统版本与网络"
    }
    rm -f "$tmp"
  fi
  command -v docker >/dev/null 2>&1 || die "Docker 安装后仍不可用"

  if ! docker compose version >/dev/null 2>&1; then
    install_compose_plugin
  fi
  docker compose version >/dev/null 2>&1 || die "Docker Compose v2 不可用"

  log "启动 Docker 服务..."
  if command -v systemctl >/dev/null 2>&1; then
    systemctl enable --now docker >/dev/null 2>&1 || systemctl start docker >/dev/null 2>&1 || true
  elif command -v service >/dev/null 2>&1; then
    service docker start >/dev/null 2>&1 || true
  fi
  docker info >/dev/null 2>&1 || die "Docker daemon 未运行，请检查 systemctl status docker"
}

ensure_python() {
  if ! command -v python3 >/dev/null 2>&1 ||
    ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
    log "未检测到 Python 3.8+，先安装 python3..."
    if command -v apt-get >/dev/null 2>&1; then
      apt-get update -y || die "apt-get update 失败"
      DEBIAN_FRONTEND=noninteractive apt-get install -y python3 ca-certificates || die "安装 python3 失败"
    elif command -v dnf >/dev/null 2>&1; then
      dnf install -y python3 ca-certificates || die "安装 python3 失败"
    elif command -v yum >/dev/null 2>&1; then
      yum install -y python3 ca-certificates || die "安装 python3 失败"
    elif command -v apk >/dev/null 2>&1; then
      apk add --no-cache python3 ca-certificates || die "安装 python3 失败"
    else
      die "未找到可用的包管理器，请先安装 Python 3.8+"
    fi
  fi
  command -v python3 >/dev/null 2>&1 || die "python3 安装后仍不可用"
  python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1 ||
    die "宿主机更新服务需要 Python 3.8+"
  PYTHON_BIN="$(command -v python3)"
}

ensure_systemd() {
  command -v systemctl >/dev/null 2>&1 || die "页面一键更新需要 systemd，请先安装或切换到 systemd 系统"
  [ -d /run/systemd/system ] || die "当前环境没有运行 systemd，无法启用页面一键更新"
}

download_config() {
  local url tmp
  tmp="${COMPOSE_FILE}.new.$$"
  if [ -n "$SOURCE_ROOT" ] && [ -f "$SOURCE_ROOT/docker/compose.yaml" ]; then
    cp "$SOURCE_ROOT/docker/compose.yaml" "$tmp"
  else
    url="${RAW_BASE%/}/docker/compose.yaml"
    curl -fsSL "$url" -o "$tmp" || {
      rm -f "$tmp"
      die "下载 compose.yaml 失败：$url"
    }
  fi
  if [ -f "$COMPOSE_FILE" ] && ! cmp -s "$COMPOSE_FILE" "$tmp"; then
    local backup="${COMPOSE_FILE}.bak.$(date +%Y%m%d-%H%M%S)"
    cp "$COMPOSE_FILE" "$backup"
    log "compose.yaml 已更新，旧配置备份为 $backup"
  fi
  install -m 644 "$tmp" "$COMPOSE_FILE"
  rm -f "$tmp"
  if [ ! -f "$ENV_FILE" ]; then
    if [ -n "$SOURCE_ROOT" ] && [ -f "$SOURCE_ROOT/docker/.env.example" ]; then
      cp "$SOURCE_ROOT/docker/.env.example" "$ENV_FILE"
    else
      url="${RAW_BASE%/}/docker/.env.example"
      curl -fsSL "$url" -o "$ENV_FILE" || die "下载 .env 模板失败：$url"
    fi
  fi
  chmod 600 "$ENV_FILE"
  [ -f "$COMPOSE_FILE" ] || die "缺少 $COMPOSE_FILE"
  [ -f "$ENV_FILE" ] || die "缺少 $ENV_FILE"
}

download_updater_script() {
  local url tmp
  mkdir -p "$UPDATER_DIR"
  tmp="${UPDATER_SCRIPT}.new.$$"
  if [ -n "$SOURCE_ROOT" ] && [ -f "$SOURCE_ROOT/scripts/host_updater.py" ]; then
    cp "$SOURCE_ROOT/scripts/host_updater.py" "$tmp"
  else
    url="${RAW_BASE%/}/scripts/host_updater.py"
    curl -fsSL "$url" -o "$tmp" || {
      rm -f "$tmp"
      die "下载宿主机更新脚本失败：$url"
    }
  fi
  "$PYTHON_BIN" -c 'import ast, pathlib, sys; ast.parse(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))' "$tmp" ||
    die "宿主机更新脚本内容无效"
  install -m 755 "$tmp" "$UPDATER_SCRIPT"
  rm -f "$tmp"
  log "已更新宿主机更新脚本：$UPDATER_SCRIPT"
}

install_host_updater() {
  local unit_file="$UNIT_DIR/$UNIT_NAME"
  [ -x "$UPDATER_SCRIPT" ] || die "缺少宿主机更新脚本：$UPDATER_SCRIPT"
  mkdir -p "$UNIT_DIR" "$DATA_DIR/update" "$DATA_DIR/backups"
  chown 1000:1000 "$DATA_DIR/update" "$DATA_DIR/backups"
  chmod 775 "$DATA_DIR/update" "$DATA_DIR/backups"
  cat > "$unit_file" <<EOF
[Unit]
Description=ExamReview host update agent
Documentation=https://github.com/Xeubad/ExamReview
After=docker.service network-online.target
Wants=network-online.target
Requires=docker.service

[Service]
Type=simple
User=root
Environment=EXAM_DEPLOY_DIR=$INSTALL_DIR
Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=$PYTHON_BIN $UPDATER_SCRIPT
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
  chmod 644 "$unit_file"
  systemctl daemon-reload || die "systemctl daemon-reload 失败"
  systemctl enable "$UNIT_NAME" >/dev/null 2>&1 || die "启用 $UNIT_NAME 失败"
  systemctl restart "$UNIT_NAME" || die "启动 $UNIT_NAME 失败，请检查 journalctl -u $UNIT_NAME"
  systemctl is-active --quiet "$UNIT_NAME" || die "$UNIT_NAME 未正常运行，请检查 journalctl -u $UNIT_NAME"
  log "已启用宿主机更新服务：$UNIT_NAME"
}

set_env() {
  local key="$1" value="$2" file="$3" tmp
  tmp="${file}.tmp.$$"
  KEY="$key" VAL="$value" awk '
    BEGIN { k = ENVIRON["KEY"]; v = ENVIRON["VAL"]; done = 0 }
    index($0, k "=") == 1 { print k "=" v; done = 1; next }
    { print }
    END { if (!done) print k "=" v }
  ' "$file" > "$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$file"
}

read_env() {
  local key="$1" file="$2"
  awk -F= -v k="$key" '
    $1 == k { sub(/^[^=]*=/, ""); value = $0 }
    END { printf "%s", value }
  ' "$file"
}

port_in_use() {
  local port="$1" hex
  hex="$(printf '%04X' "$port")"
  if [ -r /proc/net/tcp ]; then
    awk -v h="$hex" '
      NR > 1 && $4 == "0A" {
        n = split($2, a, ":")
        if (toupper(a[n]) == h) found = 1
      }
      END { exit(found ? 0 : 1) }
    ' /proc/net/tcp && return 0
  fi
  if [ -r /proc/net/tcp6 ]; then
    awk -v h="$hex" '
      NR > 1 && $4 == "0A" {
        n = split($2, a, ":")
        if (toupper(a[n]) == h) found = 1
      }
      END { exit(found ? 0 : 1) }
    ' /proc/net/tcp6 && return 0
  fi
  if command -v ss >/dev/null 2>&1; then
    ss -H -ltn 2>/dev/null | awk -v p="$port" '
      {
        n = split($4, a, ":")
        if (a[n] == p) found = 1
      }
      END { exit(found ? 0 : 1) }
    ' && return 0
  fi
  if command -v netstat >/dev/null 2>&1; then
    netstat -ltn 2>/dev/null | awk -v p="$port" '
      NR > 2 {
        n = split($4, a, ":")
        if (a[n] == p) found = 1
      }
      END { exit(found ? 0 : 1) }
    ' && return 0
  fi
  if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
    exec 3<&- 3>&-
    return 0
  fi
  return 1
}

own_published_port() {
  docker ps --filter "name=^/exam-review$" --format '{{.Names}}' 2>/dev/null |
    grep -qx 'exam-review' || return 1
  docker port exam-review 8000/tcp 2>/dev/null | awk -F: 'NR == 1 { print $NF }'
}

next_free_port() {
  local candidate="$1"
  while [ "$candidate" -le 65535 ] && port_in_use "$candidate"; do
    candidate=$((candidate + 1))
  done
  [ "$candidate" -le 65535 ] || return 1
  printf '%s' "$candidate"
}

prepare_data() {
  local tmp
  mkdir -p "$DATA_DIR"
  chmod 700 "$DATA_DIR"
  if [ ! -f "$DATA_DIR/users.json" ]; then
    log "首次安装：生成随机管理员密码..."
    NEW_PASSWORD="$(head -c 48 /dev/urandom | base64 | LC_ALL=C tr -dc 'A-Za-z0-9' | cut -c1-32)"
    if [ "${#NEW_PASSWORD}" -lt 32 ]; then
      die "生成管理员密码失败"
    fi
    tmp="$(mktemp "$DATA_DIR/users.json.XXXXXX")"
    chmod 600 "$tmp"
    cat > "$tmp" <<EOF
{
  "users": [
    {
      "name": "admin",
      "password": "${NEW_PASSWORD}",
      "admin": true
    }
  ]
}
EOF
    mv "$tmp" "$DATA_DIR/users.json"
  else
    log "检测到已有 data/users.json，保留现有账号..."
  fi
  chown -R 1000:1000 "$DATA_DIR"
  chmod 700 "$DATA_DIR"
  chmod 600 "$DATA_DIR/users.json"
}

open_firewall() {
  local port="$1"
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
    if ufw allow "${port}/tcp" >/dev/null 2>&1; then
      log "已在 ufw 中放行 ${port}/tcp"
    fi
  elif command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
    if firewall-cmd --permanent --add-port="${port}/tcp" >/dev/null 2>&1 &&
      firewall-cmd --reload >/dev/null 2>&1; then
      log "已在 firewalld 中放行 ${port}/tcp"
    fi
  fi
}

start_services() {
  local attempts=0 out candidate
  while :; do
    if out="$(cd "$DEPLOY_DIR" && docker compose up -d --remove-orphans 2>&1)"; then
      # 兼容旧版部署：新版 compose 不再定义 updater 服务，清理遗留容器。
      docker rm -f exam-review-updater >/dev/null 2>&1 || true
      return 0
    fi
    printf '%s\n' "$out" >&2
    if printf '%s' "$out" | grep -qiE 'port is already allocated|address already in use|bind for .* failed'; then
      attempts=$((attempts + 1))
      [ "$attempts" -lt 20 ] || die "多次尝试后仍无法解决端口冲突，请手动指定 EXAM_PORT"
      candidate="$(next_free_port $((ACTIVE_PORT + 1)))" || die "找不到可用端口"
      log "端口 ${ACTIVE_PORT} 在启动时被占用，改用 ${candidate} 重试..."
      ACTIVE_PORT="$candidate"
      set_env EXAM_PORT "$ACTIVE_PORT" "$ENV_FILE"
      chmod 600 "$ENV_FILE"
    else
      die "docker compose up 启动失败，请检查上面的错误信息"
    fi
  done
}

wait_for_health() {
  local i ready=0
  for i in $(seq 1 60); do
    if curl --noproxy '*' -fsS --max-time 2 \
      "http://127.0.0.1:${ACTIVE_PORT}/api/health" >/dev/null 2>&1; then
      ready=1
      break
    fi
    sleep 1
  done
  if [ "$ready" -ne 1 ]; then
    log "服务未在 60 秒内就绪，输出最近日志："
    (cd "$DEPLOY_DIR" && docker compose logs --tail 80) || true
    die "启动失败，请检查日志"
  fi
}

print_summary() {
  local ip=""
  if command -v hostname >/dev/null 2>&1; then
    ip="$(hostname -I 2>/dev/null | awk '{ print $1 }' || true)"
  fi
  if [ -z "$ip" ] && command -v ip >/dev/null 2>&1; then
    ip="$(ip route get 1.1.1.1 2>/dev/null |
      awk '{ for (i = 1; i <= NF; i++) if ($i == "src") { print $(i + 1); exit } }' || true)"
  fi
  log "安装完成"
  if [ -n "$ip" ]; then
    printf '访问地址：http://%s:%s\n' "$ip" "$ACTIVE_PORT"
  else
    printf '访问地址：http://<服务器IP>:%s\n' "$ACTIVE_PORT"
  fi
  printf '本机自检：http://127.0.0.1:%s\n' "$ACTIVE_PORT"
  printf '部署目录：%s\n' "$INSTALL_DIR"
  if [ -n "$NEW_PASSWORD" ]; then
    printf '管理员账号：admin\n管理员初始密码：%s\n' "$NEW_PASSWORD"
    printf '初始密码只显示这一次，请立即保存到密码管理器。\n'
  else
    printf '管理员账号文件：%s（已保留，可自行查看/修改）\n' "$DATA_DIR/users.json"
  fi
  printf '更新方式：页面左上角“检查更新”按钮（自动备份、拉取 GHCR 镜像并重启）。\n'
  printf '自动更新服务：%s（可用 systemctl status %s 查看）\n' "$UNIT_NAME" "$UNIT_NAME"
  warn "如果云厂商有安全组/防火墙，请确保已放行 TCP ${ACTIVE_PORT}；页面内更新由宿主机 systemd 服务执行。"
}

main() {
  require_root
  validate_paths
  ensure_curl
  ensure_python
  ensure_systemd
  determine_source_root
  log "准备配置目录：$INSTALL_DIR"
  mkdir -p "$DEPLOY_DIR"
  download_config
  download_updater_script
  ensure_docker

  set_env EXAM_DEPLOY_DIR "$INSTALL_DIR" "$ENV_FILE"
  if [ -n "$IMAGE_TAG_OVERRIDE" ]; then
    set_env EXAM_IMAGE_TAG "$IMAGE_TAG_OVERRIDE" "$ENV_FILE"
  fi
  chmod 600 "$ENV_FILE"

  prepare_data

  local port="${PORT_OVERRIDE:-$(read_env EXAM_PORT "$ENV_FILE")}"
  port="${port:-$DEFAULT_PORT}"
  case "$port" in
    '' | *[!0-9]*) die "EXAM_PORT 必须是数字：$port" ;;
  esac
  [ "$port" -ge 1 ] && [ "$port" -le 65535 ] || die "EXAM_PORT 超出范围：$port"

  local own_port=""
  own_port="$(own_published_port || true)"
  if [ -n "$own_port" ] && [ "$own_port" = "$port" ]; then
    log "沿用当前运行中的端口 $port"
  elif port_in_use "$port"; then
    local free_port
    free_port="$(next_free_port "$port")" || die "找不到可用端口"
    log "端口 $port 已被占用，自动改用空闲端口 $free_port"
    port="$free_port"
  else
    log "使用端口 $port"
  fi
  ACTIVE_PORT="$port"
  set_env EXAM_PORT "$ACTIVE_PORT" "$ENV_FILE"
  chmod 600 "$ENV_FILE"

  log "拉取镜像（首次可能需要几分钟）..."
  (cd "$DEPLOY_DIR" && docker compose pull) || die "镜像拉取失败，请检查网络或 GHCR 访问"

  log "启动服务..."
  start_services
  open_firewall "$ACTIVE_PORT"
  wait_for_health
  install_host_updater
  print_summary
}

if [ "${EXAMREVIEW_LIBRARY_ONLY:-0}" != "1" ]; then
  main "$@"
fi
