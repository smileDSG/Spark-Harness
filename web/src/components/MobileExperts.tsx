import { AuthUser } from "../api";
import ExpertMarket from "./ExpertMarket";

interface Props {
  user: AuthUser;
}

/**
 * 移动端助手页 —— 手机上看看有哪些助手可选。
 *
 * 外壳沿用技能页那套（#/mobile/experts，见 App.tsx 的路由），
 * 里面的列表与桌面端共用同一个组件，行为完全一致。
 */
export default function MobileExperts({ user }: Props) {
  return (
    <div className="mfiles">
      <header className="mfiles-head">
        <button className="mfiles-back" onClick={() => (window.location.hash = "#/chat")}>
          返回对话
        </button>
        <div className="mfiles-title">
          可以交给谁<small>（{user.username}）</small>
        </div>
      </header>
      <div className="mskills-body">
        <ExpertMarket />
      </div>
    </div>
  );
}
