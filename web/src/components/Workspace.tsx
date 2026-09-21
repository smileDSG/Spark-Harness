import { useCallback, useEffect, useState } from "react";
import Sidebar from "./Sidebar";
import Chat from "./Chat";
import {
  AuthUser,
  SessionInfo,
  SkillInfo,
  fetchHealth,
  fetchSessionMessages,
  fetchSessions,
  fetchSkills,
  sendAgentStream,
} from "../api";
import { ChatMessage, StreamEvent } from "../types";

interface Props {
  user: AuthUser;
  onLogout: () => void;
}

/**
 * 登录之后的主界面：左侧会话列表 + 右侧对话。
 *
 * 这里的每个请求都会自动带上登录凭证（见 api.ts），
 * 所以如果 token 在别处失效了，接口会回 401，页面会被送回登录页。
 */
export default function Workspace({ user, onLogout }: Props) {
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [thinking, setThinking] = useState(false);
  // 流式进行中的实时状态：一行过程描述 + 已经吐出来的正文（草稿）。
  // done 帧到达时整个清空，换成正式的 assistant 气泡。
  const [live, setLive] = useState<{ status: string; text: string } | null>(null);
  const [online, setOnline] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 窄屏（手机）上侧栏是抽屉：默认收起，点汉堡打开，选中会话后自动合上。
  const [sidebarOpen, setSidebarOpen] = useState(false);
  // 技能列表与当前选中项（null = 服务端默认技能）
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [skillId, setSkillId] = useState<string | null>(null);

  const refreshSessions = useCallback(() => {
    fetchSessions().then(setSessions).catch(() => setSessions([]));
  }, []);

  useEffect(() => {
    fetchHealth().then(setOnline);
    refreshSessions();
    const timer = setInterval(() => fetchHealth().then(setOnline), 10000);
    return () => clearInterval(timer);
  }, [refreshSessions]);

  useEffect(() => {
    fetchSkills()
      .then((data) => {
        setSkills(data.skills);
        setSkillId((cur) => cur ?? data.default); // 首次进入默认选中服务端默认技能
      })
      .catch(() => setSkills([]));
  }, []);

  const pickSession = (id: string) => {
    setSidebarOpen(false); // 手机抽屉点完就合上
    setCurrentId(id);
    setError(null);
    fetchSessionMessages(id)
      .then((stored) => {
        // 只显示对话正文（user / assistant）；工具摘要只在 trace 里看
        const view = stored
          .filter((m) => m.role === "user" || m.role === "assistant")
          .map((m) => ({ role: m.role as "user" | "assistant", content: m.content }));
        setMessages(view);
      })
      .catch((e) => setError(String(e.message ?? e)));
  };

  const newChat = () => {
    setCurrentId(null);
    setMessages([]);
    setError(null);
  };

  // 把一帧过程事件翻译成一行人话（给左侧状态条用）。
  const describe = (e: StreamEvent): string => {
    switch (e.type) {
      case "status":
        return String(e.text ?? "");
      case "action":
        return String(e.reason ?? "");
      case "plan":
        return `拆成 ${e.steps.length} 步：${(e.steps as string[]).join(" → ")}`;
      case "replan":
        return `补充计划：${(e.steps as string[]).join(" → ")}`;
      case "tool_start":
        return `调用 ${e.name}…`;
      case "tool_result":
        return `${e.name} 完成`;
      case "reflect":
        return e.verdict === "enough" ? "信息够了，开始汇总" : "信息还不够，再查一步";
      default:
        return "";
    }
  };

  const send = async (text: string) => {
    setError(null);
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setThinking(true);
    setLive({ status: "正在连接…", text: "" });
    try {
      await sendAgentStream(text, currentId, skillId, (e) => {
        if (e.type === "session") {
          setCurrentId(e.session_id);
        } else if (e.type === "delta") {
          setLive((prev) => ({
            status: prev?.status ?? "正在生成…",
            text: (prev?.text ?? "") + String(e.text ?? ""),
          }));
        } else if (e.type === "done") {
          setLive(null);
          setMessages((prev) => [
            ...prev,
            {
              role: "assistant",
              content: String(e.answer ?? ""),
              meta: {
                rounds: Number(e.rounds ?? 0),
                seconds: Number(e.seconds ?? 0),
                tokens: Number(e.tokens ?? 0),
                stopped_by: String(e.stopped_by ?? "done"),
                traceId: String(e.trace_id ?? ""),
                toolCalls: (e.tool_trace ?? [])
                  .filter((t: StreamEvent) => t.action === "tool")
                  .map((t: StreamEvent) => ({
                    tool: t.tool,
                    args: t.args,
                    result: t.result_preview,
                  })),
              },
            },
          ]);
          refreshSessions();
        } else if (e.type === "error") {
          setLive(null);
          setMessages((prev) => [
            ...prev,
            { role: "assistant", content: String(e.message ?? "出错了"), error: true },
          ]);
          setError(String(e.message ?? "出错了"));
        } else {
          const s = describe(e);
          if (s) setLive((prev) => ({ status: s, text: prev?.text ?? "" }));
        }
      });
    } catch (e: any) {
      setLive(null);
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: String(e?.message ?? e), error: true },
      ]);
      setError(String(e?.message ?? e));
    } finally {
      setThinking(false);
      setLive(null);
    }
  };

  return (
    <div className="app">
      <Sidebar
        sessions={sessions}
        currentId={currentId}
        onPick={pickSession}
        onNew={newChat}
        online={online}
        user={user}
        onLogout={onLogout}
        open={sidebarOpen}
      />
      <div className="main">
        <button
          className="hamburger"
          aria-label="打开会话列表"
          onClick={() => setSidebarOpen((v) => !v)}
        >
          ☰
        </button>
        {error && <div className="error-banner">{error}</div>}
        <Chat
          messages={messages}
          thinking={thinking}
          disabled={!online}
          onSend={send}
          live={live}
          skills={skills}
          skillId={skillId}
          onSkillChange={setSkillId}
        />
      </div>
    </div>
  );
}
