"""Build generator fixtures from the three real mutation response declarations."""

import argparse
import json
from pathlib import Path
from typing import Annotated

from pydantic import Field, TypeAdapter

from backend.api.admin_entity.resolution_review_disclosure import (
    AcceptedResolutionReview,
    CommittedResolutionReview,
    RejectedResolutionReview,
    SpecializedResolutionReview,
)


def review_fixture() -> dict:
    spec = {
        "openapi": "3.1.0",
        "info": {"title": "Review response SDK contract fixture", "version": "1.0"},
        "paths": {},
        "components": {"schemas": {}},
    }
    for action, model in (
        ("accept", AcceptedResolutionReview),
        ("reject", RejectedResolutionReview),
        ("specialize", SpecializedResolutionReview),
    ):
        adapter = TypeAdapter(
            Annotated[model | CommittedResolutionReview, Field(discriminator="type")]
        )
        schema = adapter.json_schema(
            mode="serialization", ref_template="#/components/schemas/{model}"
        )
        spec["components"]["schemas"].update(schema.pop("$defs"))
        spec["paths"][f"/proof/{action}"] = {
            "post": {
                "operationId": f"{action}ResolutionDecision",
                "tags": ["resolution"],
                "responses": {
                    "200": {
                        "description": "Actual review result or committed action receipt",
                        "content": {"application/json": {"schema": schema}},
                    }
                },
            }
        }
    return spec


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(review_fixture(), indent=2) + "\n")
