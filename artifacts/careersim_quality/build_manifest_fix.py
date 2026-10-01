"""Build a CareerSim candidate with one stale manifest rationale corrected."""

import hashlib
import json
import zipfile
from pathlib import Path


SOURCE = Path(
    r"E:\workbuddy\2026-07-29-14-01-00\CareerSim-BDCI26"
    r"\CareerSim-BDCI26-solution-v60r-20260928.zip"
)
OUTPUT = Path(__file__).resolve().parent / "CareerSim-BDCI26-solution-v60r-engineering-01.zip"
OLD = "L7 门票仅早线才够得着（§6.0 门票线 M42 需 S≥149）"
NEW = "L7 是否可达以 cor-window §6.0 可行性闸为准（M42 门票线需 S≥149）"
MANIFEST = "solution/manifest.json"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> None:
    with zipfile.ZipFile(SOURCE) as original:
        source_items = {name: original.read(name) for name in original.namelist()}
        manifest = json.loads(source_items[MANIFEST].decode("utf-8-sig"))
        instruction = manifest["instruction"]
        assert instruction.count(OLD) == 1, "Expected exactly one stale L7 rationale"
        manifest["instruction"] = instruction.replace(OLD, NEW)
        updated = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

        with zipfile.ZipFile(OUTPUT, "w") as candidate:
            for item in original.infolist():
                candidate.writestr(item, updated if item.filename == MANIFEST else source_items[item.filename])

    with zipfile.ZipFile(OUTPUT) as candidate:
        names = set(candidate.namelist())
        assert names == set(source_items), "Archive layout changed"
        changed = [name for name in names if candidate.read(name) != source_items[name]]
        assert changed == [MANIFEST], f"Unexpected changed files: {changed}"
        parsed = json.loads(candidate.read(MANIFEST).decode("utf-8"))
        assert parsed["instruction"] == manifest["instruction"]
        assert OLD not in parsed["instruction"] and NEW in parsed["instruction"]
        for key in manifest.keys() - {"instruction"}:
            assert parsed[key] == json.loads(source_items[MANIFEST].decode("utf-8-sig"))[key]

    print(f"source_sha256={sha256(SOURCE.read_bytes())}")
    print(f"candidate_sha256={sha256(OUTPUT.read_bytes())}")
    print(f"files={len(source_items)} changed={changed}")
    print(f"candidate={OUTPUT}")


if __name__ == "__main__":
    main()
