"""ExamReview FastAPI 入口。

- 启动时建库建表
- 挂载 API 路由
- 托管前端构建产物（frontend/dist），单容器部署
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import APP_TOKEN, BASE_DIR
from .db import init_db
from .routers import backup, import_, questions


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not APP_TOKEN.strip():
        raise RuntimeError("必须配置 APP_TOKEN")
    init_db()
    yield


app = FastAPI(title="ExamReview", version="0.1.0", lifespan=lifespan)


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
app.include_router(backup.router)


@app.get("/health", include_in_schema=False)
@app.get("/api/health")
def health():
    return {"ok": True}


# 前端静态托管：frontend/dist 存在时挂到根路径
_frontend = BASE_DIR / "frontend" / "dist"
if _frontend.exists():
    app.mount("/", StaticFiles(directory=_frontend, html=True), name="frontend")
