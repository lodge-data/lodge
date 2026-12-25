#!/usr/bin/env python3
"""Scan regular files in configured roots; retain exclusions and coverage errors."""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile


def enumerate_files(roots, output):
    counts = {'regular': 0, 'excluded_nonregular': 0, 'errors': 0}

    def error(_exception):
        counts['errors'] += 1

    for root in roots:
        if not root.is_dir() or root.is_symlink():
            counts['errors'] += 1
            continue
        for directory, dirs, files in os.walk(root, followlinks=False, onerror=error):
            for name in list(dirs):
                if (Path(directory) / name).is_symlink():
                    dirs.remove(name)
                    counts['excluded_nonregular'] += 1
            for name in files:
                path = Path(directory) / name
                try:
                    if not stat.S_ISREG(path.lstat().st_mode):
                        counts['excluded_nonregular'] += 1
                    elif '\n' in str(path) or '\r' in str(path):
                        counts['errors'] += 1
                    else:
                        output.write(os.fsencode(path) + b'\n')
                        counts['regular'] += 1
                except OSError as exc:
                    error(exc)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--roots', type=Path, default=Path('/var/lib/lodge-security/scan-paths'))
    parser.add_argument('--log', default='/var/log/lodge-security/periodic.log')
    args = parser.parse_args()
    roots = [Path(line) for line in args.roots.read_text().splitlines() if line]
    if not roots or any(not root.is_absolute() for root in roots):
        parser.error('Scan roots must be nonempty absolute paths')
    # Private list: customer filenames must not appear in world-readable temporary files.
    with tempfile.NamedTemporaryFile(dir=args.roots.parent, prefix='regular-files-') as listing:
        counts = enumerate_files(roots, listing)
        listing.flush()
        print(json.dumps({'scope': 'regular files; symlinks and special files excluded', **counts}), flush=True)
        if not counts['regular']:
            return 2
        scan = subprocess.run([
            '/usr/bin/clamdscan', '--fdpass', '--infected',
            '--file-list=' + listing.name, '--log=' + args.log,
        ], check=False)
        # Never turn a partial enumeration or scanner failure into a passing result.
        return 2 if counts['errors'] else scan.returncode


if __name__ == '__main__':
    raise SystemExit(main())
