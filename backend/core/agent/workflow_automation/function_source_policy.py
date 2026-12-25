"""Policy checks for agent-generated function code.

AST-level source validation (rejecting network/filesystem/process/database/
cloud I/O in a function's ``source_code``) lives in
``function_source_ast_policy`` and is re-exported here so this module stays
the single import surface for function source policy.
"""

from __future__ import annotations

import ast

from packaging.utils import canonicalize_name

from backend.core.agent.workflow_automation.function_source_ast_policy import (
    BOUNDARY_IMPORT_ROOTS,
    _literal_string,
    _raise_boundary_error,
    validate_transform_only_function_source,
)
from backend.core.sandbox.package_requirements import parse_requirements

__all__ = [
    "BOUNDARY_IMPORT_ROOTS",
    "BOUNDARY_PACKAGE_NAMES",
    "_literal_string",
    "DEFAULT_APPROVED_PACKAGE_IMPORT_ROOTS",
    "SAFE_STDLIB_IMPORT_ROOTS",
    "PACKAGE_IMPORT_ROOTS",
    "REQUESTABLE_PACKAGE_IMPORT_ROOTS",
    "FunctionImportNotApprovedError",
    "validate_transform_only_function_source",
    "validate_function_package_requirements",
    "requestable_packages_for_import_roots",
    "validate_function_import_roots",
    "is_default_approved_package",
    "import_roots_for_package",
    "allowed_function_import_roots",
    "blocked_function_import_roots",
    "function_package_catalog",
    "split_requirement",
    "package_requirement_identity",
    "package_requirement_label",
]

BOUNDARY_PACKAGE_NAMES = BOUNDARY_IMPORT_ROOTS | frozenset(
    {
        "snowflake-connector-python",
    }
)
DEFAULT_APPROVED_PACKAGE_IMPORT_ROOTS: dict[str, tuple[str, ...]] = {
    "numpy": ("numpy",),
    "openpyxl": ("openpyxl",),
    "pandas": ("pandas",),
    "pydantic": ("pydantic",),
    "pyproj": ("pyproj",),
    "python-dateutil": ("dateutil",),
    "python-docx": ("docx", "lxml"),
    "python-pptx": ("pptx",),
    # Geometry, projection and numerical methods for engineering and site
    # analysis: setbacks and areas in metres, interpolation, optimisation.
    "scipy": ("scipy",),
    "shapely": ("shapely",),
}
SAFE_STDLIB_IMPORT_ROOTS = frozenset(
    {
        "base64",
        "bz2",
        "calendar",
        "collections",
        "csv",
        "datetime",
        "decimal",
        "difflib",
        "enum",
        "functools",
        "gzip",
        "hashlib",
        "heapq",
        "html",
        "io",
        "itertools",
        "json",
        "lzma",
        "math",
        "operator",
        "random",
        "re",
        "statistics",
        "string",
        "textwrap",
        "time",
        "traceback",
        "typing",
        "uuid",
        "zlib",
    }
)
PACKAGE_IMPORT_ROOTS: dict[str, tuple[str, ...]] = {
    **DEFAULT_APPROVED_PACKAGE_IMPORT_ROOTS,
    "beautifulsoup4": ("bs4",),
    "pillow": ("PIL",),
    "pypdf": ("pypdf",),
    "pyyaml": ("yaml",),
    "python-docx": ("docx", "lxml"),
}
REQUESTABLE_PACKAGE_IMPORT_ROOTS: dict[str, tuple[str, ...]] = {
    package: roots
    for package, roots in PACKAGE_IMPORT_ROOTS.items()
    if package not in DEFAULT_APPROVED_PACKAGE_IMPORT_ROOTS
}


def validate_function_package_requirements(
    requirements: list[str],
    *,
    index: int,
) -> None:
    for requirement in parse_requirements(requirements):
        package = canonicalize_name(requirement.name)
        if package in BOUNDARY_PACKAGE_NAMES:
            _raise_boundary_error(index, f"package requirement {package}")
        name, version = split_requirement(str(requirement))
        if len(name) > 128 or (version and len(version) > 128):
            raise ValueError(
                f"functions[{index}].package_requirements contains an oversized requirement"
            )


class FunctionImportNotApprovedError(ValueError):
    """Raised when function source imports a module that is not approved.

    Carries the blocked import roots and, for any that map to a requestable
    first-party package, the package names the operator can approve. This lets
    the agent surface an "approve this package?" action instead of a dead-end
    error and re-author with the package declared once it is approved.
    """

    def __init__(
        self,
        message: str,
        *,
        blocked_imports: list[str],
        requestable_packages: list[str],
    ) -> None:
        super().__init__(message)
        self.blocked_imports = blocked_imports
        self.requestable_packages = requestable_packages


def _normalize_import_root(root: str) -> str:
    return root.replace("-", "_")


# Reverse index: import root -> requestable package that provides it. Derived
# once from REQUESTABLE_PACKAGE_IMPORT_ROOTS (itself derived from the curated
# PACKAGE_IMPORT_ROOTS allowlist), so the package<->import mapping has a single
# source of truth rather than a second hand-maintained structure.
_REQUESTABLE_PACKAGE_BY_IMPORT_ROOT: dict[str, str] = {
    _normalize_import_root(root): package
    for package, roots in REQUESTABLE_PACKAGE_IMPORT_ROOTS.items()
    for root in roots
}


def requestable_packages_for_import_roots(import_roots: list[str]) -> list[str]:
    """Requestable first-party package names that provide the given imports.

    e.g. a function importing ``bs4`` without declaring it maps back to the
    requestable ``beautifulsoup4`` package the operator can approve.
    """
    matches = {
        _REQUESTABLE_PACKAGE_BY_IMPORT_ROOT[_normalize_import_root(root)]
        for root in import_roots
        if _normalize_import_root(root) in _REQUESTABLE_PACKAGE_BY_IMPORT_ROOT
    }
    return sorted(matches)


def validate_function_import_roots(
    source_code: str,
    requirements: list[str],
    *,
    index: int,
) -> None:
    blocked_imports = blocked_function_import_roots(
        source_code,
        allowed_function_import_roots(requirements),
    )
    if any(not is_default_approved_package(item) for item in requirements):
        # Distribution names and import names need not match. The installed
        # environment supplies the actual roots and is checked at execution.
        blocked_imports = [root for root in blocked_imports if root in BOUNDARY_IMPORT_ROOTS]
    if blocked_imports:
        requestable = requestable_packages_for_import_roots(blocked_imports)
        message = f"functions[{index}].source_code imports are not approved: " + ", ".join(
            blocked_imports
        )
        if requestable:
            message += ". Declare and request these packages to proceed: " + ", ".join(requestable)
        raise FunctionImportNotApprovedError(
            message,
            blocked_imports=blocked_imports,
            requestable_packages=requestable,
        )


def is_default_approved_package(requirement: str) -> bool:
    parsed = parse_requirements([requirement])[0]
    package = canonicalize_name(parsed.name)
    if parsed.specifier or parsed.extras or parsed.marker:
        # Pinning a specific version of a default package deviates from the
        # vetted platform baseline and needs explicit project approval.
        return False
    return package in DEFAULT_APPROVED_PACKAGE_IMPORT_ROOTS


def import_roots_for_package(requirement: str) -> tuple[str, ...]:
    package = canonicalize_name(parse_requirements([requirement])[0].name)
    return PACKAGE_IMPORT_ROOTS.get(package, (package.replace("-", "_"),))


def allowed_function_import_roots(requirements: list[str]) -> set[str]:
    roots = set(SAFE_STDLIB_IMPORT_ROOTS)
    for root_names in DEFAULT_APPROVED_PACKAGE_IMPORT_ROOTS.values():
        roots.update(root_names)
    for requirement in requirements or []:
        roots.update(import_roots_for_package(requirement))
    return {root.replace("-", "_") for root in roots if root}


def blocked_function_import_roots(source_code: str, allowed_roots: set[str]) -> list[str]:
    try:
        tree = ast.parse(source_code)
    except SyntaxError as exc:
        raise ValueError("function source has invalid syntax") from exc
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level != 0 or node.module is None:
                imported.add("<relative>")
            else:
                imported.add(node.module.split(".", 1)[0])
    return sorted(root for root in imported if root not in allowed_roots)


def function_package_catalog() -> dict[str, list[dict[str, object]]]:
    return {
        "default_approved": _package_catalog_items(DEFAULT_APPROVED_PACKAGE_IMPORT_ROOTS),
        "requestable": _package_catalog_items(REQUESTABLE_PACKAGE_IMPORT_ROOTS),
    }


def _package_catalog_items(packages: dict[str, tuple[str, ...]]) -> list[dict[str, object]]:
    return [
        {"package_name": package, "import_roots": list(roots)}
        for package, roots in sorted(packages.items())
    ]


def split_requirement(requirement: str) -> tuple[str, str | None]:
    parsed = parse_requirements([requirement])[0]
    name = str(canonicalize_name(parsed.name))
    if parsed.extras:
        name += "[" + ",".join(sorted(parsed.extras)) + "]"
    version = str(parsed.specifier)
    if parsed.marker:
        version += f"; {parsed.marker}"
    return name, version or None


def package_requirement_identity(requirement: str) -> tuple[str, str | None]:
    package_name, version_specifier = split_requirement(requirement)
    return package_name, version_specifier


def package_requirement_label(identity: tuple[str, str | None]) -> str:
    package_name, version_specifier = identity
    return f"{package_name}{version_specifier or ''}"
