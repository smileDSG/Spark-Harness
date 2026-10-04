import { AuthUser } from "../api";
import ConnectorMarket from "./ConnectorMarket";

interface Props {
  user: AuthUser;
}

/**
 * 移动端连接器页 —— 手机上查看已加载的外部连接器。
 *
 * 外壳沿用技能页那套（#/mobile/connectors，见 App.tsx 的路由），
 * 里面的连接器市场与桌面端共用同一个组件，行为完全一致。
 */
export default function MobileConnectors({ user }: Props) {
  return (
    <div className="mfiles">
      <header className="mfiles-head">
        <button className="mfiles-back" onClick={() => (window.location.hash = "#/chat")}>
          返回对话
        </button>
        <div className="mfiles-title">
          连接器<small>（{user.username}）</small>
        </div>
      </header>
      <div className="mskills-body">
        <ConnectorMarket />
      </div>
    </div>
  );
}
