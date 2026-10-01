# CareerSim v60r 工程质量改进 04：运行契约离线检查

## 有什么问题

此前三步主要修提交包文档，偏离了“提高 Skill 工程质量”的核心目标。现有装包校验能检查文件格式和指纹，却不能回答 Agent 在真实局中是否加载了两个 Skill、是否给行动留下 `CAP-SNAP`、是否在行动后重新 `observe`。只看最终分数也无法定位这类协作缺陷。

## 用什么思路

利用已经产生的 `events-*.jsonl`，按结构化工具调用检查可观察的契约，不启动新对局，也不把文本路由一致性误报成策略等价。

## 怎么解决

新增 `audit_runtime_contract.py`：识别 `skill_tool` / Skill 文件读取、`take_action`、`observe`；要求主 Skill 在首次行动前加载、两个 Skill 在日志中出现、每次行动的 `notes` 含 `CAP-SNAP`，且下一次行动前已调用 `observe`。用合成日志测试正常、漏加载/漏痕迹/漏对账及最后一次行动未对账的情况。

## 测试与结果

- `python -m unittest discover -s artifacts/careersim_quality -p test_audit_runtime_contract.py -v`：3 个测试通过。
- 用 V60r 已有对局 `20260928T115754Z` 的 `events` 检查：27 次行动、`cor-career` 与 `cor-window` 均有加载调用、报告问题 0 条。
- 无新跑局、无策略或候选包改动，因此不宣称得分提升。

## 限制与下一步

本检查只证实调用记录存在，尚未核验工具返回是否成功、`CAP-SNAP` 数值是否与 `observe` 状态一致、窗口加载是否早于资源分配。该 V60r 局在 M6 提前中止，不能覆盖后期窗口与终局规则。下一步应先补这些更强的离线断言，再基于发现的实际失败修改运行时 Skill；不是继续修 README。
