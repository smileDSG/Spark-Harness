"""模型连接器 usage 字段兼容测试。"""

from unittest.mock import patch

import model_client


def run_all():
    response = {
        "choices": [{"message": {"content": "好的", "tool_calls": []}}],
        "usage": {"prompt_tokens": 21, "completion_tokens": 5, "total_tokens": 26},
    }
    with patch.object(model_client, "_post", return_value=response):
        result = model_client.chat([{"role": "user", "content": "你好"}])
    assert result["tokens"] == 26
    assert result["total_tokens"] == 26
    assert result["prompt_tokens"] == 21
    assert result["completion_tokens"] == 5
    assert result["ttft_seconds"] is None
    print("model client usage tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_all())
