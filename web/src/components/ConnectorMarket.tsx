import { useCallback, useEffect, useMemo, useState } from "react";
import { ConnectorInfo, fetchConnectors } from "../api";
import { connectorLabel, connectorToolLabel } from "../labels";
import CapabilityTabs from "./CapabilityTabs";

function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/** 用人话说清这个外部服务能替用户做什么。 */
function whatFor(id: string): string {
  const map: Record<string, string> = {
    shell: "能在这台电脑上直接执行命令。你说「跑一下 pytest」这类需求，它来动手。",
  };
  return map[id] ?? "这是一个外部服务，聊天时你直接说需求就行。";
}

function connectorCategory(id: string): string {
  return id === "shell" ? "本机工具" : "外部服务";
}

/**
 * 外部服务 —— 告诉用户它现在能替电脑做哪些事。
 *
 * 和插件市场的区别：外部服务由电脑上的配置决定开不开（改 .env 生效），
 * 所以这里只展示"已经开着的"，不提供安装按钮。
 *
 * 组件不区分桌面/手机：外层套什么壳由调用方决定。
 */
export default function ConnectorMarket() {
  const [connectors, setConnectors] = useState<ConnectorInfo[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("全部");

  const refresh = useCallback(async () => {
    setBusy(true);
    try {
      const data = await fetchConnectors();
      setConnectors(data.connectors);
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
    () => ["全部", ...new Set(connectors.map((connector) => connectorCategory(connector.id)))],
    [connectors],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return connectors.filter((connector) =>
      (category === "全部" || connectorCategory(connector.id) === category) &&
      (!q || `${connectorLabel(connector.id)} ${whatFor(connector.id)} ${connector.tools.join(" ")}`.toLowerCase().includes(q)),
    );
  }, [connectors, query, category]);

  return (
    <section className="market connector-market" aria-label="连接器">
      <CapabilityTabs active="connectors" />
      <header className="market-head">
        <div>
          <h2>已启用服务</h2>
        </div>
        <button type="button" onClick={() => void refresh()} disabled={busy}>
          刷新
        </button>
      </header>

      {error && <div className="error-banner">{error}</div>}

      <div className="market-tools">
        {connectors.length > 4 && (
          <div className="market-search">
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜索连接器"
              aria-label="搜索连接器"
            />
          </div>
        )}
        {categories.length > 2 && (
          <div className="market-filters" role="group" aria-label="连接器分类">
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

      <div className="market-result-count connector-count" aria-live="polite">找到 {filtered.length} 个连接器</div>
      <div className="market-grid">
        {filtered.map((c) => (
          <article className="pcard" key={c.id}>
            <div className="pcard-top">
              <div className="pcard-title">
                <h3>{connectorLabel(c.id)}</h3>
                <span className="pcard-category">{connectorCategory(c.id)}</span>
              </div>
              <span className="connector-state"><span aria-hidden />已开启</span>
            </div>
            <p className="pcard-desc">{whatFor(c.id)}</p>
            {c.tools.length > 0 && (
              <p className="pcard-when">
                <span className="pcard-when-label">可用工具</span>
                {c.tools.map(connectorToolLabel).join("、")}
              </p>
            )}
          </article>
        ))}
        {filtered.length === 0 && (
          <div className="connector-empty">
            <strong>{connectors.length ? "没有符合条件的连接器" : "暂无已启用的连接器"}</strong>
            {!connectors.length && <span>启用后会显示在这里</span>}
          </div>
        )}
      </div>
    </section>
  );
}
