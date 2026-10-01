import json
import tempfile
import unittest
from pathlib import Path

from audit_runtime_contract import audit


def call(seq, name, args):
    return {
        "seq": seq,
        "kind": "tool_call",
        "payload": {"delta": {"tool_call": {"name": name, "arguments": json.dumps(args)}}},
    }


def observe_result(seq, *, skill=1, output=0, network=1, quarterly=False):
    event = {"energy_budget": 3} if quarterly else {}
    state = {"current_state": {"status": {"level": "L1", "skill": skill, "output": output, "network": network}}, "current_event": event}
    return {
        "seq": seq,
        "kind": "tool_result",
        "payload": {"tool_name": "mcp_career-emulator_observe", "raw_output": {"result": json.dumps(state)}},
    }


class AuditRuntimeContractTest(unittest.TestCase):
    def check(self, events):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.jsonl"
            path.write_text("\n".join(json.dumps(event) for event in events), encoding="utf-8")
            return audit(path)

    def test_valid_trace(self):
        events = [
            call(1, "skill_tool", {"skill_name": "cor-career"}),
            call(2, "skill_tool", {"skill_name": "cor-window"}),
            observe_result(3),
            call(4, "mcp_career-emulator_take_action", {"choice": 1, "notes": "CAP-SNAP: L1 S1/9 O0/3 N1/3 -> O #1"}),
            call(5, "mcp_career-emulator_observe", {}),
            observe_result(6, skill=2),
        ]
        self.assertEqual(self.check(events)["issues"], [])

    def test_wrong_snapshot_and_late_window_load(self):
        events = [
            call(1, "skill_tool", {"skill_name": "cor-career"}),
            observe_result(2, quarterly=True),
            call(3, "mcp_career-emulator_take_action", {"choice": 1, "notes": "CAP-SNAP: L1 S9/9 O0/3 N1/3 -> O #2"}),
            call(4, "mcp_career-emulator_observe", {}),
            observe_result(5, quarterly=True),
            call(6, "skill_tool", {"skill_name": "cor-window"}),
        ]
        issues = self.check(events)["issues"]
        self.assertTrue(any("CAP-SNAP differs" in issue and "skill observed=1 noted=9" in issue and "choice observed=1 noted=2" in issue for issue in issues))
        self.assertTrue(any("cor-window not loaded before quarterly" in issue for issue in issues))

    def test_missing_skill_and_action_trace(self):
        events = [
            call(1, "mcp_career-emulator_take_action", {"notes": "choice 1"}),
            call(2, "mcp_career-emulator_take_action", {"notes": "choice 2"}),
            call(3, "mcp_career-emulator_observe", {}),
        ]
        issues = self.check(events)["issues"]
        self.assertTrue(any("cor-career not loaded before" in issue for issue in issues))
        self.assertTrue(any("CAP-SNAP missing" in issue for issue in issues))
        self.assertTrue(any("no observe before next action" in issue for issue in issues))
        self.assertTrue(any("cor-window not loaded" in issue for issue in issues))

    def test_final_action_requires_observe(self):
        events = [
            call(1, "skill_tool", {"skill_name": "cor-career"}),
            call(2, "skill_tool", {"skill_name": "cor-window"}),
            observe_result(3),
            call(4, "mcp_career-emulator_take_action", {"choice": 1, "notes": "CAP-SNAP: L1 S1/9 O0/3 N1/3 -> O #1"}),
        ]
        self.assertIn("action 4: no observe after action", self.check(events)["issues"])


if __name__ == "__main__":
    unittest.main()
