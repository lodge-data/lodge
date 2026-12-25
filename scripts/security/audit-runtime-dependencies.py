#!/usr/bin/env python3
"""Audit shipped Python pins without resolving or installing newer packages."""

import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCKS = (
    "backend/requirements.lock",
    "docker/app-ide/requirements.lock",
    "services/lodge_model_runner/requirements.lock",
    "services/lodge_runner_host/requirements.lock",
    "services/lodge_model_serving/requirements.lock",
)


def main() -> int:
    ignore_file = ROOT / "backend/.pip-audit-ignore"
    ignores = []
    for line in ignore_file.read_text().splitlines():
        identifier = line.partition("#")[0].strip()
        if identifier:
            ignores.extend(("--ignore-vuln", identifier))

    status = 0
    with tempfile.TemporaryDirectory(prefix="lodge-dependency-audit-") as directory:
        for index, relative in enumerate(LOCKS):
            print(f"Auditing {relative}", flush=True)
            lock = ROOT / relative
            if not lock.is_file():
                print(f"Missing runtime lock: {relative}", file=sys.stderr)
                status = 2
                continue
            # The spaCy data wheel has no PyPI advisory record. It is a pinned
            # model artifact, not a package whose version pip-audit can query.
            # Packages under oss/ are this repository's own source, audited as
            # Lodge code; their third-party dependencies are pinned and audited
            # on their own lines.
            lines = [
                line
                for line in lock.read_text().splitlines()
                if not re.match(r"^en[-_]core[-_]web[-_]sm(?:[= @]|$)", line)
                and not line.startswith("./oss/")
            ]
            requirements = Path(directory) / f"{index}.txt"
            requirements.write_text("\n".join(lines) + "\n")
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip_audit",
                    "-r",
                    str(requirements),
                    "--no-deps",
                    "--disable-pip",
                    "--strict",
                    *ignores,
                ],
                cwd=ROOT,
                check=False,
            )
            if result.returncode:
                status = max(status, 1)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
