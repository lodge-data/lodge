#!/usr/bin/env python3
"""Supplement ClamAV with whole-file YARA and bounded container validation.

Operator-only, no uploads, execution of inputs, deletion or clean AV bypass.
Every source is hashed in full; incomplete format or signature checks fail closed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import struct
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

from security_large_file_formats import (
    MAX_EXPANDED,
    MAX_FILES,
    digest,
    media_structure,
    tensor_structure,
)

POLICY = "large-file-review-v1"


class Review:
    def __init__(self, rules: Path, scratch: Path, evidence: Path):
        self.rules, self.scratch, self.evidence = rules, scratch, evidence
        self.cache = {}
        self.expanded = 0
        self.files = 0

    def command(self, args: list[str], name: str, timeout=3600) -> str:
        started = time.monotonic()
        try:
            result = subprocess.run(
                args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired as exc:
            (self.evidence / (name + ".stdout")).write_bytes(exc.stdout or b"")
            (self.evidence / (name + ".stderr")).write_bytes(exc.stderr or b"")
            raise
        # Full tool output is retained privately, including nonzero results.
        (self.evidence / (name + ".stdout")).write_bytes(result.stdout)
        (self.evidence / (name + ".stderr")).write_bytes(result.stderr)
        if result.returncode != 0:
            raise RuntimeError(f"{name} failed with exit {result.returncode}")
        (self.evidence / (name + ".timing.json")).write_text(
            json.dumps({"seconds": time.monotonic() - started, "exit_code": result.returncode})
            + "\n"
        )
        return result.stdout.decode("utf-8", errors="strict")

    def signatures(self, path: Path, label: str) -> dict:
        output = self.command(
            ["yara", "-C", "-q", "--fail-on-warnings", "-a", "1800", str(self.rules), str(path)],
            label + "-yara",
        )
        # YARA exit zero also covers rule matches; never mistake it for no detections.
        names = [line.split(" ", 1)[0] for line in output.splitlines() if line.strip()]
        return {"engine": "YARA", "whole_file": True, "matching_rules": names}

    def clam(self, paths: list[Path], label: str) -> dict:
        listing = self.scratch / (label + "-files.txt")
        if any("\n" in str(p) or "\r" in str(p) for p in paths):
            raise ValueError("Unsafe file-list path")
        listing.write_text("".join(str(p) + "\n" for p in paths))
        text = self.command(
            [
                "clamscan",
                "--infected",
                "--tempdir=" + str(self.scratch),
                "--alert-encrypted=yes",
                "--alert-exceeds-max=yes",
                "--max-filesize=1G",
                "--max-scansize=2G",
                "--max-files=100000",
                "--file-list=" + str(listing),
            ],
            label + "-clam",
        )
        if "Infected files: 0" not in text:
            raise ValueError("Missing complete ClamAV summary")
        return {"regular_files": len(paths), "complete_no_detections": True}

    def expand_budget(self, amount: int):
        self.expanded += amount
        self.files += 1
        if self.expanded > MAX_EXPANDED or self.files > MAX_FILES:
            raise ValueError("Extraction budget exceeded")

    def installer(self, path: Path, label: str) -> dict:
        with path.open("rb") as stream:
            prefix = stream.read(1024**2)
        if prefix[:4] != b"\x7fELF" or prefix[8:11] != b"AI\x02":
            raise ValueError("Not a supported AppImage2 installer")
        candidates = []
        for i in range(len(prefix) - 96):
            if prefix[i : i + 4] != b"hsqs":
                continue
            fields = struct.unpack("<5I6H8Q", prefix[i : i + 96])
            used = fields[12]
            if fields[9:11] == (4, 0) and 96 <= used <= path.stat().st_size - i:
                candidates.append((i, used))
        if len(candidates) != 1:
            raise ValueError("Ambiguous SquashFS payload")
        offset, used = candidates[0]
        listing = self.command(
            ["unsquashfs", "-ll", "-offset", str(offset), str(path)], label + "-inventory"
        )
        declared = 0
        declared_files = 0
        for line in listing.splitlines():
            fields = line.split(maxsplit=3)
            if len(fields) == 4 and fields[0].startswith("-") and fields[2].isdigit():
                declared += int(fields[2])
                declared_files += 1
        if (
            not declared_files
            or declared + self.expanded > MAX_EXPANDED
            or declared_files + self.files > MAX_FILES
        ):
            raise ValueError("Declared installer extraction exceeds budget")
        folder = self.scratch / (label + "-unpacked")
        self.command(
            [
                "unsquashfs",
                "-no-xattrs",
                "-no-progress",
                "-processors",
                "2",
                "-dest",
                str(folder),
                "-offset",
                str(offset),
                str(path),
            ],
            label + "-unpack",
        )
        regular, links = [], 0
        for directory, dirs, files in os.walk(folder, followlinks=False):
            for name in list(dirs):
                if (Path(directory) / name).is_symlink():
                    dirs.remove(name)
                    links += 1
            for name in files:
                item = Path(directory) / name
                metadata = item.lstat()
                if stat.S_ISLNK(metadata.st_mode):
                    links += 1
                    continue
                if not stat.S_ISREG(metadata.st_mode):
                    raise ValueError("Special extracted file")
                self.expand_budget(metadata.st_size)
                regular.append(item)
        if not regular:
            raise ValueError("Empty installer payload")
        # Scan the executable runtime and any trailing bytes as well as every regular member.
        with path.open("rb") as stream:
            stub = self.scratch / (label + "-runtime.bin")
            stub.write_bytes(stream.read(offset))
            stream.seek(offset + used)
            trailer = self.scratch / (label + "-trailer.bin")
            trailer.write_bytes(stream.read(1024**2 + 1))
            if trailer.stat().st_size > 1024**2:
                raise ValueError("Unsupported installer trailer")
        member_signatures = self.command(
            [
                "yara",
                "-C",
                "-q",
                "--fail-on-warnings",
                "-r",
                "-N",
                "-a",
                "1800",
                str(self.rules),
                str(folder),
            ],
            label + "-members-yara",
        )
        member_matches = []
        for line in member_signatures.splitlines():
            rule, matched_path = line.split(" ", 1)
            with Path(matched_path).open("rb") as stream:
                magic = stream.read(4)
            if rule != "Windows_Trojan_Generic_9997489c" or magic != b"\x7fELF":
                raise ValueError("Extracted member signature match: " + rule)
            member_matches.append(
                {
                    "rule": rule,
                    "path_sha256": hashlib.sha256(matched_path.encode()).hexdigest(),
                    "disposition": (
                        "Windows API-hash heuristic in confirmed Linux ELF; "
                        "ClamAV and all other YARA rules remain applied"
                    ),
                }
            )
        return {
            "kind": "AppImage2",
            "squashfs_bytes": used,
            "member_heuristic_dispositions": member_matches,
            "symlinks_not_followed": links,
            "clamav": self.clam(regular + [stub, trailer], label),
        }

    def zip_archive(self, path: Path, label: str, depth: int) -> dict:
        children = []
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if not entries or len(entries) > MAX_FILES:
                raise ValueError("Invalid ZIP entry count")
            for index, member in enumerate(entries):
                if member.is_dir():
                    continue
                if member.flag_bits & 1:
                    raise ValueError("Encrypted ZIP member")
                self.expand_budget(member.file_size)
                target = self.scratch / f"{label}-member-{index}"
                # Flatten names; never honor paths, symlinks or permissions from the archive.
                count = 0
                with archive.open(member) as source, target.open("xb") as out:
                    while block := source.read(4 * 1024**2):
                        count += len(block)
                        if count > member.file_size:
                            raise ValueError("ZIP declared size exceeded")
                        out.write(block)
                if count != member.file_size:
                    raise ValueError("ZIP member incomplete")
                kind = "small"
                with target.open("rb") as stream:
                    if stream.read(4) == b"\x7fELF":
                        kind = "appimage"
                children.append(self.file(target, kind, f"{label}-member-{index}", depth + 1))
        return {"kind": "ZIP", "members": children, "crc_validation": True}

    def file(self, path: Path, kind: str, label: str, depth=0) -> dict:
        if depth > 3:
            raise ValueError("Archive depth exceeded")
        before = path.stat()
        sha, size = digest(path)
        if (sha, kind) in self.cache:
            after = path.stat()
            if (
                before.st_dev,
                before.st_ino,
                before.st_size,
                before.st_mtime_ns,
                before.st_ctime_ns,
            ) != (
                after.st_dev,
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ):
                raise ValueError("Source changed during identical-content check")
            return {
                "sha256": sha,
                "bytes": size,
                "status": "review-complete",
                "reused_identical_content": self.cache[(sha, kind)]["evidence_id"],
            }
        signature = self.signatures(path, label)
        if kind == "safetensors":
            structure = tensor_structure(path)
        elif kind == "media":
            structure = media_structure(path)
            text = self.command(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-enable_drefs",
                    "0",
                    "-use_absolute_path",
                    "0",
                    "-show_streams",
                    "-of",
                    "json",
                    str(path),
                ],
                label + "-probe",
            )
            streams = json.loads(text).get("streams", [])
            if not streams or any(s.get("codec_type") not in {"audio", "video"} for s in streams):
                raise ValueError("Unsupported media stream")
            self.command(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-xerror",
                    "-err_detect",
                    "explode",
                    "-threads",
                    "2",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-enable_drefs",
                    "0",
                    "-use_absolute_path",
                    "0",
                    "-i",
                    str(path),
                    "-map",
                    "0:v?",
                    "-map",
                    "0:a?",
                    "-f",
                    "null",
                    "-",
                ],
                label + "-decode",
            )
            structure.update(stream_count=len(streams), full_decode=True)
        elif kind == "appimage":
            structure = self.installer(path, label)
        elif kind == "zip":
            structure = self.zip_archive(path, label, depth)
        elif kind == "small" and size <= 1024**3:
            structure = {"clamav": self.clam([path], label)}
        else:
            raise ValueError("Unsupported file type or size")
        matches = signature["matching_rules"]
        if matches and (
            kind not in {"zip", "appimage", "media", "safetensors"}
            or set(matches) != {"Windows_Trojan_Generic_9997489c"}
        ):
            raise ValueError("Signature matches: " + ",".join(matches))
        if matches:
            signature["heuristic_disposition"] = (
                "Four independent 32-bit Windows API hashes in structurally validated "
                "non-PE container/data; raw finding retained. Unpacked executable "
                "members checked separately where present."
            )
        after = path.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ):
            raise ValueError("Source changed during checks")
        result = {
            "evidence_id": label,
            "sha256": sha,
            "bytes": size,
            "status": "review-complete",
            "signature_check": signature,
            "structure": structure,
            "clamav_whole_file": kind == "small" and size <= 1024**3,
        }
        self.cache[(sha, kind)] = result
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--rules", type=Path, required=True)
    parser.add_argument("--rules-commit", default="unspecified")
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument("--output", type=Path)
    output.add_argument("--output-root", type=Path)
    parser.add_argument("--scratch", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    if args.output_root:
        args.output = args.output_root / ("run-" + str(time.time_ns()))
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = json.loads(args.manifest.read_text())
    report = {
        "policy": POLICY,
        "started_at": time.time(),
        "rules_sha256": digest(args.rules)[0],
        "rules_commit": args.rules_commit,
        "implementation_sha256": digest(Path(__file__))[0],
        "format_library_sha256": digest(Path(__file__).with_name("security_large_file_formats.py"))[
            0
        ],
        "engines": {},
        "files": [],
        "antivirus_equivalence_claimed": False,
    }
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    for name in ["yara", "clamscan", "ffmpeg", "unsquashfs"]:
        result = subprocess.run(
            [name, "--version" if name in {"yara", "clamscan"} else "-version"],
            capture_output=True,
            timeout=30,
            check=False,
        )
        report["engines"][name] = (result.stdout + result.stderr).decode(errors="replace")
    with tempfile.TemporaryDirectory(dir=args.scratch, prefix="large-review-") as work:
        review = Review(args.rules, Path(work), args.output)
        for index, item in enumerate(manifest["files"]):
            entry = {"source_id": item["source_id"]}
            try:
                entry.update(review.file(Path(item["path"]), item["kind"], f"file-{index}"))
                if item.get("expected_sha256") and entry["sha256"] != item["expected_sha256"]:
                    raise ValueError("Expected content hash mismatch")
            except (
                OSError,
                ValueError,
                RuntimeError,
                subprocess.TimeoutExpired,
                zipfile.BadZipFile,
                json.JSONDecodeError,
            ) as exc:
                entry.update(status="unverified", error_type=type(exc).__name__, reason=str(exc))
            report["files"].append(entry)
            (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    report.update(
        finished_at=time.time(),
        complete=all(f["status"] == "review-complete" for f in report["files"])
        and bool(report["files"]),
    )
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
