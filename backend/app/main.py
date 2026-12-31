"""ExamReview FastAPI 入口。

- 启动时建库建表
- 挂载 API 路由
- 托管前端构建产物（frontend/dist），单容器部署
"""

import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .auth import (
    add_account,
    authenticate,
    bearer_token,
    check_rate_limit,
    clear_failures,
    client_ip,
    create_session,
    delete_session,
    delete_user_sessions,
    ensure_user,
    record_failure,
    require_admin,
    require_user,
    update_account_password,
)
from .config import ADMIN_NAME, BASE_DIR
from .db import connect, get_db, init_db
from .routers import backup, import_, media, progress, questions, simulations, update
from .schemas import (
    AdminResetPasswordIn,
    ChangePasswordIn,
    CredentialsIn,
    RegisterIn,
    UserDisabledIn,
)
from .version import APP_VERSION


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    try:
        from .services.import_stages import prune_expired_stages
        from .services.question_media import prune_orphan_media

        prune_expired_stages()
        conn = connect()
        try:
            prune_orphan_media(conn)
        finally:
            conn.close()
    except OSError:
        pass
    yield


app = FastAPI(title="ExamReview", version=APP_VERSION, lifespan=lifespan)


# 开发期前端跨域（生产同源，不触发）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(questions.router)
app.include_router(import_.router)
app.include_router(media.router)
app.include_router(progress.router)
app.include_router(simulations.router)
app.include_router(backup.router)
app.include_router(update.router)


@app.post("/api/auth/register", status_code=201)
def register(body: RegisterIn, request: Request, conn=Depends(get_db)):
    client = client_ip(request)
    check_rate_limit(client)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="名字不能为空")
    if name == ADMIN_NAME or conn.execute(
        "SELECT 1 FROM users WHERE name = ?", (name,)
    ).fetchone():
        raise HTTPException(status_code=409, detail="这个名字已被占用")
    add_account(name, body.password)
    user = ensure_user(conn, name)
    token = create_session(conn, user["id"])
    conn.commit()
    clear_failures(client)
    return {"token": token, "user": {"id": user["id"], "name": user["name"], "role": user["role"]}}


@app.post("/api/auth/login")
def login(body: CredentialsIn, request: Request, conn=Depends(get_db)):
    client = client_ip(request)
    check_rate_limit(client)
    try:
        user = authenticate(conn, body.name.strip(), body.password)
    except RuntimeError as exc:
        # 账号文件是手改的，写坏了要让人看见原因，而不是空白 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if not user:
        record_failure(client)
        raise HTTPException(status_code=401, detail="名字或密码不对")
    if user["disabled"]:
        record_failure(client)
        raise HTTPException(status_code=403, detail="账号已被停用")
    clear_failures(client)
    token = create_session(conn, user["id"])
    conn.commit()
    return {"token": token, "user": {"id": user["id"], "name": user["name"], "role": user["role"]}}


@app.post("/api/auth/logout", status_code=204)
def logout(authorization: str | None = Header(default=None), conn=Depends(get_db)):
    token = bearer_token(authorization)
    if token:
        delete_session(conn, token)
        conn.commit()
    return Response(status_code=204)


@app.get("/api/auth/me")
def me(user: dict = Depends(require_user)):
    return {"user": user}


@app.post("/api/auth/password")
def change_password(
    body: ChangePasswordIn,
    authorization: str | None = Header(default=None),
    user: dict = Depends(require_user),
    conn=Depends(get_db),
):
    verified = authenticate(conn, user["name"], body.old_password)
    if not verified:
        raise HTTPException(status_code=401, detail="原密码不正确")
    update_account_password(user["name"], body.new_password)
    delete_user_sessions(conn, user["id"], keep_token=bearer_token(authorization))
    conn.commit()
    return {"ok": True}


@app.get("/api/users")
def list_users(admin=Depends(require_admin), conn=Depends(get_db)):
    rows = conn.execute(
        "SELECT u.id, u.name, u.role, u.disabled, u.created_at,"
        " COALESCE((SELECT SUM(p.attempts) FROM question_progress p WHERE p.user_id = u.id), 0)"
        "   AS attempts,"
        " (SELECT MAX(p.last_answered_at) FROM question_progress p WHERE p.user_id = u.id)"
        "   AS last_answered_at"
        " FROM users u ORDER BY u.id"
    )
    return {"items": [dict(row) for row in rows]}


@app.patch("/api/users/{user_id}/disabled")
def set_user_disabled(
    user_id: int,
    body: UserDisabledIn,
    admin=Depends(require_admin),
    conn=Depends(get_db),
):
    row = conn.execute(
        "SELECT id, name, role, disabled, created_at FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="账号不存在")
    if row["id"] == admin["id"] or row["role"] == "admin":
        raise HTTPException(status_code=400, detail="不能停用管理员账号")
    flag = 1 if body.disabled else 0
    conn.execute("UPDATE users SET disabled = ? WHERE id = ?", (flag, user_id))
    if flag:
        delete_user_sessions(conn, user_id)
    conn.commit()
    updated = conn.execute(
        "SELECT id, name, role, disabled, created_at FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    return dict(updated)


@app.post("/api/users/{user_id}/reset-password")
def reset_user_password(
    user_id: int,
    body: AdminResetPasswordIn,
    admin=Depends(require_admin),
    conn=Depends(get_db),
):
    row = conn.execute(
        "SELECT id, name, role FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="账号不存在")
    update_account_password(row["name"], body.new_password)
    delete_user_sessions(conn, user_id)
    conn.commit()
    return {"ok": True}


@app.get("/health", include_in_schema=False)
@app.get("/api/health")
def health():
    return {"ok": True, "version": APP_VERSION}


# 前端静态托管：frontend/dist 存在时挂到根路径，并回退到 index.html 支持前端路由
# 打包成单目录可执行文件后，资源在 PyInstaller 的 _MEIPASS 下
_resource_root = Path(getattr(sys, "_MEIPASS", BASE_DIR))
_frontend = _resource_root / "frontend" / "dist"
if (_frontend / "assets").exists():
    app.mount("/assets", StaticFiles(directory=_frontend / "assets"), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str):
    if full_path == "api" or full_path.startswith(("api/", "health")):
        raise HTTPException(status_code=404, detail="Not Found")
    index = _frontend / "index.html"
    if not index.exists():
        raise HTTPException(status_code=404, detail="前端未构建")
    if full_path:
        candidate = (_frontend / full_path).resolve()
        if candidate.is_file() and _frontend.resolve() in candidate.parents:
            return FileResponse(candidate)
    # 入口页每次更新后必须重新校验，避免旧页面继续引用已删除的哈希资源。
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
