import { useCallback, useEffect, useState } from "react";
import {
  createAutomation,
  deleteAutomation,
  fetchAutomationRuns,
  fetchAutomations,
  patchAutomation,
  runAutomationNow,
} from "../api";
import type { AutomationItem, AutomationRun } from "../types";

/**
 * 自动化流程页 —— 定时任务 = 一条提示词 + 一个调度（桌面/移动共用）。
 *
 * 对照 2026-10-06 harness 调研：Codex / Claude Code / WorkBuddy / ZCode 都有
 * "定时任务"这条自动化底线。这里只做克制的两种调度：every:<分钟> / daily:HH:MM。
 * 执行走与手动请求完全相同的链路（owner / 工作根 / 预算门一致），不开特权。
 */

const RUN_STATUS: Record<string, string> = {
  running: "运行中",
  ok: "成功",
  error: "失败",
};

export default function Automations() {
  const [items, setItems] = useState<AutomationItem[]>([]);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [prompt, setPrompt] = useState("");
  const [schedule, setSchedule] = useState("daily:09:00");
  const [busy, setBusy] = useState(false);
  const [runsFor, setRunsFor] = useState<number | null>(null);
  const [runs, setRuns] = useState<AutomationRun[]>([]);

  const reload = useCallback(() => {
    fetchAutomations().then(setItems).catch((e) => setError(String(e?.message ?? e)));
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  const toggle = async (item: AutomationItem) => {
    setError("");
    try {
      await patchAutomation(item.id, { enabled: item.enabled === 0 });
      reload();
    } catch (e: any) {
      setError(String(e?.message ?? e));
    }
  };

  const remove = async (item: AutomationItem) => {
    setError("");
    try {
      await deleteAutomation(item.id);
      if (runsFor === item.id) {
        setRunsFor(null);
        setRuns([]);
      }
      reload();
    } catch (e: any) {
      setError(String(e?.message ?? e));
    }
  };

  const runNow = async (item: AutomationItem) => {
    setError("");
    setBusy(true);
    try {
      const result = await runAutomationNow(item.id);
      if (result.status !== "ok") {
        setError(result.error || "运行失败");
      }
      reload();
    } catch (e: any) {
      setError(String(e?.message ?? e));
    } finally {
      setBusy(false);
    }
  };

  const showRuns = async (item: AutomationItem) => {
    setError("");
    if (runsFor === item.id) {
      setRunsFor(null);
      setRuns([]);
      return;
    }
    try {
      setRuns(await fetchAutomationRuns(item.id));
      setRunsFor(item.id);
    } catch (e: any) {
      setError(String(e?.message ?? e));
    }
  };

  const create = async () => {
    setError("");
    if (!name.trim() || !prompt.trim()) {
      setError("名称和提示词都不能为空");
      return;
    }
    setBusy(true);
    try {
      await createAutomation({ name: name.trim(), prompt: prompt.trim(), schedule: schedule.trim() });
      setName("");
      setPrompt("");
      reload();
    } catch (e: any) {
      setError(String(e?.message ?? e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="automations">
      <section className="auto-create">
        <h3>新建自动化</h3>
        <p className="auto-hint">
          到点后用你的账号、你的工作根、同一套预算门执行一次提示词。
          调度支持 <code>every:分钟</code>（如 every:60）或 <code>daily:时:分</code>（如 daily:09:00）。
        </p>
        <input
          placeholder="名称（如：每日早报）"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <textarea
          placeholder="到点要做什么（提示词），如：把今天改过的笔记整理成一段早报"
          rows={3}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
        />
        <input
          placeholder="every:60 或 daily:09:00"
          value={schedule}
          onChange={(e) => setSchedule(e.target.value)}
        />
        <button className="auto-create-btn" onClick={create} disabled={busy}>
          {busy ? "处理中…" : "创建"}
        </button>
      </section>

      {error && <div className="auto-error">{error}</div>}

      <section className="auto-list">
        {items.length === 0 && (
          <p className="auto-empty">还没有自动化。上面建一个，到点自动执行。</p>
        )}
        {items.map((item) => (
          <div className="auto-item" key={item.id}>
            <div className="auto-item-head">
              <strong>{item.name}</strong>
              <span className={"auto-state" + (item.enabled ? " on" : "")}>
                {item.enabled ? "已启用" : "已停用"}
              </span>
            </div>
            <div className="auto-schedule">
              调度 <code>{item.schedule}</code>
              {item.next_run_at && <span> · 下次 {item.next_run_at.slice(5, 16)}</span>}
              {item.last_run_at && <span> · 上次 {item.last_run_at.slice(5, 16)}</span>}
              <span> · 已跑 {item.run_count} 次</span>
            </div>
            <div className="auto-prompt">{item.prompt}</div>
            <div className="auto-actions">
              <button onClick={() => toggle(item)} disabled={busy}>
                {item.enabled ? "停用" : "启用"}
              </button>
              <button onClick={() => runNow(item)} disabled={busy}>立即跑一次</button>
              <button onClick={() => showRuns(item)}>
                {runsFor === item.id ? "收起历史" : "运行历史"}
              </button>
              <button className="auto-danger" onClick={() => remove(item)} disabled={busy}>
                删除
              </button>
            </div>
            {runsFor === item.id && (
              <ul className="auto-runs">
                {runs.length === 0 && <li className="auto-empty">还没有运行记录</li>}
                {runs.map((r) => (
                  <li key={r.id}>
                    <span className={"auto-run-status auto-run-" + r.status}>
                      {RUN_STATUS[r.status] ?? r.status}
                    </span>
                    <span>{r.started_at.slice(5, 16)}</span>
                    <span className="auto-run-text">
                      {r.error || r.answer_preview || ""}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}
      </section>
    </div>
  );
}
