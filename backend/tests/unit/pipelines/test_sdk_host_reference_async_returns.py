"""The App SDK reference must say which host methods return a promise.

The build agent writes app code from HOST_METHODS. When an entry names only the
resolved value of an asynchronous method, the agent calls it synchronously:
``sources()`` was documented as ``string[]``, so a built app ran
``sources().includes(...)`` on a Promise and every page failed to load.
"""

import re
from pathlib import Path

from backend.core.agent.app_workspace.sdk_host_reference import HOST_METHODS

REPO_ROOT = Path(__file__).resolve().parents[4]
TYPESCRIPT_APP_SDK = REPO_ROOT / "sdks" / "typescript" / "src" / "app.ts"


def _declared_return(source: str, name: str) -> str | None:
    match = re.search(rf"\n\s*{re.escape(name)}\s*\([^;]*?\)\s*:\s*([^;\n]+);", source)
    return match.group(1).strip() if match else None


def test_async_sdk_methods_are_documented_as_promises() -> None:
    source = TYPESCRIPT_APP_SDK.read_text(encoding="utf-8")
    checked = []
    for method in HOST_METHODS:
        documented = method.get("returns")
        declared = _declared_return(source, method["name"])
        if documented is None or declared is None or not declared.startswith("Promise<"):
            continue
        checked.append(method["name"])
        assert str(documented).startswith("Promise<"), (
            f"{method['name']} returns {declared} in the TypeScript SDK; its reference "
            f"entry must say Promise<...> so built apps await it"
        )
    assert {"sources", "getEntityAvatar"} <= set(checked)
