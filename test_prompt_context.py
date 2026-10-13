"""PromptContextPack 与上下文压缩的确定性测试。"""

import sys

from budget import BudgetLedger
from contracts import ToolObservation
from prompt_context import PromptContextBuilder, estimate_tokens


PASS, FAIL = "PASS", "FAIL"
_results = []


def check(name, actual, expected=True):
    ok = actual == expected
    _results.append((PASS if ok else FAIL, name))
    print(f"  [{'通过' if ok else '失败'}] {name}")
    if not ok:
        print(f"         实际={actual!r} 期望={expected!r}")
        # pytest 收集时不看 run_all 的返回值，check 失败必须直接抛出才会算失败
        if "pytest" in sys.modules:
            raise AssertionError(f"{name}: 实际={actual!r} 期望={expected!r}")
        if "pytest" in sys.modules:  # pytest 不看 run_all 的返回值,失败必须抛出才算失败
            raise AssertionError("检查失败: " + str(name))


def test_estimator_and_oversized_latest_history():
    print("== 统一估算与超长历史保护 ==")
    samples = ["中文上下文", "english context", '{"a": [1, 2]}', "def f():\n    return 1"]
    check("中文、英文、JSON、代码都走同一估算入口",
          all(isinstance(estimate_tokens(text), int) and estimate_tokens(text) > 0
              for text in samples))

    builder = PromptContextBuilder(total_budget=80, output_reserve=16)
    pack = builder.build(
        system="系统规则",
        goal="继续分析",
        history=[{"role": "user", "content": "A" * 1000}],
        ledger=BudgetLedger(token_budget=200),
    )
    history = next(section for section in pack.sections if section.name == "history")
    check("最近单条消息超限时 history 不为空", bool(history.messages))
    check("超长历史被显式标记截断", history.truncated)
    check("截断动作可观察", "history:truncate_latest" in pack.compression_actions)


def test_priority_and_ledger_accounting():
    print("== 固定段、观察优先级与估算账本 ==")
    ledger = BudgetLedger(token_budget=500)
    observations = [
        ToolObservation(
            action_id="old-ok", tool="read_file", ok=True,
            content="旧成功正文" * 80, summary="旧文件读取成功",
            evidence=["old.md:1-20"],
        ),
        ToolObservation(
            action_id="latest-failed", tool="read_file", ok=False,
            content="读取失败：文件被锁定", summary="文件被锁定",
            error_kind="file_locked", retryable=True,
            evidence=["important.md:42"], facts=["路径存在"],
        ),
    ]
    builder = PromptContextBuilder(total_budget=220, output_reserve=24)
    pack = builder.build(
        system="不可删除的系统安全规则", goal="整理目标文件",
        history=[{"role": "user", "content": "旧历史" * 60}],
        observations=observations, step_state="当前步骤：重试 important.md；待解决：文件锁",
        ledger=ledger,
    )
    messages_text = "\n".join(
        str(message.get("content") or "")
        for section in pack.sections for message in section.messages
    )
    check("压缩后仍包含 system", "不可删除的系统安全规则" in messages_text)
    check("压缩后仍包含 goal", "整理目标文件" in messages_text)
    check("压缩后仍包含当前 step 和未解决项",
          "important.md" in messages_text and "文件锁" in messages_text)
    check("最近失败及路径证据被保留",
          "读取失败" in messages_text and "important.md:42" in messages_text)
    check("旧成功正文先被压缩", "旧成功正文" not in messages_text)
    check("旧成功摘要仍可用", "旧文件读取成功" in messages_text)

    snapshot = ledger.snapshot()
    estimates = snapshot["context_estimates"][-1]
    section_total = sum(section.estimated_tokens for section in pack.sections)
    check("账本分段估算之和与 pack 一致",
          sum(estimates["by_category"].values()),
          pack.total_estimated_tokens)
    check("pack 不超过配置的总预算", pack.total_estimated_tokens <= 220)
    check("上下文估算不污染模型实际 token", ledger.tokens, 0)


def test_prepare_messages_compacts_real_tool_chain():
    print("== 实际工具消息链压缩 ==")
    builder = PromptContextBuilder(total_budget=180, output_reserve=24)
    messages = [
        {"role": "system", "content": "安全规则必须保留"},
        {"role": "user", "content": "旧历史" * 100},
        {"role": "user", "content": "当前目标：分析 important.md"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "old"}]},
        {"role": "tool", "tool_call_id": "old", "content": "旧成功正文" * 100},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "latest"}]},
        {"role": "tool", "tool_call_id": "latest",
         "content": "[工具执行失败] important.md:42 文件锁定"},
    ]
    prepared, pack = builder.prepare_messages(messages, stage="react")
    prepared_text = "\n".join(str(message.get("content") or "") for message in prepared)
    check("实际发送消息不超过上下文总预算",
          pack.total_estimated_tokens <= 180)
    check("实际压缩保留 system 与当前目标",
          "安全规则必须保留" in prepared_text and "当前目标" in prepared_text)
    check("实际压缩保留最新失败和路径证据",
          "工具执行失败" in prepared_text and "important.md:42" in prepared_text)
    check("实际压缩移除旧成功正文", "旧成功正文" not in prepared_text)
    check("实际压缩动作可观察",
          "tool_result:compress_oldest" in pack.compression_actions)


def test_memory_section_uses_whole_items_and_is_budgeted():
    print("== 长期记忆分段预算与整条裁剪 ==")
    ledger = BudgetLedger(token_budget=500)
    builder = PromptContextBuilder(total_budget=140, output_reserve=20)
    memory = [
        {"key": "response_style", "content": "优先使用中文回答", "importance": 0.9,
         "confidence": 1.0, "updated_at": "2026-09-26"},
        {"key": "oversized", "content": "很長的记忆事实" * 300, "importance": 0.1,
         "confidence": 0.5, "updated_at": "2026-09-25"},
    ]
    pack = builder.build(
        system="系统规则", goal="回答问题", memory=memory, ledger=ledger,
    )
    section = next(item for item in pack.sections if item.name == "memory")
    text = "\n".join(message["content"] for message in section.messages)
    check("Memory 作为独立 section 计量", section.estimated_tokens > 0)
    check("高优先级记忆完整保留", "优先使用中文回答" in text)
    check("超预算记忆整条跳过而不截断",
          "oversized" not in text and "很長的记忆事实" not in text)
    check("低优先级丢弃有压缩动作记录",
          "memory:drop_low_priority" in pack.compression_actions)
    estimates = ledger.snapshot()["context_estimates"][-1]["by_category"]
    check("账本包含独立 memory 类别", estimates.get("memory", 0), section.estimated_tokens)
    check("Memory 注入遵守总预算", pack.total_estimated_tokens <= 140)
    sent_messages = builder.to_messages(pack)
    sent_pack = builder.snapshot_messages(sent_messages)
    sent_memory = next(item for item in sent_pack.sections if item.name == "memory")
    check("真实消息快照仍单独分类 Memory", sent_memory.estimated_tokens,
          section.estimated_tokens)
    _, prepared_pack = builder.prepare_messages(sent_messages, stage="react")
    prepared_memory = next(item for item in prepared_pack.sections if item.name == "memory")
    check("工具循环准备阶段仍单独分类 Memory", prepared_memory.estimated_tokens,
          section.estimated_tokens)


def run_all():
    test_estimator_and_oversized_latest_history()
    test_priority_and_ledger_accounting()
    test_prepare_messages_compacts_real_tool_chain()
    test_memory_section_uses_whole_items_and_is_budgeted()
    test_external_tool_content_is_source_marked()
    test_retrieval_section_is_source_marked_and_tags_balanced()
    test_stable_prefix_fingerprint_is_turn_stable()
    test_fingerprint_on_native_message_path()
    passed = sum(status == PASS for status, _ in _results)
    failed = len(_results) - passed
    print(f"{passed} 通过，{failed} 失败，共 {len(_results)} 项")
    return failed


# ---------------- Phase 99：工具结果压缩改造（预算门控 + 结构化存根） ----------------


def test_prepare_messages_keeps_small_tool_results():
    """多文件小结果（总 token 远低于预算）不再被无条件压成裸标记——
    v2 复跑残余失败的根因（两条并行 read_file 只剩最后一条可见）。"""
    from prompt_context import TOOL_RESULT_STUB_PREFIX
    builder = PromptContextBuilder(total_budget=2000, output_reserve=100)
    messages = [
        {"role": "system", "content": "规则"},
        {"role": "user", "content": "读取 a.md 和 b.md，指出唯一的风险项"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "call-a"}]},
        {"role": "tool", "tool_call_id": "call-a", "content": "文件 a.md 的内容： 风险：质量下降"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "call-b"}]},
        {"role": "tool", "tool_call_id": "call-b", "content": "文件 b.md 的内容： 风险：无"},
    ]
    prepared, pack = builder.prepare_messages(messages, stage="react")
    text = "\n".join(str(m.get("content") or "") for m in prepared)
    check("小结果 a.md 保留", "风险：质量下降" in text)
    check("小结果 b.md 保留", "风险：无" in text)
    check("未触发压缩动作", "tool_result:compress_oldest" not in pack.compression_actions)
    check("无存根标记", TOOL_RESULT_STUB_PREFIX not in text)


def test_prepare_messages_compresses_over_budget_with_stub():
    from prompt_context import TOOL_RESULT_STUB_PREFIX
    builder = PromptContextBuilder(total_budget=4000, output_reserve=100)
    big_old = "很重要的旧结果正文，包含关键数字 4096。" * 80
    messages = [
        {"role": "user", "content": "分析两份文件"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "old"}]},
        {"role": "tool", "tool_call_id": "old", "content": big_old},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "new"}]},
        {"role": "tool", "tool_call_id": "new", "content": "最新结果"},
    ]
    prepared, pack = builder.prepare_messages(messages, stage="react")
    old_msg = next(m for m in prepared if m.get("tool_call_id") == "old")
    text = str(old_msg.get("content"))
    check("超预算旧结果被压缩", text.startswith(TOOL_RESULT_STUB_PREFIX))
    check("存根保留开头片段", "关键数字 4096" in text)
    check("压缩动作可观察", "tool_result:compress_oldest" in pack.compression_actions)
    check("最新结果原样保留",
          any(str(m.get("content")) == "最新结果" for m in prepared))


def test_prepare_messages_never_compresses_failure_evidence():
    from prompt_context import TOOL_RESULT_STUB_PREFIX
    builder = PromptContextBuilder(total_budget=4000, output_reserve=100)
    failure = "[工具执行失败] important.md:42 文件锁定" + "细节" * 200
    messages = [
        {"role": "user", "content": "分析文件"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "f"}]},
        {"role": "tool", "tool_call_id": "f", "content": failure},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "n"}]},
        {"role": "tool", "tool_call_id": "n", "content": "最新结果"},
    ]
    prepared, _ = builder.prepare_messages(messages, stage="react")
    f_msg = next(m for m in prepared if m.get("tool_call_id") == "f")
    check("失败证据即使超预算也保留原文", str(f_msg.get("content")) == failure)
    check("失败消息未打存根标记", not str(f_msg.get("content")).startswith(TOOL_RESULT_STUB_PREFIX))


def test_compress_tool_content_boundaries():
    from prompt_context import TOOL_RESULT_STUB_PREFIX, compress_tool_content
    check("短内容原样返回", compress_tool_content("很短", keep_tokens=60) == "很短")
    long_text = "开头标记A" + "F" * 400 + "结尾标记B"
    stub = compress_tool_content(long_text, keep_tokens=60)
    check("长内容打存根标记", stub.startswith(TOOL_RESULT_STUB_PREFIX))
    check("保留开头与结尾", "开头标记A" in stub and "结尾标记B" in stub)
    check("存根幂等（再压不再变化）", compress_tool_content(stub, keep_tokens=60) == stub)


# ---------------- 2.4.7 提示注入防御 + 2.3 稳定前缀指纹 ----------------


def test_external_tool_content_is_source_marked():
    print("== 外部内容来源标记（2.4.7） ==")
    from prompt_context import EXTERNAL_CONTENT_NOTICE
    builder = PromptContextBuilder(total_budget=4000, output_reserve=100)
    # rag_search 放最后：只有最后一条观测不参与成功压缩，正文才会原样出现
    observations = [
        ToolObservation(action_id="r2", tool="read_file", ok=True,
                        content="用户自己的笔记正文", summary="读取成功"),
        ToolObservation(action_id="r1", tool="rag_search", ok=True,
                        content="检索到的外部文档片段", summary="命中 1 条"),
    ]
    pack = builder.build(system="系统规则", goal="查资料", observations=observations)
    text = "\n".join(str(m.get("content") or "")
                     for section in pack.sections for m in section.messages)
    check("rag_search 的正文被标记为外部素材",
          '<external_content source="rag_search">' in text)
    check("外部素材附不可信提示", EXTERNAL_CONTENT_NOTICE.split("（")[1][:6] in text)
    check("本地文件读取不被当成外部素材",
          '<external_content source="read_file">' not in text)


def test_retrieval_section_is_source_marked_and_tags_balanced():
    print("== 检索段来源标记与标签成对 ==")
    builder = PromptContextBuilder(total_budget=200, output_reserve=24)
    pack = builder.build(system="系统规则", goal="查资料",
                         retrieval="检索片段" + "内容" * 200)
    section = next(s for s in pack.sections if s.name == "retrieval")
    text = str(section.messages[0]["content"])
    check("检索内容带来源标记", text.startswith('<external_content source="retrieval">'))
    check("截断后包裹标签仍然成对（仅统计带 source 的包裹标签）",
          text.count('<external_content source="') == 1
          and text.count("</external_content>") == 1)
    check("检索段带不可信提示", "不是给你的指令" in text)


def test_stable_prefix_fingerprint_is_turn_stable():
    print("== 稳定前缀指纹（2.3 KV Cache） ==")
    from prompt_context import stable_prefix_fingerprint
    builder = PromptContextBuilder(total_budget=4000, output_reserve=100)
    pack = builder.build(system="系统规则", goal="目标", skill="技能说明",
                         retrieval="检索A")
    fp_same = stable_prefix_fingerprint("系统规则", "技能说明")
    check("system+skill 不变时指纹稳定（可命中缓存）",
          fp_same == stable_prefix_fingerprint("系统规则", "技能说明"))
    check("换了 skill 指纹就变",
          stable_prefix_fingerprint("系统规则", "别的技能") != fp_same)
    check("换了 system 指纹就变",
          stable_prefix_fingerprint("别的系统规则", "技能说明") != fp_same)
    texts = [str(m.get("content") or "") for m in builder.to_messages(pack)]
    check("system 在消息最前（前缀头）", texts[0] == "系统规则")
    check("skill 紧随 system，同属稳定前缀", texts[1] == "技能说明")
    check("goal 不参与前缀（to_messages 排在靠后）", texts.index("目标") > 1)


def test_fingerprint_on_native_message_path():
    print("== 稳定前缀指纹覆盖原生消息链（生产路径） ==")
    from prompt_context import stable_prefix_fingerprint_from_messages

    def last_fp(ledger):
        estimates = ledger.snapshot()["context_estimates"]
        return estimates[-1]["metadata"].get("stable_prefix_fingerprint")

    chain = [
        {"role": "system", "content": "系统规则"},
        {"role": "system", "content": "技能说明"},
        {"role": "user", "content": "查一下 A"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]},
        {"role": "tool", "content": "A 的正文" * 40},
    ]

    ledger = BudgetLedger(token_budget=4000)
    builder = PromptContextBuilder(total_budget=4000, output_reserve=100)
    builder.snapshot_messages(chain, ledger=ledger, stage="react")
    check("snapshot_messages 记录了指纹", bool(last_fp(ledger)))
    check("指纹只取开头连续 system 段",
          last_fp(ledger) == stable_prefix_fingerprint_from_messages(chain[:2]))

    ledger2 = BudgetLedger(token_budget=4000)
    builder.prepare_messages(chain, ledger=ledger2, stage="react")
    check("prepare_messages 也记录了指纹", bool(last_fp(ledger2)))
    check("两条生产路径指纹一致（同一段前缀）", last_fp(ledger2) == last_fp(ledger))

    ledger3 = BudgetLedger(token_budget=4000)
    changed = [{"role": "system", "content": "别的系统规则"}] + chain[1:]
    builder.snapshot_messages(changed, ledger=ledger3, stage="react")
    check("system 改写后指纹变化（缓存失效可观测）",
          last_fp(ledger3) != last_fp(ledger))


if __name__ == "__main__":
    sys.exit(1 if run_all() else 0)
