"""Extract reviewable long-term memory candidates from completed turns."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from pathlib import Path

from contracts import MemoryItem


_PREFERENCE = re.compile(
    r"^(?:请)?(?:以后|今后|往后|每次|始终|默认)(?:都)?(?:请)?(.+)$"
)
_REMEMBER = re.compile(r"^(?:请)?记住(?:[:：，,]\s*)?(.+)$")
_SAVE_MEMORY = re.compile(
    r"^(?:请)?保存(?:一条|一项)?(?:待审核(?:的)?)?(?:长期)?记忆\s*[:：，,]\s*(.+)$"
)
_SENSITIVE = re.compile(
    r"(?i)(?:密码|口令|验证码|密钥|私钥|身份证|银行卡|住址|家庭地址|手机号|"
    r"token|api[_ -]?key|secret|password|bearer\s+\S+|\b\d{11}\b|"
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,})"
)
_TEMPORARY = re.compile(r"(?:今天|明天|这次|本次|当前|刚才|暂时|临时|只在本轮)")
_NEGATED = re.compile(r"^(?:不要记住|别记住|不要保存|别保存|忘记)")
_WRITE_OPERATIONS = {"write_note", "edit_file", "append_file"}


def _preference_key(text: str, digest: str) -> str:
    if "回答" in text and any(word in text for word in ("中文", "英文", "英语")):
        return "user_preference:answer_language"
    if "回答" in text and any(word in text for word in ("简洁", "简短", "详细")):
        return "user_preference:answer_detail"
    return "user_preference:" + digest


def _verified_file(effect: dict) -> bool:
    operation = effect.get("operation")
    relative = effect.get("relative_path")
    root_text = effect.get("work_root")
    digest = effect.get("sha256")
    if (operation not in _WRITE_OPERATIONS or not relative or not root_text
            or not re.fullmatch(r"[0-9a-f]{64}", str(digest or ""))
            or _SENSITIVE.search(str(relative))):
        return False
    root = Path(root_text).resolve()
    path = (root / relative).resolve()
    if root not in path.parents:
        return False
    try:
        if not path.is_file() or path.stat().st_size > 1_000_000:
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest() == digest
    except OSError:
        return False


def file_memory_is_current(item: MemoryItem) -> bool:
    """Hide a project file memory after its evidence file changes or disappears."""
    digest = item.metadata.get("file_sha256")
    if not digest:
        return True
    return _verified_file({
        "operation": item.metadata.get("operation"),
        "relative_path": item.metadata.get("relative_path"),
        "work_root": item.scope_id,
        "sha256": digest,
    })


def is_explicit_save_request(text: str) -> bool:
    """Return whether the user directly asked to queue a long-term memory."""
    normalized = str(text or "").strip()
    return bool(normalized and "\n" not in normalized and _SAVE_MEMORY.fullmatch(normalized))


def _explicit_save_content(text: str) -> str | None:
    normalized = str(text or "").strip()
    if not normalized or len(normalized) > 500 or "\n" in normalized:
        return None
    match = _SAVE_MEMORY.fullmatch(normalized)
    if not match:
        return None
    content = match.group(1).strip(" ：:，,。.!！")
    return content if 3 <= len(content) <= 300 else None


def extract(*, owner_id: str, session_id: str, run_id: str,
            user_text: str, stopped_by: str, task_state=None,
            tool_trace=None) -> list[MemoryItem]:
    """Return sourced candidates; never write or approve them here.

    Only verified write effects are accepted from tools. Model prose is never
    treated as a fact source.
    """
    if not owner_id or not run_id:
        return []
    candidates = []
    text = str(user_text or "").strip()
    explicit_content = _explicit_save_content(text)
    if explicit_content and not _SENSITIVE.search(explicit_content):
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        candidates.append(MemoryItem(
            owner_id=owner_id, scope="user", kind="semantic",
            key="user_fact:" + digest, content=explicit_content,
            source_type="agent_derived",
            source_ref=f"run:{run_id}:user:{digest}",
            confidence=1.0, importance=0.8,
            tags=["explicit_fact", "explicit_save_request"],
            metadata={"source_text": text, "run_id": run_id,
                      "session_id": session_id},
        ))

    # Directly requested user facts do not depend on the model finishing its
    # response. Other inferred preferences and verified file effects do.
    if stopped_by != "done":
        return candidates

    if (text and len(text) <= 180 and "\n" not in text
            and not any(pattern.search(text) for pattern in
                        (_SENSITIVE, _TEMPORARY, _NEGATED))):
        cleaned = text.rstrip("。.!！")
        preference_match = _PREFERENCE.fullmatch(cleaned)
        fact_match = _REMEMBER.fullmatch(cleaned) if preference_match is None else None
        match = preference_match or fact_match
        if match:
            fact = match.group(1).strip(" ：:，,。.!！")
            if 3 <= len(fact) <= 100:
                digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
                candidates.append(MemoryItem(
                    owner_id=owner_id, scope="user", kind="semantic",
                    key=_preference_key(text, digest) if preference_match
                        else "user_fact:" + digest,
                    content=text if preference_match else fact,
                    source_type="agent_derived",
                    source_ref=f"run:{run_id}:user:{digest}",
                    confidence=0.9, importance=0.7,
                    tags=["preference" if preference_match else "explicit_fact"],
                    metadata={"source_text": text, "run_id": run_id,
                              "session_id": session_id},
                ))

    snapshot = getattr(task_state, "context_snapshot", {}) if task_state else {}
    effects = list(snapshot.get("file_effects") or [])
    for trace in tool_trace or []:
        if (trace.get("action") == "tool" and trace.get("ok")
                and trace.get("status") != "checkpoint_replay"
                and trace.get("file_effect")):
            effects.append({**trace["file_effect"], "action_id": trace.get("action_id")})
    seen = set()
    for effect in reversed(effects):
        relative = effect.get("relative_path")
        root = effect.get("work_root")
        action_id = effect.get("action_id")
        if not action_id or (root, relative) in seen or not _verified_file(effect):
            continue
        seen.add((root, relative))
        operation = effect["operation"]
        verb = "新建笔记" if operation == "write_note" else "修改文件"
        candidates.append(MemoryItem(
            owner_id=owner_id, scope="project", scope_id=root,
            kind="episodic", key="project_file:" + relative,
            content=f"本项目已{verb}：{relative}",
            source_type="tool",
            source_ref=f"run:{run_id}:tool:{action_id}:sha256:{effect['sha256']}",
            confidence=1.0, importance=0.5,
            tags=["file_change", relative],
            metadata={"run_id": run_id, "session_id": session_id,
                      "tool_action_id": action_id, "operation": operation,
                      "relative_path": relative, "file_sha256": effect["sha256"]},
            expires_at=(datetime.now() + timedelta(days=30)).isoformat(timespec="seconds"),
        ))
        if len(candidates) >= 4:
            break
    return candidates
