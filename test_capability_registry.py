"""Capability Registry 的兼容旁路测试。"""

import tools
from capability_registry import CapabilityRegistry, list_capabilities, resolve


def test_registry_mirrors_legacy_tools():
    capabilities = list_capabilities()
    # Registry 与 CapabilityRegistry 必须一一对应（不漏工具、不臆造），不硬编码数量
    assert len(capabilities) == len(tools.REGISTRY)
    assert [item.spec.name for item in capabilities] == list(tools.REGISTRY)
    # 新上线的执行器必须被显式分类为 execute，而不是掉进默认 deny
    rp_legacy = resolve("run_python", policy="legacy")
    assert rp_legacy is not None
    assert rp_legacy.kind == "execute"
    assert rp_legacy.approval == "auto"  # legacy 兼容自动放行
    assert resolve("run_python", policy="strict").approval == "ask"  # strict 需确认


def test_skill_filter_matches_legacy_tool_specs():
    for skill in (None, "general", "files", "writing"):
        old_names = [item["function"]["name"] for item in tools.get_tool_specs(skill)]
        new_names = [item.spec.name for item in list_capabilities(skill=skill)]
        assert new_names == old_names


def test_read_capability_is_auto_and_low_risk():
    capability = resolve("read_file", policy="strict")
    assert capability is not None
    assert capability.kind == "read"
    assert capability.risk == "low"
    assert capability.approval == "auto"


def test_write_capability_asks_only_in_strict_policy():
    strict = resolve("edit_file", policy="strict")
    legacy = resolve("edit_file", policy="legacy")
    assert strict is not None and strict.approval == "ask"
    assert legacy is not None and legacy.approval == "auto"


def test_unknown_capability_is_not_created():
    assert resolve("delete_everything", policy="strict") is None


def test_skill_visibility_is_enforced_when_resolving_for_execution():
    assert resolve("edit_file", policy="strict", skill="files") is None
    assert resolve("read_file", policy="strict", skill="files") is not None


def test_registry_rejects_unknown_policy():
    try:
        CapabilityRegistry(policy="unsafe")
    except ValueError as err:
        assert "legacy" in str(err) and "strict" in str(err)
    else:
        raise AssertionError("未知策略必须被拦截")


if __name__ == "__main__":
    test_registry_mirrors_legacy_tools()
    test_skill_filter_matches_legacy_tool_specs()
    test_read_capability_is_auto_and_low_risk()
    test_write_capability_asks_only_in_strict_policy()
    test_unknown_capability_is_not_created()
    test_skill_visibility_is_enforced_when_resolving_for_execution()
    test_registry_rejects_unknown_policy()
    print("7 passed")
