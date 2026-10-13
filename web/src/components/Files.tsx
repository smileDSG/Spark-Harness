import { useCallback, useEffect, useRef, useState } from "react";
import {
  AuthUser,
  FileEntry,
  createProjectPreview,
  downloadNoteFile,
  downloadFile,
  getWorkRoot as apiGetWorkRoot,
  listFiles,
  listNotes,
  readFile,
  readNoteFile,
  setWorkRoot as apiSetWorkRoot,
  uploadFile,
  uploadNoteFile,
} from "../api";

interface Props {
  user: AuthUser;
  /** 窄屏（手机）模式：单栏 + 顶部返回条；宽屏模式：两栏 + 侧栏导航。 */
  compact?: boolean;
}

function formatSize(n: number | null): string {
  if (n == null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function parentOf(dir: string): string {
  const i = dir.lastIndexOf("/");
  return i < 0 ? "" : dir.slice(0, i);
}

function errMsg(e: unknown): string {
  if (e instanceof Error) return e.message;
  return String(e);
}

interface ViewState {
  path: string;
  name: string;
  loading: boolean;
  content: string;
  totalLines: number;
  truncated: boolean;
}

function FolderIcon() {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden>
      <path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6z" />
    </svg>
  );
}

function FileIcon() {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden>
      <path d="M6 3h8l4 4v13a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z" />
    </svg>
  );
}

function PinIcon() {
  return (
    <svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden>
      <path d="M16 3l5 5-3 1-3 3 1 5-2 2-4-4-3 3-1-1 3-2" />
      <path d="M3 16l3 3" />
    </svg>
  );
}

/**
 * 手机浏览访问范围内的文件；桌面浏览 NOTES_ROOT 中的笔记。
 *
 * 一套逻辑两种外壳（路由 #/files）：
 *   compact=true  手机：单栏 + 顶部返回条
 *   compact=省略 桌面：左列表 + 右内容预览的两栏布局
 *
 * 处理范围（工作根）决定助手「只会改动这个文件夹里的内容」，
 * 所以两个外壳都在顶部常驻显示，避免用户不知道边界在哪。
 */
export default function Files({ user, compact = false }: Props) {
  const [dir, setDir] = useState("");
  const [entries, setEntries] = useState<FileEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<ViewState | null>(null);
  const [uploading, setUploading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [workRoot, setWorkRoot] = useState<string>("");
  const fileInput = useRef<HTMLInputElement>(null);

  const load = useCallback((target: string) => {
    setLoading(true);
    setError(null);
    (compact ? listFiles(target) : listNotes(target))
      .then((es) => {
        setEntries(es);
        setDir(target);
      })
      .catch((e) => setError(errMsg(e)))
      .finally(() => setLoading(false));
  }, [compact]);

  useEffect(() => {
    load("");
    if (compact) {
      apiGetWorkRoot()
        .then(setWorkRoot)
        .catch(() => setWorkRoot(""));
    }
  }, [compact, load]);

  const open = (path: string, name: string) => {
    setView({ path, name, loading: true, content: "", totalLines: 0, truncated: false });
    (compact ? readFile(path) : readNoteFile(path))
      .then((f) =>
        setView({
          path,
          name,
          loading: false,
          content: f.content,
          totalLines: f.total_lines,
          truncated: f.truncated,
        }),
      )
      .catch((e) =>
        setView({
          path,
          name,
          loading: false,
          content: `读取失败：${errMsg(e)}`,
          totalLines: 0,
          truncated: false,
        }),
      );
  };

  const save = async (path: string, name: string) => {
    try {
      const blob = compact ? await downloadFile(path) : await downloadNoteFile(path);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      setNotice(`已开始下载 ${name}`);
    } catch (e) {
      setNotice(`下载失败：${errMsg(e)}`);
    }
  };

  const setAsWork = async (path: string, name: string) => {
    try {
      const label = await apiSetWorkRoot(path);
      setWorkRoot(label);
      setNotice(`已把「${name}」设为处理范围，之后只会改动这个文件夹里的内容`);
    } catch (e) {
      setNotice(`设置失败：${errMsg(e)}`);
    }
  };

  const previewProject = async () => {
    const previewTab = window.open("about:blank", "_blank");
    if (!previewTab) {
      setNotice("浏览器阻止了预览窗口，请允许弹出窗口后重试");
      return;
    }
    previewTab.opener = null;
    try {
      previewTab.location.replace(await createProjectPreview());
    } catch (e) {
      previewTab.close();
      setNotice(`预览失败：${errMsg(e)}`);
    }
  };

  const pick = (f: File | null) => {
    if (!f) return;
    setUploading(true);
    setNotice(null);
    (compact ? uploadFile(dir, f) : uploadNoteFile(dir, f))
      .then(() => {
        setNotice(`已上传 ${f.name}`);
        load(dir);
      })
      .catch((e) => setNotice(`上传失败：${errMsg(e)}`))
      .finally(() => {
        setUploading(false);
        if (fileInput.current) fileInput.current.value = "";
      });
  };

  const segments = dir ? dir.split("/") : [];
  const crumbs = segments.map((seg, i) => ({
    label: seg,
    target: segments.slice(0, i + 1).join("/"),
  }));

  /* ---------------- 列表区（两种外壳共用） ---------------- */

  const breadcrumb = (
    <div className="mfiles-crumbs">
      <button className={dir ? "" : "crumb-cur"} onClick={() => load("")}>
        {compact ? "磁盘" : "笔记"}
      </button>
      {crumbs.map((c) => (
        <span key={c.target} className="crumb-seg">
          <span className="crumb-sep">/</span>
          <button className="crumb-cur" onClick={() => load(c.target)}>
            {c.label}
          </button>
        </span>
      ))}
    </div>
  );

  const toolbar = (
    <div className="mfiles-toolbar">
      <button onClick={() => load(parentOf(dir))} disabled={!dir || loading}>
        上级
      </button>
      <button onClick={() => load(dir)} disabled={loading}>
        刷新
      </button>
      {compact && workRoot && dir === workRoot && (
        <button onClick={previewProject}>
          预览项目
        </button>
      )}
      <span className="mfiles-spacer" />
      <input
        ref={fileInput}
        type="file"
        hidden
        onChange={(e) => pick(e.target.files?.[0] ?? null)}
      />
      <button onClick={() => fileInput.current?.click()} disabled={uploading}>
        {uploading ? "上传中…" : "上传文件"}
      </button>
    </div>
  );

  const fileList = (
    <div className="mfiles-list">
      {loading && entries.length === 0 && <div className="empty">加载中…</div>}
      {!loading && entries.length === 0 && !error && (
        <div className="empty">这个文件夹是空的</div>
      )}
      {entries.map((e) =>
        e.type === "dir" ? (
          <div key={e.path} className="mfile-row" onClick={() => load(e.path)}>
            <span className="mfile-icon folder">
              <FolderIcon />
            </span>
            <span className="mfile-name">{e.name}</span>
            {compact && (
              <button
                className="mfile-action"
                onClick={(ev) => {
                  ev.stopPropagation();
                  setAsWork(e.path, e.name);
                }}
              >
                设为处理范围
              </button>
            )}
            <span className="mfile-arrow">›</span>
          </div>
        ) : (
          <div
            key={e.path}
            className={"mfile-row" + (view?.path === e.path ? " active" : "")}
            onClick={() => open(e.path, e.name)}
          >
            <span className="mfile-icon">
              <FileIcon />
            </span>
            <span className="mfile-name">{e.name}</span>
            <span className="mfile-size">{formatSize(e.size)}</span>
          </div>
        ),
      )}
    </div>
  );

  const workRootBar = (
    <div className="mfiles-workroot">
      <span className="mfiles-workroot-label">
        <PinIcon /> 处理范围
      </span>
      <span className="mfiles-workroot-value">
        {workRoot ? `只会在「${workRoot}」里改动` : "未设置（默认只动你的笔记）"}
      </span>
    </div>
  );

  /* ---------------- 手机：单栏 ---------------- */

  if (compact) {
    return (
      <div className="mfiles">
        <header className="mfiles-head">
          <button className="mfiles-back" onClick={() => (window.location.hash = "#/chat")}>
            返回对话
          </button>
          <div className="mfiles-title">
            我的文件<small>（{user.username}）</small>
          </div>
        </header>
        {workRootBar}
        {breadcrumb}
        {toolbar}
        {error && <div className="error-banner">{error}</div>}
        {notice && <div className="mfiles-notice">{notice}</div>}
        {fileList}
        {view && (
          <div className="mfile-view">
            <div className="mfile-view-head">
              <div>
                <div className="mfile-view-name">{view.name}</div>
                <div className="mfile-view-meta">
                  {view.totalLines} 行{view.truncated ? "（只显示前 200 行）" : ""}
                </div>
              </div>
              <div className="mfile-view-actions">
                <button onClick={() => save(view.path, view.name)}>下载</button>
                <button onClick={() => setView(null)}>关闭</button>
              </div>
            </div>
            <pre className="mfile-view-body">{view.loading ? "读取中…" : view.content}</pre>
          </div>
        )}
      </div>
    );
  }

  /* ---------------- 桌面：左列表 + 右预览 两栏 ---------------- */

  return (
    <div className="files2col">
      {compact && workRootBar}
      <div className="files2col-body">
        <section className="files2col-list">
          {breadcrumb}
          {toolbar}
          {error && <div className="error-banner">{error}</div>}
          {notice && <div className="mfiles-notice">{notice}</div>}
          {fileList}
        </section>
        <section className="files2col-view">
          {view ? (
            <>
              <div className="mfile-view-head">
                <div>
                  <div className="mfile-view-name">{view.name}</div>
                  <div className="mfile-view-meta">
                    {view.totalLines} 行{view.truncated ? "（只显示前 200 行）" : ""}
                  </div>
                </div>
                <div className="mfile-view-actions">
                  <button onClick={() => save(view.path, view.name)}>下载</button>
                  <button onClick={() => setView(null)}>关闭</button>
                </div>
              </div>
              <pre className="mfile-view-body">{view.loading ? "读取中…" : view.content}</pre>
            </>
          ) : (
            <div className="files2col-empty">
              <div className="files2col-empty-title">选一个文件看看</div>
              <p>左边点文件名就能在这里预览内容。</p>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
