"""Unit tests for the BagIt (RFC 8493) serializer.

Exercises ``build_bagit_zip`` as a pure function — no DB needed.
Integration-level validation of the whole bundle (gather + build)
lives in the API test file.
"""

from __future__ import annotations

import hashlib
import io
import zipfile

import pytest

from backend.modules.archive.bagit import (
    BagItBundle,
    BagItFile,
    _render_bag_info,
    _slugify,
    build_bagit_zip,
)

pytestmark = pytest.mark.unit


def _build(
    files: list[BagItFile] | None = None,
    bag_info: dict[str, str] | None = None,
    slug: str = "my_project",
) -> bytes:
    return build_bagit_zip(
        BagItBundle(
            slug=slug,
            files=tuple(files or []),
            bag_info=dict(bag_info or {}),
        )
    )


def _open_members(zip_bytes: bytes) -> dict[str, bytes]:
    zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    return {name: zf.read(name) for name in zf.namelist()}


class TestSlugify:
    def test_strips_non_safe_chars(self) -> None:
        assert _slugify('My "Study" 2026') == "My_Study_2026"

    def test_empty_falls_back(self) -> None:
        assert _slugify("  ") == "project"

    def test_truncates_long_names(self) -> None:
        assert len(_slugify("x" * 200)) == 64


class TestRenderBagInfo:
    def test_single_line_per_key(self) -> None:
        # Multi-line value must collapse to single line; BagIt
        # readers split on the first ": " and would otherwise
        # treat the next line as a new header.
        body = _render_bag_info({"Source-Organization": "Univ\nof\n Example"})
        assert body == "Source-Organization: Univ of Example\n"

    def test_preserves_insertion_order(self) -> None:
        body = _render_bag_info({"A": "1", "B": "2", "C": "3"})
        assert body.splitlines() == ["A: 1", "B: 2", "C: 3"]


class TestRequiredTagFiles:
    def test_bagit_declaration_is_spec_compliant(self) -> None:
        members = _open_members(_build())
        decl = members["my_project/bagit.txt"].decode("utf-8")
        assert "BagIt-Version: 1.0" in decl
        assert "Tag-File-Character-Encoding: UTF-8" in decl

    def test_empty_payload_still_produces_manifest(self) -> None:
        members = _open_members(_build())
        # manifest-sha256.txt exists even for a zero-file bag
        # (consumers don't treat absence as "no payload"; they
        # treat it as a malformed bag).
        assert "my_project/manifest-sha256.txt" in members
        # For a zero-file bag, the manifest is a single trailing
        # newline (per our serializer's "\n".join + "\n" pattern).
        assert members["my_project/manifest-sha256.txt"] == b"\n"

    def test_bag_info_includes_payload_oxum(self) -> None:
        members = _open_members(_build(files=[BagItFile("a.txt", b"hello")]))
        body = members["my_project/bag-info.txt"].decode("utf-8")
        assert "Payload-Oxum: 5.1" in body

    def test_bag_info_defaults_do_not_overwrite_caller(self) -> None:
        members = _open_members(
            _build(
                files=[BagItFile("a.txt", b"hi")],
                bag_info={"Payload-Oxum": "999.7", "Source-Organization": "Custom"},
            )
        )
        body = members["my_project/bag-info.txt"].decode("utf-8")
        assert "Payload-Oxum: 999.7" in body
        assert "Source-Organization: Custom" in body


class TestManifestIntegrity:
    def test_manifest_lines_match_actual_payload_hashes(self) -> None:
        files = [
            BagItFile("docs/a.md", b"# alpha"),
            BagItFile("docs/b.md", b"# beta"),
            BagItFile("project.json", b'{"x": 1}'),
        ]
        members = _open_members(_build(files=files))
        manifest = members["my_project/manifest-sha256.txt"].decode("utf-8")
        for f in files:
            hex_hash = hashlib.sha256(f.content).hexdigest()
            # Two-space separator per spec, forward slashes only.
            assert f"{hex_hash}  data/{f.relative_path}" in manifest
            # And the ZIP actually contains the file at the
            # expected path + with the expected content.
            assert members[f"my_project/data/{f.relative_path}"] == f.content

    def test_manifest_entries_sorted(self) -> None:
        # Inputs in reverse order — output must still be sorted
        # so repeated exports diff cleanly.
        files = [
            BagItFile("z.txt", b"z"),
            BagItFile("a.txt", b"a"),
            BagItFile("m.txt", b"m"),
        ]
        members = _open_members(_build(files=files))
        lines = [
            line
            for line in members["my_project/manifest-sha256.txt"].decode().splitlines()
            if line.strip()
        ]
        paths = [line.split("  ", 1)[1] for line in lines]
        assert paths == ["data/a.txt", "data/m.txt", "data/z.txt"]

    def test_tagmanifest_covers_all_tag_files(self) -> None:
        members = _open_members(_build(files=[BagItFile("a.txt", b"x")]))
        tag_manifest = members["my_project/tagmanifest-sha256.txt"].decode("utf-8")
        for required in ("bagit.txt", "bag-info.txt", "manifest-sha256.txt"):
            assert required in tag_manifest

    def test_tagmanifest_hashes_match_actual_tag_bytes(self) -> None:
        members = _open_members(_build(files=[BagItFile("a.txt", b"x")]))
        tag_manifest = members["my_project/tagmanifest-sha256.txt"].decode("utf-8")
        # Parse each line and verify the hash matches what we'd
        # compute over the stored bytes — catches a serializer
        # bug where the tag manifest is computed over one body
        # but a different body was written to the ZIP.
        by_hash: dict[str, str] = {}
        for line in tag_manifest.splitlines():
            if not line.strip():
                continue
            h, path = line.split("  ", 1)
            by_hash[path] = h
        for tag_path, expected_hash in by_hash.items():
            actual = hashlib.sha256(members[f"my_project/{tag_path}"]).hexdigest()
            assert actual == expected_hash


class TestDeterministicOutput:
    def test_same_input_produces_byte_identical_zip(self) -> None:
        files = [BagItFile("a.txt", b"alpha"), BagItFile("b.txt", b"beta")]
        info = {"Source-Organization": "Lodge"}
        out1 = _build(files=files, bag_info=info)
        out2 = _build(files=files, bag_info=info)
        assert out1 == out2


class TestErrorPaths:
    def test_duplicate_path_raises(self) -> None:
        with pytest.raises(ValueError, match="duplicate"):
            _build(
                files=[
                    BagItFile("dup.txt", b"a"),
                    BagItFile("dup.txt", b"b"),
                ]
            )

    def test_slug_sanitized_in_zip_paths(self) -> None:
        # A project name containing spaces + quotes shouldn't
        # produce archive paths that some OS unzipper can't
        # handle. Top-level dir must be the slug only.
        members = _open_members(_build(files=[BagItFile("x.txt", b"x")], slug='My "Study" 2026'))
        # Every member name starts with the slugified prefix.
        slug = _slugify('My "Study" 2026')
        assert all(name.startswith(f"{slug}/") for name in members)


class TestZipSlipGuard:
    """BagItFile.__post_init__ validates payload paths so a crafted
    relative_path can't land in the archive and traverse on unzip."""

    @pytest.mark.parametrize(
        "bad",
        [
            "",
            "/abs/path",
            "\\windows\\abs",
            "../escape",
            "a/../../escape",
            "ok/../../escape",
            "with\nnewline",
            "with\x00nul",
        ],
    )
    def test_rejects_unsafe_paths(self, bad: str) -> None:
        with pytest.raises(ValueError):
            BagItFile(bad, b"x")

    def test_accepts_safe_nested_paths(self) -> None:
        # A legitimate nested path with dots in segment names
        # (e.g. versioned file like v1.0.1.json) must NOT trip
        # the ".." filter — split on "/" first, then check
        # exact ".." segments.
        BagItFile("reports/v1.0.1.json", b"x")
        BagItFile("docs/nested/deep/file.md", b"y")


class TestSecurityHardening:
    def test_slug_never_contains_traversal_tokens(self) -> None:
        # Guard against a crafted project name trying to escape
        # the bag's top-level directory via ``../``.
        slug = _slugify("../../etc/passwd")
        assert "/" not in slug
        assert ".." not in slug

    def test_bag_info_crlf_is_flattened(self) -> None:
        # Values must not smuggle header injection into bag-info:
        # a CR/LF in a value would terminate the current field
        # and let a caller inject arbitrary bag-info keys. After
        # flattening the injected substring still appears, but as
        # part of the Contact-Name field's content — not as a
        # separate parseable header line.
        body = _render_bag_info({"Contact-Name": "Legit\r\nExternal-Identifier: injected"})
        # Single-line output.
        assert body.count("\n") == 1
        # The injected text sits inside the Contact-Name value;
        # no standalone header line starts with "External-".
        lines = body.splitlines()
        assert len(lines) == 1
        assert lines[0].startswith("Contact-Name:")
