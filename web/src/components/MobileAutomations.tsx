import { AuthUser } from "../api";
import Automations from "./Automations";

interface Props {
  user: AuthUser;
}

/**
 * 移动端自动化页 —— 与桌面端共用同一个 Automations 组件，
 * 外壳沿用连接器/技能页那套（#/automations，见 App.tsx 的路由）。
 */
export default function MobileAutomations({ user }: Props) {
  return (
    <div className="mfiles">
      <header className="mfiles-head">
        <button className="mfiles-back" onClick={() => (window.location.hash = "#/chat")}>
          返回对话
        </button>
        <div className="mfiles-title">
          自动化<small>（{user.username}）</small>
        </div>
      </header>
      <div className="mskills-body">
        <Automations />
      </div>
    </div>
  );
}
