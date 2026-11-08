# ExamReview · 背题与检索

> 一个极简的考试复习题库平台：**只存题目和答案**，模糊检索 + 背题模式。
> 单用户、token 登录、SQLite、FastAPI + Vue3、Docker 单容器。

## 功能

- 科目 → 学期 → 阶段（期中/期末）四级分类
- 模糊检索（题目 / 答案，中文友好，支持空格分隔多个关键词）
- 题目与答案默认一起显示；开启「隐藏答案 · 背题」后，可逐题查看答案
- 搜索框始终可见，题目与答案高亮命中词，支持代码块和行内代码
- 导入 JSON / CSV / Excel（.xlsx），题干自动去重
- 备份 API：下载一致性 SQLite 快照，支持恢复备份
- 检索结果分页，每页 50 条
- 自建科目、学期和阶段
- 认证失败按连接地址限流

## 快速开始（本地）

首次使用需准备 Python 虚拟环境及前端依赖：

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements-dev.txt
cd frontend && npm ci && cd ..
```

在项目根目录启动前后端：

```bash
./scripts/dev.sh
```

首次启动时，如项目根目录不存在 `.env`，脚本会生成随机 token 并写入 `.env`。本机打开 `http://127.0.0.1:5173`；同一局域网内的其他设备打开启动日志中的 `Network` 地址，使用 `.env` 中的 `APP_TOKEN` 登录。前端监听局域网，后端由前端代理，仍只监听本机。局域网 HTTP 不加密，请仅在可信网络中使用。按 `Ctrl+C` 同时停止两个服务；启动前请确保 8000 和 5173 端口可用。脚本会优先使用当前环境中的 `APP_TOKEN` 等环境变量。

## 复习与查找

1. 选择科目、学期和期中/期末；只显示已有题目的范围。
2. 平时直接阅读题目与答案。需要自测时，勾选「隐藏答案 · 背题」，再逐题点击「查看答案」。
3. 查找时在顶部输入题目或答案片段，点击「搜索」或按回车；多个关键词用空格分开。提交搜索会直接显示答案，并高亮命中词。
4. 点击「清空搜索」恢复当前范围的全部题目；没有关键词时，列表标为「全部题目」，不显示为检索结果。

手机上搜索栏在滚动时保持可用，代码过长可在代码框内左右滑动。所有题库内容均作为文字安全显示，不执行 HTML。

## 题库格式

**JSON（标准，智能体产出用这个）**

```json
{
  "questions": [
    { "stem": "TCP 三次握手的第三次握手，客户端发送的是？", "answer": "ACK" },
    { "stem": "OSI 七层模型从下往上第二层是？", "answer": "数据链路层" }
  ]
}
```

**CSV / Excel（.xlsx）**：首行表头为 `stem,answer`（或中文 `题目,答案`）；Excel 读取第一个工作表。

> 分类（科目/学期/阶段）由导入时选择或目录路径决定，不写进文件。

## 题库源文件夹（智能体工作流）

```
题库源/
└── 2026-2027-1/
    └── 计算机网络/
        ├── 期中/
        │   ├── 原始/          # 老师给的 Word/PDF/TXT/图片
        │   └── 题库.json      # 智能体分析后的产出
        └── 期末/
```

1. 原始材料放进 `原始/`
2. 用 `scripts/analyze_prompt.md` 提示智能体 → 生成 `题库.json`
3. 人复核
4. `python scripts/import_dir.py` 扫目录导入（路径自动映射为科目/学期/阶段）

恢复备份会替换当前全部数据，请先下载现有备份；恢复文件大小受 `UPLOAD_MAX_MB` 限制。

## Docker 部署

```bash
# 构建前端
cd frontend && npm ci && npm run build && cd ..

# 启动
cd docker
cp .env.example .env          # 在 .env 中填写 openssl rand -hex 32 生成的 token
docker compose up -d --build   # http://<host>:8080
```

- `.env.example` 是模板；Compose 需要读取 `docker/.env`，必须填写真实的随机 token。登录时使用该文件中的 token。
- 数据卷：`docker/data/`，可通过 `/api/backup` 下载备份（需 Bearer token）；Linux 上目录必须可由容器内 UID 1000 写入。
- **HTTPS**：本镜像不含 TLS，由外部反代（Nginx / 云 SLB）处理。应用按直接连接地址限制认证失败；反代后的客户端可能共享同一限额，应同时在反代按真实客户端 IP 限流。

### 依赖下载失败

构建时默认从 PyPI 下载依赖。如服务器访问 PyPI 较慢，可在 `docker/.env` 设置可信 HTTPS 镜像源，例如：

```dotenv
PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
```

然后重新执行 `docker compose --progress=plain build`。如仍失败，请查看 pip 输出中最早的 `ERROR` 或 `Traceback`，确认是网络、证书还是依赖问题。

## 配置

| 环境变量 | 说明 | 默认 |
|---|---|---|
| `APP_TOKEN` | 访问 token（必填） | — |
| `DATABASE_PATH` | SQLite 路径 | `data/exam.db` |
| `UPLOAD_MAX_MB` | 上传上限 | `10` |
| `SEARCH_LIMIT` | 检索默认条数 | `50` |
| `PIP_INDEX_URL` | Docker 构建依赖的 Python 包索引 | `https://pypi.org/simple` |

## 测试

```bash
cd backend && .venv/bin/python -m pytest -q
cd ../frontend && npm test && npm run build
```

## 架构文档

见 `docs/架构与开发文档.md`（v0.5 定稿）。

## License

MIT
