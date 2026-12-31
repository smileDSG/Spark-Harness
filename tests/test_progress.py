"""Deterministic tests for progress signals and loop decisions."""

from contracts import PlanStep, ToolAction, ToolObservation
from schemas.progress import (
    ProgressTracker,
    action_fingerprint,
    diff_progress,
    loop_decision,
    observation_digest,
)


def _observation(*, summary="new evidence", ok=True, retryable=False):
    return ToolObservation(
        action_id="a1",
        operation_id="op-a1",
        tool="search_files",
        ok=ok,
        content=summary,
        summary=summary,
        retryable=retryable,
        error_kind="rate_limited" if retryable else None,
    )


def test_fingerprint_ignores_argument_order_and_whitespace():
    first = ToolAction(
        id="one", name="search_files", args={"query": "alpha   beta", "path": " notes "},
    )
    second = ToolAction(
        id="two", name="search_files", args={"path": "notes", "query": "alpha beta"},
    )

    assert action_fingerprint(first) == action_fingerprint(second)


def test_observation_digest_excludes_raw_result_body():
    first = _observation(summary="same summary")
    second = _observation(summary="same summary")
    first.content = "secret result A"
    second.content = "secret result B"

    assert observation_digest(first) == observation_digest(second)


def test_diff_progress_only_reports_semantic_changes():
    before = {"steps": [PlanStep(id=1, goal="search")], "evidence": ["old"]}
    after = {
        "steps": [PlanStep(id=1, goal="search", status="done", evidence=["new"])],
        "evidence": ["old"],
    }

    delta = diff_progress(before, after)

    assert delta["changed"] is True
    assert delta["steps_changed"] is True
    assert delta["done_steps_added"] == [1]


def test_tracker_distinguishes_repeat_with_progress_from_no_progress():
    tracker = ProgressTracker()
    action = ToolAction(id="a1", name="search_files", args={"query": "alpha"})

    first = tracker.evaluate(action, _observation(summary="page 1"))
    second = tracker.evaluate(action, _observation(summary="page 2"))
    third = tracker.evaluate(action, _observation(summary="page 2"))

    assert first.classification == "progress"
    assert second.classification == "repeat_with_progress"
    assert third.classification == "no_progress"
    assert third.streak == 1


def test_tracker_classifies_retryable_failure_and_checkpoint_replay():
    tracker = ProgressTracker()
    action = ToolAction(id="a1", name="read_file", args={"path": "a.md"})

    retry = tracker.evaluate(action, _observation(ok=False, retryable=True))
    replay = tracker.evaluate(action, _observation(summary="done"), replayed=True)

    assert retry.classification == "retryable_failure"
    assert loop_decision("retryable_failure", retry_budget_remaining=1) == "retry"
    assert replay.classification == "checkpoint_replay"
    assert replay.decision == "continue"


def test_tracker_detects_oscillation_after_returning_to_old_action():
    tracker = ProgressTracker()
    action_a = ToolAction(id="a", name="search_files", args={"query": "a"})
    action_b = ToolAction(id="b", name="search_files", args={"query": "b"})

    tracker.evaluate(action_a, _observation(summary="same"))
    tracker.evaluate(action_b, _observation(summary="same"))
    signal = tracker.evaluate(action_a, _observation(summary="same"))

    assert signal.classification == "oscillation"
    assert signal.decision == "replan"


if __name__ == "__main__":
    test_fingerprint_ignores_argument_order_and_whitespace()
    test_observation_digest_excludes_raw_result_body()
    test_diff_progress_only_reports_semantic_changes()
    test_tracker_distinguishes_repeat_with_progress_from_no_progress()
    test_tracker_classifies_retryable_failure_and_checkpoint_replay()
    test_tracker_detects_oscillation_after_returning_to_old_action()
    print("6 passed")
