import { FormEvent, useState } from "react";
import { ApiError, AuthUser, login, register } from "../api";

interface Props {
  onAuthed: (user: AuthUser) => void;
}

type Mode = "register" | "login";

/** 一个内联的警示图标，避免为了一个图标去引整个图标库。 */
function WarnIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <circle cx="8" cy="8" r="6.6" stroke="currentColor" strokeWidth="1.4" />
      <path d="M8 4.7v4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      <path d="M8 11.1v.6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

function SparkIcon() {
  return (
    <svg width="19" height="19" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M12 2.6l2.3 6.1 6.1 2.3-6.1 2.3L12 19.4l-2.3-6.1L3.6 11l6.1-2.3L12 2.6z"
        fill="currentColor"
      />
    </svg>
  );
}

/**
 * 登录 / 注册页 —— 这是整个应用唯一的入口。
 *
 * 两条门禁，缺一不可，而且它们管的事不一样：
 *   邀请码 —— 拦住"谁能注册"。这是准入，注册表单上它是第一格。
 *   密码   —— 拦住"谁能登录"。这是认证，管的是进来之后的事。
 *
 * 页面上这两道校验只是让用户少等一次网络往返，
 * 真正说了算的是后端（前端拦不住任何一个会用 curl 的人）。
 */
export default function AuthPage({ onAuthed }: Props) {
  const [mode, setMode] = useState<Mode>("register");
  const [invite, setInvite] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const switchMode = (next: Mode) => {
    if (busy || next === mode) return;
    setMode(next);
    setError(null);
    setPassword("");
    setConfirm("");
  };

  /** 本地先看一眼，能当场说清的就不让用户白等一次请求。 */
  const validate = (): string | null => {
    if (!username.trim()) return "请填写用户名";
    if (mode === "register" && !invite.trim()) {
      return "请填写邀请码 —— 没有邀请码暂时无法注册";
    }
    if (!password) return "请填写密码";
    if (mode === "register") {
      if (password.length < 6) return "密码至少 6 位，太短容易被猜到";
      if (password !== confirm) return "两次输入的密码不一样";
    }
    return null;
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;

    const localError = validate();
    if (localError) {
      setError(localError);
      return;
    }

    setError(null);
    setBusy(true);
    try {
      const user =
        mode === "register"
          ? await register(username.trim(), password, invite.trim())
          : await login(username.trim(), password);
      onAuthed(user);
    } catch (err) {
      // 后端把"邀请码不对/用户名被占/密码错了"都写成了中文文案，直接显示即可
      setError(err instanceof ApiError ? err.message : "请求失败，请确认后端服务已启动");
      setBusy(false);
    }
  };

  return (
    <div className="auth-page">
      <div className="auth-box">
        <div className="auth-brand">
          <span className="auth-logo">
            <SparkIcon />
          </span>
          <div>
            <div className="auth-brand-name">Spark 笔记管家</div>
            <div className="auth-brand-sub">端侧运行 · 数据不出设备</div>
          </div>
        </div>

        <h1 className="auth-title">{mode === "register" ? "用邀请码开通" : "欢迎回来"}</h1>
        <p className="auth-sub">
          {mode === "register"
            ? "这个助手目前只对内测用户开放，需要一张有效的邀请码才能注册。"
            : "输入你的用户名和密码继续。"}
        </p>

        <div className="auth-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "register"}
            className={"auth-tab" + (mode === "register" ? " active" : "")}
            onClick={() => switchMode("register")}
          >
            注册
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "login"}
            className={"auth-tab" + (mode === "login" ? " active" : "")}
            onClick={() => switchMode("login")}
          >
            登录
          </button>
        </div>

        <form className="auth-form" onSubmit={submit} noValidate>
          {mode === "register" && (
            <label className="auth-field is-invite">
              <span className="auth-label">
                邀请码 <em className="auth-req">必填</em>
              </span>
              <input
                value={invite}
                // 邀请码统一大写、不留空格：避免"码是对的、只是打了空格"这种无谓失败
                onChange={(e) => setInvite(e.target.value.toUpperCase().replace(/\s/g, ""))}
                placeholder="SPARK-2026"
                autoComplete="off"
                spellCheck={false}
                autoFocus
              />
            </label>
          )}

          <label className="auth-field">
            <span className="auth-label">用户名</span>
            <input
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="2~20 位，中文、字母、数字或下划线"
              autoComplete="username"
              autoFocus={mode === "login"}
            />
          </label>

          <label className="auth-field">
            <span className="auth-label">密码</span>
            <span className="auth-input-wrap">
              <input
                type={showPassword ? "text" : "password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={mode === "register" ? "至少 6 位" : "输入密码"}
                autoComplete={mode === "register" ? "new-password" : "current-password"}
              />
              <button
                type="button"
                className="auth-eye"
                onClick={() => setShowPassword((v) => !v)}
                tabIndex={-1}
              >
                {showPassword ? "隐藏" : "显示"}
              </button>
            </span>
          </label>

          {mode === "register" && (
            <label className="auth-field">
              <span className="auth-label">确认密码</span>
              <input
                type={showPassword ? "text" : "password"}
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                placeholder="再输一遍"
                autoComplete="new-password"
              />
            </label>
          )}

          {error && (
            <div className="auth-error" role="alert">
              <WarnIcon />
              <span>{error}</span>
            </div>
          )}

          <button className="auth-submit" type="submit" disabled={busy}>
            {busy && <span className="auth-spinner" />}
            {busy ? "处理中…" : mode === "register" ? "用邀请码开通" : "登录"}
          </button>
        </form>

        <div className="auth-switch">
          {mode === "register" ? (
            <>
              已经有账号了？
              <button type="button" onClick={() => switchMode("login")}>
                去登录
              </button>
            </>
          ) : (
            <>
              还没有账号？
              <button type="button" onClick={() => switchMode("register")}>
                用邀请码注册
              </button>
            </>
          )}
        </div>
      </div>

      <div className="auth-foot">本地运行 · 账号和笔记都只存在这台电脑上</div>
    </div>
  );
}
