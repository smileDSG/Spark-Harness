# CareerSim v60r 工程质量改进 05：CAP-SNAP 真值校验

## 有什么问题

上一版离线门禁只检查 `CAP-SNAP` 是否出现，会把“写了错误数值”误判为合格。V60r 真实日志 `20260928T115754Z` 中，第 118 号记录的成功 `observe` 返回 `status.output=2`，但第 123 号 `take_action` 的 `notes` 写成 `O0/3`。这不是策略目标变化，而是行动前账本现值抄错。现行主 Skill 虽要求以 `observe` 为真值，尚缺提交前逐项等值检查。

## 用什么思路

先让离线门禁核对结构化状态与行动痕迹，再给运行时 Skill 加一个小的提交前等值闸。只限制错误状态下提交，不改 cap、目标维公式或选项优先级。历史日志只能证明旧错误存在，不能证明新指令在未来局必然生效。

## 怎么解决

- `audit_runtime_contract.py` 读取成功 `observe` 的 `current_state.status`，逐项比对下一次行动 `CAP-SNAP` 的 L/S/O/N 现值和选项号；季度体力事件用 `energy_budget` 判断，要求此前加载 `cor-window`。
- 在 `cor-career/SKILL.md` 的现有 `CAP-SNAP` 条款旁新增“提交前等值闸”：不一致时重新观察、重写痕迹，然后才能行动。
- 候选包 `CareerSim-BDCI26-solution-v60r-engineering-04.zip` 基于候选 03；README 只同步候选编号。

## 测试与结果

- 4 个离线门禁测试通过，覆盖正确样例、错误快照、季度加载过晚、缺痕迹/缺观察。
- 旧 V60r 日志重审：27 次行动，发现 `action 123: output observed=2 noted=0`；其余已解析的现值和选项号未报差异。旧日志检查返回非零是预期结果。
- 候选 04 与候选 03 对比：19 个条目不变，只有 README 和主 Skill 正文变化；manifest、`cor-window`、全部附录字节未变。
- 候选 04 SHA-256：`d65ca0f6402b4f8eec66bcc5daa2726d2718ca3a9f8ccb106868245ca24a22d2`。
- 解压候选的 `validate_submission_contract` 通过。未运行完整环境校验或新对局。

## 尚未验证

新指令能否让模型在真实局中自行发现并修正快照错误、是否影响时间或 token、是否提高评分，均未知。离线门禁目前检查工具调用与 `observe` 返回，不证明选项本身最优。后续可先用已有更多完整局统计快照错误率，再决定是否集中跑一次候选版。
