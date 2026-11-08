"""环境变量集中配置。所有可调项都从这里读，代码里不硬编码。"""

import os
from pathlib import Path

# 项目根（backend 的上一级）
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# 认证 token：部署时用 `openssl rand -hex 32` 生成，写进 .env
APP_TOKEN = os.getenv("APP_TOKEN", "")

# SQLite 数据库路径（默认 backend/data/exam.db）
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", BASE_DIR / "data" / "exam.db"))

# 上传文件大小上限（MB）
UPLOAD_MAX_MB = int(os.getenv("UPLOAD_MAX_MB", "10"))

# 检索默认返回条数
SEARCH_LIMIT = int(os.getenv("SEARCH_LIMIT", "50"))
