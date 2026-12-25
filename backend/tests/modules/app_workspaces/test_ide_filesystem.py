from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.modules.app_workspaces.ide_editor_support import (
    TSCONFIG_PATH,
    TYPES_PATH,
    editor_scaffold,
)
from backend.modules.app_workspaces.ide_filesystem import (
    SAVE_ACK_SCHEMA,
    AppIdeFilesystemError,
    canonical_package_json,
    materialize_workspace,
    request_editor_flush,
    runtime_is_ready,
    scan_workspace,
)
from backend.modules.app_workspaces.ide_filesystem import _record_collision_key as record_key

pytestmark = pytest.mark.unit


def test_canonical_package_json_preserves_metadata_and_replaces_dependencies() -> None:
    source = json.dumps(
        {
            "name": "custom-app",
            "scripts": {"test": "vitest"},
            "dependencies": {"old": "1.0.0"},
        }
    )

    package = json.loads(canonical_package_json(source, {"react": "19.2.4"}))

    assert package["name"] == "custom-app"
    assert package["scripts"] == {"test": "vitest"}
    assert package["private"] is True
    assert package["type"] == "module"
    assert package["dependencies"] == {"react": "19.2.4"}


def test_materialize_and_scan_preserve_complete_text_tree(tmp_path: Path) -> None:
    workspace = SimpleNamespace(
        source_files={
            "src/main.tsx": "export default 1;\n",
            "src/nested/data.json": '{"ok":true}\n',
        },
        source_directories=["empty", "src", "src/nested"],
        dependencies={},
    )
    workspace_path = materialize_workspace(
        workspace,
        shared_root=str(tmp_path),
        session_id=uuid.uuid4(),
    )

    files, directories = scan_workspace(workspace_path)

    assert {key: value for key, value in files.items() if key != "package.json"} == (
        workspace.source_files
    )
    assert json.loads(files["package.json"])["dependencies"] == {}
    assert directories == ["empty", "src", "src/nested"]


def test_scan_rejects_links_and_non_utf8_files(tmp_path: Path) -> None:
    workspace_path = tmp_path / "workspace"
    (workspace_path / "src").mkdir(parents=True)
    (workspace_path / "src/main.tsx").write_text("export default 1", encoding="utf-8")
    (workspace_path / "linked").symlink_to(workspace_path / "src", target_is_directory=True)
    with pytest.raises(AppIdeFilesystemError, match="regular file or directory"):
        scan_workspace(workspace_path)

    (workspace_path / "linked").unlink()
    (workspace_path / "src/binary.bin").write_bytes(b"\xff\xfe")
    with pytest.raises(AppIdeFilesystemError, match="UTF-8"):
        scan_workspace(workspace_path)


def test_scan_rejects_hardlinks(tmp_path: Path) -> None:
    workspace_path = tmp_path / "workspace"
    (workspace_path / "src").mkdir(parents=True)
    entry = workspace_path / "src/main.tsx"
    entry.write_text("export default 1", encoding="utf-8")
    (workspace_path / "src/alias.tsx").hardlink_to(entry)
    with pytest.raises(AppIdeFilesystemError, match="hardlink"):
        scan_workspace(workspace_path)


def test_portable_path_keys_reject_case_and_unicode_collisions() -> None:
    seen: dict[str, str] = {}
    record_key("src/Foo.ts", seen)
    with pytest.raises(AppIdeFilesystemError, match="collide"):
        record_key("src/foo.ts", seen)

    seen.clear()
    record_key("src/é.ts", seen)
    with pytest.raises(AppIdeFilesystemError, match="Unicode"):
        record_key("src/é.ts", seen)


@pytest.mark.parametrize(
    ("ack_payload", "error_match"),
    [
        ({"schema": SAVE_ACK_SCHEMA, "nonce": "wrong", "ok": True}, "Timed out"),
        (
            {"schema": SAVE_ACK_SCHEMA, "nonce": "known", "ok": False, "error": "dirty"},
            "dirty",
        ),
    ],
)
def test_editor_flush_rejects_mismatch_timeout_and_failed_ack(
    tmp_path: Path,
    ack_payload: dict[str, object],
    error_match: str,
) -> None:
    workspace_path = tmp_path / "session" / "workspace"
    workspace_path.mkdir(parents=True)
    runtime_path = workspace_path.parent / "runtime"

    def acknowledge() -> None:
        request_path = runtime_path / "save-request.json"
        while not request_path.exists():
            time.sleep(0.001)
        (runtime_path / "save-ack.json").write_text(json.dumps(ack_payload), encoding="utf-8")

    worker = threading.Thread(target=acknowledge)
    worker.start()
    with pytest.raises(AppIdeFilesystemError, match=error_match):
        request_editor_flush(
            workspace_path,
            timeout_seconds=0.03,
            poll_interval_seconds=0.002,
            nonce="known",
        )
    worker.join(timeout=1)


def test_editor_flush_accepts_only_matching_success_ack(tmp_path: Path) -> None:
    workspace_path = tmp_path / "session" / "workspace"
    workspace_path.mkdir(parents=True)
    runtime_path = workspace_path.parent / "runtime"

    def acknowledge() -> None:
        request_path = runtime_path / "save-request.json"
        while not request_path.exists():
            time.sleep(0.001)
        request = json.loads(request_path.read_text(encoding="utf-8"))
        (runtime_path / "save-ack.json").write_text(
            json.dumps(
                {
                    "schema": SAVE_ACK_SCHEMA,
                    "nonce": request["nonce"],
                    "ok": True,
                }
            ),
            encoding="utf-8",
        )

    worker = threading.Thread(target=acknowledge)
    worker.start()
    assert (
        request_editor_flush(
            workspace_path,
            timeout_seconds=0.2,
            poll_interval_seconds=0.002,
            nonce="known",
        )
        == "known"
    )
    worker.join(timeout=1)


def test_runtime_readiness_rejects_wrong_generation_and_symlink(tmp_path: Path) -> None:
    session_id = uuid.uuid4()
    workspace_path = tmp_path / str(session_id) / "workspace"
    runtime_path = workspace_path.parent / "runtime"
    workspace_path.mkdir(parents=True)
    runtime_path.mkdir()
    marker = runtime_path / "ready.json"
    marker.write_text(
        json.dumps(
            {
                "schema": "lodge.app-ide-ready.v1",
                "session_id": str(uuid.uuid4()),
                "ready": True,
            }
        ),
        encoding="utf-8",
    )
    assert runtime_is_ready(workspace_path, session_id=session_id) is False

    marker.unlink()
    target = tmp_path / "outside.json"
    target.write_text(
        json.dumps(
            {
                "schema": "lodge.app-ide-ready.v1",
                "session_id": str(session_id),
                "ready": True,
            }
        ),
        encoding="utf-8",
    )
    marker.symlink_to(target)
    assert runtime_is_ready(workspace_path, session_id=session_id) is False


def test_materialize_adds_editor_scaffolding_that_never_reaches_saved_source(
    tmp_path: Path,
) -> None:
    workspace = SimpleNamespace(
        source_files={"src/main.tsx": "export default 1;\n"},
        source_directories=["src"],
        dependencies={"react": "19.2.4"},
    )

    workspace_path = materialize_workspace(
        workspace,
        shared_root=str(tmp_path),
        session_id=uuid.uuid4(),
    )

    tsconfig = (workspace_path / TSCONFIG_PATH).read_text()
    declarations = (workspace_path / TYPES_PATH).read_text()
    assert '"jsx": "react-jsx"' in tsconfig
    assert '/opt/openvscode-server/lodge-types/node_modules/@types/react/index.d.ts' in tsconfig
    assert 'declare module "react";' not in declarations
    assert 'declare module "react/*";' not in declarations
    assert 'declare module "@lodge/sdk";' in declarations

    files, directories = scan_workspace(workspace_path)

    assert sorted(files) == ["package.json", "src/main.tsx"]
    assert directories == ["src"]


def test_scaffolding_never_replaces_a_file_the_app_already_ships(tmp_path: Path) -> None:
    workspace = SimpleNamespace(
        source_files={
            "src/main.tsx": "export default 1;\n",
            TSCONFIG_PATH: '{"compilerOptions": {"jsx": "react"}}\n',
        },
        source_directories=[],
        dependencies={"react": "19.2.4"},
    )

    workspace_path = materialize_workspace(
        workspace,
        shared_root=str(tmp_path),
        session_id=uuid.uuid4(),
    )

    assert (workspace_path / TSCONFIG_PATH).read_text() == workspace.source_files[TSCONFIG_PATH]
    assert 'declare module "react";' in (workspace_path / TYPES_PATH).read_text()

    files, _directories = scan_workspace(workspace_path)

    assert files[TSCONFIG_PATH] == workspace.source_files[TSCONFIG_PATH]


def test_a_file_the_author_writes_at_a_scaffold_path_is_saved(tmp_path: Path) -> None:
    workspace = SimpleNamespace(
        source_files={"src/main.tsx": "export default 1;\n"},
        source_directories=[],
        dependencies={},
    )
    workspace_path = materialize_workspace(
        workspace,
        shared_root=str(tmp_path),
        session_id=uuid.uuid4(),
    )
    (workspace_path / TSCONFIG_PATH).write_text('{"compilerOptions": {"strict": true}}\n')
    (workspace_path / TYPES_PATH).write_text("declare module 'mine';\n")

    files, _directories = scan_workspace(workspace_path)

    assert files[TSCONFIG_PATH] == '{"compilerOptions": {"strict": true}}\n'
    assert files[TYPES_PATH] == "declare module 'mine';\n"


def test_editor_react_types_accept_valid_hooks_and_reject_invalid_state(tmp_path: Path) -> None:
    node = shutil.which("node")
    modules = Path(__file__).resolve().parents[4] / "frontend/node_modules"
    compiler = modules / "typescript/bin/tsc"
    react_types = modules / "@types/react/index.d.ts"
    if not node or not compiler.exists() or not react_types.exists():
        pytest.skip("frontend TypeScript and React type dependencies are not installed")
    scaffold = editor_scaffold({"react": "19.2.5"})
    for path, content in scaffold.items():
        (tmp_path / path).write_text(
            content.replace("/opt/openvscode-server/lodge-types/node_modules", str(modules))
        )
    app = tmp_path / "app.tsx"
    app.write_text(
        "import React, { useState } from 'react';\n"
        "const [items] = useState<{id: string}[]>([]);\n"
        "const item = new Map(items.map(x => [x.id, x])).get('x');\n"
        "export default () => <div>{item?.id}</div>;\n"
    )
    valid = subprocess.run(
        [node, str(compiler), "-p", str(tmp_path)], capture_output=True, text=True, check=False
    )
    assert valid.returncode == 0, valid.stdout + valid.stderr
    app.write_text("import { useState } from 'react';\nuseState<number>('wrong');\n")
    invalid = subprocess.run(
        [node, str(compiler), "-p", str(tmp_path)], capture_output=True, text=True, check=False
    )
    assert invalid.returncode != 0
    assert "TS2345" in invalid.stdout


def test_older_react_versions_keep_permissive_offline_declarations() -> None:
    scaffold = editor_scaffold({"react": "18.3.1"})
    assert "/opt/openvscode-server/lodge-types" not in scaffold[TSCONFIG_PATH]
    assert 'declare module "react";' in scaffold[TYPES_PATH]
