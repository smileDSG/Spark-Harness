import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  PluginInfo,
  SkillInfo,
  fetchPlugins,
  fetchSkills,
  installPlugin,
  installSkillFromPath,
  installSkillFromZip,
  uninstallSkill,
} from "../api";
import { skillHint } from "../labels";
import CapabilityTabs from "./CapabilityTabs";

interface Props {
  /** 技能装/卸之后回调，让外层的「帮我做」选择条跟着刷新 */
  onChanged?: () => void;
}

function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

const CATEGORIES = [
  { id: "all", label: "全部" },
  { id: "notes", label: "笔记整理" },
  { id: "writing", label: "写作表达" },
  { id: "research", label: "资料研究" },
  { id: "development", label: "开发" },
] as const;

type CategoryId = (typeof CATEGORIES)[number]["id"];

function categoryFor(id: string): Exclude<CategoryId, "all"> {
  if (["weekly-report", "meeting-notes", "inbox-triage", "decision-log"].includes(id)) return "notes";
  if (["brand-style", "self-review", "clarify-first", "polish-writing"].includes(id)) return "writing";
  if (["quick-summarize", "research-digest"].includes(id)) return "research";
  return "development";
}

function categoryLabelFor(id: string): string {
  return CATEGORIES.find((item) => item.id === categoryFor(id))?.label ?? "开发";
}

/**
 * 插件市场 —— 一眼看懂每个插件能干什么，点一下就装上。
 *
 * 分两块：
 *   1. 能添加的（预置插件货架，GET /plugins）：卡片带说明 + 触发例句 + 「添加」
 *   2. 已经有的（内置 + 已装）：只读的清单，右侧可卸载
 *
 * 底部还留着"从本地路径装"的入口：想装自己的包的人用得着，
 * 但它不占主位——普通用户只需要点「添加」。
 *
 * 组件本身不区分桌面/手机：外层套什么壳由调用方决定。
 */
export default function SkillMarket({ onChanged }: Props) {
  const [plugins, setPlugins] = useState<PluginInfo[]>([]);
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [kw, setKw] = useState("");
  const [category, setCategory] = useState<CategoryId>("all");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [path, setPath] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    try {
      const [p, s] = await Promise.all([fetchPlugins(), fetchSkills()]);
      setPlugins(p.plugins);
      setSkills(s.skills);
      setError(null);
    } catch (e) {
      setError(errMsg(e));
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // 搜索和分类都只影响目录展示，不影响已安装技能。
  const filtered = useMemo(() => {
    const q = kw.trim().toLowerCase();
    return plugins.filter((p) =>
      (category === "all" || categoryFor(p.id) === category) &&
      (!q || [p.name, p.description, p.when_to_use].join(" ").toLowerCase().includes(q)),
    );
  }, [plugins, kw, category]);

  const add = async (p: PluginInfo) => {
    setBusy(true);
    setNotice(null);
    setError(null);
    try {
      await installPlugin(p.id);
      setNotice(`「${p.name}」已添加，在对话页的「帮我做」里就能选它了。`);
      await refresh();
      onChanged?.();
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (s: SkillInfo) => {
    if (!window.confirm(`卸载「${s.name}」？卸载后它就不好用了。`)) return;
    setBusy(true);
    setNotice(null);
    setError(null);
    try {
      await uninstallSkill(s.id);
      setNotice(`已卸载「${s.name}」。`);
      await refresh();
      onChanged?.();
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const installFromPath = async () => {
    setBusy(true);
    setNotice(null);
    setError(null);
    try {
      const s = await installSkillFromPath(path.trim());
      setNotice(`已添加「${s.name}」。`);
      setPath("");
      await refresh();
      onChanged?.();
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const installFromZip = async (file: File | null) => {
    if (!file) return;
    setBusy(true);
    setNotice(null);
    setError(null);
    try {
      const s = await installSkillFromZip(file);
      setNotice(`已添加「${s.name}」。`);
      await refresh();
      onChanged?.();
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  };

  const owned = skills.filter((s) => s.source === "installed");
  const builtin = skills.filter((s) => s.source !== "installed");

  return (
    <section className="market skill-directory" aria-label="技能">
      <CapabilityTabs active="skills" />
      <header className="market-head">
        <div>
          <h2>技能库</h2>
          <p className="market-subtitle">为常见任务添加专用做事方式</p>
        </div>
        <button type="button" onClick={() => void refresh()} disabled={busy}>
          刷新
        </button>
      </header>

      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="market-notice">{notice}</div>}

      <div className="market-tools">
        {plugins.length > 4 && (
          <div className="market-search">
            <input
              value={kw}
              onChange={(e) => setKw(e.target.value)}
              placeholder="搜索技能"
              aria-label="搜索技能"
            />
          </div>
        )}
        <div className="market-filters" role="group" aria-label="技能分类">
          {CATEGORIES.map((item) => (
            <button
              key={item.id}
              type="button"
              aria-pressed={category === item.id}
              className={category === item.id ? "active" : ""}
              onClick={() => setCategory(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      <div className="market-result-count" aria-live="polite">找到 {filtered.length} 个技能</div>

      <div className="market-grid">
        {filtered.map((p) => (
          <article className="pcard" key={p.id}>
            <div className="pcard-top">
              <div className="pcard-title">
                <h3>{p.name}</h3>
                <span className="pcard-category">{categoryLabelFor(p.id)}</span>
              </div>
            </div>
            <p className="pcard-desc">{p.description}</p>
            {p.needs_shell && (
              <p className="pcard-warn">会用到终端，能在电脑上执行命令</p>
            )}
            <p className="pcard-when">
              <span className="pcard-when-label">这样用</span>
              {p.when_to_use}
            </p>
            <div className="pcard-foot">
              {p.installed ? (
                <span className="pcard-added">已添加</span>
              ) : (
                <button
                  type="button"
                  className="pcard-add"
                  disabled={busy}
                  onClick={() => void add(p)}
                >
                  添加
                </button>
              )}
            </div>
          </article>
        ))}
        {filtered.length === 0 && (
          <p className="market-empty">
            {kw ? `没找到和「${kw}」有关的技能。` : "这个分类里暂时没有技能。"}
          </p>
        )}
      </div>

      <div className="market-own">
        <details className="market-disclosure">
          <summary className="market-disclosure-summary">
            <span>已添加的技能</span>
            <span className="market-disclosure-count">{builtin.length + owned.length}</span>
          </summary>
          <div className="own-list">
            {builtin.map((s) => (
              <div className="own-row" key={s.id}>
                <span className="own-name">{s.name}</span>
                <span className="own-desc">{skillHint(s) || s.description}</span>
                <span className="own-tag">自带</span>
              </div>
            ))}
            {owned.map((s) => (
              <div className="own-row" key={s.id}>
                <span className="own-name">{s.name}</span>
                <span className="own-desc">{s.description}</span>
                <button
                  className="own-remove"
                  type="button"
                  disabled={busy}
                  onClick={() => void remove(s)}
                >
                  卸载
                </button>
              </div>
            ))}
          </div>
        </details>
      </div>

      <div className="market-own">
        <details className="market-disclosure">
          <summary className="market-disclosure-summary">安装自己的技能包</summary>
          <div className="market-path">
            <p className="market-path-hint">
              技能包是一个文件夹（里面放一份 SKILL.md）或者它的 zip。想分享给别人时用这条。
            </p>
            <div className="market-path-row">
              <input
                value={path}
                onChange={(e) => setPath(e.target.value)}
                placeholder="技能包所在路径，例如 E:/我的技能包"
                onKeyDown={(e) => {
                  if (e.key === "Enter" && path.trim() && !busy) void installFromPath();
                }}
              />
              <button
                type="button"
                disabled={busy || !path.trim()}
                onClick={() => void installFromPath()}
              >
                安装
              </button>
            </div>
            <div className="market-path-row">
              <input
                ref={fileInput}
                type="file"
                accept=".zip"
                hidden
                onChange={(e) => void installFromZip(e.target.files?.[0] ?? null)}
              />
              <button type="button" disabled={busy} onClick={() => fileInput.current?.click()}>
                上传 zip
              </button>
            </div>
          </div>
        </details>
      </div>
    </section>
  );
}
