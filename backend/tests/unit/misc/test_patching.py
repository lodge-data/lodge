from __future__ import annotations

from dataclasses import dataclass

from backend.core.patches.json_patch import apply_patch


@dataclass
class PatchTarget:
    public_name: str = "old"
    admin_only: bool = False


def test_apply_patch_sets_allowed_fields_only():
    target = PatchTarget()

    apply_patch(
        target,
        {"public_name": "new", "admin_only": True, "missing": "ignored"},
        allowed_fields={"public_name"},
    )

    assert target.public_name == "new"
    assert target.admin_only is False
    assert not hasattr(target, "missing")
