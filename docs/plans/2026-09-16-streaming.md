# 流式输出（SSE 全流程事件流）实施计划

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 把「等 30 秒才知道结果」的 /agent 变成 SSE 事件流：调度动作、工具调用、反思实时可见，最终答案逐字吐出；老接口 /agent 原样保留。

**Architecture:** agent_loop 是同步循环 → 加 `emit` 回调钩子（默认 None，零侵入）；model_client 的 `chat()` 加 `on_delta` 参数走 `stream:true` 增量解析；main.py 新增 `/agent/stream`，用「工作线程跑 agent_loop + 事件写队列 + 生成器读队列转 SSE」的经典桥接。前端 fetch ReadableStream 手解 SSE（EventSource 不支持 POST）。

**Tech Stack:** FastAPI StreamingResponse + requests 流式 + queue.Queue + threading；React 18 + fetch reader。

---

## 事件协议（SSE，`data: <JSON>\n\n`）

| type | 字段 | 时机 |
|---|---|---|
| session | session_id | 会话定位后立刻发（前端拿到编号） |
| status | text | 起步档位 |
| action | action/reason/layer | 每次调度决策 |
| plan / replan | steps[] | 计划生成/重规划 |
| tool_start | name/args | 每次调工具前 |
| tool_result | name/preview | 工具返回后（预览截断） |
| reflect | verdict/reason | 反思结论 |
| delta | text | 模型正文增量（ReAct 各轮草稿 + 最终答案，逐字） |
| ask | question | ASK_USER 挂起 |
| done | 全量 outcome（含 answer/tool_trace/plan/session_id…） | 收口，最后一帧 |
| error | message | 模型挂/会话错 |

保活：队列空闲 15s 发一行 SSE 注释 `: ping`。客户端断开：生成器退出，工作线程继续跑完并存档（不丢会话记录）。

---

## Task 1: model_client 流式解析

**Files:** Modify `model_client.py`；Test: `test_stream.py`（先写测试再改）

- `chat(messages, tools=None, model_name=None, on_delta=None)`：on_delta 非空时走 `_post_stream`
- `_post_stream(body)`：`requests.post(..., stream=True)`，逐行解 `data: {...}`；`delta.content` → on_delta + 累积；`delta.tool_calls` 按 index 拼装（id/name/arguments 字符串拼接）；`[DONE]` 结束；拼回与 `chat()` 相同的 raw 结构（choices[0].message + usage），下游解包零改动
- 退化：stream 请求 4xx → 回退 `_post(body)` 非流式重试一次；`stream_options: {"include_usage": true}` 拿 token 数
- 中途断流（ChunkedEncodingError/Timeout）→ ModelError 中文提示

**Step 1** 写 `test_stream.py` A 组：假 resp（monkeypatch requests.post）验 text 累积、delta 顺序、tool_calls 拼装、400 回退非流式。
**Step 2** `python test_stream.py` 确认失败 → **Step 3** 实现 → **Step 4** 通过。

## Task 2: agent_loop emit 钩子

**Files:** Modify `agent_loop.py`；Test: `test_stream.py` B 组（假模型跑状态机）

- `run(..., emit=None)`；`_drive/_execute/_direct_answer/_summarize` 透传 emit
- 发事件点：起步档位、每次 decide_action 结果、plan/replan 步骤、reflect 结论、ask、tool_start/tool_result、delta（仅 _drive 轮次正文、_direct_answer、_summarize、收口直答——plan/reflect/meta 等 JSON 调用**不**发 delta，避免垃圾刷屏）
- 所有 emit 参数默认 None：不传 = 行为与现在完全一致（评测/老测试零影响），返回 dict 不变

## Task 3: /agent/stream 端点

**Files:** Modify `main.py`；Test: `test_stream.py` C 组（TestClient + monkeypatch agent_loop.run）

- gate 先拿（拿不到 429，与 /agent 一致）→ 工作线程：定位/建会话 → 发 session 帧 → `agent_loop.run(emit=...)` 入队 → 存档 save_turn/record_trace → 发 done 帧 + None 哨兵 → finally 释放 gate
- 生成器：queue.get(timeout=15)，Empty 则 `: ping`；None 收尾；StreamingResponse(text/event-stream, Cache-Control: no-cache)
- done 帧 = `{"type":"done", **outcome}`（outcome 全是可 JSON 化的原生类型）

## Task 4: 前端

**Files:** Modify `web/src/types.ts`、`web/src/api.ts`、`web/src/components/Workspace.tsx`、`Chat.tsx`、`styles.css`

- api.ts：`sendAgentStream(text, sessionId, onEvent)` —— fetch POST + reader 逐块解码，按 `\n\n` 切帧、`data:` 解 JSON；401 复用 unauthorizedHandler；解析失败帧静默跳过
- Workspace.send() 改走流式：live 状态 `{status, text}`；session 帧更新 currentId；action/tool_* 帧更新状态行；delta 追加 live 文本；done 落正式气泡（含 meta）+ refreshSessions；error 落错误气泡
- Chat.tsx：新增 `live` 渲染区（状态行 + 半透明流式文本）；`thinking && !live` 时保留原三点动画
- styles.css 追加 `.bubble.live` 样式
- 验证：`npm run build`（tsc 类型检查）

## Task 5: 回归 + 文档

- 跑旧测试防回归：`python test_loop.py --only-a`、`python test_gate.py`、`python test_editing.py`（都不需要模型服务）
- README：接口列表加 `/agent/stream`；已知限制 #3 改为「已实现，附事件协议」；测试清单加 test_stream.py
- 全部收尾后写工作记忆

## 明确不做（YAGNI）

- WebSocket（SSE 够用，单向就够）
- /ask 流式（笔记管家主链路是 /agent）
- 中间 JSON 调用（plan/reflect）的逐字流（对用户是噪音）
- 中断推理（客户端断开 = 前端不看了，后端跑完存档，本地单卡场景无害）

---

## Task 6（09-17 追加）：StreamCollector 拼装器 + async for 接口

对照用户提供的 demo 框架（llm/stream_collector.py + Agent.run 异步生成器）补齐两块：

- **`stream_collector.py`（新增）**：`StreamChunk` + `StreamCollector`。
  与用户贴的版本的两处关键差异：① 用服务端 `index` 做 key（原版 len/max 写法在
  并行双工具、参数分片交错时必串味）；② `tool_call_name` 做累积（原版只取第一片）。
  额外记账 usage / finish_reason / is_empty。`model_client._post_stream` 改为复用它，
  对外行为零变化（A 组 8 项原样通过）。
- **`agent_stream.py`（新增）**：`run_stream()` 异步生成器 = 同步 agent_loop 的
  asyncio 桥（to_thread + queue），yield emit 事件 dict，末块 done 带全量 outcome，
  出错给 error 块；`python agent_stream.py "问题"` 命令行实测打字机效果。
  与 main.py 的 /agent/stream 是两条消费路（Python async vs HTTP SSE），共用同一 agent_loop。
- 测试：test_stream.py 扩到 49 项（D 组拼装器 12 项含并行交错归位、E 组 async 6 项），全绿；
  test_loop / resilience / editing 回归通过。
