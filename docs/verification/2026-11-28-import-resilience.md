# 导入韧性验收记录（v0.7）

日期：2026-11-28。主项目：`/Users/xeu/Desktop/Work/Project/ExamReview`。范围：Markdown 围栏剥离、答案文本归一化、范围级题干去重与迁移、导入跳过明细、跨范围复制、备份恢复与 320/375px 响应式。Git 未提交、未推送。

## 自动验证

| 验证 | 结果 |
|---|---|
| `cd backend && .venv/bin/python -m pytest -q` | 80 passed，1 条第三方 Starlette/anyio BlockingPortal 弃用警告 |
| `cd frontend && npm test` | 31 passed，0 failed（node:test，约 83ms） |
| `cd frontend && npm run build` | Vite 6.4.5 成功，50 模块，主 JS 113.81 kB / gzip 44.38 kB，423ms |
| `git diff --check` | 通过 |
| 正式库副本连续两次 `init_db()` | 迁移前后 subjects/terms/phases/questions 逐行相等（7/13/24/250）；全局 `stem_hash` 唯一索引替换为 `uq_question_scope_stem(stem_hash, subject_id, term_id, phase_id)`，无残留全局唯一；`revision` 无空值；`PRAGMA foreign_key_check` 为空；二次执行不重建 |

后端回归覆盖：围栏 JSON（数组/对象两种形态、围栏内代码原样）导入；答案文本→选项 id（判断同义词/√×/T F、单选 `A`/`A. 文本`/`（A）`/`选A`/纯文本、多选 `A、C`/`AC`/`A. 甲；C. 丙`、多命中歧义明确拒绝、显式 `answer_ids` 仍严格）；跳过明细的序号/题干截断 80/上限 50 与跨范围不计入；跨范围复制（空目标成功且新 revision 无进度、目标重复计入 `skipped_items`、目标 scope 不匹配 400、源 id 缺失 404 不落库、跨科目计数、200 上限与重复 id 去重、空列表 422）；旧库幂等迁移（新表结构仅复合唯一索引、题目/进度/模拟快照保留、`foreign_key_check` 为空）；新备份含跨范围同题干可恢复、旧备份兼容。

## 浏览器验收

使用 browser-use MCP，后端在 `127.0.0.1:8000` 直接提供构建产物，数据库为正式库一致性快照的演示副本 `/tmp/exam-t7-demo.db`（追加了演示用进度/模拟/每日统计），临时 token 认证。正式库 `data/exam.db` 未迁移、未写入。走查在页面真实渲染下完成：

1. 粘贴「```json 围栏 + **加粗** + 编号列表」的 AI 输出 → 解析预览识别 2 题（问答 + 单选），导入成功，题干原文与选项正确，计算机网络从 0→2。
2. 文件导入 4 种答案写法（判断 `√`、单选 `B. 网络层`、单选 `列`、多选 `A、B`）→ 4 题全部入库，`answer_ids` 与派生答案正确，正确答案按钮高亮正确。
3. 同一题干分别导入期中、期末 → 两个范围各自可检索；同范围重复导入 → 响应 `导入 0，跳过 4` 并逐条列明细（第 N 题 + 题干）；期中保留 7 题、期末 1 题基线不受影响。
4. 管理页勾选 4 题 →「已选 4 题」→ 复制到 计算机网络/2026-2027-1/期末 → toast「已复制 4 题」，期末 1→5，勾选与复制条自动清空；库内复制题（id 258–262）无 `question_progress`；期末错题本 0 题、统计全 0；源题 254 的作答记录（attempts 1 / wrong 1）仍保留，期中错题本 1 题。
5. 旧库升级与备份往返：正式库副本启动时迁移，7/13/24/250 与演示学习数据（进度 1 条、模拟 1 场、快照 1 条、每日统计 1 天）全部保留。UI 下载备份（`exam-backup.db`，249,856 字节，`quick_check` ok，含复合唯一索引与修订号）；新增标记题（期中 7→8）后通过 UI 选择该备份恢复（确认后页面自动重载），标记题消失（回到 7/5、总 262），进度/模拟/每日统计与复合唯一索引保留，`foreign_key_check` 为空。另：手工构造的不合规模拟快照（问答题 + NULL options）被恢复校验以「备份无效或不兼容」拒绝，符合「模拟只收客观题」的既有约束（`simulations.py` 仅接受 single/multiple/judgment）。
6. 320px/375px：以同源视口复现管理页，展开复制条（三个目标下拉 + 「复制 N 题」）与导入跳过明细后，`documentElement.scrollWidth === clientWidth`（320→320、375→375），全页无任何元素右边界越出视口；截图确认布局为纵向堆叠、文字换行正常。

已知小问题（未修复，记录备查）：导入面板的导入结果与错误横幅在切换科目/学期/阶段后仍显示上一次内容（`ImportPanel` 未在 scope 变化时重置 `result`/`error`/`preview`）。不影响任何数据写入，属提示层问题，建议后续监听 `store.scope` 变化清空。

## 数据与收尾

`data/exam.db` 保留 250 道题目的原库状态；迁移动作只在 `/tmp` 副本与 pytest 临时库执行，`data/exam.db.bak-2026-11-28` 备份保留。演示库、临时备份文件、浏览器下载的演示用 `exam-backup.db` 在验收后删除；`127.0.0.1:8000` 临时服务已停止。提交、推送和实际部署均未执行。