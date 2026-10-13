import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  KnowledgeCategory,
  KnowledgeDraft,
  KnowledgeItem,
  SessionInfo,
  createKnowledge,
  deleteKnowledge,
  draftKnowledge,
  fetchKnowledge,
  fetchSessions,
  updateKnowledge,
} from "../api";
import { renderMarkdown } from "../markdown";

const CATEGORIES: { id: KnowledgeCategory; label: string }[] = [
  { id: "overview", label: "项目概览" },
  { id: "decision", label: "技术决策" },
  { id: "solution", label: "解决方案" },
  { id: "pitfall", label: "踩坑经验" },
  { id: "workflow", label: "操作流程" },
];

const EMPTY_DRAFT: KnowledgeDraft = {
  title: "",
  summary: "",
  content: "",
  category: "solution",
  project: "",
  source_session_id: null,
};

interface Props {
  onOpenSession: (id: string) => void;
  draftSessionId: string | null;
  onDraftConsumed: () => void;
}

function dateLabel(value: string): string {
  const date = new Date(value.replace(" ", "T"));
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString();
}

export default function Knowledge({ onOpenSession, draftSessionId, onDraftConsumed }: Props) {
  const [items, setItems] = useState<KnowledgeItem[]>([]);
  const [projects, setProjects] = useState<string[]>([]);
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [project, setProject] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [compose, setCompose] = useState<KnowledgeDraft | null>(null);
  const [editingId, setEditingId] = useState("");
  const [sourceDialog, setSourceDialog] = useState(false);
  const [sourceId, setSourceId] = useState("");
  const draftRequests = useRef(new Map<string, Promise<KnowledgeDraft>>());

  const selected = useMemo(
    () => items.find((item) => item.id === selectedId) ?? items[0] ?? null,
    [items, selectedId],
  );
  const sessionTitles = useMemo(
    () => new Map(sessions.map((session) => [session.id, session.title || "未命名对话"])),
    [sessions],
  );

  const refresh = useCallback(async () => {
    try {
      const result = await fetchKnowledge({ query, category, project });
      setItems(result.items);
      setProjects(result.projects);
      setSelectedId((current) =>
        result.items.some((item) => item.id === current)
          ? current
          : result.items[0]?.id ?? "",
      );
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }, [query, category, project]);

  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => { void fetchSessions().then(setSessions).catch(() => setSessions([])); }, []);
  useEffect(() => {
    if (!draftSessionId) return;
    let active = true;
    setBusy(true);
    setError("");
    let request = draftRequests.current.get(draftSessionId);
    if (!request) {
      request = draftKnowledge(draftSessionId);
      draftRequests.current.set(draftSessionId, request);
      void request.finally(() => {
        if (draftRequests.current.get(draftSessionId) === request) {
          draftRequests.current.delete(draftSessionId);
        }
      }).catch(() => {});
    }
    request
      .then((draft) => {
        if (!active) return;
        setCompose(draft);
        setEditingId("");
      })
      .catch((cause) => {
        if (active) setError(cause instanceof Error ? cause.message : String(cause));
      })
      .finally(() => {
        if (active) {
          setBusy(false);
          onDraftConsumed();
        }
      });
    return () => { active = false; };
  }, [draftSessionId, onDraftConsumed]);

  const openNew = () => {
    setEditingId("");
    setCompose({ ...EMPTY_DRAFT });
    setError("");
  };

  const openEdit = (item: KnowledgeItem) => {
    setEditingId(item.id);
    setCompose({
      title: item.title,
      summary: item.summary,
      content: item.content,
      category: item.category,
      project: item.project,
      source_session_id: item.source_session_id,
    });
    setError("");
  };

  const generate = async () => {
    if (!sourceId) return;
    setBusy(true);
    setError("");
    try {
      const draft = await draftKnowledge(sourceId);
      setCompose(draft);
      setEditingId("");
      setSourceDialog(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!compose) return;
    setBusy(true);
    setError("");
    try {
      const saved = editingId
        ? await updateKnowledge(editingId, compose)
        : await createKnowledge(compose);
      setCompose(null);
      setEditingId("");
      await refresh();
      setSelectedId(saved.id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!selected || !window.confirm(`删除「${selected.title}」？`)) return;
    setBusy(true);
    try {
      await deleteKnowledge(selected.id);
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  };

  const sourceTitle = (id: string | null) =>
    id ? sessionTitles.get(id) ?? `对话 ${id.slice(-6)}` : "手动创建";

  return (
    <section className="knowledge-page" aria-label="项目知识">
      <header className="knowledge-header">
        <div>
          <h1>项目知识</h1>
          <p>把项目中的决策、解决方案和经验留下来，之后还能找到来源。</p>
        </div>
        <div className="knowledge-header-actions">
          <button type="button" onClick={() => setSourceDialog(true)}>从对话生成</button>
          <button type="button" className="primary" onClick={openNew}>新建笔记</button>
        </div>
      </header>

      {error && !compose && !sourceDialog && <div className="error-banner">{error}</div>}
      <div className="knowledge-toolbar">
        <label className="knowledge-search">
          <span aria-hidden>⌕</span>
          <input value={query} onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索标题、摘要和正文" aria-label="搜索项目知识" />
        </label>
        <select value={category} onChange={(event) => setCategory(event.target.value)}
          aria-label="按分类筛选">
          <option value="">全部分类</option>
          {CATEGORIES.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
        <select value={project} onChange={(event) => setProject(event.target.value)}
          aria-label="按项目筛选">
          <option value="">全部项目</option>
          {projects.map((item) => <option key={item} value={item}>{item}</option>)}
        </select>
        <span className="knowledge-count">{items.length} 条</span>
      </div>

      <div className="knowledge-layout">
        <div className="knowledge-list" aria-label="知识笔记列表">
          {items.map((item) => (
            <button type="button" key={item.id}
              className={`knowledge-row${selected?.id === item.id ? " active" : ""}`}
              onClick={() => setSelectedId(item.id)}>
              <span className="knowledge-row-meta">
                {CATEGORIES.find((entry) => entry.id === item.category)?.label ?? "项目经验"}
                {item.project && <span>{item.project}</span>}
              </span>
              <strong>{item.title}</strong>
              <span className="knowledge-row-summary">{item.summary || item.content.slice(0, 100)}</span>
              <span className="knowledge-row-date">{dateLabel(item.updated_at)}</span>
            </button>
          ))}
          {!items.length && !error && (
            <div className="knowledge-empty">
              <strong>这里还没有项目知识</strong>
              <p>可以从一段已完成的对话整理经验，也可以先写一条笔记。</p>
              <button type="button" onClick={() => setSourceDialog(true)}>从对话生成</button>
            </div>
          )}
        </div>

        <article className="knowledge-detail">
          {selected ? (
            <>
              <div className="knowledge-detail-meta">
                <span>{CATEGORIES.find((entry) => entry.id === selected.category)?.label}</span>
                {selected.project && <span>{selected.project}</span>}
                <span>更新于 {dateLabel(selected.updated_at)}</span>
              </div>
              <h2>{selected.title}</h2>
              {selected.summary && <p className="knowledge-summary">{selected.summary}</p>}
              <div className="knowledge-content">{renderMarkdown(selected.content)}</div>
              <footer className="knowledge-detail-footer">
                {selected.source_session_id ? (
                  <button type="button" className="knowledge-source"
                    onClick={() => onOpenSession(selected.source_session_id!)}>
                    来源对话：{sourceTitle(selected.source_session_id)}
                  </button>
                ) : <span>手动创建</span>}
                <div>
                  <button type="button" onClick={() => openEdit(selected)}>编辑</button>
                  <button type="button" className="danger" disabled={busy} onClick={() => void remove()}>删除</button>
                </div>
              </footer>
            </>
          ) : (
            <div className="knowledge-detail-empty">选择一条笔记查看内容</div>
          )}
        </article>
      </div>

      {sourceDialog && (
        <div className="knowledge-modal-backdrop" role="presentation" onMouseDown={(event) => {
          if (event.target === event.currentTarget) setSourceDialog(false);
        }}>
          <section className="knowledge-modal" role="dialog" aria-modal="true" aria-labelledby="knowledge-source-title">
            <header>
              <div>
                <h2 id="knowledge-source-title">从对话整理</h2>
                <p>AI 会先生成草稿，检查和确认后才会保存到项目知识。</p>
              </div>
              <button type="button" aria-label="关闭" onClick={() => setSourceDialog(false)}>×</button>
            </header>
            <label className="knowledge-field">
              <span>选择一段对话</span>
              <select value={sourceId} onChange={(event) => setSourceId(event.target.value)}>
                <option value="">选择最近对话</option>
                {sessions.map((session) => (
                  <option key={session.id} value={session.id}>
                    {session.title || "未命名对话"} · {session.msg_count} 条消息
                  </option>
                ))}
              </select>
            </label>
            <footer>
              <button type="button" onClick={() => setSourceDialog(false)}>取消</button>
              <button type="button" className="primary" disabled={!sourceId || busy} onClick={() => void generate()}>
                {busy ? "正在整理…" : "生成草稿"}
              </button>
            </footer>
            {error && <div className="error-banner">{error}</div>}
          </section>
        </div>
      )}

      {compose && (
        <div className="knowledge-modal-backdrop" role="presentation">
          <form className="knowledge-modal knowledge-editor" role="dialog" aria-modal="true"
            aria-labelledby="knowledge-editor-title" onSubmit={(event) => void save(event)}>
            <header>
              <div>
                <h2 id="knowledge-editor-title">{editingId ? "编辑知识笔记" : "确认知识笔记"}</h2>
                <p>{compose.source_session_id ? `来源：${sourceTitle(compose.source_session_id)}` : "保存后可在项目知识中搜索和筛选。"}</p>
              </div>
              <button type="button" aria-label="关闭" onClick={() => setCompose(null)}>×</button>
            </header>
            <div className="knowledge-editor-fields">
              <label className="knowledge-field">
                <span>标题</span>
                <input required maxLength={120} value={compose.title}
                  onChange={(event) => setCompose({ ...compose, title: event.target.value })} />
              </label>
              <div className="knowledge-editor-row">
                <label className="knowledge-field">
                  <span>分类</span>
                  <select value={compose.category} onChange={(event) => setCompose({ ...compose, category: event.target.value as KnowledgeCategory })}>
                    {CATEGORIES.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
                  </select>
                </label>
                <label className="knowledge-field">
                  <span>项目</span>
                  <input maxLength={120} value={compose.project}
                    onChange={(event) => setCompose({ ...compose, project: event.target.value })}
                    placeholder="可留空" />
                </label>
              </div>
              <label className="knowledge-field">
                <span>摘要</span>
                <input maxLength={300} value={compose.summary}
                  onChange={(event) => setCompose({ ...compose, summary: event.target.value })}
                  placeholder="用一句话概括，方便以后搜索" />
              </label>
              <label className="knowledge-field">
                <span>内容</span>
                <textarea required value={compose.content}
                  onChange={(event) => setCompose({ ...compose, content: event.target.value })}
                  rows={12} placeholder="记录背景、结论和可复用步骤" />
              </label>
            </div>
            {error && <div className="error-banner">{error}</div>}
            <footer>
              <button type="button" onClick={() => setCompose(null)}>取消</button>
              <button type="submit" className="primary" disabled={busy}>{busy ? "保存中…" : "确认保存"}</button>
            </footer>
          </form>
        </div>
      )}
    </section>
  );
}
