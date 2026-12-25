"""Unit tests for the deploy-time frontend volume sync."""

from __future__ import annotations

import base64
import hashlib
import os
import time
from pathlib import Path

import pytest

from backend.core.ops.sync_frontend_dist import (
    ORPHAN_GRACE_SECONDS,
    PREVIEW_HASHES_KEPT,
    PREVIEW_HASHES_NAME,
    PREVIEW_HOST_NAME,
    sync,
)


def _build_dist(root: Path, *, marker: str) -> Path:
    source = root / "dist"
    (source / "assets").mkdir(parents=True, exist_ok=True)
    (source / "index.html").write_text(f"<html>{marker}</html>")
    (source / "assets" / f"app-{marker}.js").write_text(f"console.log('{marker}')")
    (source / "favicon.svg").write_text(f"icon-{marker}")
    return source


def test_fresh_sync_copies_everything(tmp_path: Path) -> None:
    source = _build_dist(tmp_path, marker="v1")
    target = tmp_path / "volume"

    sync(source, target)

    assert (target / "index.html").read_text() == "<html>v1</html>"
    assert (target / "assets" / "app-v1.js").read_text() == "console.log('v1')"
    assert (target / "favicon.svg").read_text() == "icon-v1"


def test_same_named_asset_is_rewritten_from_source(tmp_path: Path) -> None:
    # Correctness must not depend on the frontend build's content-hashing
    # conventions: a same-named file whose bytes differ gets the new bytes.
    source = _build_dist(tmp_path, marker="v1")
    target = tmp_path / "volume"
    (target / "assets").mkdir(parents=True)
    (target / "assets" / "app-v1.js").write_text("stale bytes under a reused name")

    sync(source, target)

    assert (target / "assets" / "app-v1.js").read_text() == "console.log('v1')"


def test_non_asset_files_are_replaced(tmp_path: Path) -> None:
    source = _build_dist(tmp_path, marker="v2")
    target = tmp_path / "volume"
    target.mkdir()
    (target / "index.html").write_text("<html>v1</html>")
    (target / "favicon.svg").write_text("icon-v1")

    sync(source, target)

    assert (target / "index.html").read_text() == "<html>v2</html>"
    assert (target / "favicon.svg").read_text() == "icon-v2"


def test_orphans_prune_only_after_grace_window(tmp_path: Path) -> None:
    source = _build_dist(tmp_path, marker="v2")
    target = tmp_path / "volume"
    (target / "assets").mkdir(parents=True)
    now = time.time()

    old_chunk = target / "assets" / "app-old.js"
    old_chunk.write_text("old chunk")
    stale = now - ORPHAN_GRACE_SECONDS - 60
    os.utime(old_chunk, (stale, stale))

    recent_chunk = target / "assets" / "app-recent.js"
    recent_chunk.write_text("recent chunk")

    sync(source, target, now=now)

    assert not old_chunk.exists(), "orphan past the grace window must be pruned"
    assert recent_chunk.exists(), "recent orphan must survive for open tabs"


def test_emptied_directories_are_removed(tmp_path: Path) -> None:
    source = _build_dist(tmp_path, marker="v2")
    target = tmp_path / "volume"
    abandoned = target / "legacy" / "nested"
    abandoned.mkdir(parents=True)
    now = time.time()
    stale_file = abandoned / "gone.js"
    stale_file.write_text("bye")
    stale = now - ORPHAN_GRACE_SECONDS - 60
    os.utime(stale_file, (stale, stale))

    sync(source, target, now=now)

    assert not (target / "legacy").exists()


def test_missing_index_refuses_to_sync(tmp_path: Path) -> None:
    source = tmp_path / "dist"
    (source / "assets").mkdir(parents=True)
    (source / "assets" / "app.js").write_text("js")
    target = tmp_path / "volume"

    with pytest.raises(FileNotFoundError):
        sync(source, target)

    # Nothing was written: a build with no entry point must not touch the
    # serving volume at all.
    assert not target.exists() or not any(target.iterdir())


def test_symlinks_in_the_build_are_not_followed(tmp_path: Path) -> None:
    source = _build_dist(tmp_path, marker="v1")
    outside = tmp_path / "outside.txt"
    outside.write_text("must never reach the web root")
    (source / "assets" / "link.txt").symlink_to(outside)
    target = tmp_path / "volume"

    sync(source, target)

    assert not (target / "assets" / "link.txt").exists()
    assert (target / "index.html").exists()


def test_missing_source_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        sync(tmp_path / "does-not-exist", tmp_path / "volume")


def _preview_host(script: str) -> str:
    return f'<html><script id="lodge-app-preview-bootstrap">{script}</script></html>'


def _csp_hash(script: str) -> str:
    return f"'sha256-{base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()}'"


def _sync_preview_host(root: Path, target: Path, script: str) -> str:
    source = _build_dist(root / f"release-{script}", marker=script)
    (source / PREVIEW_HOST_NAME).write_text(_preview_host(script))
    sync(source, target)
    return (target / PREVIEW_HASHES_NAME).read_text()


def test_preview_hashes_list_the_incoming_and_outgoing_hosts(tmp_path: Path) -> None:
    target = tmp_path / "volume"
    target.mkdir()
    # A volume filled by a release that did not record hashes yet.
    (target / PREVIEW_HOST_NAME).write_text(_preview_host("v1"))

    recorded = _sync_preview_host(tmp_path, target, "v2")

    assert recorded == f'served "{_csp_hash("v2")} {_csp_hash("v1")}";\n'
    assert (target / PREVIEW_HASHES_NAME).stat().st_mode & 0o777 == 0o644


def test_preview_hashes_survive_a_repeated_sync_and_a_rollback(tmp_path: Path) -> None:
    target = tmp_path / "volume"
    _sync_preview_host(tmp_path, target, "v1")
    _sync_preview_host(tmp_path, target, "v2")

    # Re-running the same release must not forget the one a rollback restores.
    assert _csp_hash("v1") in _sync_preview_host(tmp_path, target, "v2")
    recorded = _sync_preview_host(tmp_path, target, "v1")
    assert recorded == f'served "{_csp_hash("v1")} {_csp_hash("v2")}";\n'


def test_preview_hashes_are_bounded_and_never_pruned(tmp_path: Path) -> None:
    target = tmp_path / "volume"
    for index in range(PREVIEW_HASHES_KEPT + 2):
        recorded = _sync_preview_host(tmp_path, target, f"v{index}")
    assert recorded.count("'sha256-") == PREVIEW_HASHES_KEPT

    far_future = time.time() + ORPHAN_GRACE_SECONDS * 2
    sync(tmp_path / f"release-v{index}" / "dist", target, now=far_future)
    assert (target / PREVIEW_HASHES_NAME).exists()


def test_preview_host_without_a_bootstrap_fails_before_the_swap(tmp_path: Path) -> None:
    source = _build_dist(tmp_path, marker="v2")
    (source / PREVIEW_HOST_NAME).write_text("<html></html>")
    target = tmp_path / "volume"
    target.mkdir()
    (target / "index.html").write_text("<html>v1</html>")

    with pytest.raises(ValueError, match="no bootstrap script"):
        sync(source, target)

    assert (target / "index.html").read_text() == "<html>v1</html>"


def test_a_damaged_served_preview_host_is_repaired(tmp_path: Path) -> None:
    target = tmp_path / "volume"
    target.mkdir()
    (target / PREVIEW_HOST_NAME).write_text("<html></html>")

    recorded = _sync_preview_host(tmp_path, target, "v2")

    assert recorded == f'served "{_csp_hash("v2")}";\n'
    assert (target / PREVIEW_HOST_NAME).read_text() == _preview_host("v2")
