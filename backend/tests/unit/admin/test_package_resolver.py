from pathlib import Path

import pytest

from backend.core.sandbox.package_resolver import (
    PackageResolutionError,
    install_locked_requirements,
)

_HASH = "a" * 64


@pytest.mark.parametrize(
    "lock",
    [
        "",
        "pulp>=1 --hash=sha256:" + _HASH,
        "pulp==1.* --hash=sha256:" + _HASH,
        "pulp @ https://example.com/pulp.whl --hash=sha256:" + _HASH,
        "--index-url https://example.com\npulp==1 --hash=sha256:" + _HASH,
        "pulp==1 --hash=sha256:" + _HASH + " --extra-index-url https://example.com",
        "pulp==1 --hash=sha256:wrong",
    ],
)
def test_install_rejects_untrusted_lock_before_starting_resolver(tmp_path: Path, lock: str) -> None:
    target = tmp_path / "packages"
    with pytest.raises(PackageResolutionError):
        install_locked_requirements(lock, python="python", target=target)
    assert not target.exists()
