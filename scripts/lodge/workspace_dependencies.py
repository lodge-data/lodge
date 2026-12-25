"""Reuse frontend dependencies only for the new workspace's exact lockfile."""

from __future__ import annotations

import fcntl
import hashlib
import os
import subprocess
import tempfile
from pathlib import Path


def lockfile_hash(repo: Path) -> str | None:
    lock = repo / "frontend" / "package-lock.json"
    if not lock.exists():
        return None
    return hashlib.sha256(lock.read_bytes()).hexdigest()[:16]


def find_node_modules_source(repo: Path, digest: str) -> Path | None:
    """A node_modules tree that matches this exact lockfile.

    Checked in order: an explicit override, this checkout, then any other
    worktree of the repository. Many worktrees exist at once and most already
    have dependencies installed, so the fastest correct move is usually to
    borrow from a sibling.

    The lockfile hash must match. Seeding from a worktree on a different
    dependency set would install subtly wrong packages and produce failures
    that look like code bugs, which is far worse than a slow install.
    """

    override = os.environ.get("LODGE_NODE_MODULES_SOURCE")
    if override and Path(override).exists():
        candidate = Path(override)
        if lockfile_hash(candidate.parent.parent) == digest:
            return candidate

    here = repo / "frontend" / "node_modules"
    if here.exists() and lockfile_hash(repo) == digest:
        return here

    listing = subprocess.run(
        ["git", "-C", str(repo), "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
    )
    for line in listing.stdout.splitlines():
        if not line.startswith("worktree "):
            continue
        candidate = Path(line.split(" ", 1)[1])
        modules = candidate / "frontend" / "node_modules"
        if not modules.exists():
            continue
        if lockfile_hash(candidate) == digest:
            return modules
    return None


def _copy_complete_tree(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{target.name}-", dir=target.parent) as temporary:
        staged = Path(temporary) / "modules"
        subprocess.run(["cp", "-al", str(source.resolve()), str(staged)], check=True)
        staged.rename(target)


def warm_node_modules(repo: Path, workspace: Path, cache: Path) -> str:
    """Populate node_modules by hardlink from a store keyed on the lockfile.

    Copying node_modules takes minutes and gigabytes. Hardlinking is near
    instant and shares the inodes, and it is safe because installs replace
    files rather than editing them in place. Keying the store on the lockfile
    hash means two branches with different dependencies never share a tree,
    which is the bug a naive symlink into another worktree would introduce.
    """

    digest = lockfile_hash(workspace)
    if digest is None:
        return "no frontend lockfile; skipped"
    store = cache / "node_modules" / digest
    target = workspace / "frontend" / "node_modules"
    if target.exists():
        return "already present"
    if not store.exists():
        source = find_node_modules_source(repo, digest)
        if source is None:
            return "no warm store and no matching source tree; run npm ci in frontend/ once"
        store.parent.mkdir(parents=True, exist_ok=True)
        # Publish only a complete tree. A failed copy must not become a warm
        # cache, and simultaneous workspace creation must not nest copies.
        with (store.parent / f".{digest}.lock").open("a") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            if not store.exists():
                _copy_complete_tree(source, store)
    _copy_complete_tree(store, target)
    return f"hardlinked from store {digest}"
