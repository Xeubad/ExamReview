# QuizMaster 融合验收记录

日期：2026-11-17。主项目：`/Users/xeu/Desktop/Work/Project/ExamReview`。范围：四题型、五页面、题库/分类管理、导入导出、学习数据及兼容迁移。Git 未提交、未推送。

## 自动验证

| 验证 | 结果 |
|---|---|
| `cd backend && .venv/bin/python -m pytest -q` | 33 passed，1 条第三方 Starlette/anyio BlockingPortal 弃用警告 |
| `cd frontend && npm test` | 27 passed，包含原安全文本测试和新增判分/导入/草稿测试 |
| `cd frontend && npm run build` | Vite 6.4.5 成功，50 模块，主 JS 113.76 kB / gzip 44.37 kB |
| `git diff --check` | 通过 |
| 正式库副本连续两次 `init_db()` | 200 道题目、答案、分类 ID、哈希与原库逐行相等；全部为 qa，revision 已生成 |
| 源 5 道演示题与测试夹具比较 | JSON 内容一致，未导入正式库 |

后端回归覆盖真实旧表幂等迁移、题型校验、结构化导入、检索、CRUD 冲突、四种抽题、问答自评、错题掌握流转、范围清空、分类新增删除、模拟评分/快照/范围/幂等/版本冲突、UTC 活动计数、非法导入整批拒绝、新旧备份往返及非法备份保留现库。

## 浏览器验收

使用 Ego 同一 TaskSpace「ExamReview v0.6 融合验收」（space 1），本地 Vite + FastAPI，数据库为 `/tmp/demo.db`。正式库不写入验收数据。完成后 TaskSpace 已关闭。

- 登录、复习题干/选项关键词检索、问答/选择题显示、安全文本与代码展示。
- 问答先查看参考答案后自评，客观题提交及反馈、答题卡状态、上一/下一题和键盘选项操作。
- 错题标记掌握、切换已掌握列表、取消掌握、统计计数变化。
- 模拟 30 分钟、5 道客观题，作答并翻题后刷新，保留原答案、当前位置和截止时间。
- 将临时草稿调整为即将到期，仅拦截交卷请求模拟断网：只自动尝试一次，显示失败且保留草稿；数分钟后仍为一次。恢复网络后手动重试成功，成绩 20 分、用时封顶 30:00，历史及逐题回顾正常。
- 加入 revision 校验后重新开考，选答案、刷新、交卷成功；旧题修改/删除重建后的拒交由后端回归覆盖。
- 管理页粘贴 JSON、解析预览、确认导入；导出和备份下载；编辑后保存成功、删除成功。
- 科目→学期→阶段逐级创建成功，统计面板正确显示作答次数、平均分和每日计数。
- 401 无效 token 返回登录页，使用有效 token 重新进入题库。
- 375px/320px：复习、刷题设置、模拟作答、错题本、管理选择题编辑页面 `scrollWidth === innerWidth`；截图查看布局与选项状态。

临时截图：`/tmp/exam-mobile-editor.png`、`/tmp/exam-mobile-wrong.png`、`/tmp/exam-mobile-simulation.png`、`/tmp/exam-mobile-choices.png`。导出产物：`/tmp/exam-fusion-export.json`、`/tmp/exam-fusion-backup.db`，均来自临时库。

## 容器验证与限制

`cd docker && docker compose config -q` 通过。原 `docker/Dockerfile` 全新构建失败于基础工具镜像拉取：

```text
failed to fetch anonymous token: Get "https://auth.docker.io/token?scope=repository%3Adocker%2Fdockerfile%3Apull&service=registry.docker.io": dial tcp 128.121.146.228:443: connect: connection refused
```

日志：`/tmp/exam-docker-build.log`。此项未完成，不能视为全新构建通过。

使用本机已有 `docker-exam:latest` 运行环境覆盖最终 backend 与 frontend/dist，构建 `exam-review:fusion-check`，以非 root、临时数据库运行容器，在 `127.0.0.1:18080` 验证：

- `/api/health` 为 200。
- `/`、`/quiz`、`/simulation`、`/wrong`、`/manage` 均返回前端 HTML。
- `/api`、`/api/missing` 返回 JSON 404；未认证 taxonomy 为 401。
- 认证后创建分类和客观题、模拟服务端判分 100 分；同提交 ID 重试返回同一成绩，累计作答仍仅 1 次。

该验证证明最终应用在现有容器运行环境可用，不替代原 Dockerfile 的联网构建。构建日志 `/tmp/exam-docker-smoke-final-build.log`。临时验收容器与开发服务在收尾时停止，未部署到远端。

## 数据与源项目收尾

正式库 `data/exam.db` 保留原 200 道问答；迁移前备份 `data/exam.db.bak-2026-11-17` 保留。首次正常启动主项目时会执行幂等迁移。模拟草稿属于当前浏览器，不跨设备；已提交成绩、进度与错题保存在服务器。

按用户此前明确授权，验收后已删除 `/Users/xeu/Desktop/Work/Project/QuizMaster`（原无 Git），并同步 `/Users/xeu/Desktop/Work/Project/AGENTS.md`。源项目 `KnowledgeBase.vue` 未实现，仅悬空路由，未迁入无效页面。5 道演示题保留于 `backend/tests/fixtures/quizmaster.json`。

下一步只需在网络可访问 Docker Hub 的环境重跑原 Dockerfile 构建；提交、推送和实际部署均未执行。
