#!/usr/bin/env python3
"""Persist deferred trim for the production ext4 root filesystem."""

from __future__ import annotations

import argparse
import os
import shutil
import stat
from pathlib import Path


def configure_fstab(fstab: Path) -> bool:
    """Replace synchronous discard with nodiscard on the one root entry."""
    lines = fstab.read_text().splitlines(keepends=True)
    root_entries: list[tuple[int, list[str]]] = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        if len(fields) >= 4 and fields[1] == "/":
            root_entries.append((index, fields))

    if len(root_entries) != 1:
        raise RuntimeError(f"expected one root entry in {fstab}, found {len(root_entries)}")

    index, fields = root_entries[0]
    if fields[2] != "ext4":
        raise RuntimeError(f"expected ext4 root filesystem, found {fields[2]}")

    old_options = fields[3]
    options = [
        option for option in old_options.split(",") if option not in {"discard", "nodiscard"}
    ]
    options.insert(0, "nodiscard")
    new_options = ",".join(options)
    if new_options == old_options:
        return False

    original_stat = fstab.stat()
    backup = fstab.with_name("fstab.lodge-before-nodiscard")
    if not backup.exists():
        shutil.copy2(fstab, backup)

    lines[index] = lines[index].replace(old_options, new_options, 1)
    temporary = fstab.with_name(".fstab.lodge.tmp")
    with temporary.open("x") as handle:
        handle.write("".join(lines))
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(temporary, stat.S_IMODE(original_stat.st_mode))
    os.chown(temporary, original_stat.st_uid, original_stat.st_gid)
    os.replace(temporary, fstab)
    directory_fd = os.open(fstab.parent, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fstab", type=Path, default=Path("/etc/fstab"))
    args = parser.parse_args()
    changed = configure_fstab(args.fstab)
    print("root trim configuration updated" if changed else "root trim configuration already set")


if __name__ == "__main__":
    main()
