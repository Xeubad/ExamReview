# 从复习材料整理可导入的题包（与平台导入逻辑并行对齐）

按原卷顺序逐题提取，支持 **多门科目并行转换**，输出 UTF-8 JSON（`imports/<学期>-<阶段>.json`）和/或可直导 DOCX。所有转换产物必须严格对齐 `AGENTS.md` 中的题型、细分题型、语言与分类元数据契约。

## 1. 顶层元数据与分类

- **JSON 顶层字段**：携带 `subject`（课程名）、`class_name`（班级）、`year`（学年，如 `2026-2027-1`）、`phase`（阶段，如 `期末`）及 `questions` 数组；如单包混排多门课程，则在每题中填写 `subject` / `term` / `phase`。
- **DOCX 封面与命名**：
  - 文件名格式：`<班级>-<课程>-<阶段>复习题库（含答案）.docx`；
  - 封面段落或封面表格必须包含班级、课程名、学年、阶段（确保改名后仍可高置信自动识别）；
  - 正文优先使用 `【标准题库】V1` 字段标记（含 `【课程】`、`【班级】`、`【学年】`、`【阶段】`、`【细分题型】`、`【语言】`），或使用平台兼容的标准中文大标题（如 `一、单项选择题（共 N 题）`、`二、多项选择题`、`三、判断题`、`四、填空题`、`五、程序阅读题`、`六、编程题`、`四、查询分析题`、`四、计算题`、`五、应用题`、`五、综合题`、`三、简答题`），答案统一用 `参考答案：` 开头。

## 2. 题型、`subtype` 与 `language` 字段

每题填写 `type`、`subtype`、`language`、`section`、`stem`；解析、勘误与答案来源写入 `explanation`。保留代码缩进与换行，完整收录题目引用的代码、数据和条件。

- `single` / `multiple`：单选/多选，`subtype` 留空 `""`，`options` 按原顺序列出，`answer_ids` 存放正确项 ID。
- `judgment`：判断，`subtype` 留空 `""`，`["A"]` 为正确、`["B"]` 为错误（可附 `A. 正确 / B. 错误` 选项）。
- `fill`：填空，`subtype` 留空 `""`，用 `answer` 保存参考答案（多空按顺序）。
- `qa`：问答题，`subtype` 必须从 `sql_query`、`calculation`、`application`、`short_answer`、`general` 中选择；`sql_query` 设 `language: "sql"`，其余默认 `"text"`。
- `code`：编程与操作题，`subtype` 必须从 `program_reading`、`programming`、`code_general` 中选择；C 语言设 `language: "c"`，HTML/CSS 设 `"html"`/`"css"`。

```json
{
  "subject": "数据库原理及应用",
  "class_name": "2026级软件工程(专升本)5班",
  "year": "2026-2027-1",
  "phase": "期末",
  "questions": [
    {
      "type": "qa",
      "subtype": "sql_query",
      "language": "sql",
      "section": "四、查询分析题",
      "stem": "查询 Student 表中年龄大于 20 的学号和姓名。",
      "answer": "SELECT sno, sname FROM Student WHERE sage > 20;",
      "explanation": "使用 WHERE 条件过滤。"
    },
    {
      "type": "code",
      "subtype": "programming",
      "language": "c",
      "section": "六、编程题",
      "stem": "编写函数 int max2(int a, int b) 返回较大值。",
      "answer": "int max2(int a, int b) {\n    return a > b ? a : b;\n}"
    }
  ]
}
```

## 3. 并行转换与导入前校验门禁

1. 多门课程按科目并行转换，输出完成后**在隔离临时库中**并发调用平台真实接口校验：
   - JSON / CSV / XLSX：`POST /api/import/analyze`
   - DOCX：`parse_docx()` 或 `POST /api/import/docx/preview`
2. 逐份核对并确保：
   - `scope_detection.detected`（课程/班级/阶段）准确命中；
   - `analysis.by_type`、`analysis.by_subtype`、`analysis.by_language` 与原卷/源数据**逐项一致**；
   - `blocked_count == 0`、`invalid_count == 0`、`missing_answer_count == 0`。
3. 原卷缺失内容时逐题标注依据，不把占位文字当作标准答案。原卷重复且需保留的题目在题干标出原卷题号避免去重。
