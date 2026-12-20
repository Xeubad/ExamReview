# ExamReview · 复习与刷题

个人考试复习平台，融合 QuizMaster 的刷题、模拟测试和题库管理功能。Vue 3 + Vue Router、FastAPI + SQLite，多人账号登录（名字 + 密码，管理员与成员分权），Docker 单容器部署。

## 功能与页面

| 页面 | 路径 | 功能 |
|---|---|---|
| 复习 | `/` | 学校 → 科目 → 学期 → 阶段选择，多关键词检索题干、答案及选项，安全高亮、代码展示、隐藏答案背题、分页 |
| 刷题 | `/quiz` | 问答、填空、编程与操作、单选、多选、判断；随机、顺序、未做、错题四种抽题方式；答题卡、前后跳转、键盘操作、即时判分、主观题自评、结果回顾 |
| 模拟 | `/simulation` | 客观题抽题、限时作答、刷新续考、到期交卷、失败重试、成绩历史和逐题快照 |
| 错题本 | `/wrong` | 自动收录错题、按题型筛选、标记或取消掌握、错题练习、范围内进度统计 |
| 管理 | `/manage` | 题目增删改、勾选跨范围复制、按范围清空、JSON/CSV/XLSX 导入、JSON/HTML/文本粘贴预览、导出、分类管理、账号列表、完整备份与题库恢复、学习统计；仅管理员可见 |

单选和判断题选择后立即判分；答对后可自动下一题。多选需提交。问答、填空、编程与操作题可先输入答案，再对照参考答案和解析自行评价。草稿保留到本轮结束，服务器只记录自评结果。选择「全部」可一次练完整个范围。刷题支持数字 1–8 / A–H 选项、左右键翻题、多选回车提交；输入控件获得焦点时不触发快捷键。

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

首次启动时，脚本会在不存在根目录 `.env` 时按模板生成配置。打开 `http://127.0.0.1:5173`，用账号文件里的名字和密码登录（见下方「账号与登录」）；局域网设备可访问启动日志中的 Network 地址。前端监听局域网，后端仅监听本机，经 Vite 代理访问。按 `Ctrl+C` 同时停止两个服务，启动前确保 8000 和 5173 端口可用。

全新空库默认只建一个默认学校；设置 `SEED_DEFAULT_TAXONOMY=1` 才会额外生成 5 个示例科目（各带 2026-2027-1 / 2026-2027-2 两个学期、期中/期末两个阶段，都是 0 题）。示例分类可在「管理 → 分类管理」里改名或删除，不影响题库里的真实题目。

### 手动分别启动（开发模式）

```bash
# 终端 1：后端 API，监听 127.0.0.1:8000
# 首次执行；已有 .env 请直接编辑，勿覆盖
cp .env.example .env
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

## 账号与登录

账号和密码存在一个 JSON 文件里：登录时读取，注册时追加写回；也可以直接编辑这个文件：

```json
{
  "users": [
    { "name": "admin", "password": "admin" },
    { "name": "jing", "password": "admin" }
  ]
}
```

- 文件位置：与数据库同目录的 `users.json`（默认 `data/users.json`，随 `DATABASE_PATH` 一起移动）。文件缺失或格式写错时启动直接报错并指出原因。
- 登录页可以注册新账号：名字唯一、密码至少 6 位；注册成功自动登录，并把名字和密码写进 `users.json`。管理员名（`ADMIN_NAME`，默认 `admin`）不能通过注册占用。
- 加账号、改密码也可以直接编辑这个文件，**保存即生效，不用重启**；文件里的新名字第一次登录时自动建库内账号，角色为成员。
- 名字等于 `ADMIN_NAME`（默认 `admin`）的账号是管理员，其余都是成员。数据库 `users` 表只保留 id、角色和停用状态，用来关联学习数据和签发会话，密码不再入库。
- 密码是明文存放，文件权限和数据库一样需要自己保管（`data/` 已在 `.gitignore` 里）。注册接口是公开入口，放到公网前请用 HTTPS 并限制访问范围。
- 管理页「账号」面板只读，展示每个账号的角色和累计作答情况。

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

- `type`：`qa` / `fill` / `code` / `single` / `multiple` / `judgment`；省略时按字段推断，没有选项时为问答。
- 问答、填空、编程与操作题必须有非空 `answer`，不能带选项。客观题必须有 2–8 个选项和有效 `answer_ids`；单选和判断恰好一个正确答案。判断未给选项时自动补 A=对、B=错。
- 客观题未显式提供 `answer_ids` 时，会从 `answerText` / `answer` / `答案` 自动映射：选项 id（`B`）、选项文本（`传输层`）、字母前缀（`A. 传输层`、`（A）传输层`、`选A`）、多选连写（`AC`、`A、C`、`A. 甲；C. 丙`）；判断题支持 正确/错误/√/×/对/错/T/F/是/否。答案可带「答案：/正确答案：/参考答案：」前缀。文本必须唯一命中选项，歧义或无法映射时整批报错；显式 `answer_ids` 始终优先。
- 题干里直接写「( ) A. 甲 B. 乙 C. 丙」的内联选项会自动拆成结构化选项；题型写「新增单选题」「新增判断题」时忽略「新增」。标明选择题但既没有 `options` 也拆不出内联选项时，保留题干和答案按问答导入。
- 兼容 QuizMaster 的 `content`、`options[{id,text}]`、`answerOptionIds`、`answerText`，也可从选项的 `is_correct` 推导答案。
- CSV / XLSX 首行使用 `stem,answer` 或 `题目,答案`，客观题增加 `type,options,answer_ids`；数组单元格用 JSON。XLSX 读取第一个工作表。
- 管理页支持粘贴 JSON，以及按「1. 题干 / A. 选项 / 答案：AC」排列的 HTML 或文本；预览后再导入。AI 输出常见的外层 Markdown 代码围栏（```json … ```）会自动剥离。文本解析用于提取题目和答案，不单独保存解析字段。
- 单次最多 20000 条，文件默认最大 10 MB。除全空 CSV/XLSX 行外，非法题目使整批失败；标准导入不会静默漏行。题干规范化后在**同一科目、学期、阶段内**去重，重复计入跳过，同一题干可存在于不同范围。
- 导入响应为 `{imported, skipped, total, skipped_items, mode, created}`；`skipped_items` 提供跳过题目的序号、题干前 80 字符与原因（最多 50 条），`mode` 为 `school` / `scope`，`created` 是按学校导入时新建的分类节点数。界面与 `scripts/import_bank.py` 均会显示明细。
- 分类：按当前范围导入时用 `subject_id / term_id / phase_id`；按学校导入（带 `school_id`）时用文件里每题的 `subject / term / phase`，在当前学校下匹配或新建分类，不需要先选范围。按学校导出的 JSON 带顶层 `school` 和每题分类，可直接导回本校或导入另一学校；按范围/全库导出也带这些字段，旧导入会忽略。未指定学校时归入「默认学校」，旧三参数调用保持兼容。

## 现有数据升级

v0.6 首次启动自动给旧表补充 `type/options/answer_ids/revision`，原题保留为 `qa`，不从原有问答猜测选项。v0.7 起题干唯一键改为（题干哈希, 科目, 学期, 阶段）复合索引，启动时在事务内重建 `questions` 表，保留题目 id、进度与模拟快照，并做外键完整性检查。v0.8 新增学校顶层：旧库启动时在关闭外键的事务内重建 `subjects` 表（`school_id NOT NULL`），存量科目全部归入「默认学校」，科目级唯一变为（学校, 科目名），学期/阶段/题目/进度/模拟原样保留。v0.9 为 `question_progress` 补充 `known/flagged/last_reviewed_at` 三列，旧库启动时逐列 `ALTER TABLE` 补齐，原有答题进度与掌握状态原样保留。v0.10 引入多人账号：旧库启动时在关闭外键的事务内重建 `question_progress`（主键改为 user_id + question_id）与 `practice_daily`（user_id + day），并给 `simulations` 补 `user_id`，**存量进度、每日统计与模拟成绩全部归给管理员账号**，之后每个人的学习数据各自独立。账号密码来自 `data/users.json`（见「账号与登录」），启动时把库内 `users.password_hash` 清空。迁移幂等；升级前请先备份 SQLite 文件或下载备份。

完整备份包含题库、分类、账号、答题进度、掌握状态、每日活动和模拟成绩快照，可用于整体兜底。**恢复只替换题库与分类**：先验证结构、题型和引用关系，再在事务内按 id 对齐——备份里没有的题目会被删除（这些题目的学习进度随题目一起消失），备份里有的题目被覆盖或新增；账号、其余题目的进度与模拟成绩一律不动，备份里的进度与成绩也不会导入。旧版仅含四张题库表的备份同样可以恢复。**恢复前建议先下载当前备份。**

删除题目或分类会删除对应学习进度，历史模拟快照仍保留原题文本；删除成绩不撤销已累计的练习进度。最近七天活动按 UTC 日期累计作答次数，包含模拟交卷。

原 QuizMaster 的 5 道演示题仅作为 `backend/tests/fixtures/quizmaster.json` 导入兼容夹具，不导入正式题库。其未实现的知识库路由没有迁入。

## 导入题包

运行时从 SQLite（默认 `data/exam.db`）读取题目和进度。`imports/` 下的 JSON 题包可独立分发，每题自带科目、学期、阶段和题型，`explanation` 可保存解析与答案来源。

管理员进入「管理 → 导入」，选择按学校导入，选定目标学校后上传题包。系统自动建立缺少的分类，同范围同题干会跳过，已有题目的答案和题型以库中内容为准。

- `2026-2027-1-期末-golang.json` 216 题、`2026-2027-1-期末-web.json` 225 题、`2026-2027-1-期末-数据库原理及应用.json` 63 题、`2026-2027-1-期末-计算机网络.json` 143 题。数据库卷补拟的选项、补充答案、Go 推导答案及计算机网络单选推导答案已在解析中标明。
- `2026-2027-1-期中.json` 共 200 题，golang 133 题、web 67 题。

也可在项目根目录执行以下命令，将 `1` 换为目标学校 ID。整理新资料时可参考 `scripts/analyze_prompt.md`。

```bash
backend/.venv/bin/python scripts/import_bank.py --school-id 1 imports/*.json
```

## API

除健康检查、登录和注册外均需 `Authorization: Bearer <会话 token>`（登录返回）；交互文档在 `/docs`。

| 接口 | 用途 |
|---|---|
| `POST /api/auth/register` | 注册新账号（密码至少 6 位，写入 `users.json` 并直接返回会话） |
| `POST /api/auth/login`、`POST /api/auth/logout`、`GET /api/auth/me` | 登录、登出、当前账号 |
| `GET /api/users` | 账号列表（仅管理员，只读） |
| `GET/POST /api/taxonomy`、`DELETE /api/taxonomy/{kind}/{id}` | 分类读取、逐级或整组创建、删除（kind 支持 school/subject/term/phase，有题需 `force=true`；写操作仅管理员） |
| `PATCH /api/taxonomy/{kind}/{id}` | 分类改名（仅管理员；kind 支持 schools/subjects/terms/phases；空名 400、同级重名 409、不存在 404） |
| `GET/POST/DELETE /api/questions`、`PATCH/DELETE /api/questions/{id}` | 检索、新增、按范围清空（需 `force=true`）、编辑、删除；写操作仅管理员 |
| `POST /api/questions/copy` | 跨范围复制题目（仅管理员）；目标范围重复题干跳过，不复制进度、错题与模拟记录 |
| `GET /api/quiz` | 范围、题型、数量、模式抽题 |
| `POST /api/progress`、`GET /api/progress/summary` | 服务端判分 / 主观题自评、进度 |
| `GET /api/wrong-questions`、`POST /api/wrong-questions/{id}/mastered` | 错题、掌握状态切换 |
| `GET/POST /api/simulations`、`GET/DELETE /api/simulations/{id}` | 交卷、历史、详情、删除 |
| `POST /api/import`、`GET /api/export` | 导入、JSON 导出（仅管理员）；导出支持按当前学校 `school_id`、按范围三参数或全库，按学校导出带每题分类 |
| `GET /api/backup`、`POST /api/restore` | SQLite 完整备份；恢复只替换题库与分类（仅管理员） |
| `GET /api/stats`、`GET /api/health` | 学习统计、健康检查 |

## Docker 部署

镜像由 GitHub Actions 在测试通过后自动构建并推送到 GHCR：
`ghcr.io/xeubad/examreview`（`main` 打 `latest`，`v*` 标签打版本号，另带 commit 标签）。
前端已在 Docker 多阶段构建中编译，VPS 不需要安装 Node 或提前执行 `npm run build`。

### 首次部署

```bash
git clone https://github.com/Xeubad/ExamReview.git && cd ExamReview
cd docker
cp .env.example .env   # 按需调整端口、上传上限、镜像标签等
# 首次部署先放账号文件（已有则跳过，改里面的账号密码即可）
mkdir -p data && printf '{\n  "users": [\n    { "name": "admin", "password": "改成强密码" }\n  ]\n}\n' > data/users.json
docker compose pull && docker compose up -d
```

访问 `http://<host>:8080`。前端路由由 FastAPI 回退到 `index.html`，直接访问或刷新 `/quiz` 等路径可用。

数据卷为 `docker/data/`，与本地开发的 `data/` 独立；Linux 宿主目录须可由容器 UID 1000 写入。卷里要有 `users.json`（与 `exam.db` 同目录），否则容器启动即报错。迁移已有数据时直接替换挂载的 SQLite 文件；`/api/restore` 只导入题库与分类，不会带来账号和学习数据。镜像不含 TLS，可通过现有 Nginx / SLB 提供 HTTPS；局域网 HTTP 仅用于可信网络。认证失败按直接连接地址限流，反代处可按真实客户端地址补充限流。

依赖默认从 PyPI 下载；可在 `docker/.env` 设置可信 HTTPS `PIP_INDEX_URL`，再执行 `docker compose --progress=plain build`。

### VPS 一键更新与回滚

服务器只需安装 `git` 和 Docker Compose v2。把仓库拉到 VPS 后，后续修改只要推送到 `main`，等 Actions 测试并推送新镜像完成，然后在服务器执行：

```bash
scripts/update.sh
```

脚本依次执行：检查工作区没有已跟踪改动 → 用 SQLite 在线备份 API 生成恢复/更新前快照 → `git pull --ff-only` → 拉取 `EXAM_IMAGE:EXAM_IMAGE_TAG` → `docker compose up -d` → 等待容器健康检查。任一步失败会打印日志，并自动把上一镜像重新打回当前 tag、重启回滚。

- `scripts/update.sh --build`：不拉 GHCR，在当前服务器本地构建镜像（离线或改了代码但未走 CI 时使用）。
- `scripts/update.sh --no-git`：跳过 `git pull`，只重新拉镜像/重建并重启。
- 没有推送新镜像前执行脚本，会重新部署当前 tag；需要更新版本时先确认 Actions 已成功或手动提升 `EXAM_IMAGE_TAG`。
- GHCR 镜像若被设为私有，先在服务器 `docker login ghcr.io`；公开仓库的公开包可匿名拉取。
- 回滚也可手动执行：`docker tag <旧镜像ID> ghcr.io/xeubad/examreview:latest && docker compose up -d`（在 `docker/` 目录内）。

更新或恢复前自动生成的数据库快照位于 `docker/data/backups/`，默认最多保留最近 10 份且不超过 30 天，但始终保留最新一份；可通过 `BACKUP_KEEP_COUNT`、`BACKUP_MAX_AGE_DAYS` 调整。页面左上角的版本标签会显示当前版本，并定期检查 GitHub Release/Tag 是否有新版本；`GITHUB_REPO` 可改检查目标，置空可关闭检查。检查不阻塞页面，GitHub 不可达时只在提示中显示失败，不影响刷题。

**安全提示：** 不要把 `docker/data/`、`data/`、题库 JSON（`imports/`）和 `.env`/`docker/.env` 提交到仓库；公开仓库只包含代码与部署配置。

## 独立可执行文件

不想装 Python/Node 或 Docker 时，可以把后端和前端打进一个文件夹，拷到同架构的机器上直接运行：

```bash
scripts/build-binary.sh mac    # macOS（Apple 芯片），产物 dist-bin/macos-arm64/ExamReview/
scripts/build-binary.sh linux  # Linux x86_64，用 Docker 构建，产物 dist-bin/linux-x86_64/ExamReview/
scripts/build-binary.sh all    # 两个都打
```

运行：

```bash
cd dist-bin/macos-arm64/ExamReview    # Linux 换成 linux-x86_64
./ExamReview                          # 默认 http://127.0.0.1:8000
./ExamReview --port 8080              # 指定端口（-p 8080、-port 8080 也行）
./ExamReview --help                   # 查看参数
```

首次启动会在程序旁边建 `data/`，生成 `exam.db` 和 `users.json`，管理员密码打印在终端且只显示一次；之后改密码直接编辑 `users.json`。把已有的 `data/`（含 `exam.db`、`users.json`）拷到同目录即可接着用。端口以命令行 `--port` 为准，其次读 `PORT` 环境变量；监听地址用 `HOST=0.0.0.0` 开放（在容器里运行必须这样）。程序目录不可写时，用 `DATABASE_PATH=/somewhere/exam.db` 把数据放到别处。

Linux 版在 Debian 11（glibc 2.31）上构建，目标系统需 glibc ≥ 2.31（Ubuntu 20.04+、Debian 11+、RHEL 9+）。macOS 版按构建机的 CPU 架构产出，Intel Mac 需在 x86_64 环境另建。二进制未签名：本机构建可直接运行，拷贝或下载后在 macOS 上可能被 Gatekeeper 拦，右键打开或在「隐私与安全性」里放行。

## 配置与测试

| 环境变量 | 默认 / 说明 |
|---|---|
| `ADMIN_NAME` | `admin`；账号文件里这个名字的账号是管理员 |
| `SESSION_DAYS` | `30`；登录会话有效期（天） |
| `DATABASE_PATH` | `data/exam.db`；账号文件固定为同目录的 `users.json` |
| `UPLOAD_MAX_MB` | `10` |
| `SEARCH_LIMIT` | API 默认 `50`，界面每页 `20` |
| `SEED_DEFAULT_TAXONOMY` | `0`；空库只建默认学校，设 `1` 才生成 5 个示例科目和两个学期 |
| `HOST` | `127.0.0.1`；独立可执行文件的监听地址 |
| `PORT` | `8000`；独立可执行文件端口，命令行 `--port` 优先 |
| `PIP_INDEX_URL` | Docker 构建默认 `https://pypi.org/simple` |
| `EXAM_IMAGE` / `EXAM_IMAGE_TAG` | Docker 使用的镜像与标签，默认 `ghcr.io/xeubad/examreview:latest` |
| `BACKUP_KEEP_COUNT` | `10`；自动快照最多保留份数（最新一份始终保留） |
| `BACKUP_MAX_AGE_DAYS` | `30`；自动快照最长保留天数 |
| `GITHUB_REPO` | `Xeubad/ExamReview`；页面更新检查查询的仓库，置空关闭 |
| `UPDATE_CHECK_TTL_SECONDS` | `600`；更新检查成功结果缓存秒数 |
| `UPDATE_CHECK_TIMEOUT_SECONDS` | `5`；更新检查请求 GitHub 的超时秒数 |
| `GITHUB_TOKEN` | 可选；GitHub API 匿名限流时配置只读 token，不要授予额外权限 |

```bash
cd backend && .venv/bin/python -m pytest -q
cd ../frontend && npm test && npm run build
```

设计与验证细节见 [架构文档](docs/架构与开发文档.md)、[融合设计](docs/superpowers/specs/2026-11-17-quizmaster-fusion-design.md)及[实施记录](docs/superpowers/plans/2026-11-17-quizmaster-fusion.md)。

## License

MIT
