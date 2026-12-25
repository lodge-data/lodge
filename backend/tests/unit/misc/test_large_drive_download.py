"""Large Drive imports reject changed, truncated, or cancelled source bytes."""

import hashlib
import io
from types import SimpleNamespace

import pytest

from backend.core.connectors.providers.google_drive.download import (
    download_drive_file_to,
    verify_drive_file_selection,
)


class FakeDownloader:
    chunks = [b"hello ", b"world"]

    def __init__(self, destination, request, *, chunksize):
        assert request == "request"
        assert chunksize == 8 * 1024 * 1024
        self.destination = destination
        self.pending = iter(self.chunks)
        self.index = 0

    def next_chunk(self, *, num_retries):
        assert num_retries == 3
        self.destination.write(next(self.pending))
        self.index += 1
        return None, self.index == len(self.chunks)


def _download(*, size=11, md5=None, checkpoint=lambda _count: None):
    service = SimpleNamespace(files=lambda: SimpleNamespace(get_media=lambda **_kwargs: "request"))
    output = io.BytesIO()
    digest = download_drive_file_to(
        service,
        "selected-id",
        output,
        expected_size=size,
        expected_md5=md5 or hashlib.md5(b"hello world", usedforsecurity=False).hexdigest(),
        downloader_cls=FakeDownloader,
        checkpoint=checkpoint,
    )
    return output.read(), digest


def test_download_checks_complete_source_and_rewinds():
    payload, digest = _download()
    assert payload == b"hello world"
    assert digest == hashlib.sha256(payload).hexdigest()


@pytest.mark.parametrize("size,checksum", [(12, None), (10, None), (11, "0" * 32)])
def test_download_rejects_wrong_size_or_checksum(size, checksum):
    with pytest.raises(ValueError):
        _download(size=size, md5=checksum)


def test_download_checks_for_cancellation_between_chunks():
    def cancel(count):
        if count >= 6:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        _download(checkpoint=cancel)


def test_selection_requires_unchanged_file_inside_selected_folder():
    md5 = "a" * 32
    records = {
        "file": {"id": "file", "size": "11", "md5Checksum": md5, "parents": ["child"]},
        "child": {"id": "child", "parents": ["selected"]},
    }
    service = SimpleNamespace(
        files=lambda: SimpleNamespace(
            get=lambda *, fileId, **_kw: SimpleNamespace(execute=lambda: records[fileId])
        )
    )
    verify_drive_file_selection(
        service,
        "file",
        expected_size=11,
        expected_md5=md5,
        config={"folder_ids": ["selected"]},
    )
    records["child"]["parents"] = []
    with pytest.raises(ValueError, match="no longer in the selected folders"):
        verify_drive_file_selection(
            service,
            "file",
            expected_size=11,
            expected_md5=md5,
            config={"folder_ids": ["selected"]},
        )
    records["file"]["md5Checksum"] = "b" * 32
    with pytest.raises(ValueError, match="changed during transfer"):
        verify_drive_file_selection(
            service, "file", expected_size=11, expected_md5=md5,
            config={"folder_ids": ["selected"]},
        )


def test_shared_file_without_parents_is_checked_against_selected_folder_listing():
    md5 = "a" * 32
    listings = {
        "trashed = false and 'selected' in parents": [
            {"id": "child", "mimeType": "application/vnd.google-apps.folder"}
        ],
        "trashed = false and 'child' in parents": [{"id": "file", "mimeType": "video/quicktime"}],
    }
    calls = []

    def list_files(**kwargs):
        calls.append(kwargs)
        if (
            kwargs["q"] == "trashed = false and 'selected' in parents"
            and not kwargs.get("pageToken")
        ):
            response = {"files": [], "nextPageToken": "next"}
        else:
            response = {"files": listings[kwargs["q"]]}
        return SimpleNamespace(execute=lambda: response)

    service = SimpleNamespace(
        files=lambda: SimpleNamespace(
            get=lambda **_kw: SimpleNamespace(
                execute=lambda: {"id": "file", "size": "11", "md5Checksum": md5}
            ),
            list=list_files,
        )
    )
    checkpoints = []
    verify_drive_file_selection(
        service, "file", expected_size=11, expected_md5=md5,
        config={"folder_ids": ["selected"]}, checkpoint=lambda: checkpoints.append(True),
    )
    assert len(checkpoints) == len(calls) == 3
    assert calls[1]["pageToken"] == "next"

    listings["trashed = false and 'child' in parents"] = []
    with pytest.raises(ValueError, match="no longer in the selected folders"):
        verify_drive_file_selection(
            service, "file", expected_size=11, expected_md5=md5,
            config={"folder_ids": ["selected"]},
        )
