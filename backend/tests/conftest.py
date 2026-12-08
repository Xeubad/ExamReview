import json
import os
import tempfile
from pathlib import Path

# 必须在 import app 之前设置，config 会在 import 时读取
_DATA_DIR = tempfile.mkdtemp(prefix="examtest-")
os.environ.setdefault("DATABASE_PATH", os.path.join(_DATA_DIR, "test.db"))
os.environ.setdefault("SEED_DEFAULT_TAXONOMY", "1")

# 账号文件与数据库同目录；程序只读它，测试自己往里写
ACCOUNTS_FILE = Path(_DATA_DIR) / "users.json"
ACCOUNTS_FILE.write_text(
    json.dumps({"users": [{"name": "admin", "password": "admin"}]}), encoding="utf-8"
)


def add_account(name: str, password: str = "pw123456") -> None:
    payload = json.loads(ACCOUNTS_FILE.read_text(encoding="utf-8"))
    payload["users"] = [u for u in payload["users"] if u["name"] != name]
    payload["users"].append({"name": name, "password": password})
    ACCOUNTS_FILE.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def admin_headers() -> dict:
    """管理员用账号文件里的密码登录，取一个会话 token 供测试复用。"""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        response = client.post("/api/auth/login", json={"name": "admin", "password": "admin"})
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}
