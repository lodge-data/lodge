"""Cross-stack drift test for the outgoing-citations endpoint.

``GET /api/assets/{kind}/{id}/citations`` accepts
``?direction=outgoing&emitter_kind=...`` query params so the cite
button's "Your citations" panel can fetch only the citations the
user has authored from a given asset. Every backend ``AssetKind``
that exists must be queryable through that endpoint — adding a kind
to the registry without including it in this coverage list would be
silent drift: the endpoint would 422 for that kind path-param and
the cite-button panel would render empty without any error.

This test enforces a positive coverage check on the FastAPI path
parameter: every ``AssetKind`` value must successfully decode as a
valid ``kind`` enum on the route, with no kind silently rejected by
pydantic's param validation.
"""

from __future__ import annotations

import inspect
import typing

import pytest

from backend.modules.assets.types import AssetKind

pytestmark = pytest.mark.unit


def test_every_asset_kind_is_a_valid_query_target() -> None:
    """Every AssetKind enum value must be acceptable on the endpoint's
    ``kind`` path parameter. This guards against a kind being added
    to the enum without the endpoint also recognizing it (e.g., when
    the param type drifted to a narrower Literal/Enum subset)."""
    from backend.api.asset_lineage import get_asset_citations

    # Use ``typing.get_type_hints`` so PEP 563 (``from __future__ import
    # annotations``) lazy string annotations are resolved into the real
    # type objects. Plain ``__annotations__`` returns strings under
    # __future__ annotations and would fail the identity check below.
    hints = typing.get_type_hints(get_asset_citations)
    assert "kind" in hints, (
        "get_asset_citations dropped its `kind` annotation — the "
        "endpoint can't validate AssetKind path params without it."
    )
    declared_type = hints["kind"]
    # The endpoint declares ``kind: AssetKind`` directly, which makes
    # FastAPI route every AssetKind value through pydantic decoding.
    # Any narrowing here (e.g., to a Literal subset) would silently
    # exclude kinds from the endpoint without surfacing as an error
    # at write time; this assertion catches that drift.
    assert declared_type is AssetKind, (
        f"get_asset_citations.kind is typed as {declared_type!r}; "
        "expected the full AssetKind enum. Narrowing the type drops "
        "kinds from the endpoint surface silently."
    )


def test_direction_param_accepts_only_canonical_values() -> None:
    """The ``direction`` query param has a regex constraint —
    ``incoming|outgoing`` only. Any other value (or a typo) must
    422 at the framework boundary rather than be silently treated
    as "no filter". Asserting the constraint is in place prevents
    a future refactor from accidentally widening it."""
    from backend.api.asset_lineage import get_asset_citations

    # FastAPI stashes Query params in the function's defaults; inspect
    # the default for ``direction`` to find the regex constraint.
    sig = inspect.signature(get_asset_citations)
    direction_param = sig.parameters.get("direction")
    assert direction_param is not None, (
        "get_asset_citations is missing the ``direction`` parameter."
    )
    default = direction_param.default
    # FastAPI's Query() returns a FieldInfo whose metadata carries the
    # pattern. Tolerate either ``.pattern`` (older FastAPI) or
    # ``.metadata`` (newer); the value just needs to constrain to
    # the two literals.
    pattern = getattr(default, "regex", None) or getattr(default, "pattern", None)
    if pattern is None:
        # Fall back to metadata scan on newer pydantic.
        meta = getattr(default, "metadata", ())
        for entry in meta:
            pat = getattr(entry, "pattern", None)
            if pat is not None:
                pattern = pat
                break
    assert pattern is not None, (
        "``direction`` query param is missing its regex constraint. "
        "Without it the endpoint silently accepts garbage values."
    )
    assert "incoming" in pattern and "outgoing" in pattern, (
        f"direction regex {pattern!r} doesn't include both canonical "
        "values; the cite-button panel relies on these names."
    )
