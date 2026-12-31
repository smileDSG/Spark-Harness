"""Tokenizer 校准统计的确定性测试。"""

from eval_tokenizer_calibration import build_samples, summarize_samples


def run_all():
    summary = summarize_samples([
        {"estimated_prompt_tokens": 10, "prompt_tokens": 12},
        {"estimated_prompt_tokens": 20, "prompt_tokens": 20},
        {"estimated_prompt_tokens": 30, "prompt_tokens": 34},
        {"estimated_prompt_tokens": 5, "prompt_tokens": None},
    ])
    assert summary["samples"] == 3
    assert summary["missing_usage"] == 1
    assert summary["stats"] == {"samples": 3, "p50": 2, "p95": 4, "mean": 2.0}
    assert set(summary["categories"]) == {"unknown"}
    assert len(build_samples()) == 9
    assert {category for _label, category, _messages in build_samples()} == {
        "plain", "context_pack", "tool_chain", "plan"
    }
    print("tokenizer calibration tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_all())
