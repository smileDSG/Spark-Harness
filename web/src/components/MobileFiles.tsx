import { useCallback, useEffect, useRef, useState } from "react";
import { AuthUser, FileEntry, downloadFile, listFiles, readFile, uploadFile } from "../api";

interface Props {
  user: AuthUser;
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

/**
 * 手机端文件浏览器：翻电脑 notes 目录、看/下载/上传文件。
 *
 * 通过 URL hash `#/mobile` 进入（见 App.tsx 的路由判断），
 * 返回聊天就清掉 hash。桌面端没有入口，不受影响。
 */
export default function MobileFiles({ user }: Props) {
  const [dir, setDir] = useState("");
  const [entries, setEntries] = useState<FileEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<ViewState | null>(null);
  const [uploading, setUploading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const load = useCallback((target: string) => {
    setLoading(true);
    setError(null);
    listFiles(target)
      .then((es) => {
        setEntries(es);
        setDir(target);
      })
      .catch((e) => setError(errMsg(e)))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    load("");
  }, [load]);

  const open = (path: string, name: string) => {
    setView({ path, name, loading: true, content: "", totalLines: 0, truncated: false });
    readFile(path)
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
      const blob = await downloadFile(path);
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

  const pick = (f: File | null) => {
    if (!f) return;
    setUploading(true);
    setNotice(null);
    uploadFile(dir, f)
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

  return (
    <div className="mfiles">
      <header className="mfiles-head">
        <button className="mfiles-back" onClick={() => (window.location.hash = "")}>
          返回聊天
        </button>
        <div className="mfiles-title">
          文件<small>（{user.username}）</small>
        </div>
      </header>

      <div className="mfiles-crumbs">
        <button className={dir ? "" : "crumb-cur"} onClick={() => load("")}>
          笔记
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

      <div className="mfiles-toolbar">
        <button onClick={() => load(parentOf(dir))} disabled={!dir || loading}>
          上级
        </button>
        <button onClick={() => load(dir)} disabled={loading}>
          刷新
        </button>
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

      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="mfiles-notice">{notice}</div>}

      <div className="mfiles-list">
        {loading && entries.length === 0 && <div className="empty">加载中…</div>}
        {!loading && entries.length === 0 && !error && (
          <div className="empty">这个目录是空的</div>
        )}
        {entries.map((e) =>
          e.type === "dir" ? (
            <div key={e.path} className="mfile-row" onClick={() => load(e.path)}>
              <span className="mfile-icon folder">
                <FolderIcon />
              </span>
              <span className="mfile-name">{e.name}</span>
              <span className="mfile-arrow">›</span>
            </div>
          ) : (
            <div key={e.path} className="mfile-row" onClick={() => open(e.path, e.name)}>
              <span className="mfile-icon">
                <FileIcon />
              </span>
              <span className="mfile-name">{e.name}</span>
              <span className="mfile-size">{formatSize(e.size)}</span>
            </div>
          ),
        )}
      </div>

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
