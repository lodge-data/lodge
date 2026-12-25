"""Data Management Plan generators.

Renders grant-agency-required DMP templates from project metadata so
PIs don't have to hand-author them from scratch each submission.

Two agencies currently implemented:

- **NSF DMP** (PAPPG Chapter II.C.2.j, five sections)
- **NIH DMSP** (NOT-OD-21-013, six elements, effective 2023-01-25)

Both share one :class:`DmpContext` gathered from project state; each
agency has its own renderer whose only job is arranging that data
into agency-specific prose and section order.
"""

from backend.modules.dmp.context import (
    TODO_MARK,
    DmpContext,
    DmpPublication,
    gather_dmp_context,
)
from backend.modules.dmp.nih import render_nih_dmsp_markdown
from backend.modules.dmp.nsf import render_nsf_dmp_markdown

__all__ = [
    "DmpContext",
    "DmpPublication",
    "TODO_MARK",
    "gather_dmp_context",
    "render_nih_dmsp_markdown",
    "render_nsf_dmp_markdown",
]
