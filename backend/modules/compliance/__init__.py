"""Compliance module — IRB / ethics / consent gates.

Covers IRB metadata + active-protocol enforcement, export-control
flags, HIPAA de-identification, FERPA access controls, consent
tracking, DLP scanning, and user export / erasure flows.
"""

from backend.modules.compliance.consent import (
    ConsentRecordError,
    has_any_revoked_consent,
    list_consents,
    record_consent,
    revoke_consent,
    revoked_document_ids,
)
from backend.modules.compliance.deidentify import (
    DeidentificationReport,
    deidentify_text,
)
from backend.modules.compliance.dlp import (
    DlpBlockedError,
    DlpScanResult,
    apply_dlp_check,
    scan_payload,
    scan_text,
)
from backend.modules.compliance.export_controls import (
    ExportClassification,
    ExportControls,
    ExportControlsError,
    assert_export_controls_cleared,
    clear_export_controls,
    get_export_controls,
    set_export_controls,
)
from backend.modules.compliance.ferpa import (
    is_ferpa_protected,
    record_disclosure,
)
from backend.modules.compliance.irb import (
    IrbMetadataError,
    assert_protocol_active,
    get_irb_metadata,
    set_irb_metadata,
)
from backend.modules.compliance.tenant_export import (
    TenantExportBundle,
    build_tenant_export,
)
from backend.modules.compliance.user_erasure import (
    EraseError,
    ErasureReport,
    erase_user_data,
    validate_heir,
)
from backend.modules.compliance.user_export import (
    UserExportBundle,
    build_user_export,
)

__all__ = [
    "TenantExportBundle",
    "build_tenant_export",
    "ConsentRecordError",
    "DeidentificationReport",
    "DlpBlockedError",
    "DlpScanResult",
    "EraseError",
    "ErasureReport",
    "ExportClassification",
    "ExportControls",
    "ExportControlsError",
    "IrbMetadataError",
    "UserExportBundle",
    "apply_dlp_check",
    "assert_export_controls_cleared",
    "assert_protocol_active",
    "build_user_export",
    "clear_export_controls",
    "deidentify_text",
    "erase_user_data",
    "get_export_controls",
    "get_irb_metadata",
    "has_any_revoked_consent",
    "is_ferpa_protected",
    "list_consents",
    "record_consent",
    "record_disclosure",
    "revoke_consent",
    "revoked_document_ids",
    "scan_payload",
    "scan_text",
    "set_export_controls",
    "set_irb_metadata",
    "validate_heir",
]
