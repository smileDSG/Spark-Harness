import { useCallback, useEffect, useState } from "react";
import { ExpertInfo, fetchExperts } from "../api";
import { expertHint } from "../labels";

function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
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

  const renderExpert = (x: ExpertInfo) => (
    <article className="skill-card" key={x.id}>
      <div className="skill-card-head">
        <span className="skill-card-name">{x.name}</span>
        <span className={"skill-badge " + (x.id === def ? "builtin" : "")}>
          {x.id === def ? "推荐" : "可选"}
        </span>
      </div>
      <p className="skill-card-desc">{expertHint(x) || x.description}</p>
    </article>
  );

  return (
    <section className="skill-market" aria-label="助手">
      <header className="skill-market-head">
        <h2>可以交给谁</h2>
        <button type="button" onClick={() => void refresh()} disabled={busy}>
          刷新
        </button>
      </header>

      {error && <div className="error-banner">{error}</div>}

      <p className="skill-install-hint">
        不同的助手擅长的事不一样。在聊天页上方的「帮我做」里选一个，
        接下来的提问就会交给它。不选也可以，笔记管家什么都会一点。
      </p>

      <div className="skill-market-list">
        <div className="skill-group-title">共 {experts.length} 位</div>
        {experts.length === 0 && <p className="skill-empty">暂时没有可选的助手。</p>}
        {experts.map(renderExpert)}
      </div>
    </section>
  );
}
