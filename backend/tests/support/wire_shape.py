"""Prove a response model sends exactly the body its handler returns."""

from __future__ import annotations

import json
from typing import Any

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel

from backend.api.public_apps.caching import payload_encoder


def assert_wire_unchanged(model: type[BaseModel], payload: Any) -> None:
    """No field of ``payload`` is dropped, added, renamed or written differently.

    ``payload_encoder`` validates and dumps through the model as FastAPI does.
    """

    served = json.loads(payload_encoder(model)(payload))
    assert served == json.loads(json.dumps(jsonable_encoder(payload)))
