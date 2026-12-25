#!/usr/bin/env python3
"""Find where a concept lives, and what a change puts at risk.

Two questions cost real time and real outages here.

**"What else derives this?"** The App IDE origin is built twice and
independently: nginx interpolates ``https://ide.$host`` while the backend reads
a fixed ``LODGE_APP_IDE_PUBLIC_ORIGIN``. They agree on exactly one hostname, so
every alias silently produced a policy naming a host that was never deployed.
Nothing linked those two facts, and finding the second one took an access log
and luck. The same shape recurs constantly, because one concept is spelled
differently in each language: ``LODGE_APP_IDE_PUBLIC_ORIGIN`` in the
environment, ``app_ide_public_origin`` on a settings object,
``appIdePublicOrigin`` in TypeScript. A plain grep for any one spelling finds
one of them and reads as complete.

**"What does this change put at risk?"** Verification tends to cover what was
touched rather than what depends on it. A redirect added to nginx was proven
correct in isolation and took production down, because nothing said "this
changes which server block answers every host".

    lodge who app_ide_public_origin
    lodge impact
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

# How an artifact is classified for display. The point of grouping is to make a
# concept that spans two systems visible at a glance, since that is exactly the
# shape that produces the bugs above.
KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("infra", re.compile(r"^(nginx/|docker-compose[^/]*\.ya?ml$|Dockerfile|docker/)")),
    ("ci", re.compile(r"^\.github/")),
    ("env", re.compile(r"(^|/)\.env|\.env\.|env\.example")),
    ("backend-test", re.compile(r"^backend/tests/")),
    ("backend", re.compile(r"^backend/")),
    ("frontend-test", re.compile(r"^frontend/.*\.(test|spec)\.[jt]sx?$")),
    ("frontend", re.compile(r"^frontend/")),
    ("scripts", re.compile(r"^scripts/")),
    ("docs", re.compile(r"\.md$|^docs/")),
)


def classify(path: str) -> str:
    # rg is given an explicit "." to search, so every path it reports is
    # prefixed "./". Leaving it on makes every ^-anchored rule below miss, and
    # everything lands in "other" while still looking like a working report.
    path = path[2:] if path.startswith("./") else path
    for name, pattern in KINDS:
        if pattern.search(path):
            return name
    return "other"


def split_tokens(term: str) -> list[str]:
    """Break an identifier into words, whatever convention it was written in."""

    spaced = re.sub(r"[_\-.]+", " ", term)
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", spaced)
    return [token.lower() for token in spaced.split() if token]


def variants(term: str) -> list[str]:
    """Every spelling one concept plausibly has across these languages.

    Dropping a leading project prefix matters: the environment calls it
    ``LODGE_APP_IDE_PUBLIC_ORIGIN`` and the settings object calls it
    ``app_ide_public_origin``. Searching only what the caller typed finds one
    and misses the other, which is the failure this command exists to prevent.
    """

    tokens = split_tokens(term)
    if not tokens:
        return [term]
    forms: list[list[str]] = [tokens]
    if len(tokens) > 1 and tokens[0] in {"lodge", "vite", "react", "app"}:
        forms.append(tokens[1:])

    spellings: list[str] = []
    for form in forms:
        snake = "_".join(form)
        spellings += [
            snake,
            snake.upper(),
            "-".join(form),
            form[0] + "".join(word.capitalize() for word in form[1:]),
            "".join(word.capitalize() for word in form),
        ]
    seen: dict[str, None] = {}
    for spelling in spellings + [term]:
        seen.setdefault(spelling, None)
    return list(seen)


def ripgrep(patterns: list[str], repo: Path) -> list[tuple[str, int, str]]:
    command = ["rg", "--line-number", "--no-heading", "--color", "never", "-F"]
    for pattern in patterns:
        command += ["-e", pattern]
    # The explicit path and DEVNULL are both load-bearing. Given no path, rg
    # searches stdin whenever stdin is not a terminal, so under subprocess it
    # blocks forever waiting for input that never comes. It behaves correctly
    # when typed by hand, which is exactly what makes it hard to spot.
    command.append(".")
    found = subprocess.run(
        command, cwd=repo, capture_output=True, text=True,
        stdin=subprocess.DEVNULL, timeout=120,
    )
    hits: list[tuple[str, int, str]] = []
    for line in found.stdout.splitlines():
        parts = line.split(":", 2)
        if len(parts) != 3 or not parts[1].isdigit():
            continue
        hits.append((parts[0], int(parts[1]), parts[2].strip()))
    return hits


def who(term: str, repo: Path, limit: int = 6) -> int:
    spellings = variants(term)
    print(f"searching {len(spellings)} spelling(s): {', '.join(spellings)}\n")
    hits = ripgrep(spellings, repo)
    if not hits:
        print("no occurrences")
        return 1

    grouped: dict[str, list[tuple[str, int, str]]] = {}
    for path, line, text in hits:
        grouped.setdefault(classify(path), []).append((path, line, text))

    for kind in sorted(grouped):
        entries = grouped[kind]
        print(f"{kind} ({len(entries)})")
        for path, line, text in entries[:limit]:
            print(f"  {path}:{line}  {text[:110]}")
        if len(entries) > limit:
            print(f"  ... {len(entries) - limit} more")
        print()

    kinds = {kind for kind in grouped if kind not in {"docs", "backend-test", "frontend-test"}}
    if len(kinds) > 1:
        print(
            f"NOTE: this concept is defined or consumed in {len(kinds)} places "
            f"({', '.join(sorted(kinds))})."
        )
        print(
            "      Two systems deriving the same value independently is how the "
            "App IDE origin broke.\n      Changing one means checking the others."
        )
    return 0


# What to run when a given kind of file changes. Written as commands rather
# than prose so it can be pasted, and so the answer to "did you verify?" is a
# list rather than a judgement call.
#: Paths whose change can break what Main shows after a branch merge.
BRANCH_SACRED_PATHS = (
    r"^backend/(modules/project_branches/|core/ontology/branch_|core/project_branches/"
    r"|models/project_branch|models/project_main_members|modules/ontology/|api/ontology/"
    r"|modules/assets/workspace|modules/lineage/|api/tables/|api/files/"
    r"|tests/acceptance/branches/)"
)
VERIFICATION: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"^nginx/"), "make nginx-verify",
     "nginx -t only proves the file parses, not which block answers a host"),
    (re.compile(r"^frontend/.*\.(ts|tsx|css)$"), "lodge test frontend",
     "frontend sources changed"),
    (re.compile(r"^backend/.*\.py$"), "lodge test backend",
     "backend sources changed"),
    (re.compile(r"^backend/migrations/"), "python3 scripts/check_migrations.py",
     "migration chain must keep a single head"),
    (re.compile(r"^\.github/workflows/"),
     "python3 -c \"import yaml;yaml.safe_load(open('.github/workflows/ci.yml'))\"",
     "workflow yaml must parse"),
    (re.compile(r"^(frontend/appFrameCsp\.ts|frontend/public/app-preview-host\.html|nginx/)"),
     "make check-deployed-config",
     "policy changes can name origins that do not exist in DNS or on the certificate"),
    (re.compile(r"^scripts/lodge/"), "lodge doctor",
     "the agent environment changed"),
    (re.compile(BRANCH_SACRED_PATHS), "make test-branch-sacred",
     "branch/merge release gate: after a merge Main must read what the branch showed"),
)


def impact(base: str, repo: Path) -> int:
    changed = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        cwd=repo, capture_output=True, text=True,
    )
    files = [line for line in changed.stdout.splitlines() if line.strip()]
    working = subprocess.run(
        ["git", "diff", "--name-only", "HEAD"], cwd=repo, capture_output=True, text=True
    )
    files += [line for line in working.stdout.splitlines() if line.strip()]
    files = sorted(set(files))
    if not files:
        print(f"no changes against {base}")
        return 0

    by_kind: dict[str, int] = {}
    for path in files:
        by_kind[classify(path)] = by_kind.get(classify(path), 0) + 1
    summary = ", ".join(f"{k}={v}" for k, v in sorted(by_kind.items()))
    print(f"{len(files)} changed file(s): {summary}")

    commands: dict[str, str] = {}
    for path in files:
        for pattern, command, why in VERIFICATION:
            if pattern.search(path):
                commands.setdefault(command, why)

    # Tests that name a changed frontend module. Import-graph accurate enough to
    # be useful: a test that never mentions the module cannot be covering it.
    touched_tests: set[str] = set()
    for path in files:
        if not path.startswith("frontend/") or path.endswith((".test.ts", ".test.tsx")):
            continue
        stem = Path(path).stem
        if len(stem) < 4:
            continue
        found = subprocess.run(
            ["rg", "-l", "--color", "never", "-F", stem, "frontend"],
            cwd=repo, capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=120,
        )
        for candidate in found.stdout.splitlines():
            if candidate.endswith((".test.ts", ".test.tsx")):
                touched_tests.add(candidate)

    if commands:
        print("\nrun:")
        for command, why in sorted(commands.items()):
            print(f"  {command}")
            print(f"      {why}")
    if touched_tests:
        print(f"\ntests naming a changed module ({len(touched_tests)}):")
        for test in sorted(touched_tests)[:12]:
            print(f"  {test}")
        if len(touched_tests) > 12:
            print(f"  ... {len(touched_tests) - 12} more")
    if not commands and not touched_tests:
        print("\nno verification rule matched these paths")
    return 0
