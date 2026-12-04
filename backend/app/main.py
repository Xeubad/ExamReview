"""ExamReview FastAPI 入口。

- 启动时建库建表
- 挂载 API 路由
- 托管前端构建产物（frontend/dist），单容器部署
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import APP_TOKEN, BASE_DIR
from .db import init_db
from .routers import backup, import_, progress, questions, simulations


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not APP_TOKEN.strip():
        raise RuntimeError("必须配置 APP_TOKEN")
    init_db()
    yield


app = FastAPI(title="ExamReview", version="0.9.0", lifespan=lifespan)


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
