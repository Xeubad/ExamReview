"""环境变量集中配置。所有可调项都从这里读，代码里不硬编码。"""

import os
from pathlib import Path

# 项目根（backend 的上一级）
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# 管理员账号名：账号文件里这个名字的账号是管理员
ADMIN_NAME = os.getenv("ADMIN_NAME", "admin")

# 登录会话有效期（天）
SESSION_DAYS = int(os.getenv("SESSION_DAYS", "30"))

# SQLite 数据库路径（默认 backend/data/exam.db）
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", BASE_DIR / "data" / "exam.db"))

# 账号文件：与数据库同目录，存名字和明文密码，程序只读
USERS_FILE = DATABASE_PATH.parent / "users.json"

# 上传文件大小上限（MB）
UPLOAD_MAX_MB = int(os.getenv("UPLOAD_MAX_MB", "10"))

# 检索默认返回条数
SEARCH_LIMIT = int(os.getenv("SEARCH_LIMIT", "50"))

# 全新空库是否生成示例科目/学期/阶段；默认只建默认学校
SEED_DEFAULT_TAXONOMY = os.getenv("SEED_DEFAULT_TAXONOMY", "0").strip().lower() in (
    "1",
    "true",
    "yes",
)
