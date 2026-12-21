# Class Taxonomy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现学校下可独立管理、导入和学习的班级题库。

**Architecture:** 班级隶属学校，科目仍归学校，但可关联一个同学校班级。现有题目范围及进度接口继续使用科目/学期/阶段 ID。

**Tech Stack:** SQLite、FastAPI、Vue，沿用项目现有依赖。

**Spec:** [班级分类设计](../specs/2026-12-21-class-taxonomy-design.md)

## Global Constraints

- 公共题库为未关联班级的科目；迁移保留现有 ID、题目和进度。
- 班级不涉及权限。不部署、不自动迁移带班名的旧科目。

## Review Focus

- 旧库重开、跨校班级、同名科目、重复导入、空班切换分别由以下任务测试。

### Task 1: 分类存储和管理 API

**Files:** `backend/app/db.py`, `backend/app/schemas.py`, `backend/app/routers/questions.py`, `backend/tests/test_api.py`。

**Interfaces:** `GET /api/taxonomy` 增加 `classes: [{id, school_id, name, question_count}]`、科目增加 `class_id: int | null`。`kind="class"` 按学校 `parent_id` 创建，支持同现有节点改名和删除。`kind="subject"` 保留学校 `parent_id`，可附 `class_id`。

- [ ] 先测旧数据库升级保留科目/学期/阶段及 progress 的旧 ID，重开不重复迁移；公共、5 班、6 班三处各能创建 `web`，跨学校关联被拒绝；班级删除遵从现有节点的题目删除确认语义。
- [ ] 运行新增用例，确认旧代码失败。
- [ ] 增加 `classes` 表，`subjects.class_id` 可空，复用 `db.py` 的事务式表重建模式移除旧 `(school_id, name)` 唯一约束，使用公共与班级两条部分唯一索引，并用同学校复合外键限制班级归属。旧版科目迁移完成后再加班级维度。更新 API 的公共查询与分类 CRUD。
- [ ] 运行后端分类、迁移测试，确认新旧数据库行为，提交分类存储与 API。

### Task 2: 导入隔离与 5 班题包

**Files:** `backend/app/routers/import_.py`, `backend/app/services/importer.py`, `backend/tests/test_banks.py`, 5 班本地题包。

**Interfaces:** `POST /api/import` 接受可选 `class_id`，显式班级必须匹配 `school_id`；`import_rows_school(conn, rows, school_id, *, class_id=None)` 在目标分支下查建科目。现有无班级请求和 `mode` 保持兼容。

- [ ] 先测相同文件导入公共与 5 班各有独立题目；5 班重复导入不增题；错误或跨校班级不写入，不降级到其他导入路径。
- [ ] 运行新增用例，确认旧代码失败，再实现目标验证及按分支查建科目。
- [ ] 运行导入测试；用临时数据库验证 5 班题包改科目名后首次 169 题，第二次新增 0。提交代码，不追踪本地题包到 Git。

### Task 3: 管理页面、导入和学习范围

**Files:** `frontend/src/views/panels/TaxonomyPanel.vue`, `frontend/src/views/panels/ImportPanel.vue`, `frontend/src/components/ScopePicker.vue`, `frontend/src/lib/scope.js`, `frontend/src/lib/scope.test.js`, `frontend/src/store.js`, `frontend/src/api.js`。

**Interfaces:** `subjectsOfSchool(taxonomy, schoolId, classId = null)` 默认仅公共科目；`termNames` 和 `subjectsInTerms` 使用同一班级范围；保存的学习范围随科目派生 `class_id`，保留旧 scope，显式跨班级的 scope 不接受。

- [ ] 先测试同名学期/科目不会跨班累计、旧 scope 恢复为公共题库、空班范围没有跨班回退；运行前端用例并确认旧实现失败。
- [ ] 分类树折叠支持公共与班级分支，沿用现有行内新增/改名交互；导入页明确选择公共或班级，切换学校重置班级。学习范围选择器切班时清理下级状态，各学习入口继续按现有范围查询。
- [ ] 从锁定依赖的项目环境运行完整后端测试、前端测试和构建。在本地用同校公共与 5 班两套 `web`、一个空班检查分类管理、导入、背题、刷题、模拟、错题本及刷新恢复。提交前端变更并审核完整差异。
