import { AuthUser, SessionInfo } from "../api";

interface Props {
  sessions: SessionInfo[];
  currentId: string | null;
  onPick: (id: string) => void;
  onNew: () => void;
  onMemories: () => void;
  memoriesOpen: boolean;
  online: boolean;
  user: AuthUser;
  onLogout: () => void;
  /** 窄屏抽屉是否展开（桌面端始终为 false，由 CSS 决定谁生效） */
  open: boolean;
}

/** 取用户名的首字当头像。用展开而不是 [0]，避免把一个字符切坏。 */
function initial(name: string): string {
  const chars = [...name];
  return chars.length ? chars[0].toUpperCase() : "?";
}

export default function Sidebar({
  sessions,
  currentId,
  onPick,
  onNew,
  onMemories,
  memoriesOpen,
  online,
  user,
  onLogout,
  open,
}: Props) {
  return (
    <aside className={"sidebar" + (open ? " open" : "")}>
      <div className="brand">
        <div className="brand-dot" data-online={online} />
        <div>
          <div className="brand-name">Spark 笔记管家</div>
          <div className="brand-sub">{online ? "本地模型运行中" : "模型服务未连接"}</div>
        </div>
      </div>

      <button className="new-chat" onClick={onNew}>
        ＋ 新对话
      </button>

      <button className="files-link" onClick={() => (window.location.hash = "#/mobile")}>
        文件
      </button>

      <button className={"files-link" + (memoriesOpen ? " active" : "")} onClick={onMemories}>
        记忆审核
      </button>

      <div className="session-list">
        {sessions.length === 0 && <div className="empty">还没有会话记录</div>}
        {sessions.map((s) => (
          <div
            key={s.id}
            className={"session-item" + (s.id === currentId ? " active" : "")}
            onClick={() => onPick(s.id)}
          >
            <div className="session-title">{s.title || "未命名会话"}</div>
            <div className="session-meta">
              {s.msg_count} 条消息 · {s.updated_at?.slice(5, 16) ?? ""}
            </div>
          </div>
        ))}
      </div>

      <div className="sidebar-user">
        <span className="avatar">{initial(user.username)}</span>
        <div className="sidebar-user-info">
          <div className="sidebar-user-name">{user.username}</div>
          <div className="sidebar-user-sub">已登录</div>
        </div>
        <button className="logout" onClick={onLogout} title="退出登录并清除本地凭证">
          退出
        </button>
      </div>

      <div className="sidebar-foot">端侧运行 · 数据不出设备</div>
    </aside>
  );
}
