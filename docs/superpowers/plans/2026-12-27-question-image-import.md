# 题库图文展示与 Word 导入实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use `subagent-driven-development` or `executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让管理员可将带图/表的 DOCX 安全预览并导入题库，在现有练习、复盘、模拟考试中按学习阶段显示对应图文，同时保留旧库兼容与媒体备份/题包往返能力。

**Architecture:** 后端新增受限 DOCX 解析与暂存预览、确认导入事务、受控媒体存储/授权读取；现有 Question JSON 以可选图片元数据兼容扩展，普通 JSON/CSV/XLSX 无图流程不变。前端在题目预览、练习、复盘等复用的 QuestionText/Options 渲染结构化受控图片引用，答案媒体仅在揭晓后挂载/请求；模拟考试快照中答案媒体仅在阅卷状态提供。

**Tech Stack:** Python 3.12、FastAPI、SQLite、pytest；Vue 3、Vite、Node built-in test runner；DOCX OOXML/ZIP parser（实现任务中选型并固定版本）；浏览器图像显示与现有 Bearer fetch 封装。

**Spec:** `docs/superpowers/specs/2026-12-27-question-image-import-design.md`

## Global Constraints

- “不在本次处理或写入用户正式 VPS/正式题库；验收只使用隔离测试库和用户给出的 Word。”
- “不把含课程内容的源 Word、图片或完整私有题包提交到公开仓库、CI 工件或文档截图。”
- “不在用户作答文本中启用图片语法；避免将用户输入转换成外部图片请求或 HTML。”
- “用户确认普通练习以页面延迟加载为准（揭晓前不请求）；普通练习不增加后端揭晓状态授权机制。模拟考试仍须禁止提前读取答案媒体。”
- “用户确认匹配旧题只补/替换图表附件，不改题干、选项、答案或解析。”
- Word 样本全部顶层候选预览共 152 条；小题编号附属父题；可见 13 图与 4 表，旋转/裁切视觉保持。
- 现有无图 JSON / CSV / XLSX、旧 DB、无图题型与学习/判分规则向后兼容。

## Review Focus

- 恶意/畸形 OOXML、ZIP 展开炸弹、路径遍历及不支持图片类型：拒绝并清理临时内容（Task 1）。
- Word 浮动图锚、跨页续题、旋转与裁剪：解析结果保留文档次序/变换且不确定归属要求人审（Task 1）。
- 用户提供答案文本/模拟快照文本伪造图片语法：保持纯文本转义，不触发资源请求（Task 3）。
- 重复题附件补入发生 DB 错误/重复操作：事务回滚或幂等，既有 question ID 与进度不变（Task 2）。
- 数据库备份只有一部分媒体、引用悬空或老备份缺少媒体元数据：验证失败安全，老备份正常恢复（Task 4）。

---

## 文件结构与责任

- `backend/app/services/docx_importer.py`：解析受限 DOCX、按文档顺序提取段落/表格/图片、生成待确认题块和处理图像几何变换。
- `backend/app/services/question_media.py`：媒体验证、内容寻址/稳定 ID、持久化、读取和生命周期清理；不承载 DOCX 分题逻辑。
- `backend/app/routers/import_.py`：增加仅管理员的 staging、preview 和 confirm API，复用现有 taxonomy scope 校验。
- `backend/app/services/questions.py`、`backend/app/db.py`：可选 image metadata 字段迁移/序列化及必要事务支持。
- `backend/app/routers/questions.py`、`backend/app/routers/backup.py`：授权媒体读取、图文题包导出和整体备份/恢复媒体数据与引用验证。
- `backend/tests/test_docx_importer.py`、`backend/tests/test_media.py`、`backend/tests/test_api.py`、`backend/tests/test_banks.py`：隔离单元与接口测试；DOCX fixture 使用合成/脱敏微型文档，不提交用户源件。
- `frontend/src/text.js`、`frontend/src/components/QuestionText.vue`、`frontend/src/components/QuestionOptions.vue`：安全图片 token 解析与上下文渲染。
- `frontend/src/views/panels/ImportPanel.vue`、新建 `frontend/src/components/DocxImportPreview.vue`：分阶段上传、题块/媒体预览、确认与失败状态。
- `frontend/src/api.js`：Bearer 图片读取与 DOCX staging API。
- `frontend/src/components/QuestionList.vue`、`frontend/src/views/QuizView.vue`、`frontend/src/views/ReviewView.vue`、`frontend/src/views/WrongView.vue`、`frontend/src/views/SimulationView.vue`：揭晓状态与图片字段传递/渲染集成。
- `frontend/src/text.test.js`、新增 `frontend/src/lib/media.test.js` 及相关 Vue 测试：token、延迟请求、旧文本、选项按钮语义测试。

### Task 1: DOCX staging parser and media normalization

**Files:** Create `backend/app/services/docx_importer.py`, `backend/app/services/question_media.py`, `backend/tests/test_docx_importer.py`, `backend/tests/test_media.py`; update `backend/requirements.txt` and `backend/app/config.py` only for selected parser/dependency and explicit resource limits.

**Interfaces:**
- Produces `parse_docx(raw: bytes) -> DocxPreview`; `DocxPreview` exposes ordered draft rows, each image/table asset, role guess, confidence/warnings, and preview-safe references.
- Produces `normalize_media(raw: bytes, content_type: str) -> NormalizedMedia`; supports only explicit raster formats and applies orientation/crop before persistence.
- Media API for subsequent tasks: `store_media(content: bytes, media_id: str) -> None`, `read_media(media_id: str) -> tuple[bytes, str]`, `delete_staged_media(stage_id: str) -> None`.

- [ ] Write synthetic OOXML tests with inline image, floating image, a table, rotation, crop, missing relationship, malicious path, and expanded-size overflow. Assert ordered 2 draft rows, 1 table, exact warnings, valid transformed output dimensions, and rejected unsafe packages.
- [ ] Run `cd backend && .venv/bin/python -m pytest tests/test_docx_importer.py tests/test_media.py -q`; confirm failures first.
- [ ] Implement parsing with bounded ZIP/XML traversal and a pinned dependency if useful; preserve sequence and make ambiguous association explicit rather than auto-trusted. Apply Word crop/rotation to normalized output pixels. Use local private media storage with configured directory/size caps; do not preserve source filenames or docPr descriptions.
- [ ] Run targeted tests, then `cd backend && .venv/bin/python -m pytest -q`; pass before moving on.

### Task 2: Preview, confirm, transactional import, duplicate attachment policy

**Files:** Update `backend/app/routers/import_.py`, `backend/app/services/importer.py`, `backend/app/services/questions.py`, `backend/app/db.py`; create/update backend tests.

**Interfaces:**
- `POST /api/import/docx/preview` accepts DOCX, target scope and returns a temporary `stage_id` plus ordered editable new-question drafts/assets/warnings and duplicate-match suggestions; stage expires/cleans up.
- `POST /api/import/docx/confirm` accepts `stage_id`, edited new rows, and explicit per-match attachment-only actions; inserts new rows and stores refs transactionally. A duplicate action cannot mutate stem/options/answer/explanation.
- Question JSON has optional `images` metadata with `id`, `placement` (`stem|option|answer|explanation`), `alt`, and `option_id` when placement is option. Old records serialize with an empty list.

- [ ] Test admin-only preview and confirm, scope validation, invalid/expired stage, editable fields, all-or-nothing import, taxonomy mappings, and ordinary no-image API behavior.
- [ ] Test duplicate policy: first upload creates row; repeat defaults to skipped; confirmed matching attachment-only update leaves ID, stem/options/answer/explanation/revision and progress untouched; repeated same confirmation is idempotent; simulated mid-transaction media failure leaves no partial DB changes.
- [ ] Run targeted pytest tests; confirm failures before implementation.
- [ ] Add idempotent nullable/default-empty schema migration and serializers. Implement stage lifecycle and explicit confirm transaction; same-scope duplicate rows cannot overwrite or recreate question data. Reuse existing DB dedupe/scope semantics where compatible.
- [ ] Run targeted and full backend tests; assert legacy JSON/CSV/XLSX import tests remain green.

### Task 3: Safe media rendering and learning-state integration

**Files:** Update frontend parser/components/API and learning views listed above; add `frontend/src/lib/media.test.js` and component-level tests using existing Vite SSR test patterns.

**Interfaces:**
- `parseText(text)` remains compatible for existing code/text and returns safe token blocks; image token syntax is narrowly scoped to persisted question metadata, never learner-submitted text.
- `api.media(id)` uses existing Bearer token and returns a Blob/object URL with cleanup on unmount; no token in URL.

- [ ] Test plain text/code and malicious HTML remain escaped; user typed answer containing a fake media token produces no fetch; option images render inside the existing button without nested interactive controls.
- [ ] Test answer/explanation image is not requested while unrevealed in `QuestionList`, `QuizView`, and `ReviewView`; it is requested after reveal. Stem/option images are requested with question visibility. In SimulationView, answer media is absent from in-progress snapshot and available only in revealed review results.
- [ ] Run `cd frontend && npm test`; tests should fail for missing image handling before implementation.
- [ ] Add token parsing only for trusted question fields, authenticated blob lifecycle and lazy component mount (`v-if`, not hidden `v-show`) at reveal boundary. Keep user response text as escaped plain text.
- [ ] Run `cd frontend && npm test && npm run build`; resolve all failures.

### Task 4: Portable export, full backup/restore, media cleanup

**Files:** Update `backend/app/routers/questions.py`, `backend/app/routers/backup.py`, media service, and `backend/tests/test_banks.py`/`test_api.py`.

**Interfaces:**
- `/api/export` (existing JSON package) gains optional portable media payload/references without breaking import of old packages; package import revalidates media. Whole SQLite backup/restore includes media or a documented atomic sidecar contract.

- [ ] Test JSON no-media backwards compatibility and graph integrity for new media packages; roundtrip preserves bytes, placement, alt, option_id and question IDs where restore semantics require it.
- [ ] Test missing media, orphan ref, corrupted payload and unauthorized media access; reject safely without partial restore/import. Test older DB backup lacking image field still restores.
- [ ] Implement chosen export format and media integrity validation; ensure backup snapshot/restore is atomic and cleanup does not remove referenced blobs.
- [ ] Run backend targeted and full tests.

### Task 5: Admin DOCX preview UI and end-to-end acceptance

**Files:** Create `frontend/src/components/DocxImportPreview.vue`; update `frontend/src/views/panels/ImportPanel.vue`; add tests; use user Word only from local path in isolated test setup.

**Interfaces:** UI uses Task 2 preview/confirm response and exposes editable fields for new top-level candidates (type/answer/scope), image/table role and warning resolution. Duplicate matches expose attachment-only actions; existing stem/options/answer/explanation cannot be edited through a duplicate action.

- [ ] Test UI state transitions: choose DOCX → preview → edit/resolve warnings → confirm → result; cancellation and failed upload do not import; retry does not duplicate; JSON/CSV/XLSX and pasted imports remain unchanged.
- [ ] Build frontend and run backend/frontend test suites.
- [ ] In an isolated test database, preview the user’s DOCX and confirm the inventory: 152 top-level candidates, 13 visible images, 4 tables; visually inspect all 13 transformed images and the known p482/p509/p520/p581/p597 and table assignments. Record only counts/results, not source text/images, in test output or repository.
- [ ] Validate all main views (practice, wrong/review, quiz, simulation review, admin preview), lazy answer media requests, and full backup/package round trip. Do not point tests at production DB or VPS.
- [ ] Run final clean full tests (`cd backend && .venv/bin/python -m pytest -q`; `cd frontend && npm test && npm run build`) and report any unexecuted visual check clearly.
