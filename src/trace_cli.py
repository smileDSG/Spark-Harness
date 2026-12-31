"""trace 命令行查看工具 —— "黑匣子"的读数面。

用法：
    python trace_cli.py            看最近 10 次请求
    python trace_cli.py stats      看最近 7 天的统计
    python trace_cli.py t2026...   看某一次请求的完整过程
"""

import sys

import tracer as trace_store

MARK = {
    "tool_call": "[工具]",
    "final": "[作答]",
    "budget": "[预算]",
    "loop": "[卡死]",
    "error": "[错误]",
}


def show_list(limit=10):
    rows = trace_store.list_traces(limit)
    if not rows:
        print("还没有任何记录。")
        return
    print(f"最近 {len(rows)} 次请求：\n")
    print(f"{'请求编号':<24}{'轮数':>5}{'耗时':>8}{'tokens':>8}  {'结束原因':<14}问题")
    print("-" * 110)
    for r in rows:
        print(
            f"{r['id']:<24}{r['rounds'] or 0:>5}{r['seconds'] or 0:>7.2f}s"
            f"{r['tokens'] or 0:>8}  {r['stopped_by'] or '':<14}{(r['question'] or '')[:34]}"
        )


def show_detail(trace_id):
    detail = trace_store.get_trace(trace_id)
    if not detail:
        print(f"没有找到编号为 {trace_id} 的记录。")
        return
    print("=" * 70)
    print("请求编号：", detail["id"])
    print("会话编号：", detail["session_id"])
    print("问题　　：", detail["question"])
    print(
        f"结果　　：{detail['rounds']} 轮 / {detail['seconds']} 秒 / "
        f"{detail['tokens']} tokens / 结束原因：{detail['stopped_by']}"
    )
    print("回答预览：", detail["answer_preview"])
    print("=" * 70)
    print("完整过程：")
    for e in detail["events"]:
        mark = MARK.get(e["event"], "[其他]")
        print(f"  {mark} 第{e['round']}轮  {e['detail']}")


def show_stats(days=7):
    data = trace_store.stats(days)
    s = data["summary"] or {}

    def fmt(value):
        return "-" if value is None else value

    print(f"最近 {days} 天统计")
    print("=" * 46)
    print("请求总数        :", s.get("requests") or 0)
    print("平均轮数        :", s.get("avg_rounds") or 0)
    print("平均耗时        :", s.get("avg_seconds") or 0, "秒")
    print("累计 tokens     :", s.get("total_tokens") or 0)
    print("累计耗时        :", round(s.get("total_seconds") or 0, 1), "秒")
    print("工具调用失败次数:", data["failed_tool_calls"])

    print("\n延迟分位数（样本 / P50 / P95 / P99）：")
    for name, item in data.get("latency", {}).items():
        print(
            f"  {name:<24} {item.get('samples', 0):>4} / "
            f"{fmt(item.get('p50'))} / {fmt(item.get('p95'))} / "
            f"{fmt(item.get('p99'))} 秒"
        )

    model_latency = data.get("stage_latency", {}).get("model", {})
    if model_latency:
        print("\n模型阶段分位数：")
        for stage, item in model_latency.items():
            print(
                f"  {stage:<20} {item.get('samples', 0):>4} / "
                f"{fmt(item.get('p50'))} / {fmt(item.get('p95'))} / "
                f"{fmt(item.get('p99'))} 秒"
            )

    print("进展分类：")
    if data.get("progress_classifications"):
        for item in data["progress_classifications"]:
            print(f"  {item['classification']:<22} {item['times']} 次")
    else:
        print("  （还没有进展分类记录）")

    print("循环决策：")
    if data.get("loop_decisions"):
        for item in data["loop_decisions"]:
            print(f"  {item['decision']:<22} {item['times']} 次")
    else:
        print("  （还没有循环决策记录）")

    print("\n工具调用排行：")
    if data["tool_calls"]:
        for t in data["tool_calls"]:
            print(f"  {t['tool']:<16} {t['calls']} 次")
    else:
        print("  （还没有工具调用记录）")

    print("\n结束原因分布：")
    for r in data["stopped_by"]:
        print(f"  {r['stopped_by']:<16} {r['times']} 次")


if __name__ == "__main__":
    trace_store.init_db()
    args = sys.argv[1:]
    if not args:
        show_list()
    elif args[0] == "stats":
        show_stats(int(args[1]) if len(args) > 1 else 7)
    else:
        show_detail(args[0])
