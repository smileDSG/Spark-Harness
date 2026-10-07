# 主流 Agent Harness 辅助能力调研(2026-10-06)

> 文档定位:为 spark-assistant 扩展层选型做输入。来源:公开资料 + ZCode/WorkBuddy 的
> 第一手使用观察。选型结论见文末。

## 一、六家对照

| 能力 | Trae | Qoder | Codex | Claude Code | WorkBuddy | ZCode |
|---|---|---|---|---|---|---|
| 自主模式 | SOLO Coder / Builder | Ask / Agent / **Quest**(全自主:设计文档→编码→测试→交付) | 云沙箱单任务 + App 多任务编排 | 权限模式 + Auto Mode | 自然语言→计划→执行→交付 | 计划模式 / 自动模式 |
| **定时/自动化** | — | — | **Scheduled tasks**(管理在 ChatGPT web,CLI 无管理面) | **Scheduled tasks** | **自动定时任务** | **CronCreate**(cron/delay、可暂停)+ **闲时任务**(队列式) |
| MCP | MCP 服务器集成 | 内置主流 MCP 工具 | **90+ 插件全走 MCP**,任务启动自动拉起相关 server | MCP 服务器 | 兼容 OpenClaw skills 生态 | MCP 配置 + 诊断 |
| 子代理 | — | — | — | **Subagents**(独立上下文、并行、按描述自动委派) | 多智能体工作区 | 子代理/动态工作流(脚本编排) |
| Hooks/扩展点 | 规则 | 自定义 Skills | 插件 | **Hooks**(生命周期事件挂 shell 命令) | 技能 | **Hooks** + skills + plugins |
| 其他 | — | 深度代码库上下文 | **Computer use**、持久记忆、集成浏览器 | worktrees、rewind、技能 | **桌面控制**、多模态输入、专家咨询 | browser-use、检查点、权限门 |

来源:Trae([StreetInsider](https://www.streetinsider.com)、[PromptGenius](https://promptgenius.dev))、
Qoder([flowtools](https://www.flowtools.co))、Codex([vibecoding](https://vibecoding.app)、[notis](https://www.notis.ai)、[idlen](https://www.idlen.io))、
Claude Code([alexop.dev](https://alexop.dev)、[code.claude.com](https://code.claude.com)、[wal.sh](https://wal.sh))、
WorkBuddy([官方页](https://tencentcloud.com/act/pro/workbuddy)、[eigent 评测](https://eigent.ai/blog/workbuddy-ai-review)、Forbes 2026-05)、
MCP 规范([transports](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports)、[tools](https://modelcontextprotocol.io/specification/2025-06-18/server/tools))。

## 二、共同趋势(值得抄的)

1. **定时任务是人人都有的"自动化"底线**:Codex/Claude Code/WorkBuddy/ZCode 四家都有;
   实现都克制(cron 表达式或自然语言频率),共同点是——任务=一条 prompt + 一个调度,
   执行走与普通请求完全相同的链路。
2. **MCP 已是外部能力的事实标准**:全部六家支持;Codex 甚至把插件体系整体压在 MCP 上。
   stdio JSON-RPC(initialize → tools/list → tools/call)是最低公共实现。
3. **子代理走向"独立上下文 + 并行"**:Claude Code 的按描述自动委派是成熟形态
   (spark 的 M11 骨架已对齐契约,缺真实执行函数接入)。
4. **Hooks = 生命周期挂用户命令**:Claude Code/ZCode 都用"事件→用户脚本"这一种机制
   覆盖所有定制需求,值得作为后续切片的形态参照。

## 三、spark-assistant 现状与缺口

| 能力 | 现状 | 缺口 |
|---|---|---|
| 定时/自动化 | **无** | 全体竞品都有,且与现有 agent_loop 完全复用(任务=一条 prompt)——**本轮实现** |
| MCP 客户端 | 连接器契约已有(shell 参考),无 MCP 协议实现 | stdio 客户端即可接入海量现成 MCP server——**本轮实现** |
| 子代理执行 | M11 骨架(执行函数由调用方注入) | 真实执行函数接入(等真实多步场景) |
| Hooks | 无 | 形态已明确,后置 |
| 桌面控制/Computer use | 无(端侧定位不同) | 不追 |

## 四、本轮选型

1. **自动化流程**(Phase 103):SQLite 表 + 调度线程 + API + 双端页面;两种调度语法
   (`every:<分钟>`、`daily:HH:MM`),执行走普通 agent_loop 链路(owner/工作根/预算门全同)。
2. **MCP 连接器**(Phase 103):`connectors/mcp` stdio JSON-RPC 客户端(initialize →
   tools/list → tools/call),零第三方依赖,带假 server 的协议测试。
