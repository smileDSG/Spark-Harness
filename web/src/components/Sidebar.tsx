import { useMemo } from "react";
import { AuthUser, SessionInfo } from "../api";

interface Props {
  sessions: SessionInfo[];
  currentId: string | null;
  onPick: (id: string) => void;
  onNew: () => void;
  online: boolean;
  user: AuthUser;
  onLogout: () => void;
  /** 窄屏抽屉是否展开（桌面端始终为 false，由 CSS 决定谁生效） */
  open: boolean;
  /** 当前路由段（chat / files / skills / connectors / memories），用于高亮 */
  route: string;
}

/** 取用户名的首字当头像。用展开而不是 [0]，避免把一个字符切坏。 */
function initial(name: string): string {
  const chars = [...name];
  return chars.length ? chars[0].toUpperCase() : "?";
}

/** 按「今天 / 近 7 天 / 更早」给历史会话分组，对齐主流聊天产品的密度。 */
function groupSessions(sessions: SessionInfo[]): { label: string; items: SessionInfo[] }[] {
  const now = Date.now();
  const day = 24 * 60 * 60 * 1000;
  const buckets: { label: string; items: SessionInfo[] }[] = [
    { label: "今天", items: [] },
    { label: "近 7 天", items: [] },
    { label: "更早", items: [] },
  ];
  for (const s of sessions) {
    const ts = s.updated_at ? Date.parse(s.updated_at.replace(" ", "T")) : NaN;
    const age = Number.isNaN(ts) ? Infinity : (now - ts) / day;
    if (age < 1) buckets[0].items.push(s);
    else if (age < 7) buckets[1].items.push(s);
    else buckets[2].items.push(s);
  }
  return buckets.filter((b) => b.items.length > 0);
}

export default function Sidebar({
  sessions,
  currentId,
  onPick,
  onNew,
  online,
  user,
  onLogout,
  open,
  route,
}: Props) {
  const groups = useMemo(() => groupSessions(sessions), [sessions]);
  const capabilitiesActive = ["experts", "skills", "connectors"].includes(route);

  return (
    <aside className={"sidebar" + (open ? " open" : "")}>
      <div className="brand">
        <div className="brand-dot" data-online={online} />
        <div>
          <div className="brand-name">Spark 笔记管家</div>
          <div className="brand-sub">本地 AI 助手</div>
        </div>
      </div>

      <button
        className="new-chat"
        onClick={() => { window.location.hash = "#/chat"; onNew(); }}
      >
        <span className="nav-ico">＋</span> 开始新对话
      </button>

      <nav className="nav-list" aria-label="工作区">
        <div className="nav-section-label">空间</div>
        <button
          className={"nav-item" + (route === "knowledge" ? " active" : "")}
          onClick={() => (window.location.hash = "#/knowledge")}
        >
          <span className="nav-ico" aria-hidden>▤</span> 项目知识
        </button>
        <button
          className={"nav-item" + (route === "memories" ? " active" : "")}
          onClick={() => (window.location.hash = "#/memories")}
        >
          <span className="nav-ico" aria-hidden>◈</span> 记忆
        </button>

        <div className="nav-section-label nav-section-spaced">助手能力</div>
        <button
          className={"nav-item" + (capabilitiesActive ? " active" : "")}
          onClick={() => (window.location.hash = "#/experts")}
        >
          <span className="nav-ico" aria-hidden>◇</span> 能力中心
        </button>
        <button
          className={"nav-item" + (route === "automations" ? " active" : "")}
          onClick={() => (window.location.hash = "#/automations")}
        >
          <span className="nav-ico" aria-hidden>◷</span> 定时任务
        </button>
      </nav>

      <div className="session-list">
        <div className="session-list-title">最近对话</div>
        {sessions.length === 0 && (
          <div className="empty">
            还没有聊天记录
            <br />
            问一句试试
          </div>
        )}
        {groups.map((g) => (
          <div className="session-group" key={g.label}>
            <div className="session-group-label">{g.label}</div>
            {g.items.map((s) => (
              <button
                type="button"
                key={s.id}
                className={"session-item" + (s.id === currentId ? " active" : "")}
                onClick={() => onPick(s.id)}
                title={s.title || "未命名对话"}
                aria-current={s.id === currentId ? "page" : undefined}
              >
                {s.title || "未命名对话"}
              </button>
            ))}
          </div>
        ))}
      </div>

      <div className="sidebar-user">
        <span className="avatar">{initial(user.username)}</span>
        <div className="sidebar-user-info">
          <div className="sidebar-user-name">{user.username}</div>
          <div className="sidebar-user-sub">已登录</div>
        </div>
        <button className="logout" onClick={onLogout} title="退出登录">
          退出
        </button>
      </div>
    </aside>
  );
}
