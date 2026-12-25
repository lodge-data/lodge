#!/usr/bin/env python3
"""Enter an isolated task directory and replace this process with its executor."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit("usage: process_launcher.py TASK_DIRECTORY EXECUTABLE [ARG ...]")
    task_directory = Path(sys.argv[1]).resolve(strict=True)
    executable = Path(sys.argv[2])
    if not task_directory.is_dir() or not executable.is_absolute() or not executable.is_file():
        raise SystemExit("executor task directory or executable is invalid")
    os.chdir(task_directory)
    os.setsid()
    os.execv(str(executable), [str(executable), *sys.argv[3:]])


if __name__ == "__main__":
    main()
