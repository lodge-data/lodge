"""Print literal FastAPI error messages that the web client can surface."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path


def is_http_exception(call: ast.Call) -> bool:
    function = call.func
    return (isinstance(function, ast.Name) and function.id == "HTTPException") or (
        isinstance(function, ast.Attribute) and function.attr == "HTTPException"
    )


def main() -> None:
    backend_root = Path(sys.argv[1]).resolve()
    messages: set[str] = set()
    for file_path in backend_root.rglob("*.py"):
        if "tests" in file_path.parts:
            continue
        source = file_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(file_path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not is_http_exception(node):
                continue
            for keyword in node.keywords:
                if (
                    keyword.arg == "detail"
                    and isinstance(keyword.value, ast.Constant)
                    and isinstance(keyword.value.value, str)
                ):
                    messages.add(keyword.value.value)
    json.dump(sorted(messages), sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
