import { AuthUser } from "../api";
import SkillMarket from "./SkillMarket";

interface Props {
  user: AuthUser;
}

/**
 * 移动端技能页 —— 手机上装/卸技能。
 *
 * 外壳沿用文件页那套（`#/mobile/skills`，见 App.tsx 的路由），
 * 里面的技能市场与桌面端共用同一个组件，行为完全一致。
 * 手机上的典型用法：先在文件页把技能包目录 / zip 找出来，把路径抄过来安装。
 */
export default function MobileSkills({ user }: Props) {
  return (
    <div className="mfiles">
      <header className="mfiles-head">
        <button className="mfiles-back" onClick={() => (window.location.hash = "#/chat")}>
          返回对话
        </button>
        <div className="mfiles-title">
          扩展能力<small>（{user.username}）</small>
        </div>
      </header>
      <div className="mskills-body">
        <SkillMarket />
      </div>
    </div>
  );
}