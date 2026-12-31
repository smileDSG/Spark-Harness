"""工具说明书精简模式（Phase 104）的定向测试。

背景：9 个工具全量说明书 3710 字符（8K 窗口的 45.3%），越过成本红线。
TOOL_SPEC_SLIM=true 时描述取首句、参数只留类型，目标回到 7 工具时代的成本水平。
精简是否牺牲工具正确率由基准对照数据决定（台账 Phase 104），本文件只锁结构。

跑法：python -m pytest -q test_tools_spec.py
"""

import json

import tools


def test_full_mode_unchanged_by_default():
    specs = tools.get_tool_specs(slim=False)
    assert len(specs) == 9
    names = [s["function"]["name"] for s in specs]
    assert "read_file" in names and "run_python" in names
    read = next(s for s in specs if s["function"]["name"] == "read_file")
    # 全量模式参数说明保留
    assert "description" in read["function"]["parameters"]["properties"]["path"]


def test_slim_mode_smaller_and_structurally_valid():
    full = tools.get_tool_specs(slim=False)
    slim = tools.get_tool_specs(slim=True)
    full_chars = len(json.dumps(full, ensure_ascii=False))
    slim_chars = len(json.dumps(slim, ensure_ascii=False))
    assert slim_chars < full_chars
    assert slim_chars < 2600, f"精简后仍占 {slim_chars} 字符，没回到 7 工具时代水平"
    assert [s["function"]["name"] for s in slim] == [s["function"]["name"] for s in full]
    for s in slim:
        fn = s["function"]
        assert s["type"] == "function" and fn["name"]
        assert isinstance(fn["description"], str) and fn["description"]
        params = fn["parameters"]
        assert params["type"] == "object" and isinstance(params["properties"], dict)
        for pname, pdef in params["properties"].items():
            assert pdef.get("type"), f"{fn['name']}.{pname} 缺 type"


def test_slim_keeps_required_and_drops_param_descriptions():
    slim = tools.get_tool_specs(slim=True)
    read = next(s for s in slim if s["function"]["name"] == "read_file")
    params = read["function"]["parameters"]
    assert params["required"] == ["path"]
    assert "description" not in params["properties"]["path"]


def test_slim_respects_skill_narrowing():
    full_g = tools.get_tool_specs("general", slim=False)
    slim_g = tools.get_tool_specs("general", slim=True)
    assert len(slim_g) == len(full_g)  # 收窄语义不受精简影响


def test_slim_keeps_routing_cue_for_overlapping_tools():
    """功能重叠的工具，精简后必须还能区分「什么时候该用哪个」。

    实测教训（2026-10-12）：`rag_search` 上线后的 434 条运行轨迹里被选中 **0 次**，
    同期 read_file 2371 次、search_files 30 次。原因之一是 TOOL_SPEC_SLIM 只取描述的
    **第一句**，而 rag_search 把"什么时候用"写在第二句 —— 切掉之后它和 search_files 的
    "在所有笔记里搜内容"几乎同义，端侧小模型无从判断该选哪个。
    所以这里锁两件事：精简版里必须留着使用时机；且全量描述的首句就得包含它。
    """
    slim = {s["function"]["name"]: s["function"]["description"]
            for s in tools.get_tool_specs(slim=True)}
    assert "翻笔记" in slim["rag_search"], slim["rag_search"]
    assert slim["rag_search"] != slim["search_files"]

    full = next(s for s in tools.get_tool_specs(slim=False)
                if s["function"]["name"] == "rag_search")["function"]["description"]
    first_sentence = full.split("。")[0]
    assert first_sentence in slim["rag_search"], (
        f"使用时机不在首句，会被精简切掉：全量={full!r} 精简={slim['rag_search']!r}")


def test_default_is_slim_after_evidence():
    """Phase 104 起 A/B 证据支持精简为默认:不带参即精简。"""
    default_specs = tools.get_tool_specs()
    explicit = tools.get_tool_specs(slim=True)
    assert default_specs == explicit
