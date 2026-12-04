"""ExamReview FastAPI 入口。

- 启动时建库建表
- 挂载 API 路由
- 托管前端构建产物（frontend/dist），单容器部署
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .auth import (
    bearer_token,
    check_rate_limit,
    clear_failures,
    client_ip,
    create_session,
    delete_session,
    hash_password,
    record_failure,
    require_admin,
    require_user,
    verify_password,
)
from .config import APP_TOKEN, BASE_DIR, REGISTRATION_OPEN
from .db import get_db, init_db
from .routers import backup, import_, progress, questions, simulations
from .schemas import CredentialsIn, RegisterIn, UserPatchIn


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not APP_TOKEN.strip():
        raise RuntimeError("必须配置 APP_TOKEN")
    init_db()
    yield


app = FastAPI(title="ExamReview", version="0.10.0", lifespan=lifespan)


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
app.include_router(progress.router)
app.include_router(simulations.router)
app.include_router(backup.router)


@app.post("/api/auth/register", status_code=201)
def register(body: RegisterIn, request: Request, conn=Depends(get_db)):
    if not REGISTRATION_OPEN:
        raise HTTPException(status_code=403, detail="注册已关闭，请联系管理员创建账号")
    client = client_ip(request)
    check_rate_limit(client)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="名字不能为空")
    if conn.execute("SELECT 1 FROM users WHERE name = ?", (name,)).fetchone():
        raise HTTPException(status_code=409, detail="这个名字已被占用")
    user_id = conn.execute(
        "INSERT INTO users(name, password_hash, role) VALUES (?, ?, 'member')",
        (name, hash_password(body.password)),
    ).lastrowid
    token = create_session(conn, user_id)
    conn.commit()
    clear_failures(client)
    return {"token": token, "user": {"id": user_id, "name": name, "role": "member"}}


@app.post("/api/auth/login")
def login(body: CredentialsIn, request: Request, conn=Depends(get_db)):
    client = client_ip(request)
    check_rate_limit(client)
    row = conn.execute(
        "SELECT id, name, role, password_hash, disabled FROM users WHERE name = ?",
        (body.name.strip(),),
    ).fetchone()
    if not row or not verify_password(body.password, row["password_hash"]):
        record_failure(client)
        raise HTTPException(status_code=401, detail="名字或密码不对")
    if row["disabled"]:
        record_failure(client)
        raise HTTPException(status_code=403, detail="账号已被停用")
    clear_failures(client)
    token = create_session(conn, row["id"])
    conn.commit()
    return {"token": token, "user": {"id": row["id"], "name": row["name"], "role": row["role"]}}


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


@app.patch("/api/users/{user_id}")
def update_user(
    user_id: int,
    body: UserPatchIn,
    admin=Depends(require_admin),
    conn=Depends(get_db),
):
    row = conn.execute(
        "SELECT id, name, role, disabled FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="账号不存在")
    if body.disabled is None and body.password is None:
        raise HTTPException(status_code=400, detail="没有要修改的内容")
    if body.disabled and user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="不能停用自己")
    if body.disabled is not None:
        conn.execute("UPDATE users SET disabled = ? WHERE id = ?", (int(body.disabled), user_id))
    if body.password:
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(body.password), user_id),
        )
    if body.disabled or body.password:
        # 停用与改密都要立刻失效已签发的会话
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    conn.commit()
    updated = conn.execute(
        "SELECT id, name, role, disabled, created_at FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    return dict(updated)


@app.get("/health", include_in_schema=False)
@app.get("/api/health")
def health():
    return {"ok": True}


# 前端静态托管：frontend/dist 存在时挂到根路径，并回退到 index.html 支持前端路由
_frontend = BASE_DIR / "frontend" / "dist"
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
    return FileResponse(index)
