"""Find the schema contractions a migration's ``upgrade()`` performs.

A contraction removes or renames something running code may still use: a
table, view, column, composite-type attribute, function or type. During a
deploy the previous release keeps running against the migrated schema (the
drain gate holds the worker on it while it owns leased work), so a
contraction is safe only once no deployed code uses the object.

Migrations contract the schema in three ways, and all of them are read here:

- alembic helpers (``op.drop_table``, ``op.drop_column``, ...);
- SQL strings, whether passed to ``op.execute`` directly or built by helper
  functions and constants the upgrade path reaches, including helpers in
  ``backend/migrations/*.py``;
- ``backend/migrations/sql/*.sql`` files that the upgrade path loads by name.

Only code reachable from ``upgrade()`` counts, because ``downgrade()`` is
expected to drop what the upgrade created. Function bodies installed with
``CREATE FUNCTION``/``CREATE PROCEDURE`` are skipped too: their statements
run later, at call time, not during the migration. ``DROP POLICY``,
``DROP TRIGGER``, ``DROP INDEX`` and ``CREATE OR REPLACE`` are not
contractions: running code never names a policy, trigger or index, and a
replaced function keeps its name.
"""

from __future__ import annotations

import ast
import pathlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

# One SQL identifier, optionally schema-qualified. ``{}`` stands for an
# f-string placeholder, so ``DROP TABLE {table}`` still reports a finding.
_NAME = r'(?:"[^"]+"|[\w$]|\{\})+'
_IDENT = rf"{_NAME}(?:\.{_NAME})?"
_IF_EXISTS = r"(?:IF\s+EXISTS\s+)?"
# ALTER COLUMN ... DROP DEFAULT / NOT NULL / EXPRESSION / IDENTITY and
# DROP CONSTRAINT keep every column.
_NOT_A_COLUMN = r"(?!(?:CONSTRAINT|DEFAULT|NOT|EXPRESSION|IDENTITY)\b)"
_RENAMEABLE = r"(?:TABLE|VIEW|MATERIALIZED\s+VIEW|FUNCTION|PROCEDURE|TYPE|SCHEMA|SEQUENCE)"

SQL_CONTRACTIONS: dict[str, re.Pattern[str]] = {
    "DROP FUNCTION": re.compile(
        rf"\bDROP\s+(?:FUNCTION|PROCEDURE|AGGREGATE)\s+{_IF_EXISTS}({_IDENT})", re.I
    ),
    "DROP TABLE": re.compile(rf"\bDROP\s+TABLE\s+{_IF_EXISTS}({_IDENT})", re.I),
    "DROP VIEW": re.compile(rf"\bDROP\s+(?:MATERIALIZED\s+)?VIEW\s+{_IF_EXISTS}({_IDENT})", re.I),
    "DROP TYPE": re.compile(rf"\bDROP\s+(?:TYPE|DOMAIN)\s+{_IF_EXISTS}({_IDENT})", re.I),
    "DROP SCHEMA": re.compile(rf"\bDROP\s+SCHEMA\s+{_IF_EXISTS}({_IDENT})", re.I),
    # The COLUMN keyword is unambiguous on its own, which also catches
    # statements assembled from several strings.
    "DROP COLUMN": re.compile(rf"\bDROP\s+COLUMN\s+{_IF_EXISTS}({_IDENT})", re.I),
    "ALTER TABLE ... DROP": re.compile(
        rf"\bALTER\s+TABLE\b[^;]*?\bDROP\s+{_IF_EXISTS}{_NOT_A_COLUMN}(?!COLUMN\b)({_IDENT})",
        re.I,
    ),
    "DROP ATTRIBUTE": re.compile(rf"\bDROP\s+ATTRIBUTE\s+{_IF_EXISTS}({_IDENT})", re.I),
    "RENAME MEMBER": re.compile(rf"\bRENAME\s+(?:COLUMN|ATTRIBUTE|VALUE)\s+({_IDENT})", re.I),
    "RENAME": re.compile(
        rf"\bALTER\s+{_RENAMEABLE}\s+{_IF_EXISTS}(?:ONLY\s+)?({_IDENT})[^;]*?"
        r"\b(?:RENAME\b(?!\s+CONSTRAINT\b)|SET\s+SCHEMA\b)",
        re.I,
    ),
}

# alembic helpers that remove or rename a table, column or constraint.
_DESTRUCTIVE_HELPERS = frozenset({"drop_table", "drop_column", "drop_constraint", "rename_table"})

_COMMENT = re.compile(r"/\*.*?\*/|--[^\n]*", re.S)
# The body of a function or procedure the statement installs. It runs when the
# function is called, not during the migration.
_ROUTINE_BODY = re.compile(
    r"(\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|PROCEDURE)\b.*?)"
    r"(\$[A-Za-z_]*\$).*?\2",
    re.I | re.S,
)
# A session-local object: never visible to running code.
_SESSION_LOCAL = re.compile(r"^pg_temp\.", re.I)


@dataclass(frozen=True)
class Contraction:
    kind: str
    target: str
    source: str  # "upgrade" or the SQL file name

    def __str__(self) -> str:
        return f"{self.kind} {self.target} ({self.source})"


def sql_contractions(sql: str, source: str) -> list[Contraction]:
    """Contractions one SQL text performs when executed."""
    statement = _ROUTINE_BODY.sub(r"\1", _COMMENT.sub(" ", sql))
    found: list[Contraction] = []
    for kind, pattern in SQL_CONTRACTIONS.items():
        for match in pattern.finditer(statement):
            target = match.group(1)
            if not _SESSION_LOCAL.match(target):
                found.append(Contraction(kind, target, source))
    return found


def _docstring_nodes(tree: ast.AST) -> set[int]:
    nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                nodes.add(id(body[0].value))
    return nodes


def _string_literals(node: ast.AST, docstrings: set[int]) -> list[str]:
    """Every string literal under ``node``; f-string values become ``{}``."""
    inside_fstrings: set[int] = set()
    literals: list[str] = []
    for sub in ast.walk(node):
        if id(sub) in inside_fstrings or id(sub) in docstrings:
            continue
        if isinstance(sub, ast.JoinedStr):
            inside_fstrings.update(id(part) for part in ast.walk(sub) if part is not sub)
            literals.append(
                "".join(
                    part.value if isinstance(part, ast.Constant) else "{}" for part in sub.values
                )
            )
        elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            literals.append(sub.value)
    return literals


def _helper_calls(node: ast.AST) -> list[str]:
    calls: list[str] = []
    for sub in ast.walk(node):
        if not (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute)):
            continue
        name = sub.func.attr
        renames_column = name == "alter_column" and any(
            keyword.arg == "new_column_name" for keyword in sub.keywords
        )
        if name in _DESTRUCTIVE_HELPERS or renames_column:
            calls.append(name)
    return calls


def _top_level_definitions(tree: ast.Module) -> dict[str, ast.AST]:
    definitions: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            definitions[node.name] = node
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    definitions[target.id] = node
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            definitions[node.target.id] = node
    return definitions


def _referenced_names(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            names.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            names.add(sub.attr)
    return names


def _migration_helper_modules(tree: ast.Module, migrations_dir: pathlib.Path) -> list[pathlib.Path]:
    """``backend/migrations/*.py`` modules this module imports."""
    dotted: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "backend.migrations":
            dotted.extend(f"backend.migrations.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            dotted.append(node.module)
        elif isinstance(node, ast.Import):
            dotted.extend(alias.name for alias in node.names)
    paths = [
        migrations_dir / f"{name.split('.')[2]}.py"
        for name in dotted
        if name.startswith("backend.migrations.")
    ]
    return [path for path in paths if path.is_file()]


@dataclass
class _Reach:
    """What a migration's upgrade path reaches, across helper modules."""

    literals: list[str] = field(default_factory=list)
    helper_calls: list[str] = field(default_factory=list)
    visited: set[tuple[pathlib.Path, str]] = field(default_factory=set)


def _reach(
    path: pathlib.Path, entry: set[str], migrations_dir: pathlib.Path, reach: _Reach
) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    definitions = _top_level_definitions(tree)
    docstrings = _docstring_nodes(tree)
    referenced: set[str] = set()
    pending = sorted(entry & definitions.keys())
    while pending:
        name = pending.pop()
        if (path, name) in reach.visited:
            continue
        reach.visited.add((path, name))
        node = definitions[name]
        reach.literals.extend(_string_literals(node, docstrings))
        reach.helper_calls.extend(_helper_calls(node))
        names = _referenced_names(node)
        referenced |= names
        pending.extend(sorted(names & definitions.keys()))
    for helper in _migration_helper_modules(tree, migrations_dir):
        _reach(helper, referenced | {helper.stem}, migrations_dir, reach)


def _sql_file_pattern(literal: str) -> re.Pattern[str] | None:
    """A file-name matcher for a string that names a ``.sql`` file."""
    name = literal.rsplit("/", 1)[-1]
    if not name.endswith(".sql"):
        return None
    return re.compile("^" + ".+".join(re.escape(part) for part in name.split("{}")) + "$")


def sql_files_named(literals: Iterable[str], sql_dir: pathlib.Path) -> list[pathlib.Path]:
    """SQL files under ``sql_dir`` that any of ``literals`` names."""
    patterns = [p for p in (_sql_file_pattern(literal) for literal in literals) if p is not None]
    return [
        path
        for path in sorted(sql_dir.glob("*.sql"))
        if any(pattern.match(path.name) for pattern in patterns)
    ]


def upgrade_contractions(migration: pathlib.Path) -> list[Contraction]:
    """Every contraction ``migration``'s ``upgrade()`` performs."""
    migrations_dir = migration.parent.parent
    reach = _Reach()
    _reach(migration, {"upgrade"}, migrations_dir, reach)
    found = [Contraction(f"op.{call}", "", "upgrade") for call in reach.helper_calls]
    for literal in reach.literals:
        found.extend(sql_contractions(literal, "upgrade"))
    for sql_file in sql_files_named(reach.literals, migrations_dir / "sql"):
        found.extend(sql_contractions(sql_file.read_text(encoding="utf-8"), sql_file.name))
    return found


def every_named_sql_file(migrations_dir: pathlib.Path) -> set[str]:
    """SQL files named anywhere in migration code, upgrade or downgrade."""
    literals: list[str] = []
    for module in [*migrations_dir.glob("*.py"), *(migrations_dir / "versions").glob("*.py")]:
        tree = ast.parse(module.read_text(encoding="utf-8"))
        literals.extend(_string_literals(tree, set()))
    return {path.name for path in sql_files_named(literals, migrations_dir / "sql")}
