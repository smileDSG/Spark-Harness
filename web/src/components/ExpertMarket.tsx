import { useCallback, useEffect, useMemo, useState } from "react";
import { ExpertInfo, fetchExperts } from "../api";
import { expertHint } from "../labels";
import CapabilityTabs from "./CapabilityTabs";

function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function expertCategory(expert: ExpertInfo): string {
  const text = `${expert.id} ${expert.name} ${expert.description} ${expert.skills.join(" ")}`.toLowerCase();
  if (/code|dev|debug|开发|代码|工程/.test(text)) return "开发工程";
  if (/research|search|study|研究|资料|调研/.test(text)) return "资料研究";
  if (/write|content|文案|写作|创作/.test(text)) return "写作创作";
  if (/note|笔记|文档|记录/.test(text)) return "笔记管理";
  return "通用助手";
}

/**
 * 助手列表 —— 告诉用户「可以交给谁做什么」。
 *
 * 不展示 id / model_name / max_turns 这类实现细节：普通用户只关心
 * 「选了它之后会帮我干什么」。组件本身不区分桌面/手机。
 */
export default function ExpertMarket() {
  const [experts, setExperts] = useState<ExpertInfo[]>([]);
  const [def, setDef] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("全部");

  const refresh = useCallback(async () => {
    setBusy(true);
    try {
      const data = await fetchExperts();
      setExperts(data.experts);
      setDef(data.default);
      setError(null);
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const categories = useMemo(
    () => ["全部", ...new Set(experts.map(expertCategory))],
    [experts],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return experts.filter((expert) =>
      (category === "全部" || expertCategory(expert) === category) &&
      (!q || `${expert.name} ${expert.description} ${expert.skills.join(" ")}`.toLowerCase().includes(q)),
    );
  }, [experts, query, category]);

  const renderExpert = (x: ExpertInfo) => (
    <article className="skill-card" key={x.id}>
      <div className="skill-card-head">
        <span className="skill-card-name">{x.name}</span>
        {x.id === def && <span className="skill-badge builtin">默认</span>}
      </div>
      <p className="skill-card-desc">{expertHint(x) || x.description}</p>
      <div className="expert-category">{expertCategory(x)}</div>
    </article>
  );

  return (
    <section className="skill-market expert-market" aria-label="专家">
      <CapabilityTabs active="experts" />
      <header className="skill-market-head">
        <div>
          <h2>专家库</h2>
          <p className="market-subtitle">按擅长方向挑选助手</p>
        </div>
        <button type="button" onClick={() => void refresh()} disabled={busy}>
          刷新
        </button>
      </header>

      {error && <div className="error-banner">{error}</div>}

      <div className="skill-market-list">
        <div className="market-tools">
          {experts.length > 4 && (
            <div className="market-search">
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="搜索专家"
                aria-label="搜索专家"
              />
            </div>
          )}
          {categories.length > 2 && (
            <div className="market-filters" role="group" aria-label="专家分类">
              {categories.map((item) => (
                <button
                  key={item}
                  type="button"
                  aria-pressed={category === item}
                  className={category === item ? "active" : ""}
                  onClick={() => setCategory(item)}
                >
                  {item}
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="market-result-count" aria-live="polite">找到 {filtered.length} 位专家</div>
        {filtered.length === 0 && <p className="skill-empty">没有符合条件的专家。</p>}
        <div className="expert-grid">{filtered.map(renderExpert)}</div>
      </div>
    </section>
  );
}
