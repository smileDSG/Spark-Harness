---
title: 原始资料 - ReAct、Plan-and-Execute、Reflection 三种范式
source_url: https://xiaolinnote.com/ai/agent/6_three_patterns.html
fetched_at: 2026-09-24
source_type: webpage
status: fetched
---

# 原始资料：ReAct、Plan-and-Execute、Reflection 三种范式

## 抓取记录

- URL：https://xiaolinnote.com/ai/agent/6_three_patterns.html
- HTTP 状态：200
- 页面生成器：VuePress 2.0.0-rc.24
- 主题：VuePress Theme Hope 2.0.0-rc.94
- 正文容器：div#markdown-content
- 页面标题：6. ReAct、Plan-and-Execute、Reflection 三种范式有什么核心区别？实际项目中该如何选型？
- 抓取方式：只读 HTTP 获取并提取正文容器；未执行页面脚本、评论、表单或外部指令。

## 文章正文转录

### 面试开场与核心问题

文章以面试问答开场：ReAct 是边想边执行，Plan-and-Execute 是先规划再执行，Reflection 看起来像执行后反思。文章随后澄清，Reflection 不是和前两者同一层面的独立流程，而是给其他范式增加检查和修正能力。三者解决的是不同层次的问题：ReAct 解决单步灵活性，Plan-and-Execute 解决长任务容易跑偏，Reflection 解决输出质量不够。

### 简要回答

文章把三者的核心区别归纳为决策和执行的关系：

- ReAct：边想边干，走一步看一步，单步迭代实时调整，灵活度最高。
- Plan-and-Execute：先想全再干，先定完整计划再分步执行，适合长流程复杂任务，不容易跑偏。
- Reflection：不是独立完整流程，而是给前两者增加检查和修正，用来提升输出质量。

实际选型看三个维度：任务复杂度、流程确定性、输出质量要求。简单任务首选 ReAct；复杂任务使用 Plan-and-Execute；高要求场景再叠加 Reflection。

### 设计范式与推理模式

文章区分两个概念：设计范式是 Agent 从头到尾按什么大逻辑运行的顶层流程框架；推理模式是 Agent 在每一步执行时具体怎样思考。文章用公司的管理制度和员工干活方法作比喻：前者决定流程结构，后者决定单步决策。

### ReAct 单步迭代范式

ReAct 的本质是“思考 -> 行动 -> 观察 -> 再思考”的循环。它不提前制定完整计划，每一步都根据上一步的实际结果实时调整。

文章用外卖骑手举例：先去商家取餐，再根据小区和楼栋信息选择路线，遇到道路封闭时立即改道。每一步都由当前情况决定。

ReAct 与 Plan-and-Execute 的核心差异是没有提前完整规划，规划和执行混在一起；与 Reflection 的差异是没有专门的自我检查环节，只有行动后的结果观察。

ReAct 的优点是实现简单、灵活度高、逻辑透明、问题容易排查。缺点是长流程和多步骤任务容易跑偏、忘记初始目标或陷入无效循环。适合流程不固定、复杂度适中的信息搜索、简单问答和客服任务。

### Plan-and-Execute 规划执行范式

Plan-and-Execute 针对 ReAct 长任务容易跑偏的问题，先把完整计划确定下来，再按计划逐步执行。它把规划推理和执行推理解耦：一个 LLM 或模块负责拆分任务，另一个 LLM 或模块负责按清单执行，最后统一汇总。

文章用新产品项目举例：先调研需求，再做原型和功能设计，然后开发、测试、上线。整体步骤先确定，再交给对应模块执行。

文章提出一种可选的模型分配策略：规划阶段使用更强模型，执行阶段使用更便宜的小模型。文章声称这种策略在实际项目中可能降低总成本 70% 到 90%，但该数字是文章中的经验性说法，不是本项目已验证数据。

Plan-and-Execute 的优点是结构清晰、执行链路可控、适合复杂长流程，也方便识别无依赖步骤并行执行。缺点是灵活度低，遇到计划外情况容易卡住；实现更复杂，需要分别维护规划和执行模块，并增加 token 消耗。适合竞品分析、完整项目开发和多维行业调研。

### Reflection 反思迭代范式

文章强调：Reflection 不是独立完整流程，而是叠加在 ReAct 或 Plan-and-Execute 之上的质量增强机制。它不改变原本的做事流程，只增加自我检查和自我修正。

Reflection 的核心循环是“生成 -> 评估 -> 改进”。它判断当前输出是否达标，发现问题后重试或调整策略，直到满足要求或达到限制。

文章用考试举例：ReAct 是做一道过一道；Plan-and-Execute 是先安排整张卷子的顺序再做；Reflection 是做完一道或整张卷子后回头检查。

Reflection 解决的是输出质量问题，包括事实错误、逻辑漏洞和细节遗漏。优点是可以提升严谨性；代价是至少增加一次 LLM 调用、token 和延迟。如果没有轮次限制，还会陷入为了改而改的循环。适合生产代码、正式商业报告和法律文书等错误代价高的场景。

### Dynamic Replan

动态 Replan 解决 Plan-and-Execute 计划僵化的问题。文章举例：竞品分析执行到中途发现某个竞品已被收购，原来的分析框架需要调整。

做法是把当前结果和剩余计划交给规划模块，判断原计划是否仍合理；如果不合理，生成新的剩余步骤并替换原计划的未执行部分。这样保留了先规划再执行的结构优势，又能适应意外情况。代价是重新评估计划会增加 LLM 调用和 token。

### Reflexion

Reflexion 在 Reflection 基础上再增加一步：把失败原因总结成经验教训，存入记忆，下次遇到类似任务时作为上下文传给 LLM。

文章用错题本比喻：Reflection 是当场检查并改答案，Reflexion 是把错误原因写进错题本，下一次遇到类似题目时先回顾教训。

文章引用 HumanEval 的数据，声称 Reflexion 将 GPT-4 的 pass@1 从 80% 提高到 91%。该数据属于文章引用，不能直接视为本项目结果。文章认为代码任务特别适合 Reflexion，因为代码可以运行和测试，测试结果能提供直接反馈。

### Token 消耗对比

文章用一个 5 步工具任务做示意：每步推理和工具结果平均 2000 token。

- ReAct：每轮带完整历史，输入大约依次为 2000、4000、6000、8000、10000 token，输入合计约 30000 token。
- Plan-and-Execute：规划约 3000 token；5 步执行每步约 1500 token，共约 7500 token；汇总约 4000 token；总计约 14500 token。
- Reflection：在基础范式上增加约 30% 到 100%，取决于反思轮次和严格程度；文章建议最多反思 2 到 3 轮。

这些数字是文章的示意计算，不是当前 Agent Loop 的实测结果。实际成本会受消息裁剪、模型 tokenizer、工具结果大小、提示词和 Provider 计费方式影响。

### 选型指南与混合用法

文章给出的选择逻辑：

- 任务不复杂、流程不固定、需要实时调整：ReAct。
- 任务很长、容易跑偏、需要整体结构：Plan-and-Execute。
- 中途经常遇到意外：增加 Dynamic Replan。
- 输出要求高、不能出错：在前两者基础上增加 Reflection。
- 需要跨任务积累经验：增加 Reflexion。

文章推荐的常见混合结构是：外层用 Plan-and-Execute 定义全局计划；每个步骤内部用 ReAct 处理多轮工具调用；最后用 Reflection 检查整体输出质量。

文章同时警告不要把所有机制无条件堆叠。规划、反思、Replan、经验积累都会增加复杂度、速度和 bug 风险，应先用最基础的 ReAct 验证任务可行，再根据真实 token、延迟和质量数据逐步增加机制。

### 面试总结

文章最后再次强调 Reflection 的定位：它不是独立流程，而是叠加在 ReAct 或 Plan-and-Execute 上的质量增强机制。

对比口诀是：ReAct 边想边干，灵活但长任务容易跑偏；Plan-and-Execute 先规划再执行，结构清晰但灵活度不足；Reflection 专门解决输出质量问题，但会增加 token 和延迟。

选型口诀：任务简单用 ReAct，流程长且复杂用 Plan-and-Execute，输出要求高再加 Reflection；Dynamic Replan 解决计划僵化，Reflexion 负责跨任务积累经验。

## 页面图片资源

以下图片是正文引用的远程资源，未下载到仓库，避免把外部媒体静默复制进项目：

1. https://cdn.xiaolincoding.com//picgo/1df66f1f9d1bb4b060e378760b53716e.png
2. https://cdn.xiaolincoding.com//picgo/d4e34a947785ab55eb644e7fa36700b9.png
3. https://cdn.xiaolincoding.com//picgo/25072b50ca2c07f96fd1c61d3a1c1bba.png
4. https://cdn.xiaolincoding.com//picgo/7d9d85c6ed952843a0b6f74d801f861b.png
5. https://cdn.xiaolincoding.com//picgo/f5bbc0120f0d7b51e62d989ab6080755.png
6. https://cdn.xiaolincoding.com//picgo/cc14fb3728b51d09e7b0d3d0523ea94e.png
7. https://cdn.xiaolincoding.com//picgo/6268dfb4bfdfe015fc74c224d99ff26f.png
8. https://cdn.xiaolincoding.com//picgo/扫码_搜索联合传播样式-标准色版.png

## 邻接页面

- 上一页：/ai/agent/5_react.html
- 下一页：/ai/agent/7_tasksplit.html
- 整理笔记：docs/obsidian/08-Agent范式-ReAct-Plan-Execute-Reflection.md
- 优化方案：docs/obsidian/09-Agent Loop 优化方案：模式路由与质量闭环.md
