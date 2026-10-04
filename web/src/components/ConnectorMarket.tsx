import { useCallback, useEffect, useState } from "react";
import { ConnectorInfo, fetchConnectors } from "../api";
import { connectorLabel, connectorToolLabel } from "../labels";

function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/** 每个外部服务给一个字，认卡片时不用读技术名。 */
function glyphFor(id: string): string {
  const map: Record<string, string> = {
    shell: "终",
  };
  return map[id] ?? "接";
}

/** 用人话说清这个外部服务能替用户做什么。 */
function whatFor(id: string): string {
  const map: Record<string, string> = {
    shell: "能在这台电脑上直接执行命令。你说「跑一下 pytest」这类需求，它来动手。",
  };
  return map[id] ?? "这是一个外部服务，聊天时你直接说需求就行。";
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
  const [enabled, setEnabled] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setBusy(true);
    try {
      const data = await fetchConnectors();
      setConnectors(data.connectors);
      setEnabled(data.enabled);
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

  const enabledSet = new Set(
    enabled.split(",").map((s) => s.trim()).filter(Boolean),
  );

  return (
    <section className="market" aria-label="外部服务">
      <header className="market-head">
        <h2>外部服务</h2>
        <button type="button" onClick={() => void refresh()} disabled={busy}>
          刷新
        </button>
      </header>

      <p className="market-lead">
        外部服务让助手能调动这台电脑上的其他能力（比如直接跑命令）。
        它们由电脑上的配置决定开不开，装好之后聊天时你直接说需求就行。
      </p>

      {error && <div className="error-banner">{error}</div>}

      <div className="market-grid">
        {connectors.map((c) => (
          <article className="pcard" key={c.id}>
            <div className="pcard-top">
              <span className="pcard-glyph">{glyphFor(c.id)}</span>
              <div className="pcard-title">
                <h3>{connectorLabel(c.id)}</h3>
                <span className="pcard-ver">已开启</span>
              </div>
            </div>
            <p className="pcard-desc">{whatFor(c.id)}</p>
            {c.tools.length > 0 && (
              <p className="pcard-when">
                <span className="pcard-when-label">它能做</span>
                {c.tools.map(connectorToolLabel).join("、")}
              </p>
            )}
            <div className="pcard-foot">
              <span className="pcard-added">正在使用</span>
            </div>
          </article>
        ))}
        {connectors.length === 0 && (
          <p className="market-empty">
            现在没有开启任何外部服务。想要的话，在电脑的配置文件里加一行就能开。
          </p>
        )}
      </div>

      {enabledSet.size > 0 && (
        <div className="market-own">
          <div className="market-group-title">已开启的服务（{enabledSet.size}）</div>
          <div className="own-list">
            {[...enabledSet].map((id) => (
              <div className="own-row" key={id}>
                <span className="own-name">{connectorLabel(id)}</span>
                <span className="own-desc">{whatFor(id)}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
