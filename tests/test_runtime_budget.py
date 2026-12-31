"""M01 · Runtime Context / Budget 独立验收测试。"""

import json
import sys

from budget import BudgetExceeded, BudgetLedger
from contracts import RunRequest
from runtime_context import RunContext

_results = []


def check(name, condition, detail=""):
    ok = bool(condition)
    _results.append(ok)
    print(f"  [{'通过' if ok else '失败'}] {name}{'' if ok else ' —— ' + detail}")
    if not ok and "pytest" in sys.modules:  # pytest 不看汇总返回值,失败必须抛出
        raise AssertionError("检查失败: " + str(name))



def raises(fn, expected):
    try:
        fn()
    except expected:
        return True
    except Exception:
        return False
    return False


def test_context():
    request = RunRequest(text="整理项目", session_id="request-session")
    root = RunContext.create(
        request,
        session="session-1",
        owner="user-1",
        workspace="workspace-a",
        policy={"allow_network": False},
        budget_tokens=1000,
        budget_seconds=90,
    )
    check("create 绑定 request", root.request.text == "整理项目")
    check("显式 session 优先", root.session_id == "session-1")
    check("绑定 owner/workspace", root.owner == "user-1" and root.workspace == "workspace-a")
    check("根上下文身份", root.is_root and root.parent_id is None)
    check("自动生成 context_id", len(root.context_id) == 32)
    check("policy 已绑定", root.policy == {"allow_network": False})

    root.record_state("latest", {"step": 1})
    root.record_budget("system", tokens=10, seconds=1, metadata={"source": "test"})
    child = root.child("retrieval")
    check("child 继承 owner/workspace", child.owner == root.owner and child.workspace == root.workspace)
    check("child 继承 session", child.session_id == root.session_id)
    check("child 是非根上下文", not child.is_root and child.parent_id == root.context_id)
    check("child 使用独立 context_id", child.context_id != root.context_id)
    check("child 继承 scope", child.scope == "retrieval")

    child.state["latest"]["step"] = 99
    child.policy["allow_network"] = True
    child.record_budget("retrieval", tokens=20)
    check("child state 与 root 隔离", root.state["latest"]["step"] == 1)
    check("child policy 与 root 隔离", root.policy["allow_network"] is False)
    check("child budget ledger 与 root 隔离", "retrieval" not in root.budget_ledger)
    check("空 scope 被拒", raises(lambda: root.child(" "), ValueError))
    check("预算事件可序列化", isinstance(json.dumps(root.budget_events, ensure_ascii=False), str))


def test_budget():
    ledger = BudgetLedger(100)
    check("初始额度正确", ledger.used == 0 and ledger.reserved == 0 and ledger.remaining == 100)
    reservation = ledger.reserve("system", 20)
    check("reserve 增加 reserved", ledger.reserved == 20 and ledger.remaining == 80)
    ledger.commit(reservation, 12)
    check("commit 只计实际消耗", ledger.used == 12 and ledger.reserved == 0 and ledger.remaining == 88)

    released = ledger.reserve("history", 20)
    ledger.release(released)
    check("release 释放额度", ledger.reserved == 0 and ledger.used == 12)
    check("重复 release 被拒", raises(lambda: ledger.release(released), Exception))
    check("未知类别被拒", raises(lambda: ledger.reserve("unknown", 1), Exception))
    check("负数 reserve 被拒", raises(lambda: ledger.reserve("output", -1), Exception))
    check("reserve 超限被拒", raises(lambda: ledger.reserve("output", 1000), BudgetExceeded))

    check("低于 80% 为 normal", ledger.pressure() == "normal")
    ledger.record_usage("tool_result", 68)
    check("达到 80% 触发 compress", ledger.used == 80 and ledger.pressure() == "compress")
    check("普通压缩动作", ledger.compression_action() == "normal_compress")
    ledger.record_usage("output", 15)
    check("达到 95% 触发 urgent", ledger.used == 95 and ledger.pressure() == "urgent")
    check("紧急裁剪动作", ledger.compression_action() == "urgent_trim")
    ledger.record_usage("output", 5)
    check("达到 100% 停止", ledger.pressure() == "exhausted" and ledger.compression_action() == "stop")


def test_budget_reservation_safety():
    ledger = BudgetLedger(10)
    reservation = ledger.reserve("output", 5)
    check("实际消耗超过预留被拒", raises(lambda: ledger.commit(reservation, 6), BudgetExceeded))
    check("超量提交失败后预留仍在", ledger.reserved == 5 and ledger.used == 0)
    ledger.release(reservation)
    reservation = ledger.reserve("output", 5)
    check("同一账本可以重新预留", reservation.id != "")
    check("重复 commit 被拒", (ledger.commit(reservation, 5) is None) and raises(lambda: ledger.commit(reservation, 0), Exception))

    snapshot = ledger.snapshot()
    check("snapshot 含按类别账本", "by_category" in snapshot and "output" in snapshot["by_category"])
    check("snapshot JSON 可序列化", isinstance(json.dumps(snapshot), str))


def run_all():
    print("== Runtime Context ==")
    test_context()
    print("== Budget Ledger ==")
    test_budget()
    print("== Reservation Safety ==")
    test_budget_reservation_safety()
    passed = sum(_results)
    failed = len(_results) - passed
    print(f"\n== 汇总 ==\n{passed} 通过，{failed} 失败，共 {len(_results)} 项")
    return failed


if __name__ == "__main__":
    sys.exit(1 if run_all() else 0)
