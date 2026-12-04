# ExamReview · 复习与刷题

个人考试复习平台，融合 QuizMaster 的刷题、模拟测试和题库管理功能。Vue 3 + Vue Router、FastAPI + SQLite，多人账号登录（名字 + 密码，管理员与成员分权），Docker 单容器部署。

## 功能与页面

| 页面 | 路径 | 功能 |
|---|---|---|
| 复习 | `/` | 学校 → 科目 → 学期 → 阶段选择，多关键词检索题干、答案及选项，安全高亮、代码展示、隐藏答案背题、分页 |
| 刷题 | `/quiz` | 问答、单选、多选、判断；随机、顺序、未做、错题四种抽题方式；答题卡、前后跳转、键盘操作、即时判分、问答自评、结果回顾 |
| 模拟 | `/simulation` | 客观题抽题、限时作答、刷新续考、到期交卷、失败重试、成绩历史和逐题快照 |
| 错题本 | `/wrong` | 自动收录错题、按题型筛选、标记或取消掌握、错题练习、范围内进度统计 |
| 管理 | `/manage` | 题目增删改、勾选跨范围复制、按范围清空、JSON/CSV/XLSX 导入、JSON/HTML/文本粘贴预览、导出、分类管理、账号管理（停用 / 重置密码）、完整备份与题库恢复、学习统计；仅管理员可见 |

单选和判断题选择后立即判分；答对后可自动下一题。多选需提交。问答题先查看参考答案，再自行评价。刷题支持数字 1–8 / A–H 选项、左右键翻题、多选回车提交；输入控件获得焦点时不触发快捷键。

题目、进度和成绩统一存服务器，每个人有自己的学习进度。模拟考试草稿保存在当前浏览器，刷新或离开页面后仍按原截止时间计时；超时交卷失败时保留答案，手动重试使用同一提交 ID 防止重复记分。模拟仅支持客观题，是个人练习工具，计时来自浏览器。每题带版本标识，开考后题目被编辑或删除重建时拒绝按新题判分，需放弃旧场次重新开考。

## 快速开始（本地）

安装依赖（首次）：

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements-dev.txt
cd frontend && npm ci && cd ..
```

### 一键启动

```bash
./scripts/dev.sh
```

首次启动时，脚本会在不存在根目录 `.env` 时生成随机 `APP_TOKEN`。打开 `http://127.0.0.1:5173`，用 `.env` 中的 token 登录（token 等同管理员账号 `admin` 的初始密码），或直接注册一个新账号；局域网设备可访问启动日志中的 Network 地址。前端监听局域网，后端仅监听本机，经 Vite 代理访问。按 `Ctrl+C` 同时停止两个服务，启动前确保 8000 和 5173 端口可用。

### 手动分别启动（开发模式）

```bash
# 终端 1：后端 API，监听 127.0.0.1:8000
# 首次执行；已有 .env 请直接编辑，勿覆盖
cp .env.example .env   # 填写 APP_TOKEN（openssl rand -hex 32）
backend/.venv/bin/python -m uvicorn backend.app.main:app \
  --host 127.0.0.1 --port 8000 --env-file .env

# 终端 2：前端 Vite 开发服务器，监听 5173
cd frontend && npm run dev
```

访问 `http://127.0.0.1:5173`，`/api` 与 `/health` 由 Vite 代理到 8000。首次启动自动建库并执行幂等迁移，默认数据库为 `data/exam.db`，可用 `DATABASE_PATH` 覆盖。

### 单端口运行构建版

```bash
cd frontend && npm run build && cd ..
backend/.venv/bin/python -m uvicorn backend.app.main:app \
  --host 127.0.0.1 --port 8000 --env-file .env
```

访问 `http://127.0.0.1:8000`，API 与前端页面同端口提供，`/quiz` 等前端路由可直达或刷新。

## 题库格式

旧的二列问答格式保持兼容：

```json
{"questions":[{"stem":"OSI 第二层是？","answer":"数据链路层"}]}
```

新增结构化题型：

```json
{
  "questions": [
    {
      "type": "single",
      "stem": "TCP 工作在哪一层？",
      "options": [{"id":"A","text":"传输层"},{"id":"B","text":"网络层"}],
      "answer_ids": ["A"]
    },
    {"type":"judgment","stem":"HTTP 是应用层协议。","answer_ids":["A"]}
  ]
}
```

- `type`：`qa` / `single` / `multiple` / `judgment`；省略时按字段推断，没有选项时为问答。
- 问答必须有非空 `answer`，不能带选项。客观题必须有 2–8 个选项和有效 `answer_ids`；单选和判断恰好一个正确答案。判断未给选项时自动补 A=对、B=错。
- 客观题未显式提供 `answer_ids` 时，会从 `answerText` / `answer` / `答案` 自动映射：选项 id（`B`）、选项文本（`传输层`）、字母前缀（`A. 传输层`、`（A）传输层`、`选A`）、多选连写（`AC`、`A、C`、`A. 甲；C. 丙`）；判断题支持 正确/错误/√/×/对/错/T/F/是/否。文本必须唯一命中选项，歧义或无法映射时整批报错；显式 `answer_ids` 始终优先。
- 兼容 QuizMaster 的 `content`、`options[{id,text}]`、`answerOptionIds`、`answerText`，也可从选项的 `is_correct` 推导答案。
- CSV / XLSX 首行使用 `stem,answer` 或 `题目,答案`，客观题增加 `type,options,answer_ids`；数组单元格用 JSON。XLSX 读取第一个工作表。
- 管理页支持粘贴 JSON，以及按「1. 题干 / A. 选项 / 答案：AC」排列的 HTML 或文本；预览后再导入。AI 输出常见的外层 Markdown 代码围栏（```json … ```）会自动剥离。文本解析用于提取题目和答案，不单独保存解析字段。
- 单次最多 20000 条，文件默认最大 10 MB。除全空 CSV/XLSX 行外，非法题目使整批失败；标准导入不会静默漏行。题干规范化后在**同一科目、学期、阶段内**去重，重复计入跳过，同一题干可存在于不同范围。
- 导入响应为 `{imported, skipped, total, skipped_items}`；`skipped_items` 提供跳过题目的序号、题干前 80 字符与原因（最多 50 条），界面与 `scripts/import_dir.py` 均会显示明细。
- 分类（学校 / 科目 / 学期 / 阶段）由导入时选择，不写入文件；未指定学校时归入「默认学校」，旧三参数调用保持兼容。JSON 导出包含可再次导入的题型和答案。

## 现有数据升级

v0.6 首次启动自动给旧表补充 `type/options/answer_ids/revision`，原题保留为 `qa`，不从原有问答猜测选项。v0.7 起题干唯一键改为（题干哈希, 科目, 学期, 阶段）复合索引，启动时在事务内重建 `questions` 表，保留题目 id、进度与模拟快照，并做外键完整性检查。v0.8 新增学校顶层：旧库启动时在关闭外键的事务内重建 `subjects` 表（`school_id NOT NULL`），存量科目全部归入「默认学校」，科目级唯一变为（学校, 科目名），学期/阶段/题目/进度/模拟原样保留。v0.9 为 `question_progress` 补充 `known/flagged/last_reviewed_at` 三列，旧库启动时逐列 `ALTER TABLE` 补齐，原有答题进度与掌握状态原样保留。v0.10 引入多人账号：旧库启动时在关闭外键的事务内重建 `question_progress`（主键改为 user_id + question_id）与 `practice_daily`（user_id + day），并给 `simulations` 补 `user_id`，**存量进度、每日统计与模拟成绩全部归给管理员账号**，之后每个人的学习数据各自独立。迁移幂等；升级前请先备份 SQLite 文件或下载备份。

完整备份包含题库、分类、账号、答题进度、掌握状态、每日活动和模拟成绩快照，可用于整体兜底。**恢复只替换题库与分类**：先验证结构、题型和引用关系，再在事务内按 id 对齐——备份里没有的题目会被删除（这些题目的学习进度随题目一起消失），备份里有的题目被覆盖或新增；账号、其余题目的进度与模拟成绩一律不动，备份里的进度与成绩也不会导入。旧版仅含四张题库表的备份同样可以恢复。**恢复前建议先下载当前备份。**

删除题目或分类会删除对应学习进度，历史模拟快照仍保留原题文本；删除成绩不撤销已累计的练习进度。最近七天活动按 UTC 日期累计作答次数，包含模拟交卷。

原 QuizMaster 的 5 道演示题仅作为 `backend/tests/fixtures/quizmaster.json` 导入兼容夹具，不导入正式题库。其未实现的知识库路由没有迁入。

## 题库源文件夹

```text
题库源/示例大学/2026-2027-1/计算机网络/期中/
├── 原始/       # 老师给的材料
└── 题库.json   # 人工复核后的题目
```

按「学校 / 学期 / 科目 / 阶段」四段目录映射分类；旧的「学期 / 科目 / 阶段」三段布局仍可直接使用，自动归入「默认学校」。可用 `scripts/analyze_prompt.md` 辅助整理材料，复核后执行 `python scripts/import_dir.py`，按目录路径映射分类导入。

## API

除健康检查外均需 `Authorization: Bearer <会话 token>`（登录或注册返回；`APP_TOKEN` 也可作为管理员入口）；交互文档在 `/docs`。

| 接口 | 用途 |
|---|---|
| `POST /api/auth/register`、`POST /api/auth/login`、`POST /api/auth/logout`、`GET /api/auth/me` | 注册、登录、登出、当前账号 |
| `GET /api/users`、`PATCH /api/users/{id}` | 账号列表（仅管理员）、停用/启用与重置密码 |
| `GET/POST /api/taxonomy`、`DELETE /api/taxonomy/{kind}/{id}` | 分类读取、逐级或整组创建、删除（kind 支持 school/subject/term/phase，有题需 `force=true`；写操作仅管理员） |
| `GET/POST/DELETE /api/questions`、`PATCH/DELETE /api/questions/{id}` | 检索、新增、按范围清空（需 `force=true`）、编辑、删除；写操作仅管理员 |
| `POST /api/questions/copy` | 跨范围复制题目（仅管理员）；目标范围重复题干跳过，不复制进度、错题与模拟记录 |
| `GET /api/quiz` | 范围、题型、数量、模式抽题 |
| `POST /api/progress`、`GET /api/progress/summary` | 服务端判分 / 问答自评、进度 |
| `GET /api/wrong-questions`、`POST /api/wrong-questions/{id}/mastered` | 错题、掌握状态切换 |
| `GET/POST /api/simulations`、`GET/DELETE /api/simulations/{id}` | 交卷、历史、详情、删除 |
| `POST /api/import`、`GET /api/export` | 导入、JSON 导出（仅管理员） |
| `GET /api/backup`、`POST /api/restore` | SQLite 完整备份；恢复只替换题库与分类（仅管理员） |
| `GET /api/stats`、`GET /api/health` | 学习统计、健康检查 |

## Docker 部署

```bash
cd frontend && npm ci && npm run build && cd ..
cd docker
cp .env.example .env   # 填写 openssl rand -hex 32 生成的 APP_TOKEN
# 已有 docker/.env 时直接编辑，勿覆盖现有配置
docker compose up -d --build
```

访问 `http://<host>:8080`。前端路由由 FastAPI 回退到 `index.html`，直接访问或刷新 `/quiz` 等路径可用。

数据卷为 `docker/data/`，与本地开发的 `data/` 独立；Linux 宿主目录须可由容器 UID 1000 写入。迁移已有数据时直接替换挂载的 SQLite 文件；`/api/restore` 只导入题库与分类，不会带来账号和学习数据。镜像不含 TLS，可通过现有 Nginx / SLB 提供 HTTPS；局域网 HTTP 仅用于可信网络。认证失败按直接连接地址限流，反代处可按真实客户端地址补充限流。

依赖默认从 PyPI 下载；可在 `docker/.env` 设置可信 HTTPS `PIP_INDEX_URL`，再执行 `docker compose --progress=plain build`。

## 配置与测试

| 环境变量 | 默认 / 说明 |
|---|---|
| `APP_TOKEN` | 必填；也是管理员账号 `admin` 的初始密码，可作为管理员登录入口 |
| `ADMIN_NAME` | `admin`；首次启动创建的管理员账号名 |
| `REGISTRATION_OPEN` | `1`；设为 `0` 关闭自助注册 |
| `SESSION_DAYS` | `30`；登录会话有效期（天） |
| `DATABASE_PATH` | `data/exam.db` |
| `UPLOAD_MAX_MB` | `10` |
| `SEARCH_LIMIT` | API 默认 `50`，界面每页 `20` |
| `PIP_INDEX_URL` | Docker 构建默认 `https://pypi.org/simple` |

```bash
cd backend && .venv/bin/python -m pytest -q
cd ../frontend && npm test && npm run build
```

设计与验证细节见 [架构文档](docs/架构与开发文档.md)、[融合设计](docs/superpowers/specs/2026-11-17-quizmaster-fusion-design.md)及[实施记录](docs/superpowers/plans/2026-11-17-quizmaster-fusion.md)。

## License

MIT
