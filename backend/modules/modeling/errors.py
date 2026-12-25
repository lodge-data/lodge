"""The operator-readable rejection every model lifecycle service raises."""

from __future__ import annotations


class ModelAdmissionError(ValueError):
    """A stable, operator-readable rejection with an HTTP-safe status."""

    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ModelInputsRestricted(ModelAdmissionError):
    """This reader may not open one saved entry's original inputs.

    Never raised for a refused reader or for evidence that fails verification.
    """

    def __init__(self) -> None:
        super().__init__(
            "model_inputs_restricted",
            "The model's original inputs are unavailable to this reader",
            status_code=403,
        )


class ModelInferenceError(ModelAdmissionError):
    """Stable live-inference rejection or terminal failure."""


__all__ = ["ModelAdmissionError", "ModelInferenceError", "ModelInputsRestricted"]
