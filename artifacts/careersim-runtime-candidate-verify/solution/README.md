# COR 职场生存与晋升策略 · 提交包

基于**资源保存理论（COR, Conservation of Resources）**的 CCF BDCI 2026「Agent 职场长程生存与晋升挑战」参赛方案。核心思路：把健康 / 尊严 / 技能 / 人脉 / 产出 / 财富当作资源池，**保存已有资源优先于获取新资源**，让 LLM Agent 在只读叙事文字、看不到数值后果的情况下，用一套明确的否决优先级与长期调度策略活过 48 个月并尽量晋升。

> **评审阅读索引**：策略为什么这样设计 → `design/skills_design.md`；框架为什么这么选 → `design/framework_rationale.md`；
> Token 与成绩的实测权衡 → `design/token_analysis.md`；多 Skill 协同的加载机制验证与双技能拆分 → `design/skill_architecture.md`；
> 从关键词 proxy 走到 LLM Agent 的探索过程 → `design/decision_report.md`；运行规则正文 → `skills/cor-career/SKILL.md`（判据层）+ `skills/cor-window/SKILL.md`（调度层）。

## 目录结构

```
solution/
  manifest.json                 团队名 / 运行模式(agent) / 参赛者策略指令
  README.md                     本文件（入口 + 设计要点速览）
  design/
    skills_design.md            设计主文档：COR 理论 + 1.0.1 引擎机制实证 + 策略骨架 + 48月时间线 + 迭代证据链
    framework_rationale.md      框架选型与运用：为什么是 JiuwenSwarm、为什么 mode=agent、用到了什么
    token_analysis.md           Token 与成绩权衡：43 局实测数据 + 三条结论 + 提交窗预算
    skill_architecture.md       多 Skill 协同：加载机制源码级验证 + 双技能拆分 + 验证判据
    decision_report.md          决策报告（从关键词 proxy 到 LLM Agent 的探索）
  skills/
    cor-career/
      SKILL.md                  主技能（判据层，1314 行）：§0 顶层原则与一页卡 / §1 决策流 / §2 剧情阶梯+总账+§2.2c 三维均衡+§2.3c 未知分支路由门 / §3 红线 / §5.1+§5.1b 晋升链与机制表 / §7 失败恢复 / 附录索引与常驻红线
      references/               按需加载的查表（附录 A–G 已外置，避免加载时被框架截断）
        appendix-a-high-s.md    高 S 选项 99 条
        appendix-b-negative-s.md 负 S 画像 48 条
        appendix-c-high-o.md    高 O 选项 42 条
        appendix-d-high-n.md    高 N 选项 45 条
        appendix-e-n-killer.md  N-killer 规避清单
        appendix-f-fewshot.md   Few-shot 决策范例 10 例
        appendix-g-event-delta-map.md 全事件增减值真值表（171 事件 / 974 选项）
        mechanics.md            已验证的引擎机制 + 中文关键词词典
    cor-window/
      SKILL.md                  配套技能（调度层，371 行）：§4 季度体力与主行动 / §5.2–§5.4 窗口检查・挂窗处理・缺口预算 / §6 终局模式
```

## 本次提交版本与实测成绩

| 项 | 值 |
|---|---|
| 策略版本 | **v55b**（2026-09-25） |
| 主技能指纹 | `skills/cor-career/SKILL.md` = `876c3cd3c067864b4c95c5f9f2b0727a`（1314 行 / 198383 B） |
| 调度技能指纹 | `skills/cor-window/SKILL.md` = `a7634634181253ebe9d59bb0213cfbb7`（371 行 / 50892 B） |
| 官方校验 | `career_sim_runner validate --submission solution` ⇒ **overall_ok=True**（14 项全过） |
| 最近一批实测 | 2 局，**M6 / M12 / M18 三窗 2/2 全过**；两局均晋级 **L6**（量化分 76.88 / 78.04，评级 A） |
| 晋升轨迹 | L2@M5 → L3@M11 → L4@M17 → L5@M35 → L6@M47（两局逐窗一致） |

> ⚠️ **打包纪律**：本包内所有文件均与主工作区同源。解压后请用
> `uv run python -m career_sim_runner validate --submission solution` 复核，
> 并核对上表两处指纹 —— 两条都对上，才说明拿到的是这一版。

## 本地运行

```bash
make sync                       # 安装依赖（uv 管理）
cp .env.example .env            # 填入 API_KEY / API_BASE / MODEL_NAME
make setup                      # 初始化 JiuwenSwarm 实例 career_emu
make start-jiuwen               # 独立终端启动实例
make play                       # 挂载 solution/ 并跑一局
make score                      # 查看结局评分
make replay                     # 生成可读战报
```

## 运行模式

`mode: agent`（**不是** `agent.plan` / `agent.fast`——那是旧版 runner 的 sub_mode 写法，现版提交契约只接受 `{agent, team}`，见 `career_sim_runner/constants.py:27`，server 日志实测 `mode=agent, sub_mode=None`）。

选 `agent` 而非 `team` 的理由（账本连续性 / 角色单一 / token 成本），以及 JiuwenSwarm 各项能力的实际使用情况，见 `design/framework_rationale.md`。

## 设计要点速览（引擎 1.0.1 口径）

- **带宽钳制是全局约束**：每级对 S/O/N 设 `cap = int(门槛(L→L+1) × 1.2)`（即"本级自己的晋升门槛"＝"下一级的准入门槛"，两种说法是同一个数；D、H 不钳），结算后强制钳回 → **到 cap 后一切增量蒸发，晋升是唯一解锁手段**。
- **停手线不是 cap，是 `eff = min(cap, 评分饱和线)`**：终局分只认 **S 120 / N 60**（O 不进终局分）⇒ L5 的 cap 156 里有 36 点是空气、L6 的 204 里有 84 点。**推 S 过 120 = 纯浪费**（唯一例外：L6/L7 的 S 门槛 170/210 高于饱和线，门槛缺口仍要看）。
- **安全垫只有 0.2×门槛**：`cap − 门槛` = L1 **1/0/0**、L2 3/1/1、L3 7/2/3、L4 18/4/6、L5 26/6/9 ⇒ **"顶满 cap"= 刚好踩线**，且钳制**只降不升** → 被事件打掉必须主动补回。**L1 的 O/N 安全垫为 0，是全程最脆弱段**。
- **首年 mercy 兜底**：`current_month ≤ 12` 且 perf<4 → **强制 perf=4** ⇒ M6/M12 的 perf 门**物理上挂不了**；首年真正风险是 O/N 被事件打穿。代价 = 奖金落 **C 档（−1.0×月薪）**。
- **爆雷是全场最大单点损失**：`R≥5` 触发 `risk_burst`，**hp=2**——第一次 R 归零 + **O 回滚到 6 月前快照** + D−2 + W−2，且风险维 `cumulative_risk_inverted = 5×爆雷次数 + R` → **爆 1 次该维永久打 5 折（−5.0 分），`burst_count` 永不复位**；**第二次直接淘汰**。
- **门槛全是 `>=`，卡线能过**：不存在"贴线判负"；真正的挂窗死因只有硬指标缺口 / D 不足（`D≤1` 连续 3 月）/ `duration_in_level < 6`。
- **H+D 是结算线不是底线**：按**最终值**结算，中前期掉点随时能补；把它当底线会误杀大量更优选项（三局 419 决策点回放实测折损 51.5 分）。月 44 起才升级为一票优先。
- **能量必须为窗口前月预留**：每 3 个月发 3E（`1E = 门槛维 +1`，`技能学习` 花 2E）；窗口月 W 的判定在 W 月初、读 **W−1 月末**，而**上一次发能量是 W−3** ⇒ 每次领 3E 须先划 **2E 作下一窗口保险金**。
- **W 没有主动作来源**：= 月薪(level) + 半年奖金(perf 档) + 事件选项。治 W 的药在晋升链上，不在 W 本身。
- **双技能拆分（判据层 / 调度层分离）**：`cor-career` 承载**每一步都要用**的判据（§2.2c 目标维公式、剧情查表与总账、§3 红线、§5.1/§5.1b cap 与机制表），`cor-window` 承载**每季度 / 每窗口才用**的调度（§4 体力与主行动、§5.2–§5.4 窗口检查与缺口预算、§6 终局模式）。主技能 1007 → 857 → 730 → **1314 行**（含 v55 新增的 §2.3c 未知分支路由门与 CAP-SNAP 痕迹行 `M:` 字段；仍一次加载完整）；⚠️ **红线与 cap 表留在主技能**，因此即便漏加载 `cor-window` 也不会碰到底线。
- **报销做假账陷阱**：叙事"把账做平报销"实为 `hidden_risk+2`，是关键词 proxy 阶段踩过的最大坑。
- 完整机制表与 48 月窗口时间线见 `design/skills_design.md`，机制词典见 `skills/cor-career/references/mechanics.md`。
