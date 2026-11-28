# AI 题库导入韧性实施计划（2026-11-28）

状态：待执行
范围：A1 答案归一、A2 围栏/Markdown 解析、A3 范围感知去重与复制
依据：2026-11-28 全项目分析中实测到的三个导入缺口

## 1. 问题证据

| 编号 | 实测现象 | 根因位置 |
|---|---|---|
| A1 | `coerce_row` 对判断题 `answer:"正确"`、`"√"`，单选 `answer:"传输层"`、`"A. 传输层"` 全部抛「正确答案不在选项中」 | `backend/app/services/questions.py:55` 只认选项 id；前端 `frontend/src/lib/htmlImport.js:41` 却支持文本/别名，两条导入路不一致 |
| A2 | 粘贴 ` ```json … ``` ` 后 `parseQuizText` 返回 0 题；Markdown `**答案：**`、`- 1.` 前缀不识别 | `frontend/src/views/panels/ImportPanel.vue:56` 只认首字符 `{`/`[`；`htmlImport.js:24` 的逐行正则不含 Markdown 标记 |
| A3 | 题干唯一键 `stem_hash` 全表唯一（`backend/app/db.py:52`），同题导入到"期末"阶段被静默跳过，只回一个数字 | `backend/app/services/importer.py:45` 哈希不含范围；`import_rows` 只返回 imported/skipped 计数 |

当前正式库：250 题（200 qa + 34 single + 16 judgment），进度/模拟为空；迁移影响面小。

## 2. 目标与非目标

### 目标

1. 文件导入（JSON/CSV/XLSX）与粘贴导入对常见 AI 答案写法（文本、别名、带前缀、Markdown）产出一致结果。
2. 同一道题可以存在于不同阶段（期中/期末各一份），同范围内仍严格去重。
3. 导入结果能回答"哪些题被跳过、为什么"。
4. 提供"把已有题复制到其他阶段"，避免用户为了期末重新导入或手工重建。

### 非目标

- 不做题目与范围多对多（跨阶段共享同一份进度）。复制后的进度独立，这是本计划的明确语义。
- 不做 AI 答案正确性校验、自动改写答案、自动抓题。
- 不做导入批次表/按批次回滚（另立需求）。
- 不改变 `stem_hash` 算法（仍是题干归一化哈希），保证旧备份恢复校验不变。

## 3. 关键决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 去重粒度 | 唯一键改为 `(stem_hash, subject_id, term_id, phase_id)` | 改动限于 questions 表；备份恢复、导入、检索链路不变；跨阶段进度独立符合"各阶段分别复习" |
| 迁移方式 | 重建 questions 表（SQLite 无法删除列级 UNIQUE） | 一次性做对；事务内 DDL 可回滚；迁移前后校验 `foreign_key_check` |
| 答案归一位置 | 只放 `services/importer.py`（文件导入专用） | 手工新增/编辑与备份恢复仍严格按 `answer_ids` 校验，避免把模糊匹配引入写接口 |
| 复制语义 | 新 id、新 revision，不复制进度与错题 | 期末重新练，统计独立；避免"复制后掌握状态凭空出现" |
| Markdown 清洗 | 只在代码围栏外生效，保留围栏行 | 题干里的 ``` 代码块是既有展示能力，不能被剥掉 |

## 4. 任务分解

依赖关系：T1/T2/T3 相互独立，可先做；T4 是 T5/T6 的前置；T6 依赖 T4 的复合唯一键。

### T0 基线与备份（S）

- [x] 记录基线：`cd backend && .venv/bin/python -m pytest -q`（33 项）、`cd frontend && npm test`（27 项）、`npm run build`。→ 全部通过（2026-11-28）。
- [x] 复制 `data/exam.db` 到 `data/exam.db.bak-2026-11-28`，确认 250 题、分类树、索引完整。→ integrity ok，250 题，missing revisions 0，sha256 前缀 cd6c0fbc7eaf7163。
- [x] 基线失败项先记录，不混入本计划。→ 无失败，仅 1 条第三方 warning。

验收：三项基线全部通过或已有失败被单独记录。

### T1 A2 前端：剥代码围栏 + Markdown 清洗（S）

改动文件：

- `frontend/src/lib/htmlImport.js`
- `frontend/src/views/panels/ImportPanel.vue`
- `frontend/src/lib/htmlImport.test.js`

步骤：

1. 新增导出纯函数 `stripCodeFence(text)`：trim 后若整体匹配 `^```[A-Za-z]*\s*\n([\s\S]*?)\n?```$`，返回内部文本；否则原样返回。支持围栏在首尾有空白。
2. `ImportPanel.parsePasted` 先 `stripCodeFence(pasted)` 再判断 JSON/文本；JSON.parse 失败时错误信息包含原始异常原因（当前已包含）。
3. `parseQuizText` 增加逐行清洗 `cleanMarkdownLine`：
   - 行以 ``` 开头：切换 `inFence`，行本身保留（题干代码块依赖它渲染）。
   - `inFence` 内：原样返回。
   - 围栏外：去行首 `>\s?`、`#{1,6}\s+`、`[-*+]\s+`，去成对 `**` / `__`。
4. 清洗后仍走现有状态机（题号/选项/答案/解析）。`**答案：A**` 清洗为 `答案：A` 后可被 `ANSWER_LINE` 命中。

测试（node --test）：

- [x] 整段 fenced JSON 被剥离并可 JSON.parse。
- [x] `**答案：A**`、`- 1. 题干`、`> A. 选项` 解析出正确题型与答案。
- [x] 围栏内代码原样保留（` ```css … ``` ` 不丢行、不被去前缀）。
- [x] 非 fenced 普通文本行为不变（现有用例全部保留）。

验收：粘贴一段带 ```json 围栏、加粗答案、列表前缀的 AI 输出 → 预览显示题数与答案正确。

结果（2026-11-28）：前端 31/31 测试通过、构建通过；隔离库浏览器实测——粘贴 fenced JSON 预览「识别 2 题，跳过 0」，粘贴 Markdown 列表/引用/加粗样例预览「识别 1 题」且题型为 single、题干已去除标记。

### T2 A2 后端：文件内容剥围栏（S）

改动文件：

- `backend/app/services/importer.py`
- `backend/tests/test_quiz.py`

步骤：

1. 新增 `strip_json_fence(text: str) -> str`，规则与前端一致。
2. `parse_json` 入口先剥离；剥离后仍要求 `{questions:[...]}` 或顶层数组。
3. 错误信息保持"第 N 条题目…"格式。

测试：

- [x] 上传/解析带围栏的 `.json` 文本成功，题数、题型、答案正确。
- [x] 不带围栏行为不变。
- [x] 围栏内是数组、对象两种形态都覆盖。

验收：用户把 AI 输出直接存成 `.json`（含围栏）上传不再报解析失败。

结果（2026-11-28）：`parse_json` 入口先 `strip_json_fence`；新增 `test_parse_json_strips_code_fence`（对象/数组/无围栏/未闭合围栏）与 `test_fenced_json_upload_imports_questions`（经 /api/import 上传 fenced .json，'single' + 'judgment' 各 1 题，答案 A）；后端 35/35 通过。

### T3 A1 答案归一（M）

改动文件：

- `backend/app/services/importer.py`
- `backend/tests/test_quiz.py`

步骤：

1. 新增 `_answer_to_ids(raw, options, qtype) -> list[str]`，仅在 `coerce_row` 的 "无 answer_ids" 分支调用（替换现有 128–130 行的直接拆分）：
   - 先用现有 `_parse_answer_ids` 拆分（支持 `A、C`、`A,C`、JSON 数组）。
   - 直接 id 命中：全部 token 都是合法选项 id → 返回（大小写归一）。
   - 判断题语义：token 去尾标点后在 {对, 正确, √, ✓, T, TRUE, 是} → 选项文本为"对/正确/是"的 id，找不到则 A；{错, 错误, ×, ✗, F, FALSE, 否} → 同理，fallback B。
   - 前缀剥离：`A. 传输层`、`(A)`、`A、传输层`、`选A` → 提取字母 A，并校验剩余文本与 A 选项文本一致或为空；不一致则以文本匹配结果为准。
   - 文本匹配：对每个选项去空白后比较，顺序为「完全相等 → 答案包含选项文本 → 选项文本包含答案」，命中唯一选项才采纳；多命中抛 `QuestionError("答案「…」同时匹配多个选项，请使用 answer_ids")`。
   - 多选：逐 token 匹配后合并去重；任一 token 无法匹配则整体报错。
   - 最终无法匹配：抛 `QuestionError("无法将答案「…」映射到选项，请核对选项文本或改用 answer_ids")`。
2. 保持 `normalize_question` / `_clean_answer_ids` 严格不变；手工 API、备份恢复行为不变。
3. 与前端 `parseAnswerIds` 做一张行为对照（写入测试注释）：判断别名、文本包含、多选拆分三处必须一致。

测试（参数化）：

- [x] 判断题：正确/错误/√/×/对/错/T/F/是/否 → A/B 或对应自定义选项文本。
- [x] 单选：`传输层`、`A`、`A. 传输层`、`（A）传输层`、`选A` → 正确 id。
- [x] 多选：`A、C`、`AC`、`A. 甲；C. 丙` → ["A","C"]。
- [x] 歧义：`以上都对` 同时包含多个选项文本 → 明确报错。
- [x] 显式 `answer_ids` 非法 → 仍按原严格错误。
- [x] 端到端：构造 JSON/CSV 各一份包含上述写法，导入后逐题断言 `answer_ids` 与派生 `answer`。

验收：上一轮实测的 4 个失败用例全部变为成功，且 33 项后端测试无回归。

结果（2026-11-28）：`coerce_row` 无 `answer_ids` 分支改用 `_answer_to_ids`（token 直取 id → 连续字母展开 → 判断题别名 → 字母前缀剥离 → 文本三级匹配，歧义/无法映射明确报错）；判断题无选项时接受 A/B。新增 8 组测试共 34 例，后端 69/69 通过；「正确」「√」「传输层」「A. 传输层」4 个失败用例均转为成功，显式 `answer_ids` 仍走严格校验。

### T4 A3 数据模型：范围感知唯一键（L，高风险）

改动文件：

- `backend/app/db.py`
- `backend/tests/test_quiz.py`

步骤：

1. 新库 SCHEMA：`questions.stem_hash` 去掉列级 `UNIQUE`，改为普通 `TEXT`；不在 SCHEMA 内建复合索引（统一放 `_migrate`）。
2. `_migrate` 末尾统一 `CREATE UNIQUE INDEX IF NOT EXISTS uq_question_scope_stem ON questions(stem_hash, subject_id, term_id, phase_id)`。
3. 增加 `_rebuild_questions_for_scoped_unique(conn)`：
   - 检测旧约束：遍历 `PRAGMA index_list(questions)` 中 `unique=1` 的索引，用 `PRAGMA index_info(name)` 判断列集合是否恰为 `{stem_hash}`。没有则直接返回（新库/已迁移库幂等）。
   - `conn.commit()` 后 `PRAGMA foreign_keys=OFF`。
   - 事务内：`CREATE TABLE questions_new`（显式列出 id、subject_id、term_id、phase_id、stem、answer、type、options、answer_ids、stem_hash、created_at、revision）→ `INSERT … SELECT` → `DROP TABLE questions` → `RENAME TO questions` → 重建 `idx_scope`、复合唯一索引。
   - 提交后 `PRAGMA foreign_key_check` 必须为空，`PRAGMA foreign_keys=ON` 在 finally 中恢复。
   - 任何异常 `rollback` 并抛出；事务性 DDL 保证旧表原样保留。
4. `_migrate` 顺序：补列（type/options/answer_ids）→ 补 revision 列 → 重建（若需）→ 回填 revision → simulations.submission_id → 建 `idx_question_type` 与复合唯一索引。
5. `services/questions.py:insert_question` 冲突目标改为 `ON CONFLICT(stem_hash, subject_id, term_id, phase_id) DO NOTHING`。
6. `backend/app/routers/questions.py:update_question` 行为不变（重算 hash 后同范围冲突仍 409）。

测试：

- [x] 扩展 `test_init_db_upgrades_old_schema`：造旧 schema（单列 UNIQUE）+ 题目 + 进度 + 模拟快照 → `init_db()` 两次；断言表结构只有复合唯一索引、题目 id/字段/进度/快照全部保留、`foreign_key_check` 为空。
- [x] 导入同题干到两个不同 phase → 均成功；同 phase 重复 → 跳过。
- [x] 编辑某题题干为另一范围内已存在题干 → 允许；同范围重复 → 409。
- [x] 备份往返：新库备份含跨范围同题干 → 恢复成功；旧备份（单列 UNIQUE 时代）仍能恢复。
- [x] 并发/幂等：连续两次 `init_db()` 不重复重建。

验收：旧库升级后 250 题计数、分类 id、进度、模拟快照逐行一致；跨阶段同题可入库。

回滚：T4 执行前必须完成 T0 备份；迁移失败自动回滚，不产生半成品表。

结果（2026-11-28）：新库去掉列级 UNIQUE，`_migrate` 末尾建 `uq_question_scope_stem`；`_rebuild_questions_for_scoped_unique` 按 12 步流程重建并在提交前做 `foreign_key_check`（失败即回滚，保证不提交坏库）；`insert_question` 冲突目标改为四列。正式库副本实测：7/13/24 分类、250 题、进度/模拟/每日统计逐行一致，唯一索引只剩复合索引，外键检查为空，跨阶段同题插入成功、同阶段插入被拒；后端 72/72 通过。

### T5 A3 跳过明细（M）

改动文件：

- `backend/app/services/importer.py`
- `backend/app/routers/import_.py`
- `scripts/import_dir.py`
- `frontend/src/views/panels/ImportPanel.vue`
- `backend/tests/test_quiz.py`

步骤：

1. `import_rows` 返回 `(imported, skipped, skipped_items)`，`skipped_items` 为 `[{index, stem, reason}]`：
   - index 为解析后的题目序号（1 起）；stem 截断 80 字符；reason 固定文案"同一范围内已存在相同题干"。
   - 兼容调用点：`routers/import_.py`、`scripts/import_dir.py`、测试中的解包全部同步（grep 确认无遗漏）。
2. `/api/import` 响应增加 `skipped_items`（最多 50 条）与原有 imported/skipped/total。
3. 前端导入结果区展示：`导入 X，跳过 Y` + 可折叠列表（序号 + 题干），说明"跳过的题已在当前范围存在"。
4. 粘贴预览的 JSON 路径同样把重复预检结果（如有）显示出来；不新增后端预检接口。

测试：

- [x] 同范围重复 3 条 → imported/skipped 正确、skipped_items 序号与题干正确。
- [x] 不同范围同题干 → 不再出现在 skipped_items（配合 T4）。
- [x] API 响应字段契约测试。

验收：导入后能直接看到"跳过了哪几道"，不再只有一个数字。

结果（2026-11-28）：`import_rows` 返回 `(imported, skipped, skipped_items)`（index 1 起、stem 截断 80、reason 固定文案）；`/api/import` 增加 `skipped_items`（最多 50 条）；`scripts/import_dir.py` 同步解包并打印前 5 条明细；导入面板结果区增加可折叠跳过列表，粘贴 JSON 预览增加段内重复预检（纯前端，不新增接口）。新增 3 条测试（序号/题干/原因、跨范围不误报 + 50 条上限、80 字符截断），后端 75/75 通过；隔离库浏览器实测预览「其中 1 条题干重复」、导入「共 3 条：导入 2，跳过 1」且明细显示「第 2 题：…」。

### T6 A3 跨范围复制（M）

改动文件：

- `backend/app/schemas.py`（`CopyQuestionsIn`）
- `backend/app/routers/questions.py`
- `backend/app/services/questions.py`（复用 normalize/insert，必要时提供 `clone_question`）
- `frontend/src/api.js`
- `frontend/src/components/QuestionAdminList.vue`
- `frontend/src/views/ManageView.vue`（如操作条需要）
- `backend/tests/test_quiz.py`

步骤：

1. 后端 `POST /api/questions/copy`：
   - body：`{question_ids: [int], subject_id, term_id, phase_id}`，ids 去重、1–200 条。
   - 校验目标 scope 存在；任一源 id 不存在 → 404 整体失败（不静默）。
   - 对每题用源行重新 `normalize_question`（保证 answer 与选项一致）后 `insert_question` 到目标；同目标重复 → 计入 skipped。
   - 返回 `{copied, skipped, skipped_items}`；复制不携带进度、错题、模拟记录。
2. 前端管理页：
   - 列表行加复选框，表头全选当前页；分页/切范围时清空选择。
   - 操作条显示"已选 N 题 · 复制到…"；展开目标科目/学期/阶段三个下拉（基于 store.taxonomy，独立于全局 ScopePicker）。
   - 确认后调用 API，toast 显示"复制 N 题，跳过 M 题（目标范围已存在）"；刷新列表与分类计数。
   - 视觉遵循现有管理端：无动画、宽行、硬校验（目标未选齐时按钮禁用）。

测试：

- [x] 复制到空范围成功且 revision 为新值、进度为空。
- [x] 复制到已有同题干范围 → skipped_items 正确。
- [x] 目标 scope 不匹配/不存在 → 400；源 id 缺失 → 404。
- [x] 跨科目复制允许（单用户场景），分类计数正确。
- [x] 复制 200 条上限、去重重复 id。

验收：把期中 10 题复制到期末阶段后，期末范围可检索、可刷题、进度独立；同题再导入不会重复。

结果（2026-11-28）：`POST /api/questions/copy` 去重保序、1–200 条（Pydantic 422）；目标 scope 不匹配 400、任一源 id 缺失整体 404 且不落库；逐题从源行重新 `normalize_question` 后 `insert_question`，同目标重复计入 `skipped_items`（index 为请求内序号、截断 80、上限 50），复制体为新 id/new revision，无进度/错题/模拟记录。前端管理列表增加行复选框与「全选当前页」，分页/切范围/重载清空选择；选中后出现「已选 N 题 · 复制到…」操作条，目标三下拉独立于全局 ScopePicker、级联重置、未选齐时按钮禁用，成功后 toast 并刷新列表与分类计数。新增 5 条测试，后端 80/80 通过，前端 31/31 + 构建通过；隔离库浏览器实测：期中 4 题（问答/单选/多选/判断）全选复制到期末 → toast「已复制 4 题」、计数 4→8、期末可检索可抽题、进度汇总为 0 而期中保留 2 次作答与 1 道错题；重复复制 → 「复制 0 题，跳过 4 题（目标范围已存在）」；期末再导入同题干 → 2 题全部跳过。

### T7 文档与总验收（S）

- [x] README：题库格式补充"文本答案自动映射规则"；去重说明改为"同一范围内题干去重"；API 表新增 copy；导入响应字段。
- [x] CHANGELOG 增加 0.7.0（或 Unreleased）：修复导入兼容、范围去重、跳过明细、复制。
- [x] `docs/架构与开发文档.md` 增加"十八、导入韧性与范围去重"：复合唯一键、迁移重建、复制语义。
- [x] 全量回归：后端 pytest、前端 npm test、npm run build。
- [x] 浏览器手工走查（正式库副本 + 临时 token）：
  1. 粘贴带围栏+加粗+列表的 AI 输出 → 预览/导入成功。
  2. 文件导入 4 种答案写法 → 全部成功且答案正确。
  3. 同一题干导入期中、期末 → 两个范围都能搜到；同范围重复 → 明细列出。
  4. 管理页勾选复制到另一阶段 → 成功、进度为空。
  5. 旧库副本升级 → 题数/进度/模拟不变；备份下载与恢复往返。
  6. 320px/375px：复制操作条与跳过明细不横向溢出。

结果（2026-11-28）：README/CHANGELOG 0.7.0/架构文档第十八节完成，回归 80 后端 + 31 前端 + Vite 构建（50 模块、423ms）+ `git diff --check` 全绿；正式库副本两次 `init_db()` 逐表一致（7/13/24/250），全局唯一索引替换为复合 `uq_question_scope_stem`，无空 revision，`foreign_key_check` 为空。隔离演示库（正式库快照 + 临时 token）浏览器走查 6 项全过：围栏粘贴导入 2 题；4 种答案写法文件导入 4 题映射正确；同题干跨期中/期末各 1 题、同范围重复导入 `导入 0，跳过 4` 并列出明细；勾选 4 题复制到期末 toast「已复制 4 题」、期末 1→5、复制体无进度且源题错题保留；备份下载（249,856 字节、quick_check ok）与 UI 恢复往返（标记题被覆盖、7/5 与学习数据/复合索引保留）；320/375px 复制条与跳过明细 `scrollWidth === clientWidth` 无溢出。手工构造的不合规模拟快照（qa + NULL options）被恢复校验拒绝，符合「模拟只收客观题」约束。已知小问题：ImportPanel 的 result/error 在切换范围后未重置（提示层，不影响数据）。详见 [docs/verification/2026-11-28-import-resilience.md](../../verification/2026-11-28-import-resilience.md)。

## 5. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 重建 questions 表触发级联删进度 | 学习数据丢失 | 事务内 `foreign_keys=OFF` + `foreign_key_check` + T0 备份 + 迁移测试覆盖进度与快照 |
| SQLite RENAME 对子表外键的行为差异 | 进度/快照外键失效 | 迁移后 `PRAGMA foreign_key_check` 必须为空，否则回滚 |
| 文本答案匹配误判 | 答案错误入库 | 只在唯一匹配时采纳；歧义明确报错；显式 answer_ids 永远优先 |
| Markdown 清洗误伤题干 | 内容失真 | 只在围栏外清洗；只用现有测试 + 新增围栏用例锁定行为 |
| 复制产生重复内容 | 题库噪声 | 目标范围唯一约束兜底；结果返回跳过明细；不复制进度 |
| 前端选择状态跨页错位 | 复制错题 | 分页/切范围清空选择；复制请求携带显式 id 列表，后端校验存在性 |

## 6. 执行顺序

1. T0 基线（必须）
2. T1 → T2 → T3（低风险，立即解决"题库进不来"）
3. T4（备份后执行，单独验收）
4. T5 → T6（依赖 T4）
5. T7 文档与总验收

每完成一个任务更新本文件的复选框，并在 `docs/verification/` 留验收记录（沿用 2026-11-17 格式）。

## 7. 完成定义

- A1/A2 实测失败用例全部翻绿，且前后端对同一输入结果一致。
- 同一题干可在不同阶段共存，同范围去重规则不变。
- 导入结果包含跳过明细；管理页支持跨阶段复制。
- 后端 33+ 项、前端 27+ 项测试通过，构建通过；旧库升级与备份恢复验证通过。