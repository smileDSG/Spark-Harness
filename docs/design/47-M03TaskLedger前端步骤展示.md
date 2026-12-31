---
title: M03 Task Ledger 前端步骤展示
date: 2026-09-29
tags:
  - task-ledger
  - frontend
  - sse
  - recovery
---

# M03 Task Ledger 前端步骤展示

## 解决什么问题

后端已经有 Task Ledger 快照和事件，但 Workspace 只把 task_ledger 事件转成一句状态文字。用户看不到当前有几步、哪一步在执行、是否有错误，也无法在刷新后恢复进度。

## 展示什么

前端只接收紧凑状态：

- 任务状态；
- 下一动作；
- 步骤编号和状态；
- 证据数量；
- 错误数量。

不展示：

- 完整 goal；
- facts、evidence 的正文；
- 工具参数和工具输出；
- 对话历史。

这些内容继续由服务端的 checkpoint、Trace 和 Session History 管理。

## 两条数据路径

### 运行中

Agent Loop checkpoint 成功后产生 task_ledger 事件，EventSink 投影到 legacy SSE，Workspace 实时更新步骤条。

### 刷新或切换会话

Workspace 请求会话最新的紧凑账本事件。服务端通过 checkpoint 的 session_id 找到对应 run，只返回摘要 payload。这样前端不需要保存完整账本，也不会把旧会话的状态串到新会话。

## 重要问题

**为什么不直接返回 TaskLedger.to_dict？**  
因为账本里有 goal、facts、evidence 和错误上下文。当前 UI 只需要状态，不需要把任务事实复制到浏览器。

**为什么状态要同时用文字和颜色？**  
颜色不能作为唯一语义；失败、阻塞、完成和进行中都要有文字标签，移动端和无障碍阅读才不会丢信息。

**为什么步骤列表允许横向滚动？**  
步骤状态是固定宽度的紧凑元素，窄屏强行压缩会造成布局跳动。横向滚动只作用于步骤列表，不让整个页面产生横向滚动。

## 验证

- 账本/Agent Loop Python 回归 66 passed；
- TypeScript 检查通过；
- Vite 输出到 web/dist-phase72 通过；
- 会话查询回归确认不返回 goal/facts。

## 当前边界

当前是状态展示，不是步骤详情编辑器。后续仍需先完成 AgentState 到 TaskLedgerController 的运行时适配和唯一写入口，再处理后台多 worker 调度和更细的步骤详情交互。

收尾验收补充：收尾定向契约回归 50 passed；Vite 输出到 `web/dist-phase73` 通过；后端 health/OpenAPI 和前端入口 HTTP 均返回 200。CUA 浏览器内核受环境级 ACL 错误阻塞，因此没有把刷新/切换会话写成已完成的截图级验收。
