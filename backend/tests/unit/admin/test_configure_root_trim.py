"""Tests for deferred production filesystem trim configuration."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[4]
SPEC = importlib.util.spec_from_file_location(
    "configure_root_trim", ROOT / "scripts" / "configure_root_trim.py"
)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
configure_fstab = MODULE.configure_fstab


def test_configure_fstab_replaces_only_root_discard_and_is_idempotent(tmp_path: Path) -> None:
    fstab = tmp_path / "fstab"
    original = (
        "# generated\n"
        "UUID=root / ext4 discard,commit=30,errors=remount-ro 0 1\n"
        "LABEL=BOOT /boot ext4 defaults,discard 0 2\n"
    )
    fstab.write_text(original)
    fstab.chmod(0o640)

    assert configure_fstab(fstab) is True
    assert fstab.read_text() == original.replace(
        "discard,commit=30", "nodiscard,commit=30", 1
    )
    assert (fstab.stat().st_mode & 0o777) == 0o640
    assert (tmp_path / "fstab.lodge-before-nodiscard").read_text() == original
    assert configure_fstab(fstab) is False


@pytest.mark.parametrize(
    "contents, message",
    [
        ("LABEL=BOOT /boot ext4 defaults 0 2\n", "expected one root entry"),
        ("UUID=root / xfs defaults 0 1\n", "expected ext4 root filesystem"),
    ],
)
def test_configure_fstab_fails_closed_for_unexpected_root(
    tmp_path: Path, contents: str, message: str
) -> None:
    fstab = tmp_path / "fstab"
    fstab.write_text(contents)

    with pytest.raises(RuntimeError, match=message):
        configure_fstab(fstab)
