import { useMemo, useState } from "react";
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
  // 「更多」默认收起：普通用户第一眼不该看到技能包/连接器这类东西。
  const [moreOpen, setMoreOpen] = useState(false);
  const groups = useMemo(() => groupSessions(sessions), [sessions]);

  return (
    <aside className={"sidebar" + (open ? " open" : "")}>
      <div className="brand">
        <div className="brand-dot" data-online={online} />
        <div>
          <div className="brand-name">Spark 笔记管家</div>
          <div className="brand-sub">{online ? "可以用了" : "还没连上，暂时不能提问"}</div>
        </div>
      </div>

      <button
        className="new-chat"
        onClick={() => { window.location.hash = "#/chat"; onNew(); }}
      >
        <span className="nav-ico">＋</span> 开始新对话
      </button>

      <nav className="nav-list">
        <button
          className={"nav-item" + (route === "files" ? " active" : "")}
          onClick={() => (window.location.hash = "#/files")}
        >
          <span className="nav-ico" aria-hidden>▤</span> 我的文件
        </button>
        <button
          className={"nav-item" + (route === "memories" ? " active" : "")}
          onClick={() => (window.location.hash = "#/memories")}
        >
          <span className="nav-ico" aria-hidden>◈</span> 它记住了什么
        </button>
        <button
          className={"nav-item" + (route === "skills" ? " active" : "")}
          onClick={() => (window.location.hash = "#/skills")}
        >
          <span className="nav-ico" aria-hidden>◫</span> 扩展能力
        </button>
        <button
          className={"nav-item" + (route === "connectors" ? " active" : "")}
          onClick={() => (window.location.hash = "#/connectors")}
        >
          <span className="nav-ico" aria-hidden>⇄</span> 外部服务
        </button>
        <button
          className={"nav-item" + (route === "automations" ? " active" : "")}
          onClick={() => (window.location.hash = "#/automations")}
        >
          <span className="nav-ico" aria-hidden>⏰</span> 自动化
        </button>
      </nav>

      <div className="session-list">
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
              <div
                key={s.id}
                className={"session-item" + (s.id === currentId ? " active" : "")}
                onClick={() => onPick(s.id)}
                title={s.title || "未命名对话"}
              >
                {s.title || "未命名对话"}
              </div>
            ))}
          </div>
        ))}
      </div>

      {/* 技术相关的都收在这儿，默认收起 */}
      <div className="nav-advanced">
        <button
          className="nav-advanced-toggle"
          onClick={() => setMoreOpen((v) => !v)}
          aria-expanded={moreOpen}
        >
          <span>{moreOpen ? "▾" : "▸"}</span> 更多设置
        </button>
        {moreOpen && (
          <div className="nav-advanced-body">
            <button
              className={"nav-item sub" + (route === "experts" ? " active" : "")}
              onClick={() => (window.location.hash = "#/experts")}
            >
              <span className="nav-ico" aria-hidden>◇</span> 可以交给谁
            </button>
            <button
              className={"nav-item sub" + (route === "skills" ? " active" : "")}
              onClick={() => (window.location.hash = "#/skills")}
            >
              <span className="nav-ico" aria-hidden>◫</span> 装更多能力
            </button>
          </div>
        )}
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
