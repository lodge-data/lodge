#!/usr/bin/env python3
"""Check reviewed agent guidance; record a source review only with an explicit reason."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api.mcp.guidance import document_section, source_digest  # noqa: E402


def check_manifest(manifest: dict, root: Path = ROOT) -> list[str]:
    topics = manifest["instruction_topics"]
    problems = []
    used = set()
    seen = set()
    for operation in [*manifest["operations"], *manifest["excluded_operations"]]:
        key = (operation["method"].upper(), operation["path"])
        if key in seen:
            problems.append(f"Duplicate public/excluded operation: {key}")
        seen.add(key)
        name = operation.get("instructions")
        if name not in topics:
            problems.append(f"{key}: missing or unknown instruction topic {name!r}")
        else:
            used.add(name)
    for operation in manifest["excluded_operations"]:
        if not operation.get("reason", "").strip():
            problems.append(f"{operation['path']}: exclusion needs a concrete reason")
    for name, topic in topics.items():
        try:
            document_section(topic, root)
            actual = source_digest(topic, root)
        except (ValueError, OSError) as exc:
            problems.append(f"{name}: {exc}")
            continue
        if name not in used:
            problems.append(f"{name}: unused instruction topic")
        review = topic.get("review", {})
        if not review.get("reason", "").strip():
            problems.append(f"{name}: source review needs a concrete reason")
        if review.get("sha256") != actual:
            problems.append(
                f"{name}: product sources changed since instruction review; review "
                f"{topic['document']} ({topic['heading']}), then record with "
                f"scripts/check-agent-instructions.py --record {name} "
                "--reason '<what was verified>'"
            )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", nargs="+", metavar="TOPIC")
    parser.add_argument("--reason")
    args = parser.parse_args()
    path = ROOT / "backend/api/public_api_manifest.json"
    manifest = json.loads(path.read_text())
    if args.record:
        if not args.reason or not args.reason.strip():
            parser.error("--record requires --reason explaining the source/documentation review")
        unknown = set(args.record) - manifest["instruction_topics"].keys()
        if unknown:
            parser.error(f"Unknown instruction topics: {sorted(unknown)}")
        for name in args.record:
            topic = manifest["instruction_topics"][name]
            document_section(topic)
            topic["review"] = {"sha256": source_digest(topic), "reason": args.reason.strip()}
        # Preserve the compact route tables when recording a review.
        raw = path.read_text()
        start = raw.index('  "instruction_topics": ')
        path.write_text(
            raw[:start]
            + '  "instruction_topics": '
            + json.dumps(manifest["instruction_topics"], indent=2).replace("\n", "\n  ")
            + "\n}\n"
        )
    problems = check_manifest(manifest)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    print(
        f"Agent instruction contract holds: {len(manifest['operations'])} public methods, "
        f"{len(manifest['excluded_operations'])} reviewed exclusions, "
        f"{len(manifest['instruction_topics'])} canonical guidance topics"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
