import { useCallback, useEffect, useState } from "react";
import {
  deleteActiveMemory,
  fetchActiveMemories,
  fetchMemoryCandidates,
  reviewMemoryCandidate,
  type ActiveMemory,
  type MemoryCandidate,
} from "../api";

export default function MemoryReview() {
  const [items, setItems] = useState<MemoryCandidate[]>([]);
  const [saved, setSaved] = useState<ActiveMemory[]>([]);
  const [tab, setTab] = useState<"pending" | "saved">("pending");
  const [error, setError] = useState("");
  const [busyId, setBusyId] = useState("");

  const refresh = useCallback(async () => {
    try {
      const [candidates, active] = await Promise.all([
        fetchMemoryCandidates(), fetchActiveMemories(),
      ]);
      setItems(candidates);
      setSaved(active);
      setError("");
    } catch (cause) {
      setError(String(cause instanceof Error ? cause.message : cause));
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  const review = async (id: string, approve: boolean) => {
    setBusyId(id);
    try {
      await reviewMemoryCandidate(id, approve);
      await refresh();
    } catch (cause) {
      setError(String(cause instanceof Error ? cause.message : cause));
    } finally {
      setBusyId("");
    }
  };

  const remove = async (id: string) => {
    if (!window.confirm("删除这条已保存记忆？")) return;
    setBusyId(id);
    try {
      await deleteActiveMemory(id);
      await refresh();
    } catch (cause) {
      setError(String(cause instanceof Error ? cause.message : cause));
    } finally {
      setBusyId("");
    }
  };

  return (
    <section className="memory-review" aria-label="记忆管理">
      <header className="memory-review-header">
        <h2>记忆</h2>
        <button type="button" onClick={() => void refresh()}>刷新</button>
      </header>
      <div className="memory-tabs" role="tablist" aria-label="记忆视图">
        <button type="button" role="tab" aria-selected={tab === "pending"}
          className={tab === "pending" ? "active" : ""}
          onClick={() => setTab("pending")}>待审核 ({items.length})</button>
        <button type="button" role="tab" aria-selected={tab === "saved"}
          className={tab === "saved" ? "active" : ""}
          onClick={() => setTab("saved")}>已保存 ({saved.length})</button>
      </div>
      {error && <div className="error-banner">{error}</div>}
      {tab === "pending" && items.length === 0 && !error &&
        <p className="memory-empty">暂无待审核内容</p>}
      {tab === "saved" && saved.length === 0 && !error &&
        <p className="memory-empty">暂无已保存记忆</p>}
      <div className="memory-review-list">
        {tab === "pending" && items.map(({ id, item, created_at }) => (
          <article className="memory-review-item" key={id}>
            <div className="memory-review-time">{created_at.replace("T", " ")}</div>
            <p>{item.content}</p>
            <div className="memory-review-source">原话：{item.metadata.source_text || item.source_ref}</div>
            <div className="memory-review-actions">
              <button className="memory-approve" type="button" disabled={Boolean(busyId)}
                onClick={() => void review(id, true)}>记住</button>
              <button type="button" disabled={Boolean(busyId)} onClick={() => void review(id, false)}>忽略</button>
            </div>
          </article>
        ))}
        {tab === "saved" && saved.map((item) => (
          <article className="memory-review-item" key={item.id}>
            <div className="memory-review-time">{item.updated_at.replace("T", " ")} · {item.scope}</div>
            <p>{item.content}</p>
            {item.metadata.source_text &&
              <div className="memory-review-source">原话：{item.metadata.source_text}</div>}
            <div className="memory-review-actions">
              <button className="memory-delete" type="button" disabled={Boolean(busyId)}
                onClick={() => void remove(item.id)}>删除</button>
            </div>
          </article>
        ))}
      </div>
    </section>
  );
}
