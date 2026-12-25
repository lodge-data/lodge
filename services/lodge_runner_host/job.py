"""Process one claimed run: download, extract, execute, upload, complete."""

from __future__ import annotations

import signal
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .archive import ArchiveLimits, UnsafeArchiveError, extract_bundle
from .claim import (
    Lease,
    RunManifest,
    check_inputs_match_spec,
    local_input_name,
    parse_lease,
    parse_run_manifest,
    write_local_manifest,
)
from .client import LodgeClient
from .config import HostConfig
from .download import download
from .errors import (
    DownloadError,
    LeaseLost,
    LodgeRequestError,
    LodgeUnauthorized,
    LodgeUnavailable,
    PreparationError,
    ProtocolError,
    RunAborted,
)
from .execution import TIMEOUT, child_environment, run_entrypoint
from .fsutil import check_bundle_disk, fresh_directory, remove_tree
from .heartbeat import Heartbeat, ProgressState, RunSignals
from .logs import get_logger
from .outputs import RUN_LOG_FILENAME, OutputError, OutputUploader
from .overlay import apply_overlay
from .spec import ModelSpec, ModelSpecError, load_model_spec

log = get_logger(__name__)

MAX_ERROR_MESSAGE_CHARS = 20000
SHUTDOWN_MESSAGE = "runner host shutting down"
CANCELLED_MESSAGE = "cancelled at the request of Lodge"
_TRUNCATION_NOTE = (
    "[truncated to the 20000-character limit; the full text is in the runner host log]\n"
)


@dataclass(frozen=True)
class Outcome:
    status: str  # succeeded | failed | cancelled | lease_lost
    result_manifest: dict[str, Any] | None = None
    error_message: str | None = None


def failed(message: str) -> Outcome:
    return Outcome("failed", error_message=message)


def fit_error_message(message: str) -> str:
    """Keep the end of an over-long message (the most recent output) with a visible note."""
    if len(message) <= MAX_ERROR_MESSAGE_CHARS:
        return message
    keep = MAX_ERROR_MESSAGE_CHARS - len(_TRUNCATION_NOTE)
    return _TRUNCATION_NOTE + message[-keep:]


def _format_seconds(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def exit_failure_message(exit_code: int, stderr_tail: tuple[str, ...]) -> str:
    message = f"entrypoint exited with code {exit_code}"
    if exit_code < 0:
        try:
            message += f" (killed by {signal.Signals(-exit_code).name})"
        except ValueError:
            pass
    if stderr_tail:
        message += f"\nlast {len(stderr_tail)} lines of stderr:\n" + "\n".join(stderr_tail)
    return message


class JobRunner:
    def __init__(
        self,
        config: HostConfig,
        client: LodgeClient,
        shutdown: threading.Event,
        environ: Mapping[str, str],
    ) -> None:
        self._config = config
        self._client = client
        self._shutdown = shutdown
        self._environ = environ

    def run(self, body: dict[str, Any]) -> None:
        """Handle one claim end to end. Never raises; the run dir is always removed."""
        try:
            lease = parse_lease(body)
        except ProtocolError as exc:
            log.error("claim response is unusable, cannot report on it: %s", exc)
            return
        run_dir = self._config.runs_dir / lease.run_id
        signals = RunSignals(self._shutdown)
        progress = ProgressState("downloading")
        heartbeat = Heartbeat(
            self._client,
            lease.run_id,
            lease.lease_token,
            lease.heartbeat_interval_seconds,
            progress,
            signals,
        )
        log.info("run %s claimed", lease.run_id)
        heartbeat.start()
        try:
            outcome = self._attempt(body, lease, run_dir, signals, progress)
        finally:
            heartbeat.stop()
            heartbeat.flush_metrics()
            remove_tree(run_dir)
        self._report(lease, signals, outcome)

    def _attempt(
        self,
        body: dict[str, Any],
        lease: Lease,
        run_dir: Path,
        signals: RunSignals,
        progress: ProgressState,
    ) -> Outcome:
        try:
            return self._execute(body, lease, run_dir, signals, progress)
        except RunAborted as exc:
            return self._aborted(exc.reason)
        except LeaseLost as exc:
            log.warning("run %s: %s", lease.run_id, exc)
            return Outcome("lease_lost")
        except (PreparationError, DownloadError) as exc:
            log.error("run %s: %s", lease.run_id, exc)
            return failed(str(exc))
        except Exception as exc:
            log.exception("run %s: unexpected runner host error", lease.run_id)
            return failed(f"runner host internal error: {type(exc).__name__}: {exc}")

    @staticmethod
    def _aborted(reason: str) -> Outcome:
        if reason == RunAborted.LEASE_LOST:
            return Outcome("lease_lost")
        if reason == RunAborted.CANCELLED:
            return Outcome("cancelled", error_message=CANCELLED_MESSAGE)
        return failed(SHUTDOWN_MESSAGE)

    def _execute(
        self,
        body: dict[str, Any],
        lease: Lease,
        run_dir: Path,
        signals: RunSignals,
        progress: ProgressState,
    ) -> Outcome:
        fresh_directory(run_dir)
        manifest = parse_run_manifest(body, lease)
        python = self._config.environments.get(manifest.runner_label)
        if python is None:
            raise PreparationError(
                f"runner label {manifest.runner_label!r} is not configured on this host"
            )
        bundle_dir = self._prepare_bundle(manifest, run_dir, signals, progress)
        self._apply_overlay(manifest, bundle_dir, run_dir, signals, progress)
        spec = self._load_spec(bundle_dir, manifest)
        entrypoint = spec.command_for(manifest.run_kind)
        if entrypoint is None:
            raise PreparationError(
                f"the bundle's lodge-model.json defines no entrypoint for {manifest.run_kind}"
            )
        input_paths = self._download_inputs(manifest, run_dir, signals, progress)
        out_dir = run_dir / "out"
        out_dir.mkdir(mode=0o700)
        manifest_path = run_dir / "manifest.json"
        write_local_manifest(manifest, bundle_dir, input_paths, out_dir, manifest_path)
        signals.checkpoint()
        progress.set_phase("running")
        command = [
            str(python),
            *entrypoint[1:],
            "--manifest",
            str(manifest_path),
            "--out",
            str(out_dir),
        ]
        log.info("run %s: starting entrypoint %s", lease.run_id, command)
        result = run_entrypoint(
            command,
            cwd=bundle_dir,
            env=child_environment(self._environ),
            max_runtime_seconds=manifest.max_runtime_seconds,
            grace_seconds=self._config.terminate_grace_seconds,
            poll_seconds=self._config.process_poll_seconds,
            stop_reason=signals.reason,
            on_progress=progress.apply,
            console_log=run_dir / RUN_LOG_FILENAME,
        )
        uploader = OutputUploader(self._client, lease)
        if result.stop_reason != RunAborted.LEASE_LOST:
            uploader.run_log(run_dir / RUN_LOG_FILENAME)
        if result.stop_reason == TIMEOUT:
            limit = _format_seconds(manifest.max_runtime_seconds)
            return failed(f"exceeded max runtime of {limit} seconds")
        if result.stop_reason is not None:
            raise RunAborted(result.stop_reason)
        if result.exit_code != 0:
            return failed(exit_failure_message(result.exit_code or 0, result.stderr_tail))
        signals.checkpoint()
        progress.set_phase("uploading")
        try:
            if manifest.run_kind == "evaluate":
                report = uploader.evaluation(manifest, out_dir)
            elif manifest.run_kind == "train":
                report = uploader.training(manifest, out_dir, self._config.bundle_part_bytes)
            else:
                report = uploader.predictions(manifest, out_dir)
        except OutputError as exc:
            return failed(str(exc))
        return Outcome("succeeded", result_manifest=report)

    def _fetch(
        self,
        url: str,
        dest: Path,
        size: int,
        sha256: str | None,
        label: str,
        signals: RunSignals,
        progress: ProgressState,
    ) -> None:
        def on_progress(done: int, total: int) -> None:
            percent = 100.0 * done / total if total else 100.0
            progress.apply({"percent": percent, "message": f"downloading {label}"})

        progress.set_phase("downloading", f"downloading {label}")
        download(
            self._client,
            url,
            dest,
            expected_size=size,
            expected_sha256=sha256,
            chunk_bytes=self._config.download_chunk_bytes,
            label=label,
            should_abort=signals.checkpoint,
            on_progress=on_progress,
        )

    def _prepare_bundle(
        self, manifest: RunManifest, run_dir: Path, signals: RunSignals, progress: ProgressState
    ) -> Path:
        archive_path = run_dir / f"bundle.{manifest.artifact_format}"
        check_bundle_disk(
            manifest.artifact_size_bytes, manifest.artifact_extracted_bytes, archive_path
        )
        self._fetch(
            manifest.artifact_url,
            archive_path,
            manifest.artifact_size_bytes,
            manifest.artifact_sha256,
            "bundle",
            signals,
            progress,
        )
        signals.checkpoint()
        progress.set_phase("extracting")
        bundle_dir = run_dir / "bundle"
        limits = ArchiveLimits(
            max_total_bytes=self._config.max_archive_bytes,
            max_members=self._config.max_archive_members,
        )
        try:
            extract_bundle(archive_path, manifest.artifact_format, bundle_dir, limits)
        except UnsafeArchiveError as exc:
            raise PreparationError(f"bundle archive rejected: {exc}") from exc
        archive_path.unlink()
        return bundle_dir

    def _apply_overlay(
        self,
        manifest: RunManifest,
        bundle_dir: Path,
        run_dir: Path,
        signals: RunSignals,
        progress: ProgressState,
    ) -> None:
        if manifest.overlay is None:
            return
        overlay_file = run_dir / "source-overlay.json"
        self._fetch(
            manifest.overlay.url,
            overlay_file,
            manifest.overlay.size_bytes,
            manifest.overlay.sha256,
            "draft source",
            signals,
            progress,
        )
        signals.checkpoint()
        apply_overlay(bundle_dir, overlay_file)
        overlay_file.unlink()

    @staticmethod
    def _load_spec(bundle_dir: Path, manifest: RunManifest) -> ModelSpec:
        try:
            spec = load_model_spec(bundle_dir)
        except ModelSpecError as exc:
            raise PreparationError(f"invalid bundle: {exc}") from exc
        check_inputs_match_spec(manifest, spec.inputs)
        return spec

    def _download_inputs(
        self, manifest: RunManifest, run_dir: Path, signals: RunSignals, progress: ProgressState
    ) -> dict[int, Path]:
        inputs_dir = run_dir / "inputs"
        inputs_dir.mkdir(mode=0o700)
        paths: dict[int, Path] = {}
        for item in manifest.inputs:
            path = inputs_dir / local_input_name(item)
            label = f"input {item.role!r}"
            self._fetch(item.url, path, item.size_bytes, item.sha256, label, signals, progress)
            paths[item.index] = path
        return paths

    def _report(self, lease: Lease, signals: RunSignals, outcome: Outcome) -> None:
        if outcome.status == "lease_lost" or signals.lease_lost.is_set():
            log.warning("run %s: lease lost; not completing", lease.run_id)
            return
        self._complete(lease, outcome)

    def _complete(self, lease: Lease, outcome: Outcome) -> None:
        message = fit_error_message(outcome.error_message) if outcome.error_message else None
        log.info("run %s: completing as %s", lease.run_id, outcome.status)
        try:
            self._client.complete(
                lease.run_id, lease.lease_token, outcome.status, outcome.result_manifest, message
            )
        except LeaseLost as exc:
            log.warning("run %s: completion refused (%s)", lease.run_id, exc)
        except LodgeRequestError as exc:
            log.error("run %s: completion rejected: %s", lease.run_id, exc)
            if outcome.status == "succeeded" and exc.status_code == 422:
                self._complete(lease, failed(f"Lodge rejected the result manifest: {exc.message}"))
        except (LodgeUnavailable, LodgeUnauthorized, ProtocolError) as exc:
            log.error("run %s: could not complete: %s", lease.run_id, exc)
        else:
            log.info("run %s: completed as %s", lease.run_id, outcome.status)
