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

interface Props {
  /** 技能装/卸之后回调，让外层的「帮我做」选择条跟着刷新 */
  onChanged?: () => void;
}

function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/** 每个插件给一个首字图标，认卡片时不用读字。 */
function glyphFor(id: string): string {
  const map: Record<string, string> = {
    "weekly-report": "周",
    "meeting-notes": "纪",
    "inbox-triage": "整",
    "quick-summarize": "读",
    "decision-log": "录",
    "brand-style": "样",
    "self-review": "挑",
    "clarify-first": "问",
    "polish-writing": "润",
    "research-digest": "研",
    "bug-hunt": "障",
    "code-review": "审",
    "project-scan": "摸",
    "api-debug": "调",
  };
  return map[id] ?? "＋";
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
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showPath, setShowPath] = useState(false);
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

  // 关键字过滤：搜插件名、能干什么、什么时候用
  const filtered = useMemo(() => {
    const q = kw.trim().toLowerCase();
    if (!q) return plugins;
    return plugins.filter((p) =>
      [p.name, p.description, p.when_to_use].join(" ").toLowerCase().includes(q),
    );
  }, [plugins, kw]);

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
    <section className="market" aria-label="插件">
      <header className="market-head">
        <h2>插件</h2>
        <button type="button" onClick={() => void refresh()} disabled={busy}>
          刷新
        </button>
      </header>

      <p className="market-lead">
        插件是一些已经写好用法的小帮手。添加之后，在对话页的「帮我做」里选它，它就会按自己的方式帮你做事。
      </p>

      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="market-notice">{notice}</div>}

      <div className="market-search">
        <input
          value={kw}
          onChange={(e) => setKw(e.target.value)}
          placeholder="找找看，比如「周报」「整理」"
          aria-label="搜索插件"
        />
      </div>

      <div className="market-grid">
        {filtered.map((p) => (
          <article className="pcard" key={p.id}>
            <div className="pcard-top">
              <span className="pcard-glyph">{glyphFor(p.id)}</span>
              <div className="pcard-title">
                <h3>{p.name}</h3>
                <span className="pcard-ver">v{p.version}</span>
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
            {kw ? `没找到和「${kw}」有关的插件。` : "暂时没有可添加的插件。"}
          </p>
        )}
      </div>

      {/* 已有的：只读清单 */}
      <div className="market-own">
        <div className="market-group-title">已经有的（{builtin.length + owned.length}）</div>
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
      </div>

      {/* 自己装包：折叠在底部，不抢主位 */}
      <div className="market-own">
        <button className="market-toggle" onClick={() => setShowPath((v) => !v)}>
          {showPath ? "▾" : "▸"} 装自己的包
        </button>
        {showPath && (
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
        )}
      </div>
    </section>
  );
}
