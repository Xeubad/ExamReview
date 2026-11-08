import os
import tempfile

# 必须在 import app 之前设置，config 会在 import 时读取
os.environ.setdefault("APP_TOKEN", "test-token")
os.environ.setdefault(
    "DATABASE_PATH", os.path.join(tempfile.mkdtemp(prefix="examtest-"), "test.db")
)
