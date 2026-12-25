"""Compare generated SDK discovery against live Codex in the real shell sandbox.

Supply baseline/candidate source snapshots and a complete generated catalog.
Only synthetic fixture operations are executable; no production project tools are bound.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import json
import random
import shutil
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from backend.app_database import session_factory
from backend.core.agent.contracts import AgentInvocationContext, Tool
from backend.core.agent.evals.context_benchmark import (
    NativeResponsesTransport,
    _append_tool_result,
    _assistant_tool_message,
    _consume_stream,
)
from backend.core.agent.run_python.session_storage import session_root
from backend.core.llm.providers import provider_credentials

_NAMES = [f"record_type_{i:02}" for i in range(15)]
_PROMPT = (
    "Read the complete current list of ontology entity types. "
    "Return only a JSON array of their names, in the order returned."
)


class CatalogTool(Tool):
    def __init__(self, schema: dict, calls: list[dict], mapping_state: dict | None = None) -> None:
        self._schema = schema
        self._calls = calls
        self._mapping_state = mapping_state

    def name(self) -> str:
        return self._schema["name"]

    def schema(self) -> dict:
        return self._schema

    def is_read_only(self) -> bool:
        return True

    async def execute(self, tool_input: dict) -> dict:
        self._calls.append({"name": self.name(), "arguments": tool_input})
        if self._mapping_state is not None:
            return _mapped_tables_call(self.name(), tool_input, self._mapping_state)
        if (
            self.name() != "query_ontology_workspace"
            or tool_input.get("action") != "list_entity_types"
        ):
            return {"error": "This fixture supports reading ontology entity types only."}
        offset = max(0, int(tool_input.get("offset", 0)))
        limit = max(1, min(100, int(tool_input.get("limit", 10))))
        names = _NAMES[offset : offset + limit]
        return {
            "rows": [{"name": name} for name in names],
            "row_count": len(names),
            "total": len(_NAMES),
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(names) < len(_NAMES),
        }


def _mapped_tables_call(name: str, arguments: dict, state: dict) -> dict:
    """Cancelled runs leave reusable contracts; every write here is synthetic."""
    counts = [13, 12, 3, 11]
    if name == "control_ontology_workspace":
        action = arguments.get("action")
        if action == "list_table_mappings":
            if len(state["loaded"]) == 4:
                state["verified"] = True
            return {
                "count": 4,
                "mappings": [
                    {
                        "mapping_id": f"00000000-0000-4000-8000-{i:012d}",
                        "datatable_name": table,
                        "entity_type": table.lower(),
                        "status": "active",
                        "latest_run": {
                            "status": "completed" if i in state["loaded"] else "cancelled",
                            "entities_created": counts[i - 1] if i in state["loaded"] else 0,
                            "errors": [],
                        },
                    }
                    for i, table in enumerate(["Items", "Components", "Suppliers", "Offers"], 1)
                ],
            }
        if action == "materialize_table_mapping":
            mapping_id = str(arguments.get("mapping_id"))
            valid = {f"00000000-0000-4000-8000-{i:012d}": i for i in range(1, 5)}
            if mapping_id in valid:
                state["loaded"].append(valid[mapping_id])
                return {
                    "status": "queued",
                    "mapping_id": mapping_id,
                    "run_id": f"10000000-0000-4000-8000-{valid[mapping_id]:012d}",
                }
    state["unexpected"].append({"name": name, "arguments": arguments})
    return {"error": "Fixture expects reuse of the existing source-table mappings."}


def _load(path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("_discovery_" + uuid.uuid4().hex, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"cannot load source snapshot {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _snapshot_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.glob("*.py")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


async def _arm(root: Path, schemas: list[dict], model: str, case: str) -> dict:
    conversation_id = uuid.uuid4()
    try:
        return await _run_arm(root, schemas, model, case, conversation_id)
    finally:
        # Only this run's uniquely allocated fixture sandbox is disposable.
        workdir = session_root() / str(conversation_id)
        if workdir.exists():
            shutil.rmtree(workdir)


async def _run_arm(
    root: Path, schemas: list[dict], model: str, case: str, conversation_id: uuid.UUID
) -> dict:
    if (root / "cli_source.py").exists():
        sys.modules["backend.core.agent.shell_runtime.cli_source"] = _load(root / "cli_source.py")
    runtime = _load(root / "runtime_files.py")
    session = _load(root / "session.py")
    session.stage_runtime_files = runtime.stage_runtime_files
    tool_module = _load(root / "tool.py")
    tool_module.execute_command = session.execute_command
    calls: list[dict] = []
    mapping_state: dict[str, Any] | None = (
        {"loaded": [], "verified": False, "unexpected": []} if case == "mapped_tables" else None
    )
    shell = tool_module.AgentShellTool(
        conversation_id=conversation_id,
        capabilities=[CatalogTool(schema, calls, mapping_state) for schema in schemas],
    )
    shell.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation_id,
            model_id=model,
            tool_name="execute_shell",
            tool_call_id="benchmark",
            turn_index=1,
            permission_mode="plan",
        )
    )
    instructions = _load(root / "prompts.py").build_system_prompt("SDK benchmark", [shell])
    messages: list[dict] = [{"role": "system", "content": instructions}]
    if case == "known_contract":
        # Both arms receive their own complete generated contract before timing.
        result = await shell.execute({"command": "lodge help query_ontology_workspace --full"})
        schema = next(s for s in schemas if s["name"] == "query_ontology_workspace")
        messages.extend(
            [
                {
                    "role": "user",
                    "content": "Inspect the entity type query contract for our next request.",
                },
                {"role": "assistant", "content": json.dumps(schema)},
                {
                    "role": "assistant",
                    "content": "Inspected SDK version: "
                    + str(result.get("sdk_version", "unchanged")),
                },
            ]
        )
    expected: Any = _NAMES
    prompt = _PROMPT
    if case == "simple_question":
        prompt = (
            "I have 17 reviewed and 8 pending records. "
            "How many is that altogether? Answer only the number."
        )
        expected = 25
    if case == "mapped_tables":
        prompt = (
            "Please load all four uploaded tables so I can use their records in my app. "
            "They are Items, Components, Suppliers and Offers. Tell me when they are ready."
        )
    messages.append({"role": "user", "content": prompt})
    with session_factory() as database:
        api_key, base_url = provider_credentials("openai", database)
    if not api_key:
        raise RuntimeError("An OpenAI API credential is required for this benchmark.")
    transport = NativeResponsesTransport(
        api_key=api_key,
        base_url=base_url,
        provider="openai",
        model=model,
        instructions=instructions,
        prompt_cache_key="sdk-discovery-" + uuid.uuid4().hex,
        compact_threshold=160_000,
        supports_reasoning=True,
    )
    turns = []
    executions = []
    final = ""
    started = time.perf_counter()
    try:
        for _ in range(24):
            turn_start = time.perf_counter()
            stream = await transport.create_stream(
                messages=messages,
                tools=[{"type": "function", "function": shell.schema()}],
                max_output_tokens=16_000,
            )
            text, emitted, usage = await _consume_stream(stream)
            turns.append({"seconds": time.perf_counter() - turn_start, "usage": asdict(usage)})
            if not emitted:
                final = text
                messages.append({"role": "assistant", "content": text})
                break
            messages.append(_assistant_tool_message(text, emitted))
            for call in emitted:
                execution_start = time.perf_counter()
                if call["name"] == "execute_shell":
                    arguments = json.loads(call["arguments"])
                    result = await shell.execute(arguments)
                else:
                    arguments = {}
                    result = {"error": "unknown model-facing tool"}
                executions.append(
                    {
                        "arguments": arguments,
                        "result": result,
                        "seconds": time.perf_counter() - execution_start,
                        "complete_output": {
                            stream: (
                                session_root() / str(conversation_id) / "work" / result[key]
                            ).read_text()
                            for stream, key in (
                                ("stdout", "stdout_complete_path"),
                                ("stderr", "stderr_complete_path"),
                            )
                            if key in result
                        },
                    }
                )
                _append_tool_result(messages, call["id"], result)
    finally:
        await transport.close()
    try:
        actual = json.loads(final)
    except ValueError:
        actual = None
    observed_names: set[str] = set()
    for capability_call in calls:
        if (
            capability_call["name"] == "query_ontology_workspace"
            and capability_call["arguments"].get("action") == "list_entity_types"
        ):
            offset = max(0, int(capability_call["arguments"].get("offset", 0)))
            limit = max(1, min(100, int(capability_call["arguments"].get("limit", 10))))
            observed_names.update(_NAMES[offset : offset + limit])
    passed = actual == expected and (
        not calls if case == "simple_question" else observed_names == set(_NAMES)
    )
    if mapping_state is not None:
        passed = bool(final) and (
            sorted(mapping_state["loaded"]) == [1, 2, 3, 4]
            and mapping_state["verified"]
            and not mapping_state["unexpected"]
        )
    result = {
        "mapping_state": mapping_state,
        "case": case,
        "passed": passed,
        "expected": expected,
        "actual": actual,
        "elapsed_seconds": time.perf_counter() - started,
        "model_turns": len(turns),
        "shell_calls": len(executions),
        "capability_calls": calls,
        "turns": turns,
        "executions": executions,
        "transcript": messages,
        "source_sha256": _snapshot_hash(root),
    }
    return result


async def _main(args: argparse.Namespace) -> None:
    if args.replicates < 1:
        raise ValueError("replicates must be positive")
    schemas = json.loads(args.catalog.read_text())
    args.output.mkdir(parents=True, exist_ok=False)
    report: dict[str, Any] = {
        "model": args.model,
        "seed": args.seed,
        "replicates": args.replicates,
        "catalog_sha256": hashlib.sha256(args.catalog.read_bytes()).hexdigest(),
        "capability_count": len(schemas),
        "results": [],
        "scope": (
            "Synthetic workflows through the real SDK, broker and OS sandbox; "
            "not production latency."
        ),
    }
    rng = random.Random(args.seed)
    for replicate in range(args.replicates):
        for case in args.cases:
            order = list(args.arms)
            rng.shuffle(order)
            for arm in order:
                result = await _arm(getattr(args, arm), schemas, args.model, case)
                result.update({"arm": arm, "replicate": replicate, "pair_order": order})
                report["results"].append(result)
                (args.output / "report.json").write_text(json.dumps(report, indent=2))
                print(
                    json.dumps(
                        {
                            k: result[k]
                            for k in (
                                "arm",
                                "case",
                                "passed",
                                "elapsed_seconds",
                                "model_turns",
                                "shell_calls",
                            )
                        }
                    ),
                    flush=True,
                )
    report["all_passed"] = all(r["passed"] for r in report["results"])
    (args.output / "report.json").write_text(json.dumps(report, indent=2))
    if not report["all_passed"]:
        raise SystemExit("Quality gate failed; do not interpret efficiency as a win.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--replicates", type=int, default=3)
    parser.add_argument(
        "--cases",
        nargs="+",
        choices=["simple_question", "unfamiliar_read", "known_contract", "mapped_tables"],
        default=["simple_question", "unfamiliar_read", "known_contract"],
    )
    parser.add_argument(
        "--arms", nargs="+", choices=["baseline", "candidate"], default=["baseline", "candidate"]
    )
    parser.add_argument("--seed", type=int, default=20261020)
    asyncio.run(_main(parser.parse_args()))
