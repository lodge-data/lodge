"""Connectors package.

The `sources` subpackage holds the new `Source` / `Stream` abstractions
and the `SourceRegistry`; the other modules (`crypto`, `dispatch`,
`google_drive`, `preview`) pre-date the refactor and continue to
coexist. Consumers should prefer `from backend.core.connectors import
sources` over reaching into the subpackage directly.
"""

from backend.core.connectors import sources

__all__ = ["sources"]
