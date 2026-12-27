# ExamReview · 复习与刷题

个人考试复习平台，融合 QuizMaster 的刷题、模拟测试和题库管理功能。Vue 3 + Vue Router、FastAPI + SQLite，多人账号登录（名字 + 密码，管理员与成员分权），Docker Compose 部署（主应用容器 + 宿主机更新服务）。

## 功能与页面

| 页面 | 路径 | 功能 |
|---|---|---|
| 复习 | `/` | 学校 → 学年 → 课程 → 公共题库/班级 → 阶段选择，多关键词检索题干、答案及选项，安全高亮、代码展示、隐藏答案背题、分页 |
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

全新空库默认只建一个默认学校；设置 `SEED_DEFAULT_TAXONOMY=1` 才会额外生成示例分类：2026-2027-1 / 2026-2027-2 两个学年，每个学年 5 个示例课程，每门课程带公共题库分支和期中/期末两个阶段，都是 0 题。示例分类可在「管理 → 分类管理」里改名或删除，不影响题库里的真实题目。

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

账号和密码存在一个 JSON 文件里：登录时读取，注册时追加写回；也可以直接编辑这个文件。下面只是字段格式示例，`<...>` 是必须替换的占位符，不要原样使用：

```json
{
  "users": [
    { "name": "admin", "password": "<随机强密码>" },
    { "name": "jing", "password": "<随机强密码>" }
  ]
}
```

- 文件位置：与数据库同目录的 `users.json`（默认 `data/users.json`，随 `DATABASE_PATH` 一起移动）。文件缺失或格式写错时启动直接报错并指出原因。
- 登录页可以注册新账号：名字唯一、密码至少 6 位；注册成功自动登录，并把名字和密码写进 `users.json`。管理员名（`ADMIN_NAME`，默认 `admin`）不能通过注册占用。
- 加账号、改密码也可以直接编辑这个文件，**保存即生效，不用重启**；文件里的新名字第一次登录时自动建库内账号，角色为成员。
- 名字等于 `ADMIN_NAME`（默认 `admin`）的账号是管理员，其余都是成员。数据库 `users` 表只保留 id、角色和停用状态，用来关联学习数据和签发会话，密码不再入库。
- 密码是明文存放，务必把 `users.json` 权限设为 `600`、数据目录设为 `700`（Docker 部署命令已包含）；注册接口是公开入口，放到公网前请用 HTTPS 并限制访问范围。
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
- 单次最多 20000 条，文件默认最大 10 MB。除全空 CSV/XLSX 行外，非法题目使整批失败；标准导入不会静默漏行。题干规范化后在**同一学年、同一课程下的公共题库/班级分支、同一阶段内**去重，重复计入跳过，同一题干可存在于不同范围。
- 导入响应为 `{imported, skipped, total, skipped_items, mode, created}`；`skipped_items` 提供跳过题目的序号、题干前 80 字符与原因（最多 50 条），`mode` 为 `school` / `scope`，`created` 是按学校导入时新建的分类节点数。界面与 `scripts/import_bank.py` 均会显示明细。
- 分类：按当前范围导入时用 `branch_id / year_id / phase_id`；按学校导入（带 `school_id`）时用文件里每题的 `year / course / phase`（可选 `class`，或在请求中给 `class_id`），在当前学校下匹配或新建学年、课程、公共题库/班级分支和阶段，不需要先选范围。兼容旧字段别名 `subject / term`。按学校导出的 JSON 带顶层 `school` 和每题 `year / course / class / phase`，可直接导回本校或导入另一学校；按范围/全库导出也带这些字段。

## 现有数据升级

v0.6 首次启动自动给旧表补充 `type/options/answer_ids/revision`，原题保留为 `qa`，不从原有问答猜测选项。v0.7 起题干唯一键改为（题干哈希, 科目, 学期, 阶段）复合索引，启动时在事务内重建 `questions` 表，保留题目 id、进度与模拟快照，并做外键完整性检查。v0.8 新增学校顶层：旧库启动时在关闭外键的事务内重建 `subjects` 表（`school_id NOT NULL`），存量科目全部归入「默认学校」，科目级唯一变为（学校, 科目名），学期/阶段/题目/进度/模拟原样保留。v0.9 为 `question_progress` 补充 `known/flagged/last_reviewed_at` 三列，旧库启动时逐列 `ALTER TABLE` 补齐，原有答题进度与掌握状态原样保留。v0.10 引入多人账号：旧库启动时在关闭外键的事务内重建 `question_progress`（主键改为 user_id + question_id）与 `practice_daily`（user_id + day），并给 `simulations` 补 `user_id`，**存量进度、每日统计与模拟成绩全部归给管理员账号**，之后每个人的学习数据各自独立。账号密码来自 `data/users.json`（见「账号与登录」），启动时把库内 `users.password_hash` 清空。v0.20 分类层级重构为「学校 → 学年 → 课程 → 公共题库/班级 → 阶段」：旧 `terms` 按（学校, 名称）合并为学年，旧 `subjects` 按（学年, 名称）合并为课程，旧的公共/班级科目成为课程下的分支（班级引用原班级），旧 `phases` 挂到分支下；旧题 id、媒体、学习进度与模拟快照保留，旧模拟的学年/分支/阶段按映射更新，旧 `subjects/terms` 表在迁移完成后删除。旧备份恢复同样做兼容转换。迁移幂等；升级前请先备份 SQLite 文件或下载备份。

完整备份包含题库、分类、账号、答题进度、掌握状态、每日活动和模拟成绩快照，可用于整体兜底。**恢复只替换题库与分类**：先验证结构、题型和引用关系，再在事务内按 id 对齐——备份里没有的题目会被删除（这些题目的学习进度随题目一起消失），备份里有的题目被覆盖或新增；账号、其余题目的进度与模拟成绩一律不动，备份里的进度与成绩也不会导入。旧版仅含四张题库表的备份同样可以恢复。**恢复前建议先下载当前备份。**

删除题目或分类会删除对应学习进度，历史模拟快照仍保留原题文本；删除成绩不撤销已累计的练习进度。最近七天活动按 UTC 日期累计作答次数，包含模拟交卷。

原 QuizMaster 的 5 道演示题仅作为 `backend/tests/fixtures/quizmaster.json` 导入兼容夹具，不导入正式题库。其未实现的知识库路由没有迁入。

## 导入题包

运行时从 SQLite（默认 `data/exam.db`）读取题目和进度。`imports/` 下的 JSON 题包可独立分发，每题自带课程、学年、阶段和题型（旧 `subject / term` 字段仍兼容），`explanation` 可保存解析与答案来源。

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
| `GET/POST /api/taxonomy`、`DELETE /api/taxonomy/{kind}/{id}` | 分类读取、逐级创建、删除（kind 支持 school/class/year/course/branch/phase，有题需 `force=true`，班级被分支引用时禁止删除；写操作仅管理员） |
| `PATCH /api/taxonomy/{kind}/{id}` | 分类改名（仅管理员；kind 支持 schools/classes/years/courses/phases；空名 400、同级重名 409、不存在 404） |
| `PATCH /api/taxonomy/{kind}/{id}/move` | 分类移动（课程/分支换上级、阶段换分支；仅限同校，子树与学习记录一起移动；冲突 409） |
| `PATCH /api/taxonomy/{kind}/{id}/order` | 同级上移/下移（学年/课程/分支/阶段；`direction=up|down`） |
| `GET/POST/DELETE /api/questions`、`PATCH/DELETE /api/questions/{id}` | 检索、新增、按范围清空（需 `force=true`）、编辑、删除；写操作仅管理员 |
| `POST /api/questions/copy` | 跨范围复制题目（仅管理员）；目标范围重复题干跳过，不复制进度、错题与模拟记录 |
| `GET /api/quiz` | 范围、题型、数量、模式抽题 |
| `POST /api/progress`、`GET /api/progress/summary` | 服务端判分 / 主观题自评、进度 |
| `GET /api/wrong-questions`、`POST /api/wrong-questions/{id}/mastered` | 错题、掌握状态切换 |
| `GET/POST /api/simulations`、`GET/DELETE /api/simulations/{id}` | 交卷、历史、详情、删除 |
| `POST /api/import`、`GET /api/export` | 导入、JSON 导出（仅管理员）；导出支持按当前学校 `school_id`、按范围三参数或全库，按学校导出带每题分类 |
| `GET /api/backup`、`POST /api/restore` | SQLite 完整备份；恢复只替换题库与分类（仅管理员） |
| `GET /api/update/check`、`GET /api/update/status` | 检查 GitHub 标签是否有新版本、查看更新服务与更新进度（需登录） |
| `POST /api/update/apply` | 提交一键更新请求（仅管理员，需要宿主机更新服务在线） |
| `GET /api/stats`、`GET /api/health` | 学习统计、健康检查 |

## Docker 部署

镜像由 GitHub Actions 在测试通过后自动构建并推送到 GHCR：
`ghcr.io/xeubad/examreview`（`main` 打 `latest`，`v*` 标签打版本号，另带 commit 标签）。
项目只使用 GitHub 软件包（GHCR），不创建 GitHub Release。前端已在 Docker 多阶段构建中编译，VPS 不需要安装 Node 或提前执行 `npm run build`，也不需要克隆仓库。

### 一键安装（推荐）

在一台全新的 Linux VPS 上执行下面的命令即可，无需预先安装 Docker、Node 或 Python，也不需要克隆仓库；系统需要运行 systemd（主流 Linux VPS 默认提供）：

```bash
curl -fsSL https://raw.githubusercontent.com/Xeubad/ExamReview/main/scripts/install.sh -o /tmp/examreview-install.sh
sudo bash /tmp/examreview-install.sh
```

脚本会依次完成：

1. 检测系统；缺少 Docker 或 Docker Compose v2 时使用 Docker 官方安装脚本安装并启动 Docker；缺少 Python 3.8+ 时自动安装，供宿主机更新服务使用；
2. 创建 `/opt/examreview` 目录，刷新 `docker/compose.yaml`，下载宿主机更新脚本 `updater/host_updater.py`，并在缺失时创建 `.env`；
3. 首次安装时生成 `admin` 账号和随机管理员密码，设置 `data/` 权限；重复运行脚本会保留已有账号、数据和 `.env`，不会重置密码；
4. 如果 `EXAM_PORT`（默认 `8080`）被占用，自动寻找下一个空闲端口并写回 `.env`；启动过程中若端口再次冲突也会自动重试；
5. 从 GHCR 拉取主应用镜像，启动 `exam` 服务，并清理旧版遗留的 `exam-review-updater` 容器；
6. 安装、启用并启动宿主机 systemd 服务 `examreview-updater`，等待主应用健康检查通过；
7. 在已启用的 `ufw` / `firewalld` 中自动放行端口（云厂商安全组仍需自行放行）。

安装完成后脚本会打印访问地址以及 `admin` 的初始密码。**初始密码只显示一次，请立即保存**；如果已有 `data/users.json`，脚本会保留现有账号。

可以通过环境变量自定义安装行为，例如：

```bash
sudo INSTALL_DIR=/opt/examreview EXAM_PORT=8080 EXAM_IMAGE_TAG=latest bash /tmp/examreview-install.sh
```

脚本需要 root 权限，目前面向 Linux（Debian/Ubuntu、RHEL/CentOS/Rocky/Fedora 等）。服务器无法访问 `get.docker.com` 或 GitHub 时，请先手动安装 Docker 与 Compose，再按下方手动部署步骤操作。

### 手动部署（可选）

如果不使用安装脚本，服务器需要 Docker、Docker Compose v2、systemd 和 Python 3.8+。从空目录开始，在 VPS 上执行：

```bash
# 1. 创建部署目录，并进入目录
sudo mkdir -p /opt/examreview/docker
cd /opt/examreview/docker

# 2. 下载部署配置（使用 GHCR 镜像，不需要 git clone）
sudo curl -fsSL https://raw.githubusercontent.com/Xeubad/ExamReview/main/docker/compose.yaml -o compose.yaml
sudo curl -fsSL https://raw.githubusercontent.com/Xeubad/ExamReview/main/docker/.env.example -o .env

# 3. 按需编辑端口、EXAM_DEPLOY_DIR、上传上限等
sudo nano .env

# 4. 创建数据目录和账号文件（现场生成随机管理员密码）
sudo mkdir -p data/update data/backups
ADMIN_PASSWORD="$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | cut -c1-32)"
sudo tee data/users.json >/dev/null <<EOF
{
  "users": [
    { "name": "admin", "password": "${ADMIN_PASSWORD}" }
  ]
}
EOF
echo "管理员账号：admin"
echo "管理员初始密码（只显示一次，请立即保存）：${ADMIN_PASSWORD}"
unset ADMIN_PASSWORD

# 5. 数据目录和账号文件权限（容器内 UID 1000 可写，其他用户不可读）
sudo chown -R 1000:1000 data
sudo chmod 700 data
sudo chmod 600 data/users.json
sudo chown 1000:1000 data/update data/backups
sudo chmod 775 data/update data/backups

# 6. 拉取 GHCR 镜像并启动主应用（compose 只包含 exam 服务）
sudo docker compose pull
sudo docker compose up -d

# 7. 注册宿主机更新服务（页面一键更新需要；服务以 root 运行，不进入主应用容器）
sudo mkdir -p /opt/examreview/updater
sudo curl -fsSL https://raw.githubusercontent.com/Xeubad/ExamReview/main/scripts/host_updater.py -o /opt/examreview/updater/host_updater.py
sudo chmod 755 /opt/examreview/updater/host_updater.py
sudo tee /etc/systemd/system/examreview-updater.service >/dev/null <<'EOF'
[Unit]
Description=ExamReview host update agent
After=docker.service network-online.target
Wants=network-online.target
Requires=docker.service

[Service]
Type=simple
User=root
Environment=EXAM_DEPLOY_DIR=/opt/examreview
Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=/usr/bin/python3 /opt/examreview/updater/host_updater.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now examreview-updater
```

如果 `python3` 不在 `/usr/bin/python3`，或部署目录不是 `/opt/examreview`，请同步修改 unit 里的 `ExecStart` 和 `EXAM_DEPLOY_DIR`；也可以直接重跑一键安装脚本自动生成。访问 `http://<host>:8080`（默认 `EXAM_PORT=8080`）。前端路由由 FastAPI 回退到 `index.html`，直接访问或刷新 `/quiz` 等路径可用。如果服务器已安装 docker 组权限，可以去掉上面的 `sudo`。

compose 只启动一个服务：

- `exam`：主应用，以 UID 1000 的非 root 用户运行，只挂载数据卷，不接触 Docker，也不挂载 Docker socket。

平台内一键更新由宿主机 systemd 服务 `examreview-updater`（`/opt/examreview/updater/host_updater.py`）执行，它读取 `docker/data/update/` 下的共享控制文件，直接调用宿主机上的 `docker compose`。`docker/.env` 里的 `EXAM_DEPLOY_DIR` 必须与实际部署目录一致。可以用 `systemctl status examreview-updater` 查看状态、用 `journalctl -u examreview-updater -f` 查看日志。

数据卷为 `docker/data/`，与本地开发的 `data/` 独立。卷里要有 `users.json`（与 `exam.db` 同目录），否则主应用启动即报错；Linux 宿主目录必须可由容器 UID 1000 写入，上面的 `chown -R 1000:1000 data` 已处理。迁移已有数据时直接替换挂载的 SQLite 文件；`/api/restore` 只导入题库与分类，不会带来账号和学习数据。镜像不含 TLS，可通过现有 Nginx / SLB 提供 HTTPS；局域网 HTTP 仅用于可信网络。认证失败按直接连接地址限流，反代处可按真实客户端地址补充限流。

### 平台内一键更新

页面左上角的版本标签会定期检查 GitHub 标签（对应 GHCR 软件包）。发现新版本后，管理员打开面板点击「立即更新到 vX.Y.Z」，平台会：

1. 写入更新请求，页面显示排队、备份、拉取和重启进度；
2. 宿主机更新服务在 `exam` 容器内以 UID 1000 执行 SQLite 在线备份 API，生成 `data/backups/pre-update-<时间>.db`；
3. 在宿主机部署目录执行 `docker compose pull exam` 拉取 GHCR 镜像；
4. 记录旧镜像后执行 `docker compose up -d --remove-orphans exam`，重新读取 `.env` 并重建主应用容器；
5. 等待健康检查；任一步失败时把旧镜像重新打回当前 tag 并强制重建回滚；
6. 成功后页面自动刷新，并显示实际运行版本。

- 按钮只在管理员且宿主机 `examreview-updater` 心跳正常时出现；更新期间服务会短暂重启，页面会继续轮询，恢复后自动刷新。
- 从 v0.12.3 及更早版本迁移时，旧版更新代理运行在 `updater` 容器中且缺少 Docker CLI。升级到 v0.13.0 后需要重新执行一次一键安装命令（会保留已有 `.env`、数据和账号）：脚本会刷新 `compose.yaml`、移除旧 `updater` 容器并安装宿主机 systemd 服务。只拉取主应用镜像（只重建 `exam`）不会完成这次迁移。
- 自动更新要求 `.env` 保持 `EXAM_IMAGE_TAG=latest`（默认）。`v*` 标签构建时会同时更新 `latest`；如果固定为某个旧版本号，更新服务仍会按旧 tag 拉取，无法升级，需要改 `.env` 后手动执行 `cd /opt/examreview/docker && sudo docker compose pull exam && sudo docker compose up -d exam`。
- GHCR 镜像若为私有，先在宿主机以 root 执行 `docker login ghcr.io`（例如 `sudo docker login ghcr.io`），凭据需对 `examreview-updater` 服务可见；公开仓库的公开包可匿名拉取。
- 不需要平台内更新时，可以停止宿主机服务：`sudo systemctl disable --now examreview-updater`；页面会提示未启用自动更新。也可以使用仓库里的 `scripts/update.sh`（需要 git 克隆，非本文推荐方式）。
- 宿主机 `examreview-updater` 服务以 root 运行，可直接操作 Docker 和部署目录，请只在可信的 VPS 上启用，并限制平台管理员账号。

更新或恢复前自动生成的数据库快照位于 `docker/data/backups/`，默认最多保留最近 10 份且不超过 30 天，但始终保留最新一份；可通过 `BACKUP_KEEP_COUNT`、`BACKUP_MAX_AGE_DAYS` 调整。页面左上角的版本标签会显示当前版本，并检查 GitHub 标签是否有新版本；`GITHUB_REPO` 可改检查目标，置空可关闭检查。检查不阻塞页面，GitHub 不可达时只在提示中显示失败，不影响刷题。

**安全提示：** 不要使用示例或占位符密码，不要把 `docker/data/`、`data/`、题库 JSON（`imports/`）和 `.env`/`docker/.env` 提交到仓库；公开仓库只包含代码与部署配置。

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
| `SEED_DEFAULT_TAXONOMY` | `0`；空库只建默认学校，设 `1` 才生成两个学年、每学年 5 个示例课程及示例分支/阶段 |
| `HOST` | `127.0.0.1`；独立可执行文件的监听地址 |
| `PORT` | `8000`；独立可执行文件端口，命令行 `--port` 优先 |
| `PIP_INDEX_URL` | Docker 构建默认 `https://pypi.org/simple` |
| `EXAM_IMAGE` / `EXAM_IMAGE_TAG` | Docker 使用的镜像与标签，默认 `ghcr.io/xeubad/examreview:latest` |
| `EXAM_PORT` | Docker 对外端口，默认 `8080` |
| `EXAM_DEPLOY_DIR` | 部署目录绝对路径，默认 `/opt/examreview`；宿主机 `examreview-updater` 服务据此定位 `docker/compose.yaml` 和 `.env` |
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
