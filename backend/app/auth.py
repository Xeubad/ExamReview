"""账号密码登录、会话与角色校验。

- 密码用标准库 pbkdf2_hmac + 每用户 salt 存储，不引入新依赖。
- 会话 token 以 SHA-256 存库，可吊销（登出、停用账号）。
- APP_TOKEN 继续作为管理员入口：旧部署不用改配置即可登录。
- 按客户端 IP 的失败限流保留，登录、注册与携带无效 token 的请求共用。
"""

import hashlib
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict, deque

from fastapi import Depends, Header, HTTPException, Request

from .config import ADMIN_NAME, APP_TOKEN, SESSION_DAYS
from .db import get_db

_FAILURE_LIMIT = 10
_WINDOW_SECONDS = 60
_MAX_CLIENTS = 4096
_PBKDF2_ROUNDS = 200_000
_failures: OrderedDict[str, deque[float]] = OrderedDict()
_lock = threading.Lock()


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), _PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${_PBKDF2_ROUNDS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, rounds, salt, digest = stored.split("$")
        rounds = int(rounds)
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    expected = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), rounds).hex()
    return secrets.compare_digest(expected, digest)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def ensure_admin_user(conn: sqlite3.Connection) -> None:
    """没有管理员时用 APP_TOKEN 作为初始密码创建，旧部署不用改配置。"""
    if conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone():
        return
    row = conn.execute("SELECT id FROM users WHERE name = ?", (ADMIN_NAME,)).fetchone()
    if row:
        conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (row[0],))
        return
    # 没配 APP_TOKEN 时也要有管理员行（进度迁移依赖它），此时密码不可猜、无法登录
    password = APP_TOKEN or secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO users(name, password_hash, role) VALUES (?, ?, 'admin')",
        (ADMIN_NAME, hash_password(password)),
    )


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions(token_hash, user_id, expires_at) VALUES (?, ?, datetime('now', ?))",
        (token_hash(token), user_id, f"+{SESSION_DAYS} days"),
    )
    return token


def delete_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))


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
    if APP_TOKEN and secrets.compare_digest(token.encode("utf-8"), APP_TOKEN.encode("utf-8")):
        row = conn.execute(
            "SELECT id, name, role FROM users WHERE role = 'admin' AND disabled = 0 ORDER BY id LIMIT 1"
        ).fetchone()
        if row:
            return dict(row)
    return None


def require_user(
    request: Request,
    authorization: str | None = Header(default=None),
    conn=Depends(get_db),
) -> dict:
    if not APP_TOKEN:
        raise HTTPException(status_code=500, detail="服务端未配置 APP_TOKEN")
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
