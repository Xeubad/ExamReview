"""账号登录、会话与角色校验。

- 账号密码放在 data/users.json（名字 + 明文密码）；登录时现读，注册时追加写回。
- 数据库 users 表只保留 id、角色和停用状态，用来关联学习数据和签发会话。
- 会话 token 以 SHA-256 存库，可吊销（登出、停用账号）。
- 按客户端 IP 的失败限流保留，登录与携带无效 token 的请求共用。
"""

import hashlib
import json
import os
import secrets
import sqlite3
import tempfile
import threading
import time
from collections import OrderedDict, deque

from fastapi import Depends, Header, HTTPException, Request

from .config import ADMIN_NAME, SESSION_DAYS, USERS_FILE
from .db import get_db

_FAILURE_LIMIT = 10
_WINDOW_SECONDS = 60
_MAX_CLIENTS = 4096
_failures: OrderedDict[str, deque[float]] = OrderedDict()
_lock = threading.Lock()
_accounts_lock = threading.Lock()


def load_accounts() -> dict[str, str]:
    """读账号文件，返回 名字 -> 密码。"""
    try:
        payload = json.loads(USERS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise RuntimeError(
            f"缺少账号文件 {USERS_FILE}，格式："
            '{"users": [{"name": "admin", "password": "<随机强密码>"}]}'
        ) from None
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"账号文件 {USERS_FILE} 不是合法 JSON：{exc}") from None
    entries = payload.get("users") if isinstance(payload, dict) else None
    if not isinstance(entries, list) or not entries:
        raise RuntimeError(f"账号文件 {USERS_FILE} 里没有账号")
    accounts: dict[str, str] = {}
    for entry in entries:
        name = str(entry.get("name") or "").strip() if isinstance(entry, dict) else ""
        password = entry.get("password") if isinstance(entry, dict) else None
        if not name or not isinstance(password, str) or not password:
            raise RuntimeError(f"账号文件 {USERS_FILE} 里有条目缺少 name 或 password")
        accounts[name] = password
    return accounts


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_PBKDF2_PREFIX = "pbkdf2_sha256"
_PBKDF2_ITERATIONS = 260_000


def is_password_hashed(value: str | None) -> bool:
    return isinstance(value, str) and value.startswith(f"{_PBKDF2_PREFIX}$")


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt),
        _PBKDF2_ITERATIONS,
    ).hex()
    return f"{_PBKDF2_PREFIX}${_PBKDF2_ITERATIONS}${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    if not isinstance(stored, str) or not stored:
        return False
    if not is_password_hashed(stored):
        return secrets.compare_digest(password.encode("utf-8"), stored.encode("utf-8"))
    parts = stored.split("$")
    if len(parts) != 4 or parts[0] != _PBKDF2_PREFIX:
        return False
    try:
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected_hex = parts[3]
    except ValueError:
        return False
    if iterations < 10_000 or not salt or not expected_hex:
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    ).hex()
    return secrets.compare_digest(digest, expected_hex)


def _write_accounts_atomic(payload: dict) -> None:
    handle = None
    temp_name = ""
    try:
        fd, temp_name = tempfile.mkstemp(
            prefix=".users-", suffix=".tmp", dir=str(USERS_FILE.parent)
        )
        handle = os.fdopen(fd, "w", encoding="utf-8")
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
        handle.close()
        handle = None
        os.replace(temp_name, USERS_FILE)
    except OSError as exc:
        if handle is not None:
            handle.close()
        if temp_name:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
        raise HTTPException(
            status_code=500, detail=f"写入账号文件 {USERS_FILE} 失败：{exc}"
        ) from exc


def _read_accounts_payload() -> dict:
    try:
        payload = json.loads(USERS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise HTTPException(
            status_code=500, detail=f"缺少账号文件 {USERS_FILE}"
        ) from None
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=500, detail=f"账号文件 {USERS_FILE} 不是合法 JSON：{exc}"
        ) from None
    except OSError as exc:
        raise HTTPException(
            status_code=500, detail=f"读取账号文件 {USERS_FILE} 失败：{exc}"
        ) from exc
    entries = payload.get("users") if isinstance(payload, dict) else None
    if not isinstance(entries, list) or not entries:
        raise HTTPException(
            status_code=500, detail=f"账号文件 {USERS_FILE} 里没有账号"
        )
    return payload


def add_account(name: str, password: str) -> None:
    """把新账号追加写回 users.json（密码哈希存储）；重名 409，文件异常 500。"""
    with _accounts_lock:
        payload = _read_accounts_payload()
        entries = payload["users"]
        names = {
            str(entry.get("name") or "").strip()
            for entry in entries
            if isinstance(entry, dict)
        }
        if name in names:
            raise HTTPException(status_code=409, detail="这个名字已被占用")
        payload["users"] = [*entries, {"name": name, "password": hash_password(password)}]
        _write_accounts_atomic(payload)


def update_account_password(name: str, new_password: str) -> None:
    """原子更新 users.json 中指定账号的密码为 PBKDF2-SHA256 哈希。"""
    with _accounts_lock:
        payload = _read_accounts_payload()
        found = False
        new_entries = []
        for entry in payload["users"]:
            if isinstance(entry, dict) and str(entry.get("name") or "").strip() == name:
                new_entries.append({**entry, "password": hash_password(new_password)})
                found = True
            else:
                new_entries.append(entry)
        if not found:
            raise HTTPException(status_code=404, detail="账号不存在于账号文件中")
        payload["users"] = new_entries
        _write_accounts_atomic(payload)


def ensure_user(conn: sqlite3.Connection, name: str) -> dict:
    """取账号行；账号文件里有而库里没有时补一行，角色按 ADMIN_NAME 判定。"""
    row = conn.execute(
        "SELECT id, name, role, disabled FROM users WHERE name = ?", (name,)
    ).fetchone()
    if row:
        return dict(row)
    role = "admin" if name == ADMIN_NAME else "member"
    user_id = conn.execute(
        "INSERT INTO users(name, password_hash, role) VALUES (?, '', ?)", (name, role)
    ).lastrowid
    return {"id": user_id, "name": name, "role": role, "disabled": 0}


def authenticate(conn: sqlite3.Connection, name: str, password: str) -> dict | None:
    """按账号文件校验密码（支持哈希与旧明文自动迁移），返回账号行。"""
    expected = load_accounts().get(name)
    if expected is None or not verify_password(password, expected):
        return None
    if not is_password_hashed(expected):
        try:
            update_account_password(name, password)
        except HTTPException:
            # 账号文件只读或不可写时不阻断正常登录
            pass
    return ensure_user(conn, name)


def sync_users(conn: sqlite3.Connection) -> None:
    """启动时把账号文件里的名字补进数据库；密码以账号文件为准，清掉库里的旧哈希。"""
    conn.execute("UPDATE users SET password_hash = '' WHERE password_hash != ''")
    for name in load_accounts():
        ensure_user(conn, name)


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions(token_hash, user_id, expires_at) VALUES (?, ?, datetime('now', ?))",
        (token_hash(token), user_id, f"+{SESSION_DAYS} days"),
    )
    return token


def delete_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))


def delete_user_sessions(
    conn: sqlite3.Connection, user_id: int, keep_token: str | None = None
) -> None:
    if keep_token:
        conn.execute(
            "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
            (user_id, token_hash(keep_token)),
        )
    else:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def bearer_token(authorization: str | None) -> str:
    if authorization and authorization.startswith("Bearer "):
        return authorization[len("Bearer "):].strip()
    return ""


def client_ip(request: Request) -> str:
    # 默认使用实际连接地址；如在反向代理后部署，需在代理层按真实 IP 限流。
    return request.client.host if request.client else "unknown"


def check_rate_limit(client: str) -> None:
    now = time.monotonic()
    with _lock:
        attempts = _failures.get(client)
        if attempts is None:
            return
        while attempts and now - attempts[0] >= _WINDOW_SECONDS:
            attempts.popleft()
        if len(attempts) >= _FAILURE_LIMIT:
            retry_after = max(1, int(_WINDOW_SECONDS - (now - attempts[0])) + 1)
            raise HTTPException(
                status_code=429,
                detail="认证失败次数过多，请稍后重试",
                headers={"Retry-After": str(retry_after)},
            )


def record_failure(client: str) -> None:
    now = time.monotonic()
    with _lock:
        attempts = _failures.get(client)
        if attempts is None:
            if len(_failures) >= _MAX_CLIENTS:
                _failures.popitem(last=False)
            attempts = _failures[client] = deque()
        attempts.append(now)
        _failures.move_to_end(client)


def clear_failures(client: str) -> None:
    with _lock:
        _failures.pop(client, None)


def resolve_user(conn: sqlite3.Connection, token: str) -> dict | None:
    if not token:
        return None
    row = conn.execute(
        "SELECT u.id, u.name, u.role FROM sessions s JOIN users u ON u.id = s.user_id"
        " WHERE s.token_hash = ? AND s.expires_at > datetime('now') AND u.disabled = 0",
        (token_hash(token),),
    ).fetchone()
    if row:
        return dict(row)
    return None


def require_user(
    request: Request,
    authorization: str | None = Header(default=None),
    conn=Depends(get_db),
) -> dict:
    client = client_ip(request)
    check_rate_limit(client)
    user = resolve_user(conn, bearer_token(authorization))
    if not user:
        record_failure(client)
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
    clear_failures(client)
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可操作")
    return user
