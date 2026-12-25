"""Fatal relationship-target resolver failures."""


class RelationshipTargetResolutionError(RuntimeError):
    """Target state is unavailable or violates its declared window contract."""


__all__ = ["RelationshipTargetResolutionError"]
