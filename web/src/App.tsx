import { useCallback, useEffect, useState } from "react";
import AuthPage from "./components/AuthPage";
import MobileChat from "./components/MobileChat";
import MobileFiles from "./components/MobileFiles";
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

/**
 * 应用外壳 —— 只干一件事：决定"现在该给用户看哪一屏"。
 *
 *   checking  正在拿本地 token 问后端（一瞬）
 *   guest     没登录 → 登录注册页（进不来别的）
 *   member    已登录 → 主界面
 *
 * 为什么不直接看 localStorage 里有没有 token 就放行：
 *   token 是有期限的，也可能已经退出登录了，本地存着不等于还有效。
 *   所以启动时必须问后端一次，以服务端为准。
 */
export default function App() {
  const [phase, setPhase] = useState<Phase>("checking");
  const [user, setUser] = useState<AuthUser | null>(null);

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

  // 业务接口回 401 = 凭证已经失效（过期或在别处退出），统一送回登录页。
  // 放在这里统一处理，各个页面就不用各自写一遍"要不要跳登录"。
  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearToken();
      setUser(null);
      setPhase("guest");
    });
    return () => setUnauthorizedHandler(null);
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

  // 极简路由：只看 hash。
  //   #/mobile/files  手机端文件浏览（选目录、设为任务点）
  //   #/mobile        手机端对话（下发任务给电脑上的 agent）
  //   其余            桌面聊天主界面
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
        <span>正在校验登录状态…</span>
      </div>
    );
  }

  if (phase === "guest") {
    return <AuthPage onAuthed={handleAuthed} />;
  }

  if (hash.startsWith("#/mobile/files")) {
    return <MobileFiles user={user as AuthUser} />;
  }

  if (hash.startsWith("#/mobile")) {
    return <MobileChat user={user as AuthUser} onLogout={handleLogout} />;
  }

  return <Workspace user={user as AuthUser} onLogout={handleLogout} />;
}
