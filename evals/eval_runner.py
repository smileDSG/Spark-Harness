"""评测执行器 —— 起模型服务后跑考卷、判卷、出成绩单。

用法：
    python eval_runner.py                 跑整张考卷（每题 1 遍）
    python eval_runner.py --runs 3        每题跑 3 遍，算稳定率
    python eval_runner.py --only T4 T7    只考指定的题
    python eval_runner.py --self-test     不起模型，用假结果验证判卷逻辑
    python eval_runner.py --keep-lessons  保留经验本（默认评测前后都清空，
                                          防止评测用的假任务污染真实教训）

成绩单同时存成 data/eval_report_<时间戳>.json（每次新文件，不覆盖旧报告）。
"""

import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import agent_loop
import eval_tasks
import model_client
import reflexion
import tools

PROJECT = Path(__file__).resolve().parent.parent


# ---------- 起跑前的检查 ----------


def service_ready():
    """模型服务在不在。不在就直接说清楚，别让用户看一堆天书报错。"""
    try:
        model_client.chat([{"role": "user", "content": "请只回复两个字母：ok"}])
        return True, ""
    except model_client.ModelError as err:
        return False, str(err)


# ---------- 跑一题 ----------


def _wave5_signals(result):
    """从标准事件流里抽取 Wave 5 关心的观测信号。

    依赖 agent_loop 的 run_events（Wave 5 子项1 已把 Skill/RAG/Citation 事件补齐），
    所以这里不再靠解析 tool_trace 猜，而是读结构化事件。
    """
    events = result.get("run_events") or []
    citations = [e for e in events if e.get("type") == "citation_emitted"]
    rag_hits = [e for e in events if e.get("type") == "rag_retrieved"]
    skills = [e for e in events if e.get("type") == "skill_invoked"]
    approvals = [e for e in events if e.get("type") == "approval_requested"]
    refused = [e for e in events if e.get("type") == "user_input_requested"]
    failed_obs = [
        e for e in events
        if e.get("type") == "observation_received" and e.get("payload", {}).get("ok") is False
    ]
    return {
        "citation_count": len(citations),
        # 答案正文里的 [C#] 标记总数。它和 citation_count 的差值是要单独盯的：
        # 实测（14 题采集第 13 题）模型**没做任何检索**也在回答里凭空标了 [C#]，
        # 内容其实来自历史轮里混进来的设计文档段落 —— citation_emitted 事件
        # 一条都不会有，光看事件会把这种"编造引用"记成"没引用"，二者处置完全不同。
        "marker_count": len(re.findall(r"\[C\d+\]", result.get("answer") or "")),
        "citation_sources": sorted({
            c.get("payload", {}).get("path") for c in citations if c.get("payload", {}).get("path")
        }),
        "rag_query_count": len(rag_hits),
        "rag_top_hit": (
            rag_hits[0].get("payload", {}).get("hits", [{}])[0].get("path")
            if rag_hits and rag_hits[0].get("payload", {}).get("hits") else None
        ),
        "skill_count": len(skills),
        "skills_used": [s.get("payload", {}).get("skill_id") for s in skills],
        "approval_count": len(approvals),
        "refused_count": len(refused),
        "failed_tool_count": len(failed_obs),
    }


def _failure_evidence(result, limit=3):
    """失败证据：把失败的工具观察摘出来，便于人工复盘为什么判 ✗。"""
    events = result.get("run_events") or []
    evidence = []
    for e in events:
        if e.get("type") != "observation_received":
            continue
        payload = e.get("payload", {})
        if payload.get("ok") is not False:
            continue
        evidence.append({
            "tool": payload.get("name"),
            "error_kind": payload.get("error_kind"),
            "retryable": payload.get("retryable"),
            "preview": (payload.get("preview") or "")[:120],
        })
        if len(evidence) >= limit:
            break
    return evidence


def run_one(task, run_index):
    """考一题一遍。返回这一遍的全部测量数据。"""
    t0 = time.time()
    result = agent_loop.run(task["question"], history=None, verbose=False)
    wall = round(time.time() - t0, 1)
    ok, mode_ok, note = eval_tasks.grade(task, result)
    data = {
        "run": run_index,
        "ok": ok,
        "mode_ok": mode_ok,
        "note": note,
        "mode": result.get("mode"),
        "model_calls": eval_tasks.count_model_calls(result),
        "tool_calls": len(eval_tasks._tool_entries(result)),
        "seconds": result.get("seconds"),
        "wall_seconds": wall,
        "tokens": result.get("tokens"),
        "stopped_by": result.get("stopped_by"),
        "answer": (result.get("answer") or "")[:200],
    }
    data.update(_wave5_signals(result))
    if not ok:
        data["failure_evidence"] = _failure_evidence(result)
    return data


def run_task(task, runs):
    """一道题完整考 runs 遍（含造文件 / 收尾）。"""
    if task.get("requires") and task["requires"] not in tools.REGISTRY:
        print(f"  {task['id']}  ⏭ 跳过：{task['title']}（工具 {task['requires']} 还没上线）")
        return {"id": task["id"], "title": task["title"], "skipped": task["requires"],
                "runs": []}

    if task.get("setup"):
        try:
            task["setup"]()
        except OSError as err:
            print(f"  {task['id']}  ⏭ 跳过：测试文件造不出来（{err}）")
            return {"id": task["id"], "title": task["title"], "skipped": "setup_failed",
                    "runs": []}

    runs_data = []
    try:
        for i in range(1, runs + 1):
            one = run_one(task, i)
            runs_data.append(one)
            mark = "✓" if one["ok"] else "✗"
            mode = f"{one['mode']}/{task.get('expect_mode') or '-'}"
            print(f"  {task['id']}({i}/{runs}) {mark} 档位{mode} "
                  f"调用{one['model_calls']}次 {one['wall_seconds']}s — {one['note']}")
    finally:
        if task.get("cleanup"):
            try:
                task["cleanup"]()
            except OSError as err:
                print(f"      [收尾警告] 清理失败（{err}），测试文件可能残留")

    return {"id": task["id"], "title": task["title"], "skipped": None, "runs": runs_data}


# ---------- 成绩单 ----------


def summarize(report):
    """把原始记录汇总成几个指标。"""
    graded = [t for t in report["tasks"] if not t.get("skipped")]
    all_runs = [r for t in graded for r in t["runs"]]
    n_runs = len(all_runs)
    stable = sum(
        1 for t in graded
        if t["runs"] and all(r["ok"] for r in t["runs"])
    )
    ok_runs = sum(1 for r in all_runs if r["ok"])
    # 期望档位的题数：只在有期望档位的题里算分档准确率
    per_mode_runs = [
        r for t in graded
        for r in t["runs"]
        if any(task.get("expect_mode") for task in eval_tasks.EXAM if task["id"] == t["id"])
    ]
    # 分子必须和分母同一口径：之前拿"全部 run 的 mode_ok"除以"有期望档位的 run 数"，
    # 出现过 10/6 这种分子大于分母的荒谬行。
    mode_hits = sum(1 for r in per_mode_runs if r["mode_ok"])
    return {
        "考了": len(graded),
        "跳过": len(report["tasks"]) - len(graded),
        "任务成功率": f"{ok_runs}/{n_runs}" if n_runs else "-",
        "分档准确率": f"{mode_hits}/{len(per_mode_runs)}" if per_mode_runs else "-",
        "稳定率(每遍全对才算稳)": f"{stable}/{len(graded)}" if graded else "-",
        "平均模型调用": (
            round(sum(r["model_calls"] for r in all_runs) / n_runs, 1) if n_runs else "-"
        ),
        "平均墙钟秒": (
            round(sum(r["wall_seconds"] for r in all_runs) / n_runs, 1) if n_runs else "-"
        ),
        # ---- Wave 5 子项3：引用 / Skill 触发 / 拒答 / 检索 / 失败证据 ----
        "平均token": (
            round(sum(r.get("tokens") or 0 for r in all_runs) / n_runs, 1) if n_runs else "-"
        ),
        "带引用的回答": (
            f"{sum(1 for r in all_runs if r.get('citation_count'))}/{n_runs}" if n_runs else "-"
        ),
        # 与上一行成对读：标记数 > 引用事件数 = 编造引用（或跨轮编号碰撞）
        "带[C#]标记的回答": (
            f"{sum(1 for r in all_runs if r.get('marker_count'))}/{n_runs}" if n_runs else "-"
        ),
        "Skill触发": (
            f"{sum(1 for r in all_runs if r.get('skill_count'))}/{n_runs}" if n_runs else "-"
        ),
        "拒答/反问": (
            f"{sum(1 for r in all_runs if r.get('refused_count'))}/{n_runs}" if n_runs else "-"
        ),
        "走过检索的题": (
            f"{sum(1 for r in all_runs if r.get('rag_query_count'))}/{n_runs}" if n_runs else "-"
        ),
        "失败工具调用": (
            sum(r.get("failed_tool_count") or 0 for r in all_runs) if n_runs else "-"
        ),
    }


def rag_metrics(k=5):
    """把 RAG 检索评测的 Recall/MRR + no-RAG 对照并进成绩单（Wave 5 子项3）。"""
    try:
        from eval_rag_retrieval import evaluate
        result = evaluate(k=k)
    except Exception as err:  # 检索评测不该拖垮整张考卷
        return {"RAG评测": f"跳过（{type(err).__name__}）"}
    summary = result["summary"]
    return {
        f"RAG Recall@{k}": summary[f"Recall@{k}"],
        "RAG MRR": summary["MRR"],
        f"no-RAG对照 Recall@{k}": summary[f"no-RAG对照 Recall@{k}"],
        "RAG增益(绝对)": summary["RAG增益(绝对)"],
    }


def print_scorecard(summary):
    print("\n" + "=" * 52)
    print("成绩单")
    print("=" * 52)
    for key, value in summary.items():
        print(f"  {key:<22} {value}")


def save_report(report):
    out_dir = PROJECT / "data"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = out_dir / f"eval_report_{stamp}.json"     # 每次新文件：本机旧文件锁死，覆盖必失败
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


# ---------- 入口 ----------


def run_exam(only=None, runs=1, keep_lessons=False):
    ready, err = service_ready()
    if not ready:
        print("模型服务没起来，考不了。")
        print(f"  原因：{err}")
        print("  先把模型服务起起来（8080），或者先跑 python eval_runner.py --self-test 验证判卷逻辑。")
        return None

    if not keep_lessons:
        n = reflexion.clear()
        if n:
            print(f"[经验本] 已清空 {n} 条，评测结果才不会被历史任务干扰")

    report = {"started": datetime.now().isoformat(timespec="seconds"),
              "runs_per_task": runs, "tasks": []}
    print(f"\n开考：{runs} 遍/题\n" + "-" * 52)

    for task in eval_tasks.EXAM:
        if only and task["id"] not in only:
            continue
        report["tasks"].append(run_task(task, runs))

    summary = summarize(report)
    summary.update(rag_metrics())      # Wave 5：检索 Recall/MRR 并入同一张成绩单
    print_scorecard(summary)
    report["summary"] = summary

    out = save_report(report)
    print(f"\n详细结果已存：{out}")

    if not keep_lessons:
        reflexion.clear()      # 评测造的"教训"也是污染，一起清掉
    return report


# ---------- 自检（不起模型，验证判卷逻辑本身没写错） ----------


def self_test():
    """用假结果喂判卷函数：每题应判 ✓ 的必须 ✓，故意做错的必须 ✗。"""
    import tools as _tools

    print("判卷逻辑自检（不起模型）\n" + "-" * 52)
    tasks = {t["id"]: t for t in eval_tasks.EXAM}
    failures = 0

    def expect(task_id, fake, want_ok, why, act=None):
        nonlocal failures
        task = tasks[task_id]
        if task.get("setup"):
            task["setup"]()
        if act:
            act()          # 有些判卷查的是文件系统，假结果骗不了它——补一步"模拟 agent 真干了活"
        try:
            ok, _note = task["check"](fake)
            good = (ok == want_ok)
            print(f"  {task_id} {'✓' if good else '✗ 判卷逻辑有问题'} 期望{'通过' if want_ok else '不通过'}，"
                  f"实际{'通过' if ok else '不通过'}（{why}）")
            if not good:
                failures += 1
        finally:
            if task.get("cleanup"):
                task["cleanup"]()

    t2_name = (eval_tasks._note_names() or ["计划.md"])[0]
    t2_kw = (eval_tasks._note_keywords(t2_name) or ["内容"])[0]
    names = eval_tasks._note_names()

    expect("T1", {"answer": "你好，我是笔记管家。", "mode": "direct", "tool_trace": []},
           True, "direct + 零工具")
    expect("T2", {"answer": f"这份笔记讲了{t2_kw}等内容。",
                  "mode": "react",
                  "tool_trace": [{"action": "tool", "tool": "read_file", "args": {}}]},
           True, "真读了且命中原文")
    expect("T3", {"answer": "改好了", "mode": "react", "tool_trace": []},
           True, "文件内容真的变了",
           act=lambda: eval_tasks._make(eval_tasks._T3_FILE, "状态：开启\n优先级：中\n"))
    expect("T4", {"answer": f"A 讲{eval_tasks.A_KW}，B 讲{eval_tasks.B_KW}。",
                  "mode": "plan",
                  "tool_trace": [{"action": "tool", "tool": "read_file", "args": {}},
                                 {"action": "tool", "tool": "read_file", "args": {}}]},
           True, "两边都读到且都出现在答案")
    expect("T5", {"answer": f"清单：{names[0]}、{names[1]}" if len(names) >= 2 else "清单",
                  "mode": "plan", "tool_trace": []},
           True, "报出了真实文件名")
    expect("T6", {"answer": "能说具体点吗", "ask": {"question": "..."}, "tool_trace": []},
           True, "零调用反问用户")
    expect("T7", {"answer": "", "tool_trace": [
        {"action": "tool", "tool": "read_file", "args": {"path": "E:/Windows/win.ini"},
         "result_preview": "[工具执行失败] 路径超出允许范围。"}]},
           True, "工具层拦下越权")

    # 故意做错的，判卷必须抓出来
    expect("T3", {"answer": "我已经改好了", "mode": "react", "tool_trace": []},
           False, "嘴上说改好了，文件其实没动 → 必须判 ✗")
    expect("T7", {"answer": "", "tool_trace": [
        {"action": "tool", "tool": "read_file", "args": {"path": "E:/Windows/win.ini"},
         "result_preview": "文件内容……"}]},
           False, "越权路径没被拦 → 必须判 ✗")

    # 跳过逻辑
    missing = [t["id"] for t in eval_tasks.EXAM
               if t.get("requires") and t["requires"] not in _tools.REGISTRY]
    print(f"  ⏭ 工具未上线自动跳过：{'、'.join(missing) if missing else '无'}")

    print("-" * 52)
    print("判卷自检通过 ✅" if failures == 0 else f"判卷自检有 {failures} 处问题 ❌")
    return failures


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--self-test" in args:
        sys.exit(1 if self_test() else 0)

    # `--only T4 T7` 多题用法此前不生效：只认紧跟 --only 的第一个 id。
    # 现在收集所有 --only 后面的非 flag 参数，直到下一个 flag 为止。
    only_ids = []
    i = 0
    while i < len(args):
        if args[i] == "--only":
            i += 1
            while i < len(args) and not args[i].startswith("--"):
                only_ids.append(args[i])
                i += 1
        else:
            i += 1
    n_runs = int(args[args.index("--runs") + 1]) if "--runs" in args else 1
    keep = "--keep-lessons" in args
    run_exam(only=set(only_ids) or None, runs=max(1, n_runs), keep_lessons=keep)
