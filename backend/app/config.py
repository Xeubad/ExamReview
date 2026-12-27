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

# Private question media storage and bounded parsing/image normalization.
MEDIA_ROOT = Path(os.getenv("MEDIA_ROOT", DATABASE_PATH.parent / "media"))
MEDIA_MAX_MB = int(os.getenv("MEDIA_MAX_MB", "10"))
MEDIA_MAX_PIXELS = int(os.getenv("MEDIA_MAX_PIXELS", "20000000"))
DOCX_MAX_EXPANDED_MB = int(os.getenv("DOCX_MAX_EXPANDED_MB", "50"))

# 检索默认返回条数
SEARCH_LIMIT = int(os.getenv("SEARCH_LIMIT", "50"))

# 全新空库是否生成示例科目/学期/阶段；默认只建默认学校
SEED_DEFAULT_TAXONOMY = os.getenv("SEED_DEFAULT_TAXONOMY", "0").strip().lower() in (
    "1",
    "true",
    "yes",
)

# 自动备份快照保留策略：至少保留最近 BACKUP_KEEP_COUNT 份，且最长保留
# BACKUP_MAX_AGE_DAYS 天；但无论如何都会保留最新的一份有效快照。
BACKUP_KEEP_COUNT = max(1, int(os.getenv("BACKUP_KEEP_COUNT", "10")))
BACKUP_MAX_AGE_DAYS = max(1, int(os.getenv("BACKUP_MAX_AGE_DAYS", "30")))

# 更新检查：默认查询公开仓库的 GitHub 标签（对应 GHCR 软件包），可关闭或换成自己的仓库。
GITHUB_REPO = os.getenv("GITHUB_REPO", "Xeubad/ExamReview").strip()
UPDATE_CHECK_TTL_SECONDS = max(30, int(os.getenv("UPDATE_CHECK_TTL_SECONDS", "600")))
UPDATE_CHECK_TIMEOUT_SECONDS = max(1, int(os.getenv("UPDATE_CHECK_TIMEOUT_SECONDS", "5")))
