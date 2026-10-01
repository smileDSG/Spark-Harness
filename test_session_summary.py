"""跨请求滚动摘要存储与回放测试。"""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import session_store


def run_all():
    original_db = session_store.DB_FILE
    with TemporaryDirectory() as temp_dir:
        session_store.DB_FILE = Path(temp_dir) / "session.db"
        try:
            session_store.init_db()
            sid = session_store.create_session("summary")
            summary = {
                "text": "用户确认使用中文；项目目录为 notes",
                "version": 2,
                "source": "deterministic",
                "covered_messages": 8,
                "covered_message_id": 12,
                "updated_at": "2026-09-28T20:00:00+00:00",
                "fallback": False,
            }
            assert session_store.save_summary(sid, summary)
            assert session_store.load_summary(sid) == summary
            session_store.save_turn(
                sid,
                "继续处理",
                {"answer": "已完成", "tool_trace": [], "history_summary": summary},
            )
            assert session_store.load_summary(sid)["version"] == 2
            assert session_store.load_summary(sid)["covered_message_id"] == 12
            assert not session_store.save_summary(
                sid,
                {**summary, "version": 3, "text": "旧请求"},
                expected_version=1,
            )
            assert session_store.save_summary(
                sid,
                {**summary, "version": 3, "text": "新摘要"},
                expected_version=2,
            )
            assert session_store.load_summary(sid)["text"] == "新摘要"
            print("session summary 通过")
            return 0
        finally:
            session_store.DB_FILE = original_db


if __name__ == "__main__":
    sys.exit(run_all())
