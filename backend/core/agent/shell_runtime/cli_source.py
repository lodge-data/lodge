"""CLI staged alongside the generated Lodge Python SDK."""

from backend.core.agent.shell_runtime.limits import STDOUT_PREVIEW_CHARS

# Results up to this size print inline; larger ones print a summary and the
# saved file. It stays below the shell's stdout preview so an inline result
# always reaches the model whole, with room for other output in the command.
CLI_INLINE_CHARS = STDOUT_PREVIEW_CHARS - 4_000

_CLI_TEMPLATE = r"""#!/usr/bin/env python3
import argparse
import json
import os
import re
import shlex
import sys
import uuid

from lodge_agent import LodgeError, call_saved, sdk_capabilities, sdk_help, search

_DISCOVERY_CHARS = 2400
_INLINE_CHARS = __INLINE_CHARS__
_DOCS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "work", ".lodge"))


def _schema_filename(name):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name) + ".json"


def _print(value):
    print(json.dumps(value, indent=2, sort_keys=True, default=str))


def _summary(value):
    if isinstance(value, dict):
        return {"keys": sorted(value), "counts": {
            key: len(item) for key, item in value.items() if isinstance(item, (list, dict))
        }}
    if isinstance(value, list):
        return {"type": "list", "count": len(value)}
    return {"type": type(value).__name__}


def _write(path, encoded):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(encoded)


def _emit_result(value, *, force_full=False, output=None, inline_chars=_INLINE_CHARS,
                 saved=None):
    encoded = json.dumps(value, indent=2, sort_keys=True, default=str)
    if output:
        path = output
        _write(path, encoded)
    elif force_full or len(encoded) <= inline_chars:
        print(encoded)
        return
    elif saved is not None:
        # The SDK already saved this exact result; point at that file.
        path = saved
    else:
        os.makedirs(".lodge/results", exist_ok=True)
        path = ".lodge/results/%s.json" % uuid.uuid4().hex
        _write(path, encoded)
    envelope = _summary(value)
    envelope.update({"saved_to": path, "bytes": len(encoded)})
    _print(envelope)


def _schema(name):
    # Validate against the generated functions before reading a schema path.
    if name not in {row["name"] for row in sdk_capabilities()}:
        raise LodgeError("unknown Lodge capability: %r" % name)
    path = os.path.join(_DOCS, "capabilities", _schema_filename(name))
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _tools(args):
    query = args.query.strip()
    if query:
        found = search(query, offset=0 if args.full else args.offset,
                       limit=None if args.full else args.limit)
        relevant = found["relevant"]
        rows = found["matches"]
        total = found["total"]
    else:
        relevant = True
        everything = sdk_capabilities()
        total = len(everything)
        rows = everything if args.full else everything[args.offset:args.offset + args.limit]
    if args.full:
        signatures = {row["name"]: row for row in sdk_capabilities()}
        _emit_result([signatures[row["name"]] for row in rows], force_full=True)
        return
    if not relevant:
        print("No capability matched %s; nearest suggestions by spelling and name:"
              % json.dumps(query))
    elif query:
        print("Capabilities ranked for %s (exact contracts: lodge help <name>)"
              % json.dumps(query))
    else:
        print("Capability index (description previews; exact contracts: lodge help <name>)")
    used = 0
    shown = 0
    for row in rows:
        description = " ".join(str(row.get("description") or "").split())
        line = "%s\t%s" % (row["name"], description[:90])
        if shown and used + len(line) > _DISCOVERY_CHARS - 400:
            break
        print(line)
        used += len(line) + 1
        shown += 1
    print("Showing %s of %s %s; SDK %s" % (
        shown, total, "matches" if relevant else "suggestions", _version()))
    if args.offset + shown < total:
        print("More: lodge tools %s --offset %s --limit %s" % (
            shlex.quote(args.query), args.offset + shown, args.limit))
    print("Complete catalog: .lodge/capabilities.json; all signatures: lodge tools --full")


def _version():
    with open(os.path.join(_DOCS, "sdk-version"), encoding="utf-8") as handle:
        return handle.read().strip()


def _help(args):
    schema = _schema(args.name)
    if args.full:
        _print(schema)
        return
    if args.fields:
        args.fields = [name for group in args.fields for name in group.split(",") if name]
        properties = schema.get("parameters", {}).get("properties", {})
        missing = [name for name in args.fields if name not in properties]
        if missing:
            raise ValueError("unknown fields: " + ", ".join(missing)
                             + "; available fields: " + ", ".join(properties))
        _emit_result({
            "name": args.name,
            "required": schema.get("parameters", {}).get("required", []),
            "selected_fields": {name: properties[name] for name in args.fields},
            "complete_schema": ".lodge/capabilities/" + _schema_filename(args.name),
        }, inline_chars=_DISCOVERY_CHARS)
        return
    full_help = sdk_help(args.name)
    footer = "\nFull JSON schema: .lodge/capabilities/%s" % _schema_filename(args.name)
    if args.python or len(full_help + footer) < _DISCOVERY_CHARS:
        print(full_help + footer)
        return
    directory = os.path.join(".lodge", "help")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, _schema_filename(args.name) + ".txt")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(full_help + footer + "\n")
    row = next(row for row in sdk_capabilities() if row["name"] == args.name)
    parameters = schema.get("parameters", {})
    overview = "\n".join([
        "Help overview (full generated help saved to %s)" % path,
        "from lodge_agent import " + row["function"],
        "Description preview: " + " ".join(str(schema.get("description") or "").split())[:300],
        "Required: " + ", ".join(parameters.get("required", [])),
        "Fields: " + ", ".join(parameters.get("properties", {})),
    ])
    print(overview[:_DISCOVERY_CHARS - 400])
    print("Exact fields: lodge help %s --fields <field> ..." % args.name)
    print("Full Python help: lodge help %s --python" % args.name)
    print(footer)


def _nonnegative(value):
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return parsed


def _positive(value):
    parsed = _nonnegative(value)
    if not parsed:
        raise argparse.ArgumentTypeError("must be positive")
    return parsed


def main():
    parser = argparse.ArgumentParser(
        prog="lodge",
        description="Inspect and invoke project-scoped Lodge capabilities.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    tools_parser = sub.add_parser("tools", help="List available capabilities compactly")
    tools_parser.add_argument("query", nargs="?", default="")
    tools_parser.add_argument("--offset", type=_nonnegative, default=0)
    tools_parser.add_argument("--limit", type=_positive, default=12)
    tools_parser.add_argument(
        "--full", action="store_true", help="Print every matching signature and description")
    help_parser = sub.add_parser("help", help="Show a capability's complete schema")
    help_parser.add_argument("name")
    detail = help_parser.add_mutually_exclusive_group()
    detail.add_argument("--full", action="store_true")
    detail.add_argument(
        "--python", action="store_true", help="Print complete generated Python help")
    detail.add_argument("--fields", nargs="+", help="Show exact schemas for selected fields")
    call_parser = sub.add_parser("call", help="Invoke a capability")
    call_parser.add_argument("name")
    call_parser.add_argument("--full", action="store_true", help="Print large results inline")
    call_parser.add_argument("--output", help="Save the complete result to this path")
    source = call_parser.add_mutually_exclusive_group()
    source.add_argument("--json", default="{}", help="JSON object arguments")
    source.add_argument("--file", help="Path to a JSON arguments file")
    args = parser.parse_args()
    try:
        if args.command == "tools":
            _tools(args)
        elif args.command == "help":
            _help(args)
        else:
            if args.file:
                with open(args.file, encoding="utf-8") as handle:
                    arguments = json.load(handle)
            else:
                arguments = json.loads(args.json)
            if not isinstance(arguments, dict):
                raise ValueError("capability arguments must be a JSON object")
            result, saved = call_saved(args.name, arguments)
            _emit_result(result, force_full=args.full, output=args.output, saved=saved)
    except (LodgeError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


def cli_source() -> str:
    """Return the staged ``lodge`` CLI with its inline threshold filled in."""

    return _CLI_TEMPLATE.replace("__INLINE_CHARS__", str(CLI_INLINE_CHARS))


__all__ = ["CLI_INLINE_CHARS", "cli_source"]
