# 背题页书面答题实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 先作答后核对，并区分参考答案、教材指引与待核对的 AI 答案。

**Architecture:** 用独立纯函数从现有题目字段推导卡片的作答方式和来源提示；卡片组件保留输入、揭晓与自评状态。无 schema 变更。

**Tech Stack:** Vue 3、现有 CSS、Vite、Node 原生测试。

**Spec:** `docs/superpowers/specs/2026-12-27-review-written-answers-design.md`

## Global Constraints

- 不改题包、数据库、刷题、模拟与查找行为，不部署 VPS；无新增依赖或外部服务。
- 自评只在当前卡片显示，不计入刷题或模拟成绩。代码只作为文本。
- 宽屏并排、窄屏上下排列。所有题继续支持快速逐题浏览。

## Review Focus

- 空输入与中文输入法组合键不能意外提交或揭晓；切题不带入旧答案、自评或结果。
- `192.168.1.0/24` 的点、斜杠和大小写等有意义的内容不可被宽松匹配吞掉。
- 普通解析偶然提到答案来源时不得禁用作答；只识别题库现有明确标记。
- 无答案项不出现判分控件；AI 推导提示只在揭晓后出现。
- 手机端的长答案和网络地址可换行，不造成横向滚动。

## Task 1：卡片作答模式与来源

**Files:** 新建 `frontend/src/lib/reviewAnswers.js` 与 `frontend/src/lib/reviewAnswers.test.js`。

**Interfaces:** `reviewPresentation(question)` 返回 `{ kind, sourceNote, explanation }`，`kind` 为 `choice | fill | open | note | exercise`，`sourceNote` 与 `explanation` 分别保留来源提示和正文解析；`matchesFillAnswer(input, reference)` 返回布尔值。多行填空参考答案走多行作答和自评路径，不猜测分隔符。

- [x] 先写测试：有选项为 `choice`；单行 `fill` 为 `fill`；`qa`、`code` 为 `open`；带原题包知识点或综合题来源标记及占位答案时成为 `note`/`exercise`；普通解析仅提到答案不足以触发；112 道单选使用的明确来源标记给出提示。
- [x] 验证 `matchesFillAnswer(' １９２．１６８．１．０／２４ ', '192.168.1.0/24')` 为真，错掩码、缺斜杠、错误大小写、空串均为假。先跑 `npm --prefix frontend test`，确认新增测试红灯。
- [x] 实现纯函数。仅转换全角 ASCII、全角空格及去首尾空白；不猜同义词或拆分多空答案。来源标识兼容原题包现有说明，不凭课程名或题干风格猜测。
- [x] 重跑前端测试，确认新增用例全部通过。

## Task 2：背题卡片交互与验证

**Files:** 修改 `frontend/src/views/ReviewView.vue`、`frontend/src/style.css`；用隔离题库的 Chromium 回归覆盖卡片交互。

**Interfaces:** 使用 Task 1 两个函数和现有 `gradeAnswer(question, selected)`。输入、结果和自评随 `loadCards()`、`go(delta)` 重置。

- [x] 写卡片行为测试或浏览器回归：填空可提交并反馈匹配结果，空输入和输入法组字不提交；简答可换行，提交后仍保留原内容且可以自评；翻题后不串答；知识点与教材练习无判分控件；AI 来源在揭晓后显示。
- [x] 先运行新增用例，确认旧卡片不能满足对应要求。
- [x] 实现单行或多行答题、明确分开的「核对答案」和「直接看答案」入口。直接揭晓不产生自动核对结果；单选、多选保留既有选择和揭晓交互；移动端保持可读可操作。
- [x] 运行 `npm --prefix frontend test`、`npm --prefix frontend run build`、`PYTHONPATH=backend backend/.venv/bin/python -m pytest -q backend/tests`、`git diff --check`。前后端用例零失败，构建成功；用临时题库人工或浏览器走通单选、填空、简答、知识点和教材练习各至少一题。
