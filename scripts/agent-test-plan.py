#!/usr/bin/env python3
"""Suggest focused local verification for Lodge changes."""
from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORMAT_CONTRACT = ROOT / "backend/modules/ontology/read_cache/format_contract.py"
FORMAT_SOURCES = next(
    tuple(f"backend/{path}" for path in ast.literal_eval(node.value))
    for node in ast.parse(FORMAT_CONTRACT.read_text()).body
    if isinstance(node, ast.AnnAssign)
    and isinstance(node.target, ast.Name)
    and node.target.id == "SOURCES"
)
INSTRUCTION_SOURCE_PATTERNS = tuple(
    sorted(
        {
            source
            for topic in json.loads((ROOT / "backend/api/public_api_manifest.json").read_text())[
                "instruction_topics"
            ].values()
            for source in [topic["document"], *topic["source_globs"]]
        }
    )
)

@dataclass(frozen=True)
class Rule:
    name: str
    patterns: tuple[str, ...]
    commands: tuple[str, ...]
    notes: tuple[str, ...] = ()


RULES = (
    Rule(
        "read-cache-format",
        (*FORMAT_SOURCES, str(FORMAT_CONTRACT.relative_to(ROOT))),
        (
            "./scripts/dev-local-env.sh -- uv run pytest "
            "backend/tests/unit/tabular/test_read_cache_format_contract.py -q",
        ),
        ("Review cached response compatibility and record the format contract if needed.",),
    ),
    Rule(
        "database-diagram",
        (
            "backend/models/**",
            "backend/migrations/versions/**",
            "scripts/database_diagram.py",
            "docs/operations/database-schema.md",
        ),
        ("make database-diagram-check",),
    ),
    Rule(
        "backend",
        ("backend/**/*.py",),
        (
            "make lint-backend-local",
            "make typecheck-backend-local",
            "./scripts/dev-local-env.sh -- uv run pytest <focused backend tests> -q",
        ),
        (
            "Pick focused pytest paths for the modules touched; "
            "avoid the full backend suite by default.",
        ),
    ),
    Rule(
        "worker-connection-capacity",
        (
            "backend/workers/capacity.py",
            "backend/workers/runtime.py",
            "backend/config/workers.py",
            "backend/core/clients/*.py",
            "scripts/deploy/containerapp_worker_*.py",
            "scripts/deploy/containerapp_job_release.py",
            "infra/azure/production-capacity/worker.bicep",
            "infra/azure/production-capacity/materialization-job.bicep",
        ),
        (
            "./scripts/dev-local-env.sh -- uv run --no-project --python 3.12 "
            "--with-requirements backend/requirements.lock "
            "--with-requirements backend/requirements-dev.txt pytest "
            "backend/tests/unit/apps/test_containerapp_job_release.py "
            "backend/tests/unit/apps/test_containerapp_release_image.py "
            "backend/tests/unit/admin/test_worker_connection_capacity.py "
            "backend/tests/unit/misc/test_pool_headroom.py -q",
        ),
        ("Validate rendered deployment profiles with the actual worker startup budget guard.",),
    ),
    Rule(
        "responses-transport",
        ("backend/core/agent/loop/responses_*.py", "backend/core/agent/evals/context*.py"),
        (
            "./scripts/dev-local-env.sh -- uv run --no-project --python 3.12 "
            "--with-requirements backend/requirements.lock "
            "--with-requirements backend/requirements-dev.txt python -m pytest -q "
            "backend/tests/core/agent/test_responses*.py "
            "backend/tests/core/agent/test_context_benchmark.py "
            "backend/tests/core/agent/test_context_provider_trace.py "
            "backend/tests/core/agent/test_context_metered_socket.py",
        ),
        ("Exercise the real metered benchmark adapter as well as the bare socket.",),
    ),
    Rule(
        "backend-api",
        ("backend/api/**/*.py",),
        ("./scripts/dev-local-env.sh -- uv run pytest backend/tests/api -q",),
        ("Check api_surface_inventory.json for new or changed routes.",),
    ),
    Rule(
        "agent-instructions",
        (
            *INSTRUCTION_SOURCE_PATTERNS,
            "backend/config/connectors.py",
            "backend/workers/**",
            "backend/core/agent/app_workspace/sdk*_reference.py",
            "sdks/typescript/src/**",
            "Dockerfile",
            "Dockerfile.dockerignore",
            "scripts/check-guidance-build-context.sh",
            "backend/api/**",
            "backend/core/authz/**",
            "backend/core/auth/scopes.py",
            "backend/core/middleware/tenant_context.py",
            "backend/modules/permissions/**",
            "backend/modules/library/**",
            "backend/modules/public_apps/**",
            "backend/migrations/sql/*library*.sql",
            "frontend/src/modules/app-workspace/**",
            "docs/api/**",
            "docs/auth/**",
            "docs/project-branches.md",
            "scripts/check-agent-instructions.py",
            "backend/tests/contracts/architecture/test_agent_instruction_contract.py",
            "backend/tests/contracts/architecture/*public_manifest*.py",
            "backend/tests/contracts/agent/test_app_sdk_reference_contract.py",
            ".github/workflows/public-sdks-lint.yml",
        ),
        (
            "python3 scripts/check-agent-instructions.py",
            "./scripts/dev-local-env.sh -- uv run pytest "
            "backend/tests/contracts/architecture/test_agent_instruction_contract.py "
            "backend/tests/contracts/architecture/test_public_manifest_completeness_contract.py "
            "backend/tests/contracts/architecture/test_public_manifest_review_scope.py "
            "backend/tests/contracts/agent/test_app_sdk_reference_contract.py -q",
            "bash scripts/check-guidance-build-context.sh",
        ),
        (
            "Review changed topics against their canonical docs; "
            "--record requires a concrete review reason.",
        ),
    ),
    Rule(
        "platform-guide",
        (
            "frontend/src/**",
            "backend/core/agent/platform_guide/**",
            "backend/core/agent/skills/packages/lodge_interface/**",
            "backend/core/agent/app_workspace/sdk*_reference.py",
            "backend/core/agent/prompts.py",
            "backend/api/mcp/guidance.py",
            "docs/getting-started/orientation.md",
            "scripts/check-platform-guide.py",
            "scripts/run-platform-guide-evals.py",
            "scripts/platform-guide-signals.py",
            ".github/workflows/platform-guide.yml",
        ),
        (
            "python3 scripts/check-platform-guide.py",
            "cd frontend && npx vitest run src/components/layout/platformGuideFacts.test.ts",
            "./scripts/dev-local-env.sh -- uv run pytest "
            "backend/tests/core/agent/platform_guide -q",
        ),
        (
            "Re-review guide text whose product code changed; --record requires a concrete "
            "reason. Regenerate navigation facts with UPDATE_PLATFORM_GUIDE_FACTS=1.",
        ),
    ),
    Rule(
        "public-sdk",
        (
            "backend/api/**",
            "backend/main.py",
            "backend/models/**",
            "backend/modules/**/*models.py",
            "backend/modules/**/*schemas.py",
            "backend/core/**/*models.py",
            "backend/core/**/*schemas.py",
            "docs/openapi.json",
            "docs/public-openapi.json",
            "sdks/**",
            "openapitools.json",
            "scripts/generate-public-sdks",
            "scripts/generate_openapi.py",
            "scripts/check-public-sdks-sync.sh",
            ".github/workflows/public-sdks-lint.yml",
        ),
        ("bash scripts/check-public-sdks-sync.sh",),
        (
            "Public response models also live outside backend/api. Regenerate with "
            "scripts/generate-public-sdks and commit the canonical output before "
            "running the clean SDK sync check.",
        ),
    ),
    Rule(
        "migrations",
        ("backend/migrations/versions/**",),
        ("python3 scripts/check_migrations.py",),
        (
            "Two branches picking the same revision id leave the chain with two heads, "
            "and `alembic upgrade head` then refuses to run at all. Resolve a collision "
            "by renaming one migration to an '<n>a' suffix and repointing its successor. "
            "Move the migration that has not been applied anywhere yet: renumbering one "
            "that a database already recorded tells that database its work is done.",
        ),
    ),
    Rule(
        "frontend",
        ("frontend/src/**/*",),
        (
            "cd frontend && npx eslint src/",
            # Named script, not a bare `tsc --noEmit`: the root tsconfig.json
            # is references-only with "files": [] and checks nothing.
            "cd frontend && npm run typecheck",
            "cd frontend && npm run test -- --run",
        ),
        ("For UI behavior, run browser verification after codex-browser-guard passes.",),
    ),
    Rule(
        "gpu-graph-package",
        ("packages/gpu-graph/**/*",),
        (
            "cd packages/gpu-graph && npm run typecheck",
            "cd packages/gpu-graph && npm test",
            # The network panes compile against the package source.
            "cd frontend && npm run typecheck",
            "cd frontend && npm run test -- --run src/modules/network-analysis",
        ),
        ("Verify a large project's graph pane in a real browser after renderer changes.",),
    ),
    Rule(
        "docs",
        ("docs/**/*", "README.md", "CONTRIBUTING.md", "AGENTS.md", "CLAUDE.md", ".github/**/*.md"),
        ("scripts/agent-docs-list.py --base origin/main",),
        ("Read returned docs and update PR summary with docs changed or not applicable.",),
    ),
    Rule(
        "docs-site",
        ("docs/**", "docs-site/**"),
        ("cd docs-site && npm run build",),
        (
            "The docs build validates links against the published-page allowlist. "
            "Register linked customer guides in docusaurus.config.ts and sidebars.ts; "
            "do not publish internal runbooks to silence a link failure.",
        ),
    ),
    Rule(
        "agent-tooling",
        ("skills/*/SKILL.md", "scripts/agent-*", "scripts/validate-agent-skills"),
        (
            "scripts/validate-agent-skills",
            "python3 -m py_compile scripts/agent-test-plan.py scripts/agent-docs-list.py "
            "scripts/agent-loop-schedule.py",
            "ruby -c scripts/validate-agent-skills",
            "bash -n scripts/agent-committer scripts/worktree-hygiene-report.sh",
        ),
        ("Keep repo-owned skill descriptions short and route-oriented.",),
    ),
    Rule(
        "local-dev",
        ("Makefile", "scripts/dev-local-*.sh", "docker-compose*.yml", "Dockerfile"),
        (
            "scripts/agent-docs-list.py --base origin/main",
            "make help",
        ),
        ("Use Docker only when the changed surface requires Docker topology proof.",),
    ),
    Rule(
        "access-boundaries",
        (
            "Makefile",
            ".github/workflows/ci.yml",
            "scripts/agent-test-plan.py",
            "backend/core/agent/**",
            "backend/core/auth/**",
            "backend/core/authz/**",
            "backend/api/**",
            "backend/modules/permissions/**",
            "backend/modules/versions/**",
            "backend/modules/project_branches/**",
            "backend/modules/ontology/operations/function_graph_snapshot.py",
            "backend/modules/ontology/operations/input_snapshots.py",
            "backend/migrations/sql/*access*.sql",
            "backend/migrations/versions/*access*.py",
            "backend/tests/integration/test_history*.py",
            "backend/modules/api_keys/**",
            "backend/modules/search/**",
            "backend/modules/app_workspaces/**",
            "backend/tests/contracts/access/**",
            "backend/tests/contracts/agent/**",
            "backend/tests/contracts/architecture/test_access_boundary_gate_contract.py",
            "scripts/security/verify-agent-access-boundaries.py",
            "scripts/security/access_boundary_report.py",
            "scripts/tests/test_access_boundary_evidence.py",
        ),
        ("make test-access-boundaries",),
        ("Run sequentially in an isolated workspace: the gate temporarily removes real guards.",),
    ),
    Rule(
        "landing-signup-attribution",
        (
            "landing/landing-signup.js",
            "landing/landing-signup-attribution.js",
            "landing/signup.html",
            "landing/tools/test_signup_attribution.mjs",
        ),
        ("node --test landing/tools/test_signup_attribution.mjs",),
        ("Signup must work with no attribution and with blocked storage.",),
    ),
    Rule(
        "landing-demo-request",
        ("landing/landing-access-form.js", "landing/tools/test_access_form.mjs"),
        ("node --test landing/tools/test_access_form.mjs",),
        ("The demo_requested event must never carry what the visitor typed.",),
    ),
    Rule(
        "ai-visibility",
        (
            "scripts/ai-visibility.py",
            "scripts/ai_visibility/**",
            "scripts/tests/test_ai_visibility*.py",
            "landing/ai-agents.json",
            "landing/edge-signals.js",
            "landing/worker.js",
            "landing/landing-analytics.js",
            "landing/data/answers.json",
            "landing/tools/*.py",
            "docs-site/worker.js",
            "docs-site/plugins/**",
        ),
        (
            "uv run --no-project --python 3.12 --with pytest python -m pytest "
            "scripts/tests/test_ai_visibility.py scripts/tests/test_ai_visibility_crawlers.py "
            "scripts/tests/test_ai_visibility_trend.py "
            "scripts/tests/test_ai_visibility_listings.py "
            "scripts/tests/test_ai_visibility_aeo.py "
            "landing/tools/test_build_template_gallery.py landing/tools/test_site_nav.py -q",
            "python3 landing/tools/build-template-gallery.py --check",
            "node --test landing/tools/test_edge_signals.mjs landing/tools/test_worker_redirects.mjs",
            "cd docs-site && npm run test:llms-txt",
        ),
        ("The panel itself costs money: tests never call a provider. See docs/ai-visibility.md.",),
    ),
    Rule(
        "landing-site-chrome",
        (
            "landing/*.html",
            "landing/landing-site.css",
            "landing/landing-site.js",
            "landing/landing-theme.css",
            "landing/landing-minimal.css",
            "landing/tools/site_map.py",
            "landing/tools/site_chrome.py",
        ),
        (
            "uv run --no-project --python 3.12 --with pytest python -m pytest landing/tools/test_site_nav.py -q",
            "python3 landing/tools/build-template-gallery.py --check",
        ),
        (
            "The header and footer are generated from landing/tools/site_map.py: never edit them by hand.",
            "UI change: verify the menus in a real browser at desktop and phone widths.",
        ),
    ),
    Rule(
        "security",
        ("backend/core/auth*.py", "backend/api/auth*.py", "backend/modules/**/permissions*.py"),
        ("bash scripts/security/security-scan.sh",),
        ("Run the security review gate before PR closeout.",),
    ),
)


CONTRACT_AREAS = {
    "Python branch ownership": (
        "backend/tests/contracts/access/test_python_branch_ownership_contract.py",
        ("backend/**/*.py",),
    ),
    "access": (
        "backend/tests/contracts/access",
        ("backend/modules/permissions/**", "backend/api/**", "backend/core/auth*.py"),
    ),
    "agent": (
        "backend/tests/contracts/agent",
        ("backend/core/agent/**", "backend/modules/agent/**", ".codex/**"),
    ),
    "api surface": (
        "backend/tests/contracts/architecture/test_api_surface_inventory_contract.py",
        ("backend/api/**", "backend/tests/contracts/architecture/api_surface_inventory.json"),
    ),
    "connectors": (
        "backend/tests/contracts/connectors",
        ("backend/core/connectors/**", "backend/modules/connectors/**", "docs/connectors/**"),
    ),
    "events": (
        "backend/tests/contracts/events",
        ("backend/modules/**/events*.py", "backend/core/**/events*.py"),
    ),
    "frontend navigation": (
        "backend/tests/contracts/frontend",
        ("frontend/src/modules/admin/**", "frontend/src/**/navigation*", "frontend/src/**/routes*"),
    ),
    "lineage": (
        "backend/tests/contracts/lineage",
        ("backend/modules/lineage/**", "backend/core/lineage/**", "docs/architecture/lineage*.md"),
    ),
    "ontology": (
        "backend/tests/contracts/ontology",
        (
            "backend/modules/ontology/**",
            "backend/core/ontology/**",
            "docs/architecture/ontology*.md",
        ),
    ),
    "pipelines": (
        "backend/tests/contracts/pipelines",
        (
            "backend/core/ingestion/**",
            "backend/api/pipelines.py",
            "backend/modules/**/pipeline*.py",
        ),
    ),
    "branches (sacred merge gate)": (
        "make test-branch-sacred",
        (
            "backend/modules/project_branches/**",
            "backend/core/ontology/branch_*",
            "backend/core/project_branches/**",
            "backend/models/project_branch*",
            "backend/models/project_main_members*",
            "backend/modules/ontology/**",
            "backend/api/ontology/**",
            "backend/modules/assets/workspace*",
            "backend/modules/lineage/**",
            "backend/api/tables/**",
            "backend/api/files/**",
            "backend/tests/acceptance/branches/**",
        ),
    ),
    "registry": (
        "backend/tests/contracts/registry",
        ("backend/core/asset*", "backend/modules/assets/**", "backend/core/ontology/registry.py"),
    ),
}


def git_changed_files(base: str | None) -> list[str]:
    files: set[str] = set()
    if base:
        cmd = ["git", "diff", "--name-only", f"{base}...HEAD"]
        result = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, check=False)
        if result.returncode != 0:
            print(result.stderr.strip(), file=sys.stderr)
            sys.exit(result.returncode)
        files.update(line for line in result.stdout.splitlines() if line)

    for cmd in (
        ["git", "diff", "--name-only"],
        ["git", "diff", "--cached", "--name-only"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ):
        result = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, check=False)
        if result.returncode != 0:
            print(result.stderr.strip(), file=sys.stderr)
            sys.exit(result.returncode)
        files.update(line for line in result.stdout.splitlines() if line)

    if files:
        return sorted(files)

    if base:
        return []
    else:
        cmd = ["git", "diff", "--name-only", "HEAD"]
        result = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, check=False)
        if result.returncode != 0:
            print(result.stderr.strip(), file=sys.stderr)
            sys.exit(result.returncode)
        return sorted(line for line in result.stdout.splitlines() if line)


def matches(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", help="Changed files to analyze. Defaults to git diff.")
    parser.add_argument("--base", help="Base ref for git diff, for example origin/main.")
    args = parser.parse_args()

    files = sorted(args.files) if args.files else git_changed_files(args.base)
    if not files:
        print("No changed files detected.")
        return 0

    print("Changed files:")
    for path in files:
        print(f"- {path}")

    commands: list[str] = []
    notes: list[str] = []
    matched_rules: list[str] = []
    for rule in RULES:
        if any(matches(path, rule.patterns) for path in files):
            matched_rules.append(rule.name)
            commands.extend(rule.commands)
            notes.extend(rule.notes)

    print("\nSuggested focused checks:")
    if commands:
        for command in unique(commands):
            print(f"- {command}")
    else:
        print(
            "- No stack-specific check inferred; "
            "run the smallest command that exercises the change."
        )

    touched_contracts: list[tuple[str, str]] = []
    for area, (test_path, patterns) in CONTRACT_AREAS.items():
        if any(matches(path, patterns) for path in files):
            touched_contracts.append((area, test_path))

    print("\nSacred contract areas:")
    if touched_contracts:
        for area, test_path in touched_contracts:
            if test_path.startswith("make "):
                print(f"- {area}: {test_path}")
            else:
                print(f"- {area}: ./scripts/dev-local-env.sh -- uv run pytest {test_path} -q")
    else:
        print("- No contract slice inferred from changed paths.")

    if matched_rules:
        print("\nMatched rules:")
        for name in matched_rules:
            print(f"- {name}")

    if notes:
        print("\nNotes:")
        for note in unique(notes):
            print(f"- {note}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
