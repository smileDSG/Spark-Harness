---
title: 浏览器刷新后的 Checkpoint 恢复实践
date: 2026-09-26
tags:
  - checkpoint
  - session
  - frontend
  - recovery
  - interview
---

# 浏览器刷新后的 Checkpoint 恢复实践

## 1. 问题

ASK_USER 暂停时，后端已经保存了 `paused` checkpoint，但前端的 `pendingRunId` 只在 React 内存中。刷新浏览器后：

```text
服务端仍有 paused run
浏览器丢失 pendingRunId
下一条输入被当成新任务
```

这会破坏多轮任务的同一 `run_id` 恢复语义。

## 2. 方案

新增接口：

```http
GET /sessions/{session_id}/pending-run
```

服务端先校验 session 所属用户，再查询该 session 最新的 `paused` checkpoint。返回最小恢复信息：

```json
{
  "pending": true,
  "run_id": "run-xxx",
  "question": "请告诉我文件名",
  "input_kind": "target_file",
  "state_version": 4
}
```

前端只把 `lastSessionId` 放入 `localStorage`。刷新后：

```text
恢复 lastSessionId
-> 加载消息
-> 查询 pending-run
-> 设置 pendingRunId
-> 下一条消息携带 resume_run_id
```

Checkpoint 仍是恢复状态的权威，浏览器不保存完整 RunState。

## 3. 实现位置

- `checkpoint_store.load_latest_paused_checkpoint(session_id)`
- `main.py::session_pending_run()`
- `web/src/api.ts::fetchPendingRun()`
- `web/src/components/Workspace.tsx`
- `test_pending_run.py`

查询排序使用 `updated_at`、`state_version` 和 `run_id`，避免多个暂停记录时间精度相同时选错。

## 4. 遇到的问题

### Vite 默认构建失败

默认 `npm run build` 在清理 `web/dist/assets` 时遇到 Windows `EPERM`。这不是 TypeScript 错误，而是已有构建产物被其他进程占用。

**解决：** 先运行 `npx tsc --noEmit` 验证类型，再使用临时输出目录：

```powershell
npx vite build --outDir dist-phase24
```

临时目录构建通过。

## 5. 测试证据

```text
pending-run API / 权限测试：2/2
Checkpoint + RunState：20/20
TypeScript：通过
Vite 临时输出目录构建：通过
```

## 6. 面试表达

> 我遇到过一个典型的恢复 bug：后端 checkpoint 没丢，但浏览器刷新后 React 内存里的 pendingRunId 丢了，下一条消息变成新任务。我的修复是让浏览器只持久化 lastSessionId，刷新后调用服务端 pending-run 查询，由服务端按用户权限返回最新 paused checkpoint，再重新注入 resume_run_id。这样客户端只是导航缓存，服务端 checkpoint 才是恢复状态的唯一权威。

## 7. 后续练手

- [ ] 展示多个 paused run，让用户明确选择恢复哪一个。
- [ ] 处理 running checkpoint 的租约过期和人工接管。
- [ ] 为刷新恢复增加真实浏览器自动化测试。
- [ ] 将 phase 变化写入 RunEvent，显示恢复过程轨迹。

## 相关笔记

- [[21-Checkpoint CAS与恢复租约实践]]
- [[17-RunState与Checkpoint实践]]
- [[18-问题台账与故障复盘]]
