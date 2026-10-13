import { useCallback, useEffect, useState } from "react";
import AuthPage from "./components/AuthPage";
import MobileChat from "./components/MobileChat";
import Files from "./components/Files";
import MobileSkills from "./components/MobileSkills";
import MobileConnectors from "./components/MobileConnectors";
import MobileAutomations from "./components/MobileAutomations";
import MobileExperts from "./components/MobileExperts";
import Workspace from "./components/Workspace";
import {
  AuthUser,
  clearToken,
  fetchMe,
  getToken,
  logout,
  setUnauthorizedHandler,
} from "./api";

type Phase = "checking" | "guest" | "member";

/** 窄屏阈值：和 CSS 里的侧栏折叠断点保持一致。 */
const NARROW = 820;

/**
 * 应用外壳 —— 只干两件事：能不能进 / 现在该显示哪一页。
 *
 *   checking  正在校验登录（一瞬）
 *   guest     没登录 → 登录页
 *   member    已登录 → 按路由分发
 *
 * 路由只有一套 hash 路径（#/chat、#/files、#/skills …），
 * 桌面和手机**共用同一批路径**，由这里按窗口宽窄决定套哪个外壳：
 * 宽屏用 Workspace（左侧栏 + 主区），窄屏用 Mobile* 单栏页。
 * 以前手机页挂在 #/mobile 前缀下、桌面端没自己的入口，
 * 结果从桌面点「我的文件」会跳进手机聊天页 —— 现在没有这个断层。
 */
export default function App() {
  const [phase, setPhase] = useState<Phase>("checking");
  const [user, setUser] = useState<AuthUser | null>(null);
  const [narrow, setNarrow] = useState(
    () => window.innerWidth < NARROW,
  );

  useEffect(() => {
    let alive = true;

    if (!getToken()) {
      setPhase("guest");
      return;
    }

    fetchMe()
      .then((u) => {
        if (!alive) return;
        setUser(u);
        setPhase("member");
      })
      .catch(() => {
        if (!alive) return;
        clearToken();
        setPhase("guest");
      });

    return () => {
      alive = false;
    };
  }, []);

  // 业务接口回 401 = 凭证失效，统一送回登录页。
  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearToken();
      setUser(null);
      setPhase("guest");
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  // 窗口跨过断点时切外壳（把手机页转成桌面页，或反过来）
  useEffect(() => {
    const onResize = () => setNarrow(window.innerWidth < NARROW);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const handleAuthed = useCallback((u: AuthUser) => {
    setUser(u);
    setPhase("member");
  }, []);

  const handleLogout = useCallback(async () => {
    try {
      await logout(); // 内部会清本地那份 token
    } catch {
      /* 后端删不掉也无所谓：本地这份一定要清干净 */
    }
    setUser(null);
    setPhase("guest");
  }, []);

  const handleAuthedThenChat = useCallback(
    (u: AuthUser) => {
      window.location.hash = "#/chat";
      handleAuthed(u);
    },
    [handleAuthed],
  );

  // 极简路由：只看 hash 的第一段。#/chat 是唯一入口页，其余是功能页。
  const [hash, setHash] = useState(() => window.location.hash);
  useEffect(() => {
    const onHash = () => setHash(window.location.hash);
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  if (phase === "checking") {
    return (
      <div className="boot">
        <span className="auth-spinner" />
        <span>正在打开…</span>
      </div>
    );
  }

  if (phase === "guest") {
    return <AuthPage onAuthed={handleAuthedThenChat} />;
  }

  // 路由段：#/files → "files"；没写 hash 或不认识的一律当聊天页
  const route = (hash.replace(/^#\/?/, "").split("/")[0] || "chat").toLowerCase();

  // 窄屏（手机/平板竖屏）：单栏页。宽屏：全部交给 Workspace 用侧栏切换主区。
  if (narrow) {
    if (route === "files") return <Files user={user as AuthUser} compact />;
    if (route === "skills") return <MobileSkills user={user as AuthUser} />;
    if (route === "experts") return <MobileExperts user={user as AuthUser} />;
    if (route === "connectors") return <MobileConnectors user={user as AuthUser} />;
    if (route === "automations") return <MobileAutomations user={user as AuthUser} />;
    if (route === "memories") {
      return <Workspace user={user as AuthUser} onLogout={handleLogout} forcePanel="memories" />;
    }
    if (route === "knowledge") {
      return <Workspace user={user as AuthUser} onLogout={handleLogout} forcePanel="knowledge" />;
    }
    return <MobileChat user={user as AuthUser} onLogout={handleLogout} />;
  }

  // 宽屏：所有页面都走 Workspace（侧栏常驻 + 主区按路由切换）
  return <Workspace user={user as AuthUser} onLogout={handleLogout} />;
}
