# syntax=docker/dockerfile:1
FROM python:3.12-slim

WORKDIR /app

# 后端依赖
COPY backend/requirements.txt ./requirements.txt
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN pip install --no-cache-dir --retries 5 --timeout 60 --index-url "$PIP_INDEX_URL" -r requirements.txt

# 后端代码 + 前端构建产物（需先在仓库根执行 `cd frontend && npm ci && npm run build`）
COPY backend/ ./backend/
COPY frontend/dist/ ./frontend/dist/

# 非 root 运行
RUN useradd -m -u 1000 appuser && mkdir -p /app/data && chown -R appuser:appuser /app
USER appuser

ENV DATABASE_PATH=/app/data/exam.db
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health').status==200 else 1)"

CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
