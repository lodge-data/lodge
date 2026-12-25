"""Purpose-specific refusal to disclose a committed resolution result."""

from fastapi import HTTPException


class ModelResultWithheld(HTTPException):
    """Original model or input evidence is unavailable to this result's current reader."""
