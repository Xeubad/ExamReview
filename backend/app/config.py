"""环境变量集中配置。所有可调项都从这里读，代码里不硬编码。"""

import os
from pathlib import Path

# 项目根（backend 的上一级）
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# 认证 token：部署时用 `openssl rand -hex 32` 生成，写进 .env
APP_TOKEN = os.getenv("APP_TOKEN", "")

# 管理员账号名：首次启动用 APP_TOKEN 作为初始密码创建，登录后可改
ADMIN_NAME = os.getenv("ADMIN_NAME", "admin")

# 是否开放注册（默认开放；设为 0 关闭，账号改由管理员创建）
REGISTRATION_OPEN = os.getenv("REGISTRATION_OPEN", "1") != "0"

# 登录会话有效期（天）
SESSION_DAYS = int(os.getenv("SESSION_DAYS", "30"))

# SQLite 数据库路径（默认 backend/data/exam.db）
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", BASE_DIR / "data" / "exam.db"))

# 上传文件大小上限（MB）
UPLOAD_MAX_MB = int(os.getenv("UPLOAD_MAX_MB", "10"))

# 检索默认返回条数
SEARCH_LIMIT = int(os.getenv("SEARCH_LIMIT", "50"))
