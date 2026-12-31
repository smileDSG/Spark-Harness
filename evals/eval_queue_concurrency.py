"""并发排队观测实验 —— 延迟方案 Slice A 收尾（2026-10-04）。

背景：9-29 实机 benchmark 直连进程内 agent_loop，queue_wait 样本为 0，
排队观测从未被真实验证过。本脚本打真实 HTTP 接口，验证三件事：

  1. 并发请求在 WorkerSupervisor（max_workers=1, max_queue=1）下的 queue_wait 观测；
  2. 排队超时（QUEUE_WAIT_SECONDS=30）被明确回 429，与模型调用失败可区分；
  3. queue_wait_seconds 随 trace 落库（traces 表有值，Slice A 验收项）。

用法：先起模型服务与 API（python run.py），再
  python eval_queue_concurrency.py --url http://127.0.0.1:8000

输出：data/eval_reports/queue_concurrency_<时间戳>.json + 控制台摘要。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path


def call(method: str, url: str, body: dict | None = None, token: str | None = None,
         timeout: float = 300):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, method=method, data=data)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            return err.code, json.loads(raw)
        except json.JSONDecodeError:
            return err.code, {"detail": raw}
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        return 0, {"detail": f"{type(err).__name__}: {err}"}


def ensure_user(base: str, username: str, password: str, invite: str) -> str:
    """注册（失败则登录），返回 token。"""
    status, data = call("POST", f"{base}/auth/register",
                        {"username": username, "password": password, "invite_code": invite})
    if status == 200 and isinstance(data, dict) and data.get("token"):
        return data["token"]
    status, data = call("POST", f"{base}/auth/login",
                        {"username": username, "password": password})
    if status == 200 and isinstance(data, dict) and data.get("token"):
        return data["token"]
    raise SystemExit(f"拿不到 token：register/login -> {status} {data}")


def fire_one(base: str, token: str, text: str) -> dict:
    t0 = time.monotonic()
    status, data = call("POST", f"{base}/agent", {"text": text}, token=token)
    e2e = round(time.monotonic() - t0, 3)
    row = {"status": status, "e2e_client_seconds": e2e,
           "queue_wait_seconds": None, "stopped_by": None, "error": None}
    if isinstance(data, dict):
        row["queue_wait_seconds"] = data.get("queue_wait_seconds")
        row["stopped_by"] = data.get("stopped_by")
        if status != 200:
            row["error"] = str(data.get("detail"))[:200]
    else:
        row["error"] = f"非 JSON 响应：{str(data)[:120]}"
    return row


def run_phase(base, token, texts: list[str], concurrency: int, timeout: float) -> list[dict]:
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(fire_one, base, token, t) for t in texts]
        return [f.result(timeout=timeout) for f in futures]


def summarize(rows: list[dict]) -> dict:
    waits = sorted(r["queue_wait_seconds"] for r in rows if r["queue_wait_seconds"] is not None)
    def pct(p):
        return round(waits[max(0, int(len(waits) * p) - 1)], 3) if waits else None
    return {
        "n": len(rows),
        "http_200": sum(1 for r in rows if r["status"] == 200),
        "http_429": sum(1 for r in rows if r["status"] == 429),
        "other_status": sorted({r["status"] for r in rows if r["status"] not in (200, 429)}),
        "queue_wait_samples": len(waits),
        "queue_wait_max": round(max(waits), 3) if waits else None,
        "queue_wait_p50": pct(0.5),
        "e2e_client_max": round(max((r["e2e_client_seconds"] for r in rows), default=0), 3),
        "errors": [r["error"] for r in rows if r["error"]],
    }


def check_traces(username: str, since_epoch: float) -> dict:
    import config
    db = (config.PROJECT_DIR / config.DB_PATH).resolve()
    con = sqlite3.connect(str(db))
    try:
        rows = con.execute(
            "SELECT id, stopped_by, queue_wait_seconds FROM traces "
            "WHERE owner=? AND created_at >= ? ORDER BY created_at",
            (username, datetime.fromtimestamp(since_epoch).strftime("%Y-%m-%d %H:%M:%S")),
        ).fetchall()
        return {
            "trace_rows": len(rows),
            "with_queue_wait": sum(1 for r in rows if r[2] is not None),
            "queue_wait_values": [r[2] for r in rows],
            "stopped_by": sorted({r[1] or "?" for r in rows}),
        }
    finally:
        con.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="并发排队观测实验")
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--user", default="queue_exp")
    parser.add_argument("--password", default="queue_exp_2026")
    parser.add_argument("--invite", default="SPARK-2026")
    parser.add_argument("--fast", type=int, default=6, help="快问并发数（direct）")
    parser.add_argument("--heavy", type=int, default=8, help="重任务并发数（用于挤爆排队窗口）")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    base = args.url.rstrip("/")

    status, _ = call("GET", f"{base}/health")
    if status != 200:
        raise SystemExit(f"服务未启动：{base}/health -> {status}")
    token = ensure_user(base, args.user, args.password, args.invite)
    print(f"[auth] ok user={args.user}")

    started = time.time()
    report = {"version": "queue_concurrency_v1", "url": base, "user": args.user,
              "started_at": datetime.now(timezone.utc).isoformat()}

    fast_texts = [f"请直接回答：{i} 加 {i + 1} 等于几？只回答数字。" for i in range(args.fast)]
    print(f"[phase A] {args.fast} 路并发 direct 快问…")
    fast_rows = run_phase(base, token, fast_texts, args.fast, timeout=300)
    report["phase_a_direct"] = {"rows": fast_rows, "summary": summarize(fast_rows)}

    heavy_texts = ["把所有笔记都读一遍，然后总结我整个笔记库的主题。"] * args.heavy
    print(f"[phase B] {args.heavy} 路并发重任务（预期尾部 429）…")
    heavy_rows = run_phase(base, token, heavy_texts, args.heavy, timeout=600)
    report["phase_b_heavy"] = {"rows": heavy_rows, "summary": summarize(heavy_rows)}

    report["traces"] = check_traces(args.user, started)
    print("[traces]", json.dumps(report["traces"], ensure_ascii=False))

    import config
    out = Path(args.output) if args.output else (
        config.PROJECT_DIR / "data/eval_reports" /
        f"queue_concurrency_{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print("[summary A]", json.dumps(report["phase_a_direct"]["summary"], ensure_ascii=False))
    print("[summary B]", json.dumps(report["phase_b_heavy"]["summary"], ensure_ascii=False))
    print("[output]", out)

    a, b = report["phase_a_direct"]["summary"], report["phase_b_heavy"]["summary"]
    ok = (a["http_200"] == a["n"] and a["queue_wait_samples"] > 0
          and report["traces"]["with_queue_wait"] > 0)
    print("[verdict]", "PASS" if ok else "CHECK", "—— queue_wait 观测链路" ,
          "已验证" if ok else "未完全验证（见报告）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
