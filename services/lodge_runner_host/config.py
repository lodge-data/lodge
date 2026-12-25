"""Runner host configuration: token loading, label environments, and validation."""

from __future__ import annotations

import os
import re
import shutil
import stat
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

TOKEN_ENV_VAR = "LODGE_RUNNER_TOKEN"
_TOKEN_RE = re.compile(r"^lmr_[0-9a-f]{48}$")
_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_LOCAL_HTTP_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
DEFAULT_MAX_ARCHIVE_BYTES = 8 * 1024**3
DEFAULT_MAX_ARCHIVE_MEMBERS = 100_000


class ConfigError(Exception):
    """Invalid runner host configuration; the message is safe to print."""


@dataclass(frozen=True)
class RetryPolicy:
    """Bounded, jittered exponential backoff for one Lodge call."""

    attempts: int = 6
    base_seconds: float = 1.0
    max_seconds: float = 30.0


@dataclass(frozen=True)
class HostConfig:
    base_url: str
    token: str = field(repr=False)
    environments: dict[str, Path]
    workdir: Path
    inference_config: Path | None = None
    idle_initial_seconds: float = 2.0
    idle_max_seconds: float = 30.0
    once: bool = False
    gpu_lock_file: Path | None = None
    min_free_gpu_memory_mib: int = 0
    terminate_grace_seconds: float = 30.0
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    download_chunk_bytes: int = 1024 * 1024
    max_archive_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES
    max_archive_members: int = DEFAULT_MAX_ARCHIVE_MEMBERS
    #: A trained bundle is uploaded in parts of this size (Lodge limits one request to 50 MiB).
    bundle_part_bytes: int = 32 * 1024 * 1024
    process_poll_seconds: float = 0.2
    connect_timeout_seconds: float = 10.0
    read_timeout_seconds: float = 60.0

    def __post_init__(self) -> None:
        if self.min_free_gpu_memory_mib < 0:
            raise ConfigError("minimum free GPU memory must be non-negative")
        if self.min_free_gpu_memory_mib and self.gpu_lock_file is None:
            raise ConfigError("a GPU memory check requires --gpu-lock-file")

    @property
    def labels(self) -> list[str]:
        return sorted(self.environments)

    @property
    def runs_dir(self) -> Path:
        return self.workdir / "runs"


def validate_base_url(url: str) -> str:
    """Require an https origin (http only for loopback) without credentials."""
    parts = urlsplit(url.strip())
    if parts.scheme not in {"https", "http"} or not parts.hostname:
        raise ConfigError("--url must be an absolute http(s) URL such as https://lodge.example.com")
    if parts.scheme == "http" and parts.hostname not in _LOCAL_HTTP_HOSTS:
        raise ConfigError("--url must use https (plain http is only allowed for localhost)")
    if parts.username or parts.password:
        raise ConfigError("--url must not contain credentials")
    if parts.query or parts.fragment or parts.path not in {"", "/"}:
        raise ConfigError("--url must be the Lodge origin without a path, query, or fragment")
    return f"{parts.scheme}://{parts.netloc}"


def validate_token(token: str, source: str) -> str:
    token = token.strip()
    if not _TOKEN_RE.fullmatch(token):
        raise ConfigError(f"the runner token from {source} is not a valid lmr_ token")
    return token


def read_token_file(path: Path) -> str:
    """Read the token from a file that only its owner can read."""
    try:
        info = path.stat()
    except OSError as exc:
        raise ConfigError(f"cannot read --token-file {path}: {exc.strerror}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ConfigError(f"--token-file {path} is not a regular file")
    if info.st_mode & 0o077:
        raise ConfigError(
            f"refusing to start: --token-file {path} is readable or writable by group or "
            f"others (mode {stat.S_IMODE(info.st_mode):04o}); run `chmod 600 {path}`"
        )
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read --token-file {path}: {exc}") from exc
    return validate_token(content, f"--token-file {path}")


def load_token(token_file: Path | None, environ: dict[str, str]) -> str:
    """Resolve the token from exactly one of --token-file or the environment."""
    env_value = environ.get(TOKEN_ENV_VAR)
    if token_file is not None and env_value:
        raise ConfigError(f"set either --token-file or {TOKEN_ENV_VAR}, not both")
    if token_file is not None:
        return read_token_file(token_file)
    if env_value:
        return validate_token(env_value, TOKEN_ENV_VAR)
    raise ConfigError(f"a runner token is required: pass --token-file or set {TOKEN_ENV_VAR}")


def parse_environments(labels: list[str], env_pairs: list[str]) -> dict[str, Path]:
    """Pair every --label with exactly one --env <label>=<python executable>."""
    if not labels:
        raise ConfigError("at least one --label is required")
    for label in labels:
        if not _LABEL_RE.fullmatch(label):
            raise ConfigError(
                f"invalid --label {label!r}: use 1-64 lowercase characters [a-z0-9_.-], "
                "starting with a letter or digit"
            )
    if len(set(labels)) != len(labels):
        raise ConfigError("each --label may be given only once")
    environments: dict[str, Path] = {}
    for pair in env_pairs:
        label, sep, executable = pair.partition("=")
        if not sep or not label or not executable:
            raise ConfigError(f"invalid --env {pair!r}: expected <label>=<python executable>")
        if label in environments:
            raise ConfigError(f"--env given more than once for label {label!r}")
        environments[label] = _validate_executable(label, Path(executable))
    missing_env = sorted(set(labels) - set(environments))
    if missing_env:
        raise ConfigError(f"no --env given for label(s): {', '.join(missing_env)}")
    missing_label = sorted(set(environments) - set(labels))
    if missing_label:
        raise ConfigError(f"--env given for label(s) without --label: {', '.join(missing_label)}")
    return environments


def _validate_executable(label: str, path: Path) -> Path:
    if not path.is_absolute():
        if len(path.parts) == 1:
            found = shutil.which(str(path))
            if found is None:
                raise ConfigError(f"--env {label}: python executable not found on PATH: {path}")
            path = Path(found)
        path = path.absolute()
    if not path.is_file():
        raise ConfigError(f"--env {label}: python executable does not exist: {path}")
    if not os.access(path, os.X_OK):
        raise ConfigError(f"--env {label}: python executable is not executable: {path}")
    return path


def prepare_workdir(workdir: Path) -> Path:
    """Create the work directory (owner-only) and return its absolute path."""
    workdir = workdir.expanduser().absolute()
    try:
        workdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise ConfigError(f"cannot create --workdir {workdir}: {exc.strerror}") from exc
    if not workdir.is_dir():
        raise ConfigError(f"--workdir {workdir} is not a directory")
    if not os.access(workdir, os.W_OK | os.X_OK):
        raise ConfigError(f"--workdir {workdir} is not writable")
    return workdir


def validate_idle_max(value: float) -> float:
    if value < 2.0:
        raise ConfigError("--idle-max-seconds must be at least 2")
    return value
