"""Sync the built frontend into the shared volume nginx serves.

Run by the one-shot ``frontend-sync`` compose service on every deploy:

    python -m backend.core.ops.sync_frontend_dist /app/static /frontend-dist

Keeping the frontend OUT of the nginx image is what lets nginx keep ports
80/443 bound across deploys (a frontend change no longer produces a new nginx
image, so the container is never recreated). The volume this writes is the
push-model replacement: every deploy rewrites it from the image that was just
built, so it cannot go stale the way Docker's populate-empty-volume-once
behavior did.

Ordering rules that keep the swap safe for live traffic:

- Every file is written to a temp name and ``os.replace``d, so nginx always
  sees either the old or the new file, never a partial write. Everything is
  rewritten unconditionally — correctness must not depend on the frontend
  build's content-hashing conventions, and a full dist copy is cheap at
  deploy cadence.
- ``index.html`` is installed LAST: it is the entry point that references the
  hashed assets, so everything it points at exists before it goes live.
- Files no longer in the build are pruned only after a grace window, so open
  browser tabs holding the previous ``index.html`` can still lazy-load the
  previous deploy's chunks.
- ``app-preview-host.html`` runs one inline script that the edge allows by
  hash. nginx can reload the next release's configuration well before this
  sync runs, and a failed cutover restores the previous frontend under it.
  The sync therefore records the script hashes of the hosts it has served in
  ``.app-preview-hashes.conf``, which nginx.conf includes, so every reload
  allows the host in the volume as well as the one the configuration ships with.

Stdlib-only on purpose: the sync container runs without Lodge configuration,
a database, or a network.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import logging
import os
import re
import shutil
import sys
import time
from pathlib import Path

logger = logging.getLogger(__name__)

INDEX_FILE_NAME = "index.html"
ORPHAN_GRACE_SECONDS = 7 * 24 * 3600
_TMP_PREFIX = ".lodge-sync-tmp-"

PREVIEW_HOST_NAME = "app-preview-host.html"
PREVIEW_HASHES_NAME = ".app-preview-hashes.conf"
# The hosts a failed cutover or a slot rollback can put back, with room for
# repeated attempts in between.
PREVIEW_HASHES_KEPT = 5
_PREVIEW_BOOTSTRAP = re.compile(
    rb'<script id="lodge-app-preview-bootstrap">(.*?)</script>', re.DOTALL
)
_CSP_HASH = re.compile(r"'sha256-[A-Za-z0-9+/]{43}='")


def _install_file(source_file: Path, target_file: Path) -> None:
    target_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = target_file.parent / f"{_TMP_PREFIX}{target_file.name}"
    shutil.copy2(source_file, tmp_file)
    os.replace(tmp_file, target_file)


def _preview_bootstrap_hash(host_file: Path) -> str | None:
    if not host_file.is_file():
        return None
    script = _PREVIEW_BOOTSTRAP.search(host_file.read_bytes())
    if script is None:
        return None
    digest = base64.b64encode(hashlib.sha256(script.group(1)).digest()).decode()
    return f"'sha256-{digest}'"


def _record_preview_hashes(source: Path, target: Path) -> None:
    """List the incoming, outgoing and recent preview host hashes for nginx."""
    incoming = source / PREVIEW_HOST_NAME
    if incoming.is_file() and _preview_bootstrap_hash(incoming) is None:
        raise ValueError(f"app preview host has no bootstrap script: {incoming}")
    hashes_file = target / PREVIEW_HASHES_NAME
    recorded = _CSP_HASH.findall(hashes_file.read_text()) if hashes_file.is_file() else []
    # The outgoing host is hashed too: an image older than this list may have
    # put it there, on the first deploy of the list or after a rollback.
    current = [_preview_bootstrap_hash(root / PREVIEW_HOST_NAME) for root in (source, target)]
    hashes = list(dict.fromkeys([value for value in current if value] + recorded))
    tmp_file = target / f"{_TMP_PREFIX}{PREVIEW_HASHES_NAME}"
    # One entry of the $app_preview_served_hashes map in nginx.conf.
    tmp_file.write_text(f'served "{" ".join(hashes[:PREVIEW_HASHES_KEPT])}";\n')
    tmp_file.chmod(0o644)
    os.replace(tmp_file, hashes_file)


def sync(source: Path, target: Path, *, now: float | None = None) -> None:
    if not source.is_dir():
        raise FileNotFoundError(f"frontend build directory not found: {source}")
    if now is None:
        now = time.time()
    target.mkdir(parents=True, exist_ok=True)

    # Symlinks are refused rather than followed: the target volume is served
    # publicly by nginx, and a link must never materialize content from
    # outside the dist tree into it.
    source_set = set()
    for path in source.rglob("*"):
        if path.is_symlink():
            logger.warning("skipping symlink in frontend build: %s", path)
            continue
        if path.is_file():
            source_set.add(path.relative_to(source))
    if Path(INDEX_FILE_NAME) not in source_set:
        raise FileNotFoundError(f"frontend build has no {INDEX_FILE_NAME}: {source}")

    _record_preview_hashes(source, target)

    copied = 0
    for relative in sorted(source_set):
        if relative == Path(INDEX_FILE_NAME):
            continue  # installed last, below
        _install_file(source / relative, target / relative)
        copied += 1
    _install_file(source / INDEX_FILE_NAME, target / INDEX_FILE_NAME)
    copied += 1

    pruned = 0
    kept_orphans = 0
    for path in sorted(target.rglob("*"), reverse=True):
        if path.is_dir():
            # reverse=True visits children first, so an emptied directory
            # can be removed on the way up.
            try:
                path.rmdir()
            except OSError:
                pass
            continue
        relative = path.relative_to(target)
        if relative in source_set or relative == Path(PREVIEW_HASHES_NAME):
            continue
        if now - path.stat().st_mtime < ORPHAN_GRACE_SECONDS:
            kept_orphans += 1
            continue
        path.unlink()
        pruned += 1

    logger.info(
        "frontend sync complete: %d copied, %d pruned, %d recent orphans kept for open tabs",
        copied,
        pruned,
        kept_orphans,
    )


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="built frontend dist directory")
    parser.add_argument("target", type=Path, help="shared volume nginx serves from")
    args = parser.parse_args(argv)
    sync(args.source, args.target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
