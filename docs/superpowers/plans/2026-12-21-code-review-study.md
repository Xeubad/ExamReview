# 「代码背题」只读对照实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为当前复习范围的编程与操作题提供深色代码和实际静态网页效果的只读对照。

**Architecture:** 复用 `api.quiz` 与共享范围状态；预览模块将可识别的答案转换为隔离的静态文档。不支持预览时依旧展示参考答案。

**Tech Stack:** Vue 3、Vue Router、浏览器 HTML/CSS、现有前端测试工具。

**Spec:** `docs/superpowers/specs/2026-12-21-code-review-study-design.md`

## Global Constraints

- 不新增后端接口或依赖，不改题库内容、模拟与进度统计。
- 只预览静态 HTML/CSS；代码只读，预览不执行脚本、不联网、不跳转、不提交。

## Review Focus

- 分离样式的注册表单和悬停题仍按参考样式渲染。
- 无图片文件的轮播要能看出移动和停留，并说明占位。
- 脚本或非网页答案不出空白预览；远程资源和导航均不启用。
- 切换范围时慢返回的旧请求不得覆盖新范围；真空态与请求错误区分。
- 手机竖屏不撑宽页面，第一题和最后一题不会越界。

### Task 1: 构建静态预览

**Files:** 新建 `frontend/src/lib/codePreview.js`、`frontend/src/lib/codePreview.test.js`。

**Interface:** `splitCodeAnswer(answer) -> { html: string, css: string } | null`；`buildStaticPreview(answer) -> { srcdoc: string, hasMissingAssets: boolean } | null`。原答案单独用于左栏，不由这两个函数产生。

- [ ] 先测 `splitCodeAnswer`：完整 HTML 返回正文；双文件答案拆出 `.demo:hover`；Go 和带脚本网页返回 `null`。运行单测确认新测试先红。
- [ ] 实现识别；只在独立的文件标题行拆分。预览在惰性模板中解析，重建允许列表内的标签及结构/样式属性，不复制未经处理的 URL 属性和活动内容。图片保留原标签，用 CSS 颜色占位；CSS 背景图无实际资源时标记缺失。用预览自身 CSP 默认拒绝所有资源，仅开放内联 CSS。页面层 iframe 使用空 `sandbox`。
- [ ] 跑单测和浏览器检查：注册页浅灰背景、悬停盒子变宽、轮播有占位图且移动；注入外链、外部 CSS 图片、表单动作时不得发出网络请求，也不得离开预览；非网页答案无 iframe。若浏览器行为不符先修复再接入。

### Task 2: 接入代码背题页面

**Files:** 新建 `frontend/src/views/CodeReviewView.vue`；修改 `frontend/src/router.js`、`frontend/src/components/AppNav.vue`。

**Interface:** `/code-review` → 「代码背题」；用 `api.quiz({ ...store.scope, mode: 'random', all_questions: true, types: 'code' })` 获取当前范围的参考题目。

- [ ] 记录浏览器验收场景，确认现有主导航无该入口。加入路由与导航，复用现有范围选择器。无范围时不请求；每次范围变化立即清空当前题和预览，按请求序号丢弃旧响应。独立显示加载、空范围、无代码题及请求错误（可重试）。
- [ ] 题干沿用现有文本组件；左侧深色代码区域以文本原样展示，允许区域内滚动，右侧预览有标题。无预览显示「此题仅提供代码对照」；有缺失素材说明其为演示占位。上一题、下一题边界禁用，显示当前位置；窄屏上下排列。
- [ ] 跑现有前端测试和生产构建；在桌面及 390px 视口验证六道 Web 样本、范围切换（包括慢请求与空态）、翻题边界及无预览题。验证原有背题和模拟入口行为不变。未授权则不提交、不发版、不部署。
