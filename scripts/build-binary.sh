#!/bin/sh
# 打独立可执行文件：mac 在本机构建，linux 在 Docker 里构建。
# 用法：scripts/build-binary.sh [mac|linux|all]
set -eu

cd "$(dirname "$0")/.."
ROOT=$(pwd)
TARGET=${1:-mac}
PIP_INDEX_URL=${PIP_INDEX_URL:-https://pypi.org/simple}
OUT="$ROOT/dist-bin"

build_frontend() {
  (cd "$ROOT/frontend" && npm run build)
}

build_mac() {
  echo "==> 构建前端"
  build_frontend
  echo "==> 安装 PyInstaller"
  "$ROOT/backend/.venv/bin/pip" install --quiet --index-url "$PIP_INDEX_URL" pyinstaller
  echo "==> 打包 macOS $(uname -m)"
  rm -rf "$OUT/macos-$(uname -m)"
  "$ROOT/backend/.venv/bin/pyinstaller" --noconfirm --clean \
    --distpath "$OUT/macos-$(uname -m)" \
    --workpath "$(mktemp -d)" \
    "$ROOT/backend/packaging/ExamReview.spec"
  echo "产物：$OUT/macos-$(uname -m)/ExamReview/ExamReview"
}

build_linux() {
  echo "==> 构建前端"
  build_frontend
  echo "==> 在 Docker 里打包 Linux x86_64（glibc ≥ 2.31）"
  rm -rf "$OUT/linux-x86_64"
  docker run --rm --platform linux/amd64 \
    -e PIP_INDEX_URL="$PIP_INDEX_URL" \
    -v "$ROOT":/src -w /src \
    python:3.12-slim-bullseye sh -euc '
      apt-get update -qq
      apt-get install -y -qq --no-install-recommends binutils
      pip install --no-cache-dir --retries 5 --timeout 60 -r backend/requirements.txt pyinstaller
      pyinstaller --noconfirm --clean \
        --distpath /src/dist-bin/linux-x86_64 \
        --workpath /tmp/examreview-build \
        backend/packaging/ExamReview.spec
    '
  echo "产物：$OUT/linux-x86_64/ExamReview/ExamReview"
}

case "$TARGET" in
  mac) build_mac ;;
  linux) build_linux ;;
  all) build_mac; build_linux ;;
  *) echo "用法：scripts/build-binary.sh [mac|linux|all]" >&2; exit 2 ;;
esac
