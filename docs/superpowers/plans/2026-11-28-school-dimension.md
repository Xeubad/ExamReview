# 学校维度实施计划（2026-11-28）

状态：已完成（2026-11-28）
范围：分类树新增「学校」顶层，贯穿数据模型、迁移、分类 API、前端级联、导入脚本、备份恢复与文档
依据：用户指出题目管理端未区分学校；原始目标为「不同学校不同学期不同科目的背题刷题」

## 1. 问题证据

| 现象 | 位置 |
|---|---|
| 分类只有 科目 → 学期 → 阶段，无学校；`subjects.name` 全库唯一，两个学校的「计算机网络」无法共存 | `backend/app/db.py:23-26` |
| 分类树接口只认 subject/term/phase，创建/删除均按三级实现 | `backend/app/routers/questions.py:24-28`、`45-77`、`80-103` |
| 请求模型 `TaxonomyIn` / `TaxonomyNodeIn` 种类固定为三档 | `backend/app/schemas.py:50-59` |
| 前端 scope 只有三级，localStorage 不存学校；范围选择器三级按钮 | `frontend/src/store.js:7-23`、`84-94`；`frontend/src/components/ScopePicker.vue:14-55` |
| 管理端分类树三级、复制目标三下拉 | `frontend/src/views/panels/TaxonomyPanel.vue:87-99`、`114-139`；`frontend/src/components/QuestionAdminList.vue:26-39` |
| 导入脚本按 `<学期>/<科目>/<阶段>/题库.json` 映射 | `scripts/import_dir.py:5-6`、`63-72` |
| 备份恢复只认 `subjects(id,name)`，无 schools 概念 | `backend/app/routers/backup.py:23-30`、`66-172` |
| 旧库迁移测试（v0.5 结构）不含学校 | `backend/tests/test_quiz.py:333-354`、`376-448`、`449-503` |

基线：后端 80 项、前端 31 项测试通过；正式库 250 题、7 科目 / 13 学期 / 24 阶段；进度、模拟与每日统计当前为空（迁移测试用夹具覆盖非空场景）。当前未提交的改动只有 README 启动命令（与本计划无关，执行前先提交或确认其归属）。

## 2. 目标与非目标

### 目标

1. 分类树变为 **学校 → 科目 → 学期 → 阶段**；同校内科目名唯一，不同学校可存在同名科目、学期、阶段与题干，数据完全隔离。
2. 正式库迁移：全部旧分类归入「默认学校」，题目 id、进度、模拟快照、每日统计逐行不变；迁移幂等。
3. 分类 API、管理端所有级联（范围选择、复制目标、分类管理、导入范围标签）呈现学校。
4. 备份恢复同时支持新备份（含 schools 表）与旧备份（无 schools/school_id），旧备份恢复为默认学校。
5. 导入脚本支持新四段目录 `题库源/<学校>/<学期>/<科目>/<阶段>/题库.json`，并兼容现有三段目录（归默认学校）。

### 非目标

- 不做跨校共享题目实体或共享进度（跨校复制是两份独立数据，沿用现有复制语义）。
- 不做学校重命名、排序、归档，不做多用户/权限隔离（仍是单用户 token）。
- 不把学校写进题目文件内容（学校由目录路径或界面选择决定）。
- 不改变题干去重算法与 `questions` 复合唯一键（`subject_id` 已携带学校语义）。
- 不在学校层做独立统计页或仪表盘。

## 3. 关键决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 层级归属 | `subjects` 增加 `school_id`，term/phase 仍挂在 subject 下 | 只改一张父表，`terms/phases/questions` 结构与全部范围接口不变 |
| 唯一约束 | `subjects` 改 `UNIQUE(school_id, name)`，删除全局 `UNIQUE(name)` | 同校去重、跨校允许同名 |
| 迁移方式 | 重建 `subjects` 表（SQLite 无法删列级 UNIQUE），复用 questions 重建的 12 步流程 | 事务内 DDL 可回滚；`foreign_keys=OFF` 防止 DROP 触发级联删 term |
| 默认学校 | 常量「默认学校」；迁移、种子数据、旧备份、未显式给学校的 API 调用统一落这里 | 零破坏兼容旧前端/脚本/备份 |
| 旧备份恢复 | 缺 schools 表或缺 `subjects.school_id` → 视为默认学校，不报错 | 保留 v0.5–v0.7 备份可用性 |
| 删除学校 | 删除其下全部科目连带题目与进度，沿用 `force=true` 确认语义；模拟快照保留 | 与现有删科目/删阶段语义一致 |
| 导入目录 | 按路径段数识别：5 段为新布局，4 段为旧布局（默认学校） | 现有 `题库源/2026-2027-1/web/期末/` 无需迁移 |
| 前端 scope 兼容 | 旧 localStorage 无 `school_id` 时由 subject 推导并回写 | 老用户升级后不丢当前范围 |
| questions 唯一键 | 不变：`(stem_hash, subject_id, term_id, phase_id)` | 学校由 subject_id 天然区分，无需再重建 questions |

## 4. API 契约变化

- `GET /api/taxonomy` → 增加 `schools: [{id, name, question_count}]`；`subjects` 行增加 `school_id`；terms/phases 形状不变。
- `POST /api/taxonomy`（逐级）`kind` 增加 `school`；创建 `subject` 时 `parent_id` 为学校，省略则落默认学校；term/phase 不变。
- `POST /api/taxonomy`（整组）body 增加可选 `school`；省略落默认学校，原 `{subject, term, phase}` 载荷继续有效。
- `DELETE /api/taxonomy/schools/{id}`：统计其下题目数，有题需 `force=true`，删除题目后由外键级联删除科目/学期/阶段。
- 其余接口（检索、抽题、导入、复制、模拟、进度）不新增学校参数，学校由 `subject_id` 推出。

## 5. 任务分解

依赖关系：T0 必须最先；T1 是全部后端任务的前置；T2/T3/T4 在 T1 后可并行；T5 依赖 T2 的响应结构；T6 依赖 T5；T7 最后。

### T0 基线与备份（S）

- [x] 记录基线：`cd backend && .venv/bin/python -m pytest -q`（80 项）、`cd frontend && npm test`（31 项）、`npm run build`、`git diff --check`。
- [x] 若 README 启动命令改动仍未提交，先提交，保证本计划独立成 diff。
- [x] 备份正式库：`cp data/exam.db data/exam.db.bak-2026-11-28-school`，用只读连接核对 250 题、7/13/24 分类计数、`PRAGMA integrity_check` 与进度/模拟非空。

验收：三项基线全部通过；备份文件存在且计数一致。

结果（2026-11-28）：基线后端 80/80、前端 31/31、Vite 6.4.5 构建 466ms、`git diff --check` 通过；README 启动命令与计划文档提交为 29e0d69。正式库经 SQLite backup API 生成 `data/exam.db.bak-2026-11-28-school`，integrity ok，250 题、7 科目 / 13 学期 / 24 阶段；进度、模拟、每日统计为 0（与现状一致）。

### T1 数据模型与迁移（L，高风险）

改动文件：

- `backend/app/db.py`
- `backend/tests/test_quiz.py`

步骤：

1. `SCHEMA` 在 `subjects` 之前新增 `schools(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL)`；`subjects` 改为 `(id, name NOT NULL, school_id INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE, UNIQUE(school_id, name))`。
2. 新增 `DEFAULT_SCHOOL_NAME = "默认学校"` 与 `_ensure_default_school(conn) -> int`（不存在则插入并返回 id）。
3. 新增 `_rebuild_subjects_for_school(conn)`，复用 questions 重建模式：
   - 检测 `PRAGMA table_info(subjects)` 是否已有 `school_id`；有则直接返回（新库/已迁移库幂等）。
   - `conn.commit()` 后 `PRAGMA foreign_keys=OFF`；事务内：确保默认学校 → `CREATE TABLE subjects_new(...)` → `INSERT ... SELECT id, name, <默认学校 id> FROM subjects` → `DROP TABLE subjects` → `RENAME TO subjects` → `PRAGMA foreign_key_check` 必须为空 → 提交；异常回滚；`finally` 恢复 `foreign_keys=ON`。
   - **注意**：必须在关闭外键后进行，否则 `DROP TABLE subjects` 会按 `ON DELETE CASCADE` 清空 terms/phases。
4. `_migrate` 顺序：questions 补列/重建（现有）→ `_rebuild_subjects_for_school` → revision 回填 → simulations 补列 → 建索引；`seed_defaults` 改为：仅当 subjects 为空时，先 `_ensure_default_school` 再把 5 个默认科目挂到该校下。
5. 同步 `backend/app/routers/backup.py` 之外的任何直写 `subjects(name)` 的代码（`scripts/import_dir.py` 在 T4 处理）。

测试（扩展 `test_quiz.py`）：

- [x] 旧结构（`OLD_SCHEMA`）含科目/学期/阶段/题目/进度/模拟快照 → `init_db()` 两次：断言 schools 恰 1 条「默认学校」，subjects 全部带上其 id，terms/phases/questions/进度/模拟逐行不变，`foreign_key_check` 为空，第二次不重建。
- [x] 新建空库：默认学校存在，5 个种子科目挂其下。
- [x] 同一学校内重名科目插入被唯一约束拒绝；不同学校同名科目可插入。
- [x] `test_restore_old_backup_without_new_columns` 所用的 v0.5 结构库在 T3 更新后仍能恢复（此处先锁定迁移行为）。

验收：正式库副本（非正式库本体）迁移前后除新增 schools/subjects.school_id 外逐表一致；7/13/24/250 计数不变；二次 `init_db()` 无变化；外键检查为空。

回滚：T0 备份；迁移异常自动回滚，不产生半成品表。

结果（2026-11-28）：`schools` 表与 `subjects(school_id, UNIQUE(school_id,name))` 落地；`_rebuild_subjects_for_school` 在关闭外键的事务内重建 subjects 并归入默认学校，迁移异常自动回滚；`seed_defaults` 种子科目挂默认学校；分类创建路由同步写 `school_id`（subject 默认学校，也接受学校 parent_id）。为使既有 restore 测试在 T1 后保持全绿，`backup.py` 先落地最小兼容：schools 为可选表、旧备份 subjects.school_id 补默认学校（多校往返与旧备份断言留 T3）。后端 81/81 通过；正式库副本两次 `init_db()`：除新增 schools 与 subjects.school_id 外 8 张表逐行一致（250/7/13/24/0/0/0/0），schools=[(1,'默认学校')]，subjects.school_id 无空值，唯一索引仅 `sqlite_autoindex_subjects_1`，`foreign_key_check` 为空，二次 init 前后快照完全一致。

### T2 分类 API 与删除语义（M）

改动文件：

- `backend/app/schemas.py`
- `backend/app/routers/questions.py`
- `backend/tests/test_quiz.py`

步骤：

1. `TaxonomyNodeIn.kind` 增加 `school`（Literal 四档）；`TaxonomyIn` 增加 `school: str | None = None`。
2. `GET /api/taxonomy`：查询 schools（含 `question_count`：join subjects 统计）、subjects（`s.*` 已含 `school_id`）、terms、phases，返回四组。
3. `POST /api/taxonomy` 逐级：
   - `school`：`INSERT ... ON CONFLICT(name) DO NOTHING` 后取 id。
   - `subject`：`parent_id` 为学校；为空则 `_ensure_default_school`；插入按 `(school_id, name)` 冲突忽略。
   - `term`/`phase`：逻辑不变。
4. `POST /api/taxonomy` 整组：先按 `body.school`（或默认学校）取 school_id，再逐级插入；返回结构不变（仍以 subject_id 起点）。
5. `DELETE /api/taxonomy/{kind}/{id}`：`_TAXONOMY` 增加 schools；school 的题目计数用 `subject_id IN (SELECT id FROM subjects WHERE school_id=?)`，有题且无 `force` → 409；删除时先删这些题目，再删 schools 行（级联 subjects/terms/phases）。
6. 更新 `GET /api/taxonomy` docstring 与报错文案（如「科目、学期和阶段不能为空」保持不变，避免前端依赖变化）。

测试：

- [x] 两所学校各自创建同名科目/学期/阶段 → 均成功；`GET` 返回 schools 两条、subjects 的 `school_id` 正确、计数正确。
- [x] 同校重复建科目 → 幂等返回同一 id。
- [x] 逐级创建不传 subject 的 `parent_id`、整组创建不传 `school` → 落默认学校（现有测试不改即通过）。
- [x] 删除学校：无题直接删；有题无 force → 409 且计数正确；force 后题目、科目、学期、阶段、进度全部删除，模拟快照保留。
- [x] 跨校同题干导入（配合 T4/T5 的端到端场景，此处先覆盖 API 层：两个 subject 下各插入同 stem → 均 201）。

验收：两校同名分类互不影响；原三参数调用与现有测试无回归。

结果（2026-11-28）：`TaxonomyNodeIn.kind` 扩为 school/subject/term/phase，`TaxonomyIn` 增加可选 `school`；`GET /api/taxonomy` 返回 schools（含聚合 `question_count`），subjects 行带 `school_id`；逐级创建支持学校，subject 可指定学校（缺省落默认学校），term/phase 逻辑不变；整组创建按 `school` 落库、缺省默认学校；`DELETE /api/taxonomy/schools/{id}` 按 join 统计题目数，force 后先删题再删学校，科目/学期/阶段由外键级联删除，进度随之删除、模拟快照保留。新增 `test_taxonomy_school_levels_and_counts` 与 `test_delete_school_cascades`，覆盖跨校同名分类/同题干、同校幂等、默认回退、删除 409/force/404、快照保留；后端 83/83 通过。

### T3 备份恢复兼容（M）

改动文件：

- `backend/app/routers/backup.py`
- `backend/tests/test_quiz.py`

步骤：

1. 列定义：`BASE_COLUMNS` 最前增加 `schools: ("id", "name")`；`subjects` 基础列保持 `("id","name")`，`OPTIONAL_COLUMNS["subjects"] = (("school_id", None),)`。字典顺序同时决定恢复插入顺序（schools 先于 subjects）与清理顺序（schools 最后）。
2. 读取阶段：`schools` 表允许缺失（旧备份）→ 视为空表；schools 为空时合成一条默认学校（固定 id 1），缺失/空的 `school_id` 全部指向它。
3. 校验阶段：每个 subject 的 `school_id` 必须存在于 schools；其余原有校验（terms/phases 链、stem_hash、进度、模拟、daily）不变。
4. 写入阶段：subjects 行按含 `school_id` 的列清单插入，schools 先插入。
5. 旧备份（v0.5 无 type/options/answer_ids/revision、无 schools）继续可恢复；新备份完整保留多校映射。

测试：

- [x] 旧 v0.5 备份（无 schools、subjects 无 school_id）恢复成功，分类落在「默认学校」，题目检索正常（更新 `test_restore_old_backup_without_new_columns` 断言）。
- [x] 新建学校 A/B 各有题目 → 下载备份 → 恢复另一库/同库：schools 两条、subjects.school_id 映射不变、题目/进度/模拟一致。
- [x] 伪造 subject.school_id 指向不存在的学校 → 恢复 400，现库不变。
- [x] 现有备份相关测试（roundtrip、非法备份、模拟校验）全部保持通过。

验收：正式库副本下载备份 → 注入标记 → 恢复 → 标记被覆盖且多校映射与学习数据完好；旧备份可用。

结果（2026-11-28）：`backup.py` 的 schools 可选表、`subjects.school_id` 回填与先 schools 后 subjects 的插入顺序经 T3 验证后定稿；`test_restore_old_backup_without_new_columns` 增补「旧备份分类落默认学校」断言；新增 `test_backup_roundtrip_preserves_multiple_schools`（两校同名科目 + 各自题目、进度与模拟，备份→ force 删校 → 恢复，断言 schools 两条、subjects.school_id 映射、题目/进度/模拟一致）与 `test_restore_rejects_unknown_school_reference`（备份副本 `school_id=999999` → 400 且现库标记题仍在）。正式库副本验收：基线 7/13/24/250、默认学校 1 条；备份后注入临时学校 + 标记题 + 进度，恢复 200 返回 `restored: 250`，临时学校与标记题/进度全部消失，分类与题目计数复原。后端 85/85 通过。

### T4 题库源目录脚本（S）

改动文件：

- `scripts/import_dir.py`
- `README.md`（题库源一节在 T7 统一改，这里可先不动）

步骤：

1. 新增 `ensure_school(conn, name)`；`ensure_subject(conn, school_id, name)`。
2. 路径解析：`rel = jf.relative_to(source).parts`；
   - `len(rel) >= 5`：`school_name, term_name, subject_name, phase_name = rel[:4]`；
   - `len(rel) == 4`：旧布局，`school_name = DEFAULT_SCHOOL_NAME`，其余取 `rel[:3]`；
   - 其余跳过并打印所需层级。
3. 打印映射时带上学校名，便于确认归属。
4. 保持现有跳过明细输出与退出码行为不变。

验证（手工，配临时数据库）：

- [x] 临时 root 同时放新布局 `学校/学期/科目/阶段/题库.json` 与旧布局 `学期/科目/阶段/题库.json`，`DATABASE_PATH=/tmp/...` 运行脚本：新布局落指定学校，旧布局落默认学校，题目数/跳过数正确。
- [x] 现有 `题库源/` 目录原样运行：全部落默认学校，导入/跳过计数与改造前一致。

验收：脚本两种布局均可导入；现有目录无需改动。

结果（2026-11-28）：`scripts/import_dir.py` 增加 `ensure_school`，`ensure_subject` 改为按 `(school_id, name)` 幂等；路径 `len(rel) >= 5` 按新四段布局取学校，`len(rel) == 4` 走旧布局落 `ensure_default_school`，不足四级打印所需层级并跳过；输出带学校名。临时库验证：混合布局中新布局落「测试学校甲」、旧布局落「默认学校」，层级不足被跳过，文件内重复题干计入跳过（导入 2 / 跳过 1）；现有 `题库源/` 在全新临时库导入 250 题（golang 133、web 期中 67、web 期末 50），全部科目挂默认学校，无第二学校。

### T5 前端范围状态与选择器（M）

改动文件：

- `frontend/src/lib/scope.js`（新增纯函数 + `scope.test.js`）
- `frontend/src/store.js`
- `frontend/src/components/ScopePicker.vue`

步骤：

1. 新建 `lib/scope.js`：
   - `subjectsOfSchool(taxonomy, schoolId)`；
   - `normalizeScope(taxonomy, saved)`：校验 subject→term→phase 链；`school_id` 缺失时由 subject 推导；非法返回 null；
   - `defaultScope(taxonomy)`：按 schools→subjects→terms→phases 取第一个完整链；无学校时退回遍历 subjects（容错）。
2. `store.js`：`taxonomy` 初始化/登出增加 `schools: []`；`scope` 增加 `school_id`；`readSavedScope` 返回含 `school_id: null` 的默认值；`loadTaxonomy` 用 `normalizeScope` → 失败再 `defaultScope`；新增 `currentSchool`、`schoolsOfSchool` 语义的 `subjectsOfScope` computed 与 `setSchool(id)`（级联选第一个科目/学期/阶段）；`setSubject` 同时回填 `school_id`。
3. `ScopePicker.vue`：最上方增加「学校」行；多学校时按钮组（含 `question_count`），单学校时按现有学期样式显示为文本；科目按钮只列当前学校；空态提示改为「先在『管理』里建好学校、科目、学期和阶段」。
4. 兼容：旧 localStorage `{subject_id, term_id, phase_id}` 在加载后自动补 `school_id` 并保存。

测试（`node --test`，新增 `scope.test.js`）：

- [x] 旧 scope（无 school_id）被推导为正确学校；跨校不匹配的 scope 被拒绝。
- [x] `defaultScope` 跳过无学期/无阶段的学校，选中第一个完整链。
- [x] `subjectsOfSchool` 只返回该校科目。

验收：升级后打开页面仍停在原范围；切换学校后科目/学期/阶段自动重置为该校第一个完整链；五个页面（复习/刷题/模拟/错题/管理）均显示学校级联。

结果（2026-11-28）：新增 `lib/scope.js`（`subjectsOfSchool` / `normalizeScope` / `defaultScope`）与 `scope.test.js`；`store.js` 增加 `schools` 初始化、`school_id`、`subjectsOfScope`、`currentSchool`、`setSchool` 级联，`setSubject` 回填 `school_id`，`loadTaxonomy` 用 `normalizeScope` 校验旧 scope、失败回退 `defaultScope`；`ScopePicker` 增加学校行（单校文本、多校按钮组含题数），科目只列当前学校，空态文案含学校。前端 35/35 通过（含新增 scope 用例 4 项）。浏览器实测：旧范围自动补学校；切到第二学校后科目只剩该校 «web»，学期/阶段自动落到唯一链。

### T6 管理端与复制目标（M）

改动文件：

- `frontend/src/views/panels/TaxonomyPanel.vue`
- `frontend/src/components/QuestionAdminList.vue`
- `frontend/src/views/panels/ImportPanel.vue`

步骤：

1. `TaxonomyPanel.vue`：
   - 层级下拉增加「学校」；`subject` 的上级为学校、`term` 的上级为科目、`phase` 的上级为学期；上级下拉文案带学校前缀（如 `学校 / 科目 / 学期`）。
   - 分类树渲染四级：学校 → 科目 → 学期 → 阶段；学校行显示聚合题数；删除学校时确认文案说明会连带删除其下全部题目与进度。
2. `QuestionAdminList.vue`：`copyTarget` 增加 `school_id`，操作条增加「目标学校」下拉（置于目标科目之前），科目列表按目标学校过滤；切学校清空科目/学期/阶段；`copyReady` 要求四项齐全；`clearSelection` 一并重置。
3. `ImportPanel.vue`：`scopeLabel` 改为包含学校（`学校 / 科目 / 学期 / 阶段`）。
4. 视觉沿用现有管理端：无动画、宽行、硬校验；320px/375px 下新增行不横向溢出。

验证：

- [x] 两校同名科目下各建一题，管理列表随范围切换正确；分类树显示两所学校且计数正确。
- [x] 勾选期中题目复制到另一学校同名科目：成功、复制体独立、进度为空；目标范围重复题干计入跳过。
- [x] 导入面板范围标签含学校。
- [x] 320/375px：新学校行、复制四下拉 `scrollWidth === clientWidth`。

验收：管理端全链路（范围、分类、导入、复制）不再出现同名科目混淆。

结果（2026-11-28）：`TaxonomyPanel` 层级下拉增加「学校」，科目/学期/阶段的上级下拉带学校前缀（如 `测试学校乙 / web / 2026-2027-1`），分类树渲染四级并在学校行显示聚合题数与连带删除提示；`QuestionAdminList` 复制目标增加学校下拉（科目按目标学校过滤，切校清空下级），`copyReady` 要求四级齐全；`ImportPanel` 范围标签改为 `学校 / 科目 / 学期 / 阶段`。浏览器实测（正式库副本 + 临时 token）：建第二学校「测试学校乙」及同名科目 web、学期、阶段；分类树两校计数 1/250；在默认学校 web/期末 勾选一题复制到新校同名科目成功，提示「已复制 1 题」，切校后新范围仅 1 题且默认学校仍 250；导入标签含学校；320/375px 下文档、范围面板、复制条、分类树 `scrollWidth === clientWidth`。重复题干跳过沿用既有后端用例 `test_copy_questions_skips_stems_existing_in_target`，本次未在界面重复构造。

### T7 文档、回归与验收（S）

- [x] README：功能表「复习」行改为「学校 → 科目 → 学期 → 阶段」；题库格式去掉「分类由导入时选择」中缺省学校的表述；现有数据升级增加 v0.8 默认学校迁移说明；题库源目录改为四段布局并注明旧三段兼容；API 表 taxonomy 行补充 school 种类。
- [x] CHANGELOG 增加 0.8.0：学校顶层、默认学校迁移、旧备份兼容、导入目录双布局、管理端四层级联。
- [x] `docs/架构与开发文档.md` 增加「十九、学校维度（2026-11-28）」：模型变化、subjects 重建迁移、备份兼容、目录映射、删除语义。
- [x] 全量回归：后端 pytest、前端 npm test、npm run build、`git diff --check`。
- [x] 正式库副本迁移取证：迁移前后 subjects/terms/phases/questions/进度/模拟/每日统计逐行对比（允许新增 schools 与 subjects.school_id）；`foreign_key_check` 为空；二次 `init_db()` 幂等。
- [x] 浏览器走查（正式库副本 + 临时 token）：
  1. 新建第二学校与同名科目/学期/阶段 → 两校范围分别可检索、可刷题，互不影响。
  2. 同题干分别导入两校 → 均成功；同校重复 → 跳过明细。
  3. 管理页勾选题目复制到另一学校同名科目 → 成功、进度独立。
  4. 删除有题学校（force）→ 题目与进度删除、模拟快照保留。
  5. 旧备份恢复 → 默认学校；新备份两校往返一致。
  6. 320/375px：学校行、复制四下拉、分类树无横向溢出。
- [x] 写 `docs/verification/2026-11-28-school-dimension.md`（沿用既有格式），在本文件勾选任务并补「结果」段。

验收：上述全部通过；文档与实际行为一致。

结果（2026-11-28）：README/CHANGELOG/架构文档按条目更新；界面版本角标与前端 `package.json` 由 0.6.0 升到 0.8.0 与 CHANGELOG 对齐（升版后前端 35 项与构建重跑通过）。全量回归：后端 85 passed、前端 35 passed、构建 418ms、`git diff --check` 通过。正式库副本迁移取证：除新增 schools 与 subjects.school_id 外 8 张表逐行一致（1/7/13/24/250，进度/模拟/每日统计 0），`foreign_key_check` 为空，二次 `init_db()` 前后快照一致。浏览器走查（`/tmp/t7-ui.db` 正式库副本 + 临时 token + Vite 开发服）：第二学校「测试学校丙」与同名科目/学期/阶段可用，范围切换级联正确；同一题干跨校导入均成功（默认学校 250→251、丙 0→1），丙内重复导入显示「导入 0，跳过 1」明细；丙内刷题「第 1 / 1 题」并可自评（已答 1 · 正确 1）；UI 下载备份后注入「注入学校」+标记题+进度（3/253/2，quick_check ok），经 UI 恢复该备份后注入学校出现（253 题），再恢复干净备份后标记消失、两校 252 题与丙的进度保留——两校往返一致；分类树 UI force 删除丙，确认文案含题数，题目与丙的进度级联删除（模拟快照保留由 `test_delete_school_cascades` 覆盖，该临时库无模拟数据）；v0.5 结构旧备份经 UI 恢复为「默认学校」+「旧版科目」1 题。320/375px 复用 T6 同源视口测量（`scrollWidth === clientWidth` 320/375），本次未改布局。复制到另一学校同名科目已在 T6 走查完成（复制 1 题、切换后 1/250），标题重复跳过由后端用例 `test_copy_questions_skips_stems_existing_in_target` 覆盖。验收记录见 `docs/verification/2026-11-28-school-dimension.md`；临时服务与 `/tmp` 文件已清理，正式库与备份文件未动，未提交未推送。

## 6. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 重建 subjects 时未关外键，DROP 级联清空 terms/phases | 学期/阶段/分类丢失 | 事务外 `foreign_keys=OFF` + 提交前 `foreign_key_check` + T0 备份 + 迁移测试覆盖 terms/phases/进度/快照 |
| 旧备份无 schools 表导致恢复失败 | 老用户无法恢复 | 合成默认学校 + 缺失 school_id 回填；新增旧备份恢复测试 |
| 旧 localStorage scope 无 school_id | 升级后范围丢失或错校 | `normalizeScope` 由 subject 推导并回写；单测覆盖 |
| 同名科目在复制/分类树中混淆 | 复制错目标 | 复制目标先选学校再筛科目；分类树与导入标签展示学校前缀 |
| 删除学校误删大量数据 | 不可逆丢题 | force 确认文案含题目数；进度随之删除、模拟快照保留（既有语义）；执行前备份 |
| 导入脚本路径歧义 | 题目落错学校 | 按段数严格区分 4/5 段；新布局必须显式学校目录；手工双布局验证 |
| 备份插入顺序/外键失败 | 恢复中断 | schools 置于列定义首位，恢复按序插入；外键校验；失败整体回滚 |

## 7. 执行顺序

1. T0 基线与备份（必须）
2. T1 数据模型与迁移（单独验收）
3. T2 分类 API、T3 备份兼容、T4 导入脚本（T1 后可并行）
4. T5 前端范围与选择器
5. T6 管理端与复制目标
6. T7 文档与总验收

每完成一个任务更新本文件复选框，并在 `docs/verification/` 留验收记录（沿用 2026-11-17/2026-11-28 格式）。

## 8. 完成定义

- 两所学校可各自拥有同名科目/学期/阶段，题库、检索、刷题、导入、复制、统计、删除全部按校隔离。
- 正式库副本迁移：除新增 schools 与 subjects.school_id 外逐表一致，250 题与 7/13/24 分类不变，`foreign_key_check` 为空，二次启动幂等。
- 旧备份（v0.5–v0.7）可恢复并落默认学校；新备份多校往返一致。
- 导入脚本新旧两种目录布局均工作，现有 `题库源/` 无需改动。
- 前端旧 scope 自动补学校；五页面四级级联可用；320/375px 无横向溢出。
- 后端 80+ 项、前端 31+ 项测试通过，构建通过；README/CHANGELOG/架构文档更新，验收记录落盘。