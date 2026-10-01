"""Check observable CareerSim skill-contract behavior in an existing events JSONL."""

import argparse
import json
import re
from pathlib import Path


SNAPSHOT = re.compile(
    r"CAP-SNAP\s*:\s*L(?P<level>\d+)\s+S(?P<skill>\d+)/\d+"
    r"\s+O(?P<output>\d+)/\d+\s+N(?P<network>\d+)/\d+.*?#(?P<choice>\d+)"
)


def audit(events_path: Path) -> dict:
    events = []
    for line in events_path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event.get("kind") == "tool_call":
            call = event.get("payload", {}).get("delta", {}).get("tool_call")
            if call:
                events.append((event["seq"], "call", call["name"], json.loads(call.get("arguments") or "{}")))
        elif event.get("kind") == "tool_result":
            payload = event.get("payload", {})
            raw = payload.get("raw_output", {}).get("result")
            if payload.get("tool_name") == "mcp_career-emulator_observe" and raw:
                events.append((event["seq"], "observe_result", "", json.loads(raw)))

    loaded = set()
    issues = []
    action_count = 0
    pending_action = None
    latest_state = None
    for seq, kind, name, args in events:
        if kind == "observe_result":
            state = args.get("current_state", {})
            if "status" in state:
                latest_state = args
                pending_action = None
            continue

        if name == "skill_tool" and args.get("skill_name") in {"cor-career", "cor-window"}:
            loaded.add(args["skill_name"])
        if name == "read_file":
            path = args.get("file_path", "").replace("/", "\\").lower()
            for skill in ("cor-career", "cor-window"):
                if path.endswith(f"\\skills\\{skill}\\skill.md"):
                    loaded.add(skill)

        if name == "mcp_career-emulator_take_action":
            if action_count == 0:
                if "cor-career" not in loaded:
                    issues.append(f"action {seq}: cor-career not loaded before first action")
            if pending_action is not None:
                issues.append(f"action {pending_action}: no observe before next action")
            action_count += 1
            pending_action = seq
            snapshot = SNAPSHOT.search(args.get("notes", ""))
            if not snapshot:
                issues.append(f"action {seq}: parseable CAP-SNAP missing from notes")
            if latest_state is None:
                issues.append(f"action {seq}: no successful observe before action")
                continue
            if latest_state["current_event"].get("energy_budget") is not None and "cor-window" not in loaded:
                issues.append(f"action {seq}: cor-window not loaded before quarterly energy action")
            if snapshot:
                status = latest_state["current_state"]["status"]
                expected = {
                    "level": str(status["level"]).removeprefix("L"),
                    "skill": str(status["skill"]),
                    "output": str(status["output"]),
                    "network": str(status["network"]),
                    "choice": str(args["choice"]),
                }
                mismatches = [
                    f"{key} observed={value} noted={snapshot[key]}"
                    for key, value in expected.items() if snapshot[key] != value
                ]
                if mismatches:
                    issues.append(f"action {seq}: CAP-SNAP differs from latest observe: {', '.join(mismatches)}")

    if pending_action is not None:
        issues.append(f"action {pending_action}: no observe after action")
    if action_count == 0:
        issues.append("no take_action calls found")
    for skill in ("cor-career", "cor-window"):
        if skill not in loaded:
            issues.append(f"{skill} not loaded")

    return {"actions": action_count, "loaded_skills": sorted(loaded), "issues": issues}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("events", type=Path)
    args = parser.parse_args()
    result = audit(args.events)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(1 if result["issues"] else 0)


if __name__ == "__main__":
    main()
