"""Managed-pipeline service exception contracts."""

from __future__ import annotations


class ManagedPipelineValidationError(ValueError):
    """Raised when a definition graph or typed node/trigger config is invalid."""


class ManagedPipelinePermissionError(ManagedPipelineValidationError):
    """Raised when the caller lacks the authority a definition write needs.

    A validation subclass so every existing handler still refuses the write;
    the HTTP layer maps it to 403.
    """


class ManagedPipelineAccessRefreshing(RuntimeError):
    """Raised when a step's tables are hidden only until their classification is known.

    A table that was just written is held from other transactions until the
    access worker classifies it. That is a wait, not a missing input, so the
    step holds instead of failing.
    """

    def __init__(self, message: str = "Access to a table this step uses is still being classified"):
        super().__init__(message)


class ManagedPipelineSealRefused(ManagedPipelineValidationError):
    """Raised when access control refuses the read that seals a step's outputs.

    Inside the transaction that wrote the outputs, the refusal can come from
    that write's own pending reclassification, so the dispatcher holds the step
    and seals it on a later advance. A refusal on that later seal is real.
    """


class ManagedPipelineSnapshotRefused(ManagedPipelineValidationError):
    """Raised when access control refuses a saved receipt's content to its reader.

    A record hold refuses it the same way a missing grant does; a dispatcher
    that can tell the two apart waits out the first.
    """


class ManagedPipelineModelEvidenceLost(ManagedPipelineValidationError):
    """Raised when saved model inputs can no longer be verified, for any reader.

    A table snapshot that carried no row evidence stops being provable once a
    later snapshot replaces it. That is not a permission refusal: a step that
    meant to reuse the model can produce a verifiable one instead.
    """


class ManagedPipelineNotFoundError(LookupError):
    """Raised when a requested managed-pipeline row is absent or out of scope."""


class ManagedPipelineEditorRequiredError(ManagedPipelineNotFoundError):
    """Raised when the caller can see a pipeline its editor list excludes them from.

    A not-found subclass so every existing handler still refuses the write;
    the HTTP layer maps it to 403 with this message, because the caller can
    already open the pipeline and deserves the real reason.
    """


class ManagedPipelineConflictError(ValueError):
    """Raised when a write conflicts with an existing managed-pipeline row.

    ``error_code`` marks a conflict the user fixes in settings (see
    ``backend.core.jobs.failure_codes``), so the step's failure record keeps it.
    """

    def __init__(self, message: str = "", *, error_code: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code


__all__ = [
    "ManagedPipelineConflictError",
    "ManagedPipelineEditorRequiredError",
    "ManagedPipelineModelEvidenceLost",
    "ManagedPipelineNotFoundError",
    "ManagedPipelinePermissionError",
    "ManagedPipelineValidationError",
]
