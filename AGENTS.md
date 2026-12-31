# ExamReview Repository Guidelines (`AGENTS.md`)

## 1. 题库转换与平台导入逻辑并行对齐规范（强约束）

未来任何题库整理、脚本转换、格式渲染或 AI 批量生成任务，**必须与 ExamReview 平台导入逻辑保持并行对齐**（单一真源位于 `backend/app/services/questions.py`、`import_analyzer.py`、`docx_structured.py`、`docx_importer.py` 与 `frontend/src/lib/questionTypes.js`），严禁生成“只能看、导入后题型退化”的交付件。

### 1.1 统一题型、细分题型与语言契约
- **6 种主题型（`type`）**：`single`、`multiple`、`judgment`、`fill`、`qa`、`code`。
- **8 种细分题型（`subtype`）**：
  - `code` 允许：`program_reading`（程序阅读）、`programming`（编程）、`code_general`（通用代码）。
  - `qa` 允许：`sql_query`（SQL / 查询分析）、`calculation`（计算）、`application`（应用 / 综合）、`short_answer`（简答）、`general`（通用问答）。
  - `single` / `multiple` / `judgment` / `fill`：`subtype` 必须为空串 `""`。
- **5 种语言（`language`）**：`c`、`sql`、`html`、`css`、`text`（`sql_query` 默认 `sql`，C 语言代码默认 `c`，其余默认 `text`）。

### 1.2 DOCX 转换交付标准
1. **文件命名**：`<班级>-<课程>-<阶段>复习题库（含答案）.docx`（如 `2026级软件工程(专升本)5班-C语言程序设计-期末复习题库（含答案）.docx`）。
2. **封面元数据（必备，支持改名后仍可高置信识别）**：
   - 必须在文档顶部封面段落或封面表格中包含**班级、课程名、学年（如 `2026-2027-1`）、阶段（如 `期末`/`期中`）**；
   - 或在 `【标准题库】V1` 头部显式写出 `【课程】`、`【班级】`、`【学年】`、`【阶段】`。
3. **正文题型分区（二者择一）**：
   - **优先：`【标准题库】V1` 字段标记**（`【题目开始】` / `【题目结束】`、`【题型】`、`【细分题型】`、`【语言】`、`【小节】`、`【题干】`、`【选项】`、`【答案】`、`【解析】`、`【续行】`）；
   - **直导兼容标准大标题**：使用明确包含题型语义的中文大标题（例如：`一、单项选择题（共 N 题）`、`二、多项选择题（共 N 题）`、`三、判断题（共 N 题）`、`四、填空题（共 N 题）`、`五、程序阅读题` / `五、简答题（程序阅读题）`、`六、编程题` / `六、简答题（编程题）`、`四、分析题（查询分析题）`、`四、计算题`、`五、应用题`、`五、综合题`、`三、简答题`），且答案统一使用 `参考答案：` 或 `答案：` 开头。

### 1.3 JSON 题包转换交付标准
- 顶层对象包含 `subject`（或 `course`）、`class_name`、`year`、`phase`、`questions`。
- 每道题显式提供 `type`、`subtype`、`language`、`section`、`stem`、`options`、`answer_ids` / `answer`、`explanation`。
- 保留代码缩进与换行，不丢弃题面图片/表格引用。

### 1.4 并行转换与交付前校验门禁
1. **多科并行**：当一次处理多门科目时，转换脚本与前期校验应按科目**并行流水线**执行（对齐平台 3 路并发预分析与导入）。
2. **强制走平台真实解析器验证**（仅在隔离临时库中执行，**严禁触碰正式库 `backend/data/`**）：
   - DOCX 交付件必须经 `parse_docx()` 或 `POST /api/import/docx/preview` 验证；
   - JSON / CSV / XLSX 交付件必须经 `POST /api/import/analyze` 验证。
3. **验收通过标准**：
   - `scope_detection.detected.course` 与 `class_name` 精确命中（即使重命名文件后仍能从文档封面识别）；
   - `analysis.by_type`、`analysis.by_subtype`、`analysis.by_language` 与原题库统计**逐项一致**；
   - `analysis.blocked_count == 0`、`analysis.invalid_count == 0`、`analysis.missing_answer_count == 0`。

## 2. 开发与验证纪律

- 所有测试、验收与试导入仅使用临时 SQLite 与临时媒体目录，绝不修改正式库 `backend/data/` 或覆盖 `acceptance/`。
- 后端全量测试（从 `backend/`）：`.venv/bin/python -m pytest -q`
- 前端全量测试与构建（从 `frontend/`）：`npm test && npm run build`
- 格式检查（从根目录）：`git diff --check`
- 未经用户明确要求发版，不递增版本号、不打 tag、不创建 Release。
