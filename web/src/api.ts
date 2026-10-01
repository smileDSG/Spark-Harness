// 与后端的所有通信都走这里。
//
// 后端地址自动探测（组件⑤的思路也用在这里：出错了给退路，而不是死在一棵树上）：
//   1. 优先用相对路径 /api（vite 开发服务器会代理到 8000）
//   2. 如果不通（比如页面被嵌进别的预览面板，相对路径指向了别处），
//      自动改为直连 http://127.0.0.1:8000
// 探测结果会缓存，整个页面生命周期只探测一次。
//
// 登录凭证：
//   后端给的 token 存在 localStorage，之后每个请求都挂在 Authorization 头上。
//   为什么存 localStorage 而不是内存变量：刷新页面不该被踢出去。
//   代价是它挡不住 XSS —— 本地自用工具可以接受，正经产品应该用 httpOnly Cookie。
//
// 401 的统一处理：
//   任何业务接口回 401，都说明 token 已经失效（过期，或在别处退出了）。
//   与其让每个调用点各写一遍"要不要跳登录页"，不如在这里回调一次（见 setUnauthorizedHandler）。

import type { StreamEvent, TaskLedgerView } from "./types";

export interface ToolTraceItem {
  round: number;
  action: string;
  tool?: string;
  args?: Record<string, unknown>;
  result_preview?: string;
  seconds?: number;
}

export interface AgentResponse {
  answer: string;
  rounds: number;
  seconds: number;
  tokens: number;
  stopped_by: string;
  tool_trace: ToolTraceItem[];
  trace_id: string;
  run_id: string;
  session_id: string;
}

export interface SessionInfo {
  id: string;
  title: string;
  updated_at: string;
  msg_count: number;
}

export interface StoredMessage {
  role: string;
  content: string;
  created_at: string;
}

export interface PendingRun {
  pending: boolean;
  run_id: string | null;
  question?: string | null;
  input_kind?: string | null;
  state_version?: number;
}

export interface MemoryCandidate {
  id: string;
  created_at: string;
  item: {
    content: string;
    source_ref: string;
    metadata: { source_text?: string };
  };
}

export interface ActiveMemory {
  id: string;
  content: string;
  scope: string;
  updated_at: string;
  metadata: { source_text?: string };
}

export interface AuthUser {
  id: number;
  username: string;
  created_at: string | null;
  invite_code: string | null;
}

export interface SkillInfo {
  id: string;
  name: string;
  description: string;
}

export interface InviteInfo {
  code: string;
  note: string;
  max_uses: number;
  used_count: number;
  remaining: number;
  status: "active" | "used_up" | "expired";
  expires_at: string | null;
  created_at: string;
}

/** 带 HTTP 状态码的错误，调用方可以靠 status 区分"凭证失效"和"业务失败"。 */
export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

// ---------------------------------------------------------------- 登录凭证

const TOKEN_KEY = "spark.token";

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setToken(token: string): void {
  try {
    localStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* 隐私模式下写不了，忽略：本次会话仍然是通的 */
  }
}

export function clearToken(): void {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* 同上 */
  }
}

let unauthorizedHandler: (() => void) | null = null;

/** 注册一个"凭证失效了"的回调，由 App 传进来（未登录就跳回登录页）。 */
export function setUnauthorizedHandler(fn: (() => void) | null): void {
  unauthorizedHandler = fn;
}

// ---------------------------------------------------------------- 底层请求

// 候选后端地址，按优先级探测。
// 注意：不能用 index.html 类静态页面来"假阳性"判断某个前缀可用——
// 生产模式下后端会把未匹配的 GET（含 /api/xxx）当成 SPA 路由吞掉并返回 200，
// 那会让 "/api" 被错误选中，导致登录等业务请求错发到 /api/auth/* 上（405）。
// 因此探测必须打在真实存在的接口上：/health 就是后端真路由，返回 JSON "ok"。
const CANDIDATES = ["", "/api", "http://127.0.0.1:8000"];
let cachedBase: string | null = null;

export async function resolveBase(): Promise<string> {
  if (cachedBase) return cachedBase;
  for (const base of CANDIDATES) {
    try {
      const r = await fetch(base + "/health");
      if (r.ok && r.headers.get("content-type")?.includes("application/json")) {
        cachedBase = base;
        return base;
      }
    } catch {
      /* 换下一个候选地址 */
    }
  }
  return CANDIDATES[0];
}

async function unwrap<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = await resp.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      /* 忽略：非 JSON 错误体 */
    }
    // 登录接口自己回 401 时不该触发"被踢出去"——那是"密码输错了"，人还没进来
    if (resp.status === 401 && !resp.url.includes("/auth/")) {
      unauthorizedHandler?.();
    }
    throw new ApiError(detail, resp.status);
  }
  return resp.json() as Promise<T>;
}

/** 带上登录凭证发一个请求。 */
async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const base = await resolveBase();
  const headers: Record<string, string> = { ...((init.headers as Record<string, string>) ?? {}) };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const resp = await fetch(base + path, { ...init, headers });
  return unwrap<T>(resp);
}

function postJson<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

// ---------------------------------------------------------------- 账号

interface AuthResult {
  token: string;
  user: AuthUser;
}

/** 注册。邀请码不对的话后端会拒绝，账号根本不会被创建。成功即视为登录。 */
export async function register(
  username: string,
  password: string,
  inviteCode: string,
): Promise<AuthUser> {
  const out = await postJson<AuthResult>("/auth/register", {
    username,
    password,
    invite_code: inviteCode,
  });
  setToken(out.token);
  return out.user;
}

export async function login(username: string, password: string): Promise<AuthUser> {
  const out = await postJson<AuthResult>("/auth/login", { username, password });
  setToken(out.token);
  return out.user;
}

/** 拿本地存的 token 问一句"我还登录着吗"。前端刷新页面时用它恢复状态。 */
export async function fetchMe(): Promise<AuthUser> {
  const data = await request<{ user: AuthUser }>("/auth/me");
  return data.user;
}

/** 退出登录：后端把这张 token 删掉，同时清掉本地那份。 */
export async function logout(): Promise<void> {
  try {
    await request<{ ok: boolean }>("/auth/logout", { method: "POST" });
  } finally {
    clearToken();
  }
}

export async function fetchInvites(): Promise<{ invites: InviteInfo[]; user_count: number }> {
  return request<{ invites: InviteInfo[]; user_count: number }>("/auth/invites");
}

// ---------------------------------------------------------------- 文件（移动端用）

export interface FileEntry {
  name: string;
  path: string;
  type: "dir" | "file";
  size: number | null;
  mtime: number;
}

export interface FileContent {
  content: string;
  total_lines: number;
  truncated: boolean;
}

export async function listFiles(dir: string): Promise<FileEntry[]> {
  const data = await request<{ dir: string; entries: FileEntry[] }>(
    "/api/files?dir=" + encodeURIComponent(dir),
  );
  return data.entries ?? [];
}

export async function readFile(path: string): Promise<FileContent> {
  return request<FileContent>("/api/files/read?path=" + encodeURIComponent(path));
}

/** 下载文件：先带凭证把内容拉回来，再在浏览器里触发保存。 */
export async function downloadFile(path: string): Promise<Blob> {
  const base = await resolveBase();
  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const resp = await fetch(base + "/api/files/download?path=" + encodeURIComponent(path), {
    headers,
  });
  if (!resp.ok) {
    if (resp.status === 401) unauthorizedHandler?.();
    throw new ApiError(`HTTP ${resp.status}`, resp.status);
  }
  return resp.blob();
}

export async function uploadFile(dir: string, file: File): Promise<{ path: string; size: number }> {
  const base = await resolveBase();
  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const fd = new FormData();
  if (dir) fd.append("dir", dir);
  fd.append("file", file);
  return unwrap<{ path: string; size: number }>(
    await fetch(base + "/api/files/upload", { method: "POST", headers, body: fd }),
  );
}

// 当前工作根标签（agent 会在这个目录内改动；手机端展示用）
export async function getWorkRoot(): Promise<string> {
  const data = await request<{ work_root: string }>("/api/workroot");
  return data.work_root;
}

// 把 agent 的工作根切到访问根内选定的目录（手机端"设为任务点"）
export async function setWorkRoot(path: string): Promise<string> {
  const data = await postJson<{ work_root: string }>("/api/workroot", { path });
  return data.work_root;
}

// ---------------------------------------------------------------- 业务

export async function fetchHealth(): Promise<boolean> {
  try {
    const base = await resolveBase();
    const r = await fetch(base + "/health");
    return r.ok;
  } catch {
    return false;
  }
}

export async function fetchSessions(): Promise<SessionInfo[]> {
  const data = await request<{ sessions: SessionInfo[] }>("/sessions?limit=30");
  return data.sessions ?? [];
}

export async function fetchMemoryCandidates(): Promise<MemoryCandidate[]> {
  const data = await request<{ candidates: MemoryCandidate[] }>("/memories/candidates");
  return data.candidates ?? [];
}

export async function reviewMemoryCandidate(id: string, approve: boolean): Promise<void> {
  await postJson(`/memories/candidates/${encodeURIComponent(id)}/review`, { approve });
}

export async function fetchActiveMemories(): Promise<ActiveMemory[]> {
  const data = await request<{ memories: ActiveMemory[] }>("/memories");
  return data.memories ?? [];
}

export async function deleteActiveMemory(id: string): Promise<void> {
  await request(`/memories/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export async function fetchSessionMessages(sessionId: string): Promise<StoredMessage[]> {
  const data = await request<{ messages: StoredMessage[] }>(
    `/sessions/${sessionId}/messages`,
  );
  return data.messages ?? [];
}

export async function fetchSessionTaskLedger(
  sessionId: string,
): Promise<TaskLedgerView | null> {
  const data = await request<{ ledger: TaskLedgerView | null }>(
    `/${sessionId}/task-ledger`,
  );
  return data.ledger ?? null;
}

export async function fetchPendingRun(sessionId: string): Promise<PendingRun> {
  return request<PendingRun>(`/sessions/${sessionId}/pending-run`);
}

// 运行记录必须通过带 Authorization 的请求加载；不能用普通 href 直接打开受保护接口。
export async function fetchTrace(traceId: string): Promise<Record<string, unknown>> {
  return request<Record<string, unknown>>(`/traces/${encodeURIComponent(traceId)}`);
}

export async function sendAgent(
  text: string,
  sessionId: string | null,
  skill?: string | null,
  resumeRunId?: string | null,
  resumeAnswer?: string | null,
): Promise<AgentResponse> {
  return postJson<AgentResponse>("/agent", {
    text,
    session_id: sessionId,
    skill,
    resume_run_id: resumeRunId,
    resume_answer: resumeAnswer,
  });
}

// ---------------------------------------------------------------- 技能

export async function fetchSkills(): Promise<{ skills: SkillInfo[]; default: string }> {
  return request<{ skills: SkillInfo[]; default: string }>("/skills");
}

// ---------------------------------------------------------------- 流式输出
//
// SSE 事件流（/agent/stream）。为什么不用 EventSource：它只支持 GET、不能带
// JSON body，也没法塞 Authorization 头，所以用 fetch 拿 ReadableStream 手动切帧。
// 帧格式约定见后端 main.py 的 /agent/stream 注释：`data: {JSON}\n\n`，
// 最后一帧永远是 done（全量结果）或 error。

export async function sendAgentStream(
  text: string,
  sessionId: string | null,
  skill: string | null,
  onEvent: (e: StreamEvent) => void,
  resumeRunId?: string | null,
  resumeAnswer?: string | null,
): Promise<void> {
  const base = await resolveBase();
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;

  const resp = await fetch(base + "/agent/stream", {
    method: "POST",
    headers,
    body: JSON.stringify({
      text,
      session_id: sessionId,
      skill,
      resume_run_id: resumeRunId,
      resume_answer: resumeAnswer,
    }),
  });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = await resp.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      /* 忽略：非 JSON 错误体 */
    }
    if (resp.status === 401) unauthorizedHandler?.();
    throw new ApiError(detail, resp.status);
  }

  const reader = resp.body!.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    // 帧与帧之间以空行分隔；缓冲区里可能留有半帧，留在 buf 里等下一块
    let idx: number;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const frame = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of frame.split("\n")) {
        if (!line.startsWith("data:")) continue; // 空行 / ": ping" 保活注释
        const payload = line.slice(5).trim();
        if (!payload || payload === "[DONE]") continue;
        try {
          onEvent(JSON.parse(payload));
        } catch {
          /* 单帧坏了就跳过，不能让整条流断掉 */
        }
      }
    }
  }
}
