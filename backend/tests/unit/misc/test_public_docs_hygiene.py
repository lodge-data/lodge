"""Public documentation drift checks.

These are deliberately narrow string checks for claims that have gone
stale before. They do not try to lint prose; they protect high-risk
public facts that are easy to regress during broad docs edits.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import unquote

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
PUBLIC_DOC_PATHS = [
    REPO_ROOT / "README.md",
    REPO_ROOT / "CONTRIBUTING.md",
    REPO_ROOT / "CODE_OF_CONDUCT.md",
    REPO_ROOT / "SECURITY.md",
    REPO_ROOT / "docs",
    REPO_ROOT / "docs-site",
    REPO_ROOT / "sdks",
]
GENERATED_OR_BINARY_PUBLIC_DOCS = {
    REPO_ROOT / "docs" / "openapi.json",
    REPO_ROOT / "docs" / "public-openapi.json",
    REPO_ROOT / "docs-site" / "package-lock.json",
}

FORBIDDEN_PUBLIC_DOC_PHRASES = {
    "Parquet is internal cold storage": "Parquet is canonical internal DataTable storage now.",
    "Internal cold storage": "Parquet is canonical internal DataTable storage now.",
    "stale tables": "Use current DataTable/storage terminology.",
    "repo currently private": "The repo is preparing for public/open-source use.",
    "markm39/lodge": "Use the transferred lodge-data/lodge repository path.",
    "https://markm39.github.io": "Docs deploy from lodge-data/lodge, not the old namespace.",
    "phase16-realtime-collaboration": "Do not link private roadmap docs from public docs.",
    "J-wave": "Public docs should describe product behavior, not private implementation waves.",
    "K-wave": "Public docs should describe product behavior, not private implementation waves.",
    "PR K": "Public docs should describe current behavior, not old implementation PR labels.",
    "PR L": "Public docs should describe current behavior, not old implementation PR labels.",
    "PR M": "Public docs should describe current behavior, not old implementation PR labels.",
    "follow-up PR": "Public docs should state current behavior or roadmap plainly.",
    "future PR": "Public docs should state current behavior or roadmap plainly.",
    "CLAUDE.md": "Public docs should not reference private agent workflow files.",
    "Playwright MCP": "Public docs should not publish private verification-runbook names.",
    "playwright-mcp": "Public docs should not publish private verification-runbook names.",
    "connectors-via-airbyte": "Connector docs should point at the native connector architecture.",
    "private repository history": "Public docs should not expose private-history details.",
    ".claude/worktrees": "Public docs should not contain local agent worktree paths.",
}


def _public_doc_files() -> list[Path]:
    files: list[Path] = []
    for root in PUBLIC_DOC_PATHS:
        if root.is_file():
            files.append(root)
            continue
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if path.suffix not in {".md", ".mdx", ".ts", ".tsx", ".json"}:
                continue
            if "node_modules" in path.parts or "build" in path.parts or ".docusaurus" in path.parts:
                continue
            if "static" in path.parts and path.suffix not in {".md", ".mdx"}:
                continue
            if path in GENERATED_OR_BINARY_PUBLIC_DOCS:
                continue
            files.append(path)
    return sorted(files)


ALLOWED_PHRASE_PATHS = {
    ("CLAUDE.md", "docs/api/coding-agents.md"),
}


def test_public_docs_do_not_reintroduce_known_stale_claims() -> None:
    offenders: list[str] = []
    for path in _public_doc_files():
        rel = str(path.relative_to(REPO_ROOT))
        text = path.read_text(errors="ignore")
        for phrase, reason in FORBIDDEN_PUBLIC_DOC_PHRASES.items():
            if phrase in text and (phrase, rel) not in ALLOWED_PHRASE_PATHS:
                offenders.append(f"{rel} contains {phrase!r}: {reason}")

    assert not offenders, "\n".join(offenders)


def test_interop_matrix_names_parquet_as_canonical_table_storage() -> None:
    interop = (REPO_ROOT / "docs" / "interop-matrix.md").read_text()
    assert "Internal canonical table storage" in interop
    assert "DataTable.live_transaction_id" in interop
    assert "archived as Parquet" not in interop


def test_generated_openapi_does_not_publish_private_wave_labels() -> None:
    pattern = re.compile(
        r"\b(PR (?:[0-9]|[JKLMNO][0-9])[0-9A-Za-z.]*"
        r"|[JKLMNO]-wave|K-wave|J-wave|Pre-K[0-9]|pre-Phase|K[0-9]{2}|J[0-9]{2})\b"
    )
    offenders: list[str] = []
    for path in (
        REPO_ROOT / "docs" / "openapi.json",
        REPO_ROOT / "docs" / "public-openapi.json",
    ):
        text = path.read_text(errors="ignore")
        matches = sorted({match.group(0) for match in pattern.finditer(text)})
        if matches:
            offenders.append(f"{path.relative_to(REPO_ROOT)} contains {matches}")

    assert not offenders, "\n".join(offenders)


def test_tracked_code_and_configs_have_no_maintainer_home_paths() -> None:
    """Reject hardcoded macOS/Linux personal home paths in repo code and manifests."""
    personal_home = re.compile(
        r"/Users/(?!alice\b|bob\b|user\b|username\b|you\b|example\b|<)[A-Za-z0-9._-]+/"
    )
    roots = (
        REPO_ROOT / "README.md",
        REPO_ROOT / "CONTRIBUTING.md",
        REPO_ROOT / "Makefile",
        REPO_ROOT / "pyproject.toml",
        REPO_ROOT / "backend",
        REPO_ROOT / "frontend" / "src",
        REPO_ROOT / "scripts",
        REPO_ROOT / "services",
        REPO_ROOT / "docs",
    )
    self_path = Path(__file__).resolve()
    offenders: list[str] = []
    for root in roots:
        if not root.exists():
            continue
        paths = [root] if root.is_file() else sorted(root.rglob("*"))
        for path in paths:
            if not path.is_file() or path.resolve() == self_path:
                continue
            if any(part in {"node_modules", ".venv", "__pycache__"} for part in path.parts):
                continue
            text_suffixes = {
                ".py",
                ".ts",
                ".tsx",
                ".js",
                ".mjs",
                ".sh",
                ".md",
                ".json",
                ".yml",
                ".yaml",
                ".toml",
                "",
            }
            if path.suffix not in text_suffixes:
                continue
            if path.stat().st_size > 2_000_000:
                continue
            text = path.read_text(errors="ignore")
            if personal_home.search(text):
                offenders.append(str(path.relative_to(REPO_ROOT)))
    assert not offenders, f"Found hardcoded local home paths: {offenders}"


def test_root_community_docs_exist_and_do_not_reference_private_repo() -> None:
    root_docs = (
        REPO_ROOT / "LICENSE",
        REPO_ROOT / "README.md",
        REPO_ROOT / "CONTRIBUTING.md",
        REPO_ROOT / "CODE_OF_CONDUCT.md",
        REPO_ROOT / "SECURITY.md",
    )
    missing = [str(p.relative_to(REPO_ROOT)) for p in root_docs if not p.is_file()]
    assert not missing, f"Missing root community files: {missing}"

    offenders = [
        str(p.relative_to(REPO_ROOT))
        for p in root_docs
        if "lodge-private" in p.read_text(errors="ignore")
    ]
    assert not offenders, f"Root community docs must not reference lodge-private: {offenders}"


def test_public_docker_and_docs_site_have_no_private_registry_or_private_repo_urls() -> None:
    """Public build/compose files must not hardcode private registries or private repo URLs."""
    checked = (
        REPO_ROOT / "Dockerfile",
        REPO_ROOT / "docker-compose.yml",
        REPO_ROOT / "docker-compose.core.yml",
        REPO_ROOT / "docs-site" / "videos" / "box-stack.sh",
        REPO_ROOT / "docs" / "operations" / "deploying.md",
    )
    for path in checked:
        if not path.exists():
            continue
        text = path.read_text(errors="ignore")
        rel = path.relative_to(REPO_ROOT).as_posix()
        assert ".azurecr.io" not in text, f"Private ACR host found in {rel}"
        assert "lodge-data/lodge-private" not in text, f"Private repo URL found in {rel}"


EXPORT_SCRIPT = REPO_ROOT / "scripts" / "oss" / "export-public-tree.sh"
UNPUBLISHED_DIR_NAMES = {
    ".claude",
    ".docusaurus",
    ".git",
    ".venv",
    "__pycache__",
    "build",
    "node_modules",
    "venv",
}
# Third-party READMEs, kept as their authors published them.
VENDORED_DOC_ROOTS = ("docs-site/vendor",)
# Docs-site routes that Docusaurus generates; no file backs them.
DOCS_SITE_ROUTES = ("/api-reference",)

CODE_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
INLINE_CODE = re.compile(r"`[^`]*`")
INLINE_LINK = re.compile(r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^)]*)?\)")
REFERENCE_LINK = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*<?(\S+?)>?(?:\s|$)")
HTML_LINK = re.compile(r"<(?:a|img|source|video)\b[^>]*?\b(?:href|src)=[\"']([^\"']+)[\"']", re.I)
NOT_A_FILE_LINK = re.compile(r"[a-z][a-z0-9+.-]*:|//|#", re.I)


def _paths_removed_by_export() -> tuple[str, ...]:
    """Read the export script's PRIVATE_PATHS. An exported tree has no script and no such paths."""
    if not EXPORT_SCRIPT.is_file():
        return ()
    block = re.search(r"^PRIVATE_PATHS=\(\n(.*?)^\)", EXPORT_SCRIPT.read_text(), re.M | re.S)
    assert block, "PRIVATE_PATHS array not found in export-public-tree.sh"
    paths = tuple(re.findall(r'^\s*"([^"]+)"', block.group(1), re.M))
    assert "infra" in paths, f"PRIVATE_PATHS was not parsed correctly: {paths}"
    return paths


def _is_under(rel: str, roots: tuple[str, ...]) -> bool:
    return any(rel == root or rel.startswith(f"{root}/") for root in roots)


def _links_by_line(text: str) -> list[tuple[int, str]]:
    links: list[tuple[int, str]] = []
    fence: str | None = None
    for number, line in enumerate(text.splitlines(), 1):
        marker = CODE_FENCE.match(line)
        if marker:
            if fence is None:
                fence = marker.group(1)
            elif marker.group(1).startswith(fence):
                fence = None
            continue
        if fence is not None:
            continue
        prose = INLINE_CODE.sub("`code`", line)
        for pattern in (INLINE_LINK, REFERENCE_LINK, HTML_LINK):
            links.extend((number, target) for target in pattern.findall(prose))
    return links


def _broken_links(root: Path, removed: tuple[str, ...]) -> list[str]:
    broken: list[str] = []
    for directory, subdirectories, names in os.walk(root):
        subdirectories[:] = sorted(set(subdirectories) - UNPUBLISHED_DIR_NAMES)
        for name in sorted(names):
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            if path.suffix not in {".md", ".mdx"} or _is_under(rel, removed + VENDORED_DOC_ROOTS):
                continue
            for line, link in _links_by_line(path.read_text(errors="ignore")):
                if NOT_A_FILE_LINK.match(link):
                    continue
                target = unquote(re.split(r"[?#]", link, maxsplit=1)[0])
                if target.startswith("/"):
                    if _is_under(target, DOCS_SITE_ROUTES):
                        continue
                    resolved = root / "docs-site" / "static" / target.lstrip("/")
                else:
                    resolved = Path(os.path.normpath(path.parent / target))
                exported = resolved.is_relative_to(root) and not _is_under(
                    resolved.relative_to(root).as_posix(), removed
                )
                if not (exported and resolved.exists()):
                    broken.append(f"{rel}:{line} -> {link}")
    return broken


def test_exported_markdown_has_no_broken_relative_links() -> None:
    """Links must resolve in the public tree, so a link to a stripped path is broken too."""
    broken = _broken_links(REPO_ROOT, _paths_removed_by_export())
    assert not broken, "Broken relative links in exported Markdown:\n" + "\n".join(broken)


def test_broken_link_check_reports_missing_and_stripped_targets(tmp_path: Path) -> None:
    (tmp_path / "infra").mkdir()
    (tmp_path / "infra" / "README.md").write_text("[private source](missing.md)\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "ok.md").write_text("ok\n")
    (tmp_path / "docs" / "page.md").write_text(
        "[good](ok.md#part) [web](https://example.com) `[code](nope.md)`\n"
        "[missing](gone.md)\n"
        "[stripped](../infra/README.md)\n"
        "```\n[fenced](nope.md)\n```\n"
        "[outside](../../elsewhere.md)\n"
    )

    assert _broken_links(tmp_path, ("infra",)) == [
        "docs/page.md:2 -> gone.md",
        "docs/page.md:3 -> ../infra/README.md",
        "docs/page.md:7 -> ../../elsewhere.md",
    ]
