# QuizMaster 融合设计（2026-11-17）

> 状态：已确认并实施（2026-11-17）；最终实现调整见文末
> 关联：`docs/架构与开发文档.md`（v0.5 约束被本设计解除）

## 1. 意图

ExamReview 是「问答库 + 检索 + 背题」，QuizMaster 是「选项题库 + 刷题 + 模拟测试」。
用户要求把 QuizMaster 完整并入 ExamReview，并补齐它缺失的能力：数据落库、题目管理、
答题记录、错题本、模拟测试历史、导入导出、测试。

## 2. 目标

1. `questions` 支持四种题型：`qa`（问答，现有 200 题）、`single`、`multiple`、`judgment`。
2. 五个页面：复习 `/`、刷题 `/quiz`、模拟测试 `/simulation`、错题本 `/wrong`、题库管理 `/manage`。
3. 答题记录、错题本、模拟成绩全部落 SQLite，刷新/换设备不丢。
4. 管理页支持：筛选、编辑、新增、删除、JSON/HTML/CSV/XLSX 导入、JSON 导出、分类管理、备份/恢复。
5. 保留现有检索、背题、分页、token、Docker 部署与全部既有测试。
6. 后端 pytest、前端 node 测试覆盖新逻辑。

## 3. 非目标 / 反目标

- 不做多用户、排行榜、云端同步、在线考试防作弊。
- 不引入 UI 组件库、CSS 框架、Pinia、状态库。
- 不抓取外部题库，不自动改答案。
- 反目标：为了「像 QuizMaster」而牺牲现有可访问性、把答案渲染成 `v-html`、或让问答题被迫变成选择题。

## 4. 约束

- 现有数据不能丢：迁移后 200 题仍可检索、背题、备份。
- 旧备份（无新列）必须可恢复。
- 单用户 Bearer token + 反代后按真实 IP 限流的现状不变。
- 正文 ≥16px、320px 无横向溢出、命中高亮不得执行 HTML。
- MIT、单容器、SQLite WAL。

## 5. 方案对比

| 方案 | 做法 | 取舍 |
|---|---|---|
| **A 单表 JSON 扩展（选定）** | `questions` 加 `type`/`options`/`answer_ids` 三列（可空），选项存 JSON | 迁移最小，检索/备份/去重沿用一条链路；选项不能跨题引用（不需要） |
| B 独立 `question_options` 表 | 选项规范化建表 | 关系更「正」，但导入、检索、备份、恢复、导出都要双表事务，收益为零 |
| C 只融合交互壳 | 题库仍是问答，刷题只是翻转卡 | 丢失 QuizMaster 核心（点选项判定、多选、模拟计分），不满足「完整融合」 |

选定 A 的理由：本项目题库规模 ≤ 数万题，选项只服务单题；JSON 列的写入校验集中在
`services/questions.py`，可保证与 B 方案同等的数据正确性，却只改一次 schema。

## 6. 数据模型与迁移

```sql
ALTER TABLE questions ADD COLUMN type TEXT NOT NULL DEFAULT 'qa';
ALTER TABLE questions ADD COLUMN options TEXT;      -- JSON: [{"id":"A","text":"..."}]
ALTER TABLE questions ADD COLUMN answer_ids TEXT;   -- JSON: ["A","C"]，qa 为 NULL
```

迁移在 `init_db()` 内用 `PRAGMA table_info(questions)` 判断后逐列 `ALTER`，幂等。
存量行：`type='qa'`、`options/answer_ids=NULL`。`answer` 列保留且 NOT NULL：
选项题的 `answer` 由服务端派生为 `A、C`（人读、可检索、备份自洽）。

新表：

```sql
CREATE TABLE question_progress (
  question_id     INTEGER PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
  attempts        INTEGER NOT NULL DEFAULT 0,
  correct         INTEGER NOT NULL DEFAULT 0,
  wrong           INTEGER NOT NULL DEFAULT 0,
  last_correct    INTEGER,          -- 1/0，NULL 表示未作答
  mastered        INTEGER NOT NULL DEFAULT 0,
  last_answered_at TEXT
);

CREATE TABLE simulations (
  id INTEGER PRIMARY KEY,
  subject_id INTEGER NOT NULL, term_id INTEGER NOT NULL, phase_id INTEGER NOT NULL,
  total INTEGER NOT NULL, correct_count INTEGER NOT NULL,
  score INTEGER NOT NULL, duration_seconds INTEGER NOT NULL,
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE simulation_items (
  id INTEGER PRIMARY KEY,
  simulation_id INTEGER NOT NULL REFERENCES simulations(id) ON DELETE CASCADE,
  question_id INTEGER,               -- 允许题目删除后留 NULL
  stem TEXT NOT NULL, options TEXT, answer_ids TEXT,   -- 快照，历史可回看
  answer_ids_given TEXT, is_correct INTEGER NOT NULL,  -- NULL 表示未作答
  type TEXT NOT NULL
);
```

错题本不另建表：`question_progress.wrong > 0 AND mastered = 0` 即未掌握错题；
「标记已掌握」写 `mastered=1`，再次答错时服务端自动清零。

## 7. 后端接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/questions` | 增加 `type` 过滤；返回 options/answer_ids；命中范围含选项文本 |
| POST | `/api/questions` | body 扩展 `type/options/answer_ids`；服务端校验并派生 answer |
| PATCH | `/api/questions/{id}` | 编辑题干/答案/选项/题型；重算 stem_hash，重复 409 |
| DELETE | `/api/questions/{id}` | 现有，级联 progress |
| GET | `/api/quiz` | 范围 + `types` + `count` + `mode=random\|sequential\|wrong\|unseen` 抽题 |
| POST | `/api/progress` | 提交单题作答；选项题服务端判分，问答题自评 |
| GET | `/api/progress/summary` | 范围统计：作答/正确/错误/正确率/掌握数，按题型 |
| GET | `/api/wrong-questions` | 错题列表（分页、可按题型过滤） |
| POST | `/api/wrong-questions/{id}/mastered` | 标记/取消掌握 |
| POST | `/api/simulations` | 交卷：服务端按题库判分、写快照、返回逐题结果 |
| GET | `/api/simulations` | 历史列表（最近 N 次） |
| GET | `/api/simulations/{id}` | 详情（逐题快照与对错） |
| DELETE | `/api/simulations/{id}` | 删除一次记录 |
| GET | `/api/stats` | 题库/作答/模拟/近 7 天汇总 |
| GET | `/api/export` | 范围或全库导出 JSON（与导入同格式） |
| DELETE | `/api/taxonomy/{kind}/{id}` | kind=subjects/terms/phases；有题且未 force → 409 |

校验规则（`services/questions.py`）：
- 选项 2–8 个，id 唯一、1–4 字符，文本 1–500 字符；
- `answer_ids` 非空且 ⊆ 选项 id；`single`/`judgment` 恰好 1 个，`multiple` ≥1；
- `judgment` 无选项时自动补 `A=对 / B=错`；
- `qa` 必须 `answer` 非空，且不得带选项；
- 题干 1–5000 字符；导入单文件行数上限 20000。

导入兼容：QuizMaster 格式（`content/options[{id,text}]/answerText/answerOptionIds`）、
平台格式（`stem/answer/type/options/answer_ids`）、旧问答格式二列；CSV/XLSX 增加可选
`type/options/answer_ids` 列（单元格为 JSON），缺省仍按问答导入。

备份/恢复：导出表增加新列；恢复时若备份缺新列，按 `qa/NULL/NULL` 补齐，其余校验不变。

## 8. 前端

- 路由：`vue-router`（唯一新增运行时依赖，`createWebHistory`）；后端对未知路径回退
  `index.html`，Docker/局域网刷新可用。
- 状态：`src/store.js` 用 `reactive` 单例（token、taxonomy、当前范围、上次范围持久化），
  不引入 Pinia。
- 页面：
  - `/` 复习：现有单页原样迁入 `ReviewView`，另加「练这组题」入口跳刷题；
  - `/quiz`：范围+题型+数量+模式（随机/顺序/错题/未做）→ 题号侧栏、选项判定、
    问答自评、上一题/下一题、键盘 ←/→、进度与本次正确率、提交后写 progress；
  - `/simulation`：设置 → 倒计时（`deadline` 存 localStorage，刷新可恢复）→ 答题卡 →
    交卷确认 → 成绩页（逐题回看）→ 历史列表；
  - `/wrong`：统计卡片 + 错题列表 + 标记掌握 + 「练这组错题」；
  - `/manage`：题目列表（筛选/分页/编辑/删除）、新增（题型联动）、粘贴 JSON / 粘贴 HTML /
    上传文件导入、导出 JSON、科目/学期/阶段管理、备份下载与恢复。
- 复用：`QuestionText`（安全高亮 + 代码块）、`text.js` 纯函数；新增 `quiz.js`
  （判分/比较/计时格式化）与 `htmlImport.js`（纯文本解析，可 node 测试）。
- 视觉：沿用现有纸白+墨绿的安静排版，不搬 QuizMaster 的金色渐变；手机单列，桌面双栏
  （侧栏/正文）仅在刷题与模拟页启用。

## 9. 安全

- 全部题目文本走 Vue 文本插值/`QuestionText`，禁止 `v-html`（修掉 QuizMaster 的 XSS）。
- 服务端判分以库内 `answer_ids` 为准；客户端不参与「记不记分」的决定。
- 导入内容仍按文本处理；HTML 解析在浏览器完成、只产出纯文本草稿，提交后服务端再校验。
- 新增接口统一挂 `require_token`；分页/数量上限防止大响应。

## 10. 测试

后端（pytest）：迁移幂等与旧库升级、选项题校验（各种非法组合）、QuizMaster 格式导入、
CSV 选项列导入、检索命中选项文本、抽题四种模式、progress 判分与错题流转、模拟交卷判分与
快照/历史、stats、编辑冲突、分类删除 409/force、旧备份恢复、导出往返。

前端（node --test）：`gradeAnswer`（单选/多选/判断/问答、乱序、重复、非法输入）、
`htmlImport.parseQuizHtml`（题目/选项/答案/多选标记、脏 HTML、无题可解析）、
计时格式化、范围/题型参数序列化。

手工验证：`scripts/dev.sh` 起服务，桌面 + 375px 浏览器走完五个页面与刷新恢复；
`npm run build`、Docker 构建冒烟。

## 11. 交付

- 更新 `README.md`、`CHANGELOG.md`、`docs/架构与开发文档.md`（新增「十七、QuizMaster 融合」，
  注明 v0.5「只有问答」约束作废）。
- 融合验证通过后按用户决定删除 `../QuizMaster` 整个目录（用户已确认删除）。
- 现有 `data/exam.db` 先备份再迁移；保留备份文件用于回滚。

## 实施调整与验收

最终实现增加 `questions.revision`、`simulations.submission_id` 与 `practice_daily`，分别解决旧卷误判、重复交卷和重复练习历史统计。完整备份包含所有学习表；逐级分类协议兼容旧三层一次创建。模拟 API 混入问答时只统计客观题，全问答拒绝。草稿仅在当前浏览器恢复，已提交成绩在服务器。源项目知识库页面没有实现，不迁入悬空路由。

[实施记录](../plans/2026-11-17-quizmaster-fusion.md) · [验收记录](../../verification/2026-11-17-quizmaster-fusion.md)
