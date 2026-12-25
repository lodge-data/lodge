"""App preview host checks across a deploy, for ``nginx_verify.py``.

The host's inline script ships in the frontend volume and the hash that allows
it in the nginx configuration. A deploy reloads nginx minutes before it syncs
the frontend, and a failed cutover restores the old frontend under the new
configuration, so these checks swap the volume under the running edge with the
real sync and ask, at every step, whether a browser would run the script.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SECURITY_DIR = str(Path(__file__).resolve().parents[1] / "security")
if _SECURITY_DIR not in sys.path:
    sys.path.insert(0, _SECURITY_DIR)

from app_preview_csp_check import check_served_host  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
PREVIEW_HOST = REPO_ROOT / "frontend" / "public" / "app-preview-host.html"
_SYNC_SOURCE = REPO_ROOT / "backend" / "core" / "ops" / "sync_frontend_dist.py"
_OLD_MARKER = "/* previous release */"
_OPENING_TAG = '<script id="lodge-app-preview-bootstrap">'

# Loaded by path: the module is stdlib-only, the backend package is not.
_spec = importlib.util.spec_from_file_location("sync_frontend_dist", _SYNC_SOURCE)
assert _spec is not None and _spec.loader is not None
_sync_frontend_dist = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_sync_frontend_dist)

PREVIEW_HASHES: str = _sync_frontend_dist.PREVIEW_HASHES_NAME


def _sync_release(sandbox: Path, name: str, web_root: Path) -> None:
    _sync_frontend_dist.sync(sandbox / "releases" / name, web_root)


def seed_previous_release(sandbox: Path, web_root: Path) -> None:
    """Fill the volume the way the release before this configuration left it."""

    current = PREVIEW_HOST.read_text()
    previous = current.replace(_OPENING_TAG, _OPENING_TAG + _OLD_MARKER, 1)
    if previous == current:
        raise RuntimeError(f"{PREVIEW_HOST} has no bootstrap script")
    for name, host in (("previous", previous), ("current", current)):
        dist = sandbox / "releases" / name
        dist.mkdir(parents=True)
        (dist / "index.html").write_text((web_root / "index.html").read_text())
        (dist / "app-preview-host.html").write_text(host)
    _sync_release(sandbox, "previous", web_root)


def check_app_preview_deploy(checks, sandbox: Path, host: str, port: int) -> None:
    """Leaves the volume on the current release, as a finished deploy does."""

    web_root = sandbox / "html"

    def check(expect_previous: bool, description: str) -> None:
        body, problem = check_served_host(host, port)
        if problem is None and (_OLD_MARKER.encode() in body) != expect_previous:
            problem = "the edge served the host of the other release"
        checks.check(problem is None, description, problem or "")

    check(True, "the previous release's preview host runs under this configuration")
    _sync_release(sandbox, "current", web_root)
    check(False, "the new preview host runs once the frontend is synced")
    _sync_release(sandbox, "previous", web_root)
    check(True, "a failed cutover's restored preview host still runs")
    _sync_release(sandbox, "current", web_root)
