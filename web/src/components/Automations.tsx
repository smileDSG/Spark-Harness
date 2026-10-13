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

function scheduleLabel(schedule: string): string {
  const daily = /^daily:(\d{2}:\d{2})$/.exec(schedule);
  if (daily) return `每天 ${daily[1]}`;

  const interval = /^every:(\d+)$/.exec(schedule);
  if (interval) return `每隔 ${interval[1]} 分钟`;

  return schedule;
}

function runTimeLabel(value: string | null): string {
  return value ? value.slice(5, 16) : "尚未运行";
}

export default function Automations() {
  const [items, setItems] = useState<AutomationItem[]>([]);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [prompt, setPrompt] = useState("");
  const [scheduleMode, setScheduleMode] = useState<"daily" | "every">("daily");
  const [dailyTime, setDailyTime] = useState("09:00");
  const [intervalMinutes, setIntervalMinutes] = useState("60");
  const [busy, setBusy] = useState(false);
  const [runsFor, setRunsFor] = useState<number | null>(null);
  const [runs, setRuns] = useState<AutomationRun[]>([]);

  const schedule = scheduleMode === "daily" ? `daily:${dailyTime}` : `every:${intervalMinutes}`;
  const validInterval = /^\d{1,6}$/.test(intervalMinutes) && Number(intervalMinutes) >= 1;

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
    if (scheduleMode === "every" && !validInterval) {
      setError("执行间隔至少为 1 分钟");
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
      <div className="auto-page">
        <form
          className="auto-create"
          onSubmit={(event) => {
            event.preventDefault();
            void create();
          }}
        >
          <div className="auto-create-head">
            <div>
              <h2>新建定时任务</h2>
              <p>设置要做的事和执行时间，到点后会自动运行。</p>
            </div>
          </div>

          <div className="auto-fields">
            <label className="auto-field">
              <span>任务名称</span>
              <input
                placeholder="例如：每日早报"
                value={name}
                onChange={(event) => setName(event.target.value)}
                autoComplete="off"
              />
            </label>

            <div className="auto-field">
              <span>执行频率</span>
              <div className="auto-schedule-controls">
                <div className="auto-schedule-modes" role="group" aria-label="执行频率">
                  <button
                    type="button"
                    aria-pressed={scheduleMode === "daily"}
                    className={scheduleMode === "daily" ? "active" : ""}
                    onClick={() => setScheduleMode("daily")}
                  >
                    每天
                  </button>
                  <button
                    type="button"
                    aria-pressed={scheduleMode === "every"}
                    className={scheduleMode === "every" ? "active" : ""}
                    onClick={() => setScheduleMode("every")}
                  >
                    间隔
                  </button>
                </div>
                {scheduleMode === "daily" ? (
                  <input
                    className="auto-time-input"
                    type="time"
                    aria-label="每天执行时间"
                    value={dailyTime}
                    onChange={(event) => setDailyTime(event.target.value)}
                  />
                ) : (
                  <div className="auto-interval-control">
                    <input
                      type="number"
                      min="1"
                      max="999999"
                      step="1"
                      aria-label="间隔分钟数"
                      value={intervalMinutes}
                      onChange={(event) => setIntervalMinutes(event.target.value)}
                    />
                    <span>分钟</span>
                  </div>
                )}
              </div>
              <small>{scheduleMode === "daily" ? "按本地时间每天运行一次" : "按设定的分钟间隔重复运行"}</small>
            </div>

            <label className="auto-field auto-field-wide">
              <span>执行内容</span>
              <textarea
                placeholder="例如：把今天新增和修改的笔记整理成一段早报"
                rows={4}
                value={prompt}
                onChange={(event) => setPrompt(event.target.value)}
              />
            </label>
          </div>

          <div className="auto-create-foot">
            <span>任务会使用当前账号和工作目录运行。</span>
            <button className="auto-create-btn" type="submit" disabled={busy || !name.trim() || !prompt.trim() || (scheduleMode === "every" && !validInterval)}>
              {busy ? "处理中…" : "创建任务"}
            </button>
          </div>
        </form>

        {error && <div className="auto-error" role="alert">{error}</div>}

        <section className="auto-list" aria-label="定时任务列表">
          <header className="auto-list-head">
            <div>
              <h2>任务列表</h2>
              <span>{items.length} 项</span>
            </div>
            <button className="auto-refresh" type="button" onClick={reload}>刷新</button>
          </header>

          {items.length === 0 && (
            <div className="auto-empty">
              <strong>还没有定时任务</strong>
              <span>创建后，任务会按设定时间自动运行。</span>
            </div>
          )}

          {items.map((item) => (
            <article className="auto-item" key={item.id}>
              <div className="auto-item-head">
                <div className="auto-item-title">
                  <h3>{item.name}</h3>
                  <span className="auto-schedule">{scheduleLabel(item.schedule)}</span>
                </div>
                <span className={"auto-state" + (item.enabled ? " on" : "")}>
                  {item.enabled ? "已启用" : "已停用"}
                </span>
              </div>

              <p className="auto-prompt">{item.prompt}</p>

              <div className="auto-item-meta">
                <span><b>下次运行</b>{runTimeLabel(item.next_run_at)}</span>
                <span><b>上次运行</b>{runTimeLabel(item.last_run_at)}</span>
                <span><b>运行次数</b>{item.run_count}</span>
              </div>

              <div className="auto-actions">
                <button type="button" onClick={() => toggle(item)} disabled={busy}>
                  {item.enabled ? "停用" : "启用"}
                </button>
                <button className="auto-run-button" type="button" onClick={() => void runNow(item)} disabled={busy}>
                  立即运行
                </button>
                <button
                  type="button"
                  aria-expanded={runsFor === item.id}
                  onClick={() => void showRuns(item)}
                >
                  {runsFor === item.id ? "收起记录" : "运行记录"}
                </button>
                <button className="auto-danger" type="button" onClick={() => void remove(item)} disabled={busy}>
                  删除
                </button>
              </div>

              {runsFor === item.id && (
                <ul className="auto-runs">
                  {runs.length === 0 && <li className="auto-empty">还没有运行记录</li>}
                  {runs.map((run) => (
                    <li key={run.id}>
                      <span className={"auto-run-status auto-run-" + run.status}>
                        {RUN_STATUS[run.status] ?? run.status}
                      </span>
                      <time>{run.started_at.slice(5, 16)}</time>
                      <span className="auto-run-text">{run.error || run.answer_preview || "暂无结果"}</span>
                    </li>
                  ))}
                </ul>
              )}
            </article>
          ))}
        </section>
      </div>
    </div>
  );
}
