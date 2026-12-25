"""Archival-bundle exporters.

BagIt (RFC 8493) is the only format today — the research-preservation
endpoint repackages a project's metadata, publications, reports, and
DMP into a standards-compliant bag that institutional archives
(ICPSR, Dataverse, institutional repositories) can accept directly.
"""

from backend.modules.archive.bagit import (
    BagItBundle,
    BagItFile,
    build_bagit_zip,
    gather_project_bag,
)

__all__ = [
    "BagItBundle",
    "BagItFile",
    "build_bagit_zip",
    "gather_project_bag",
]
