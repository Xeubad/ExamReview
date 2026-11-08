# Reading and Lookup Implementation Plan

> **For agentic workers:** Use executing-plans inline. Current project has no Git repository and no standalone subagent tool; preserve changes in place, review locally, no commit or workflow dispatch.

**Goal:** 一页完成清晰阅读、搜索答案与隐藏答案自测。

**Architecture:** 保留 Vue / FastAPI API。App 管理范围、检索和隐藏答案状态；QuestionList 呈现可展开题目；QuestionText 安全呈现文本、高亮和代码。替换已有叠加 CSS，移除旧页面遗留规则。

**Tech Stack:** Vue 3、Vite、CSS、Node 内置测试、FastAPI。

**Spec:** `docs/superpowers/specs/2026-11-08-reading-and-lookup-design.md`

## Global Constraints

- 仅题目与答案；不引入依赖、不改题库或后端检索规则。
- 手机正文至少 16px；320px 无页面溢出。
- 接受最新检索返回，范围切换及分页不会混用旧结果。
- 仅启动临时本机验证服务，最后关闭。

## Review Focus

- HTML、反引号、正则特殊字符：文本不能执行，高亮不能破坏内容。
- 输入中文、清空、重复提交：输入法不误提交，空查询恢复浏览。
- 快速切科目、搜索、翻页：旧请求不能覆盖新状态。
- 失败及认证过期：反馈明确，可重试，不把旧结果当成新结果。
- 窄屏长代码、长题干、键盘聚焦：保持阅读与操作可达。

## Task 1：安全文本展示

Files: `frontend/src/text.js`, `frontend/src/text.test.js`, `frontend/src/components/QuestionText.vue`, `frontend/package.json`。

Interface: `parseText(text) -> [{type: 'text'|'inline'|'code', text}]`；`highlightText(text, query) -> [{text, match}]`。

- [x] 用 Node 内置测试覆盖中文/英文忽略大小写、重叠词、特殊字符、HTML 文本、代码缩进及未闭合围栏。
- [x] 先运行失败，再实现纯函数；组件使用 Vue 文本插值，禁止 v-html。
- [x] `cd frontend && npm test` 全通过。

## Task 2：统一复习与查找

Files: `frontend/src/App.vue`, `frontend/src/components/QuestionList.vue`, `frontend/src/components/TokenGate.vue`, `frontend/src/style.css`。

Consumes: QuestionText accepts `text` and `query` props。

- [x] 将两个页签合并；共享搜索框与范围，默认显示答案，搜索提交退出隐藏答案。
- [x] 保留版本保护、处理失败和空态、清空恢复浏览、分页回到列表开头。
- [x] 重写响应式 CSS 和清晰登录页；去除 Google Fonts 网络请求及旧布局残留。
- [x] `cd frontend && npm run build` 通过。
- [x] Ego 浏览器以真实 API 和数据库副本验证手机/桌面、搜索/清空/切换/背题/分页、代码与高亮。

## Task 3：验证与交付

- [x] 自审组件、异步边界、无障碍与文本安全；记录限制。
- [x] `cd backend && .venv/bin/python -m pytest -q` 和前端测试通过。
- [x] 更新 README / CHANGELOG 与验证记录；关闭所有本次测试服务并确认端口释放。
