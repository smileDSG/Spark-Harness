# M03 Task Ledger：前端步骤展示与刷新恢复

**日期：** 2026-09-29  
**状态：** 已完成紧凑步骤展示和会话级恢复

## 1. 目标

让用户在 Agent 运行时看见任务步骤进度，并在切换会话或刷新后恢复最后的任务状态。前端不应拿完整 Task Ledger 当作第二份上下文存储。

## 2. 实现

- Workspace 消费 task_ledger SSE 帧；
- 展示账本 status、next_action、步骤编号/状态、evidence_count 和 error_count；
- 新增会话级只读接口，读取最新账本事件的紧凑 payload；
- 查询接口通过 session_id 关联 checkpoint，只返回摘要，不返回 goal、facts、工具正文或对话原文；
- 移动端步骤列表使用横向滚动，状态同时用文字和颜色表达。

## 3. 安全边界

浏览器收到的是任务进度，不是完整任务事实。goal、facts、evidence 具体文本、工具参数和工具输出仍留在服务端的 checkpoint、Trace 或 Session History。

## 4. 验证

- 会话查询回归确认 payload 不含 goal/facts；
- 账本/Agent Loop 定向回归：66 passed；
- TypeScript 检查通过；
- Vite 构建到 web/dist-phase72 通过；收尾复建到 web/dist-phase73 通过；
- 本地 HTTP：后端 `/health`、`/openapi.json` 与前端入口均返回 200；
- CUA 浏览器验收因环境级 `apply deny-read ACLs` 无法建立控制内核，未宣称截图级刷新/切换通过。

## 5. 当前边界

当前展示的是紧凑状态条和步骤列表，不支持展开步骤详情。TaskLedgerController 唯一写入口和后台多 worker 调度仍待后续。唯一写入口迁移前必须先处理兼容 `Step` 的多个直接写点，避免账本与运行时状态双写。
