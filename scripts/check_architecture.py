#!/usr/bin/env python3
"""Check backend import boundaries.

The checks here are ratchets: existing dependency-direction violations are
listed in ``scripts/architecture_import_baseline.txt``. New violations fail CI,
and stale baseline entries also fail CI so cleanup work shrinks the baseline.
"""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
BASELINE_PATH = REPO_ROOT / "scripts" / "architecture_import_baseline.txt"

TRANSPORT_IMPORT_PATHS = (
    "backend/api/",
    "backend/enterprise/api/",
    "backend/app_lifespan.py",
    "backend/app_routers/",
    "backend/main.py",
    "backend/scripts/",
    "backend/tests/",
)

APPLICATION_IMPORT_PREFIXES = (
    "backend.api",
    "backend.core",
    "backend.modules",
    "backend.scripts",
    "backend.workers",
)

MIGRATION_IMPORT_PREFIXES = (
    "backend.api",
    "backend.core",
    "backend.models",
    "backend.modules",
    "backend.scripts",
    "backend.workers",
)

NAMESPACE_MODULES = {
    "backend",
    "backend.api",
    "backend.core",
    "backend.models",
    "backend.modules",
    "backend.scripts",
    "backend.workers",
}


@dataclass(frozen=True)
class BaselineEntry:
    rule: str
    path: str
    module: str


@dataclass(frozen=True)
class ImportViolation:
    path: str
    line: int
    module: str
    rule: str


@dataclass(frozen=True)
class ArchitectureRule:
    name: str
    applies_to: Callable[[str], bool]
    forbidden: Callable[[str], bool]


def _is_backend_api_module(module: str) -> bool:
    return module == "backend.api" or module.startswith("backend.api.")


def _is_application_module(module: str) -> bool:
    return any(
        module == prefix or module.startswith(f"{prefix}.")
        for prefix in APPLICATION_IMPORT_PREFIXES
    )


def _is_migration_layer_module(module: str) -> bool:
    return any(
        module == prefix or module.startswith(f"{prefix}.") for prefix in MIGRATION_IMPORT_PREFIXES
    )


def _is_transport_path(relative_path: str) -> bool:
    return any(
        relative_path == allowed.rstrip("/") or relative_path.startswith(allowed)
        for allowed in TRANSPORT_IMPORT_PATHS
    )


ARCHITECTURE_RULES = (
    ArchitectureRule(
        name="models-must-not-import-api",
        applies_to=lambda path: path.startswith("backend/models/"),
        forbidden=_is_backend_api_module,
    ),
    ArchitectureRule(
        name="models-must-not-import-application-services",
        applies_to=lambda path: path.startswith("backend/models/"),
        forbidden=lambda module: (
            _is_application_module(module) and not _is_backend_api_module(module)
        ),
    ),
    ArchitectureRule(
        name="migrations-must-not-import-application-code",
        applies_to=lambda path: path.startswith("backend/migrations/versions/"),
        forbidden=_is_migration_layer_module,
    ),
    ArchitectureRule(
        name="new-non-api-imports-api",
        applies_to=lambda path: not _is_transport_path(path),
        forbidden=_is_backend_api_module,
    ),
)


def _relative_path(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _parse_baseline_line(raw: str, line_number: int) -> BaselineEntry | None:
    line = raw.strip()
    if not line or line.startswith("#"):
        return None

    parts = line.split()
    if len(parts) != 3:
        raise ValueError(
            f"{BASELINE_PATH}:{line_number}: "
            f"expected '<rule> <path> <module>', got {raw.rstrip()!r}"
        )

    rule, path, module = parts
    known_rules = {architecture_rule.name for architecture_rule in ARCHITECTURE_RULES}
    if rule not in known_rules:
        raise ValueError(f"{BASELINE_PATH}:{line_number}: unknown architecture rule {rule!r}")
    if not path.startswith("backend/") or not path.endswith(".py"):
        raise ValueError(
            f"{BASELINE_PATH}:{line_number}: baseline path must be a backend Python file"
        )
    if not module.startswith("backend."):
        raise ValueError(
            f"{BASELINE_PATH}:{line_number}: baseline module must start with 'backend.'"
        )
    return BaselineEntry(rule=rule, path=path, module=module)


def load_baseline(path: Path = BASELINE_PATH) -> frozenset[BaselineEntry]:
    if not path.exists():
        return frozenset()

    entries: set[BaselineEntry] = set()
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        entry = _parse_baseline_line(raw, line_number)
        if entry is None:
            continue
        if entry in entries:
            raise ValueError(
                f"{path}:{line_number}: duplicate baseline entry "
                f"{entry.rule} {entry.path} {entry.module}"
            )
        entries.add(entry)
    return frozenset(entries)


ARCHITECTURE_BASELINE = load_baseline()


def _imported_modules(node: ast.AST) -> list[tuple[str, int]]:
    if isinstance(node, ast.Import):
        return [(alias.name, node.lineno) for alias in node.names]

    if not isinstance(node, ast.ImportFrom) or node.level != 0 or node.module is None:
        return []

    module = node.module
    if module in NAMESPACE_MODULES:
        return [
            (module if alias.name == "*" else f"{module}.{alias.name}", node.lineno)
            for alias in node.names
        ]
    return [(module, node.lineno)]


def _violations_for_import(
    *,
    relative_path: str,
    imported_module: str,
    line: int,
    observed_baseline: set[BaselineEntry],
) -> list[ImportViolation]:
    violations: list[ImportViolation] = []
    for rule in ARCHITECTURE_RULES:
        if not rule.applies_to(relative_path) or not rule.forbidden(imported_module):
            continue

        baseline_entry = BaselineEntry(
            rule=rule.name,
            path=relative_path,
            module=imported_module,
        )
        if baseline_entry in ARCHITECTURE_BASELINE:
            observed_baseline.add(baseline_entry)
            continue

        violations.append(
            ImportViolation(
                path=relative_path,
                line=line,
                module=imported_module,
                rule=rule.name,
            )
        )
    return violations


def _violations_for_file(
    path: Path,
    observed_baseline: set[BaselineEntry],
) -> list[ImportViolation]:
    relative_path = _relative_path(path)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative_path)
    except SyntaxError as exc:
        return [
            ImportViolation(
                path=relative_path,
                line=exc.lineno or 1,
                module="<syntax-error>",
                rule=f"syntax-error: {exc.msg}",
            )
        ]

    violations: list[ImportViolation] = []
    for node in ast.walk(tree):
        for imported_module, line in _imported_modules(node):
            violations.extend(
                _violations_for_import(
                    relative_path=relative_path,
                    imported_module=imported_module,
                    line=line,
                    observed_baseline=observed_baseline,
                )
            )

    return violations


def collect_violations() -> list[ImportViolation]:
    violations: list[ImportViolation] = []
    observed_baseline: set[BaselineEntry] = set()
    for path in sorted(BACKEND_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        violations.extend(_violations_for_file(path, observed_baseline))

    # The Community build deletes backend/enterprise/ but keeps this shared baseline.
    enterprise_removed = not (BACKEND_ROOT / "enterprise").is_dir()
    stale_entries = sorted(
        (
            entry
            for entry in ARCHITECTURE_BASELINE - observed_baseline
            if not (enterprise_removed and entry.path.startswith("backend/enterprise/"))
        ),
        key=lambda entry: entry.path,
    )
    for stale_entry in stale_entries:
        violations.append(
            ImportViolation(
                path=stale_entry.path,
                line=0,
                module=stale_entry.module,
                rule=f"stale-baseline-entry:{stale_entry.rule}",
            )
        )

    return violations


def main() -> int:
    try:
        violations = collect_violations()
    except ValueError as exc:
        print(f"backend architecture baseline error: {exc}", file=sys.stderr)
        return 2

    if not violations:
        print("ok: backend architecture import boundaries")
        return 0

    print("backend architecture import boundary violations:")
    for violation in violations:
        location = f"{violation.path}:{violation.line}" if violation.line else violation.path
        print(f"- {location}: {violation.rule}: imports {violation.module}")

    print(
        "\nMove shared behavior to a lower-level package, or remove stale entries "
        f"from {BASELINE_PATH.relative_to(REPO_ROOT)} after cleanup."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
