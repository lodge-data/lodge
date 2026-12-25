import uuid
from datetime import date
from typing import Any, Literal, Optional

from pydantic import field_validator
from sqlalchemy import Column, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Session, SQLModel, Text

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

# IRB review-type categories — 45 CFR §46.104 + institutional
# conventions. ``Exempt`` = minimal-risk exempt categories;
# ``Expedited`` = minimal-risk non-exempt; ``Full Board`` = more
# than minimal risk. ``NotHumanSubjects`` is the PI's self-
# declaration for work that never hits the IRB (secondary
# analysis of fully-deidentified data, etc). ``Other`` catches
# non-US and institution-specific categories without forcing
# every reviewer to normalize.
IRBReviewType = Literal[
    "Exempt",
    "Expedited",
    "FullBoard",
    "NotHumanSubjects",
    "Other",
]

# Legal basis the participant consent was obtained under. Kept
# loose — different jurisdictions (HIPAA, FERPA, GDPR, IRB
# waivers) use different language; operators can track the
# enumerated values that apply.
ConsentBasis = Literal[
    "InformedConsent",
    "WaiverOfConsent",
    "PublicData",
    "Deidentified",
    "Other",
]


class IrbMetadata(SQLModel):
    """IRB / ethics metadata per project.

    Stored as JSONB on ``Project.irb_metadata``. Read with
    ``IrbMetadata.model_validate`` so hand-edited rows fail
    loudly. The :meth:`is_active` helper gates feature access
    via the protocol-linkage hook against the approval
    window without callers re-implementing the date math.
    """

    protocol_number: Optional[str] = Field(default=None, max_length=128)
    review_type: Optional[IRBReviewType] = None
    # Institution issuing the approval (e.g., "Univ of Example
    # IRB-A"). Distinct from Project.tenant_id which identifies
    # the Lodge customer.
    institution: Optional[str] = Field(default=None, max_length=256)
    # Primary Investigator. Stored as plain name — not FK'd to
    # users.id since PIs are frequently outside the Lodge
    # tenant (multi-institution collaborations).
    principal_investigator: Optional[str] = Field(default=None, max_length=256)
    approval_date: Optional[date] = None
    expiration_date: Optional[date] = None
    consent_basis: Optional[ConsentBasis] = None
    # Free-form operator notes — usually the protocol's short
    # title + study arm references that wouldn't fit the
    # structured fields.
    notes: Optional[str] = Field(default=None, max_length=4096)

    @field_validator("protocol_number", "institution", "principal_investigator", "notes")
    @classmethod
    def _strip_text(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    def is_active(self, *, today: Optional[date] = None) -> bool:
        """Return True iff the protocol is currently valid.

        Fail-closed on both endpoints: missing ``approval_date``
        OR missing ``expiration_date`` returns False. IRB
        approvals are always time-bounded (45 CFR §46.109(e)
        requires continuing review), so treating a forgotten
        expiration date as "open-ended approval" would be a
        compliance-gate bypass. Valid window is
        ``approval_date <= today < expiration_date``.

        ``today`` is injected for testability; production
        callers omit it so ``date.today()`` is used.
        """
        if self.approval_date is None or self.expiration_date is None:
            return False
        check_day = today if today is not None else date.today()
        if self.approval_date > check_day:
            return False
        if self.expiration_date <= check_day:
            return False
        return True


class ProjectBase(SQLModel):
    name: str = Field(max_length=512, index=True)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    owner_id: uuid.UUID = Field(foreign_key="users.id", index=True)


class Project(UUIDMixin, TimestampMixin, TenantMixin, ProjectBase, table=True):
    __tablename__ = "projects"

    # Nullable — legacy projects pre-dating 11.8 have no IRB
    # metadata; the compliance-gate helpers treat missing
    # metadata as "unregulated" and skip enforcement. Populated
    # via set_irb_metadata in backend/modules/compliance/irb.py.
    irb_metadata: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )

    # Hosts sandboxed agent code may reach without an operator prompt.
    # Nullable — most projects have none, and empty means "ask the
    # operator" for an attended run and "refuse" for a scheduled one.
    # Read via backend/core/sandbox/egress_policy.py.
    egress_allowed_hosts: Optional[list[str]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )

    # Export-controls classification (ITAR / EAR / other).
    # Nullable — legacy projects and domestic-only projects have no
    # classification; the gate treats missing metadata as
    # unrestricted. Shape validated via :class:`ExportControls` in
    # backend/modules/compliance/export_controls.py.
    export_controls: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )

    # FERPA (20 U.S.C. §1232g) protection flag. When True,
    # every content-bearing read against this project emits a
    # ``ferpa.disclosure`` event into the hash-chained audit log —
    # the distinctive compliance requirement for educational
    # student-record handling. Access control itself is the same
    # owner-or-admin / project-member check as an unprotected
    # project; FERPA's added weight is the disclosure-logging
    # trail, not stricter authorization.
    ferpa_protected: bool = Field(default=False)
    # Whether document extraction writes straight into the graph (``off``) or
    # is held as a pending ``ontology_extraction_reviews`` row until a reviewer
    # accepts it (``hold``). Read via
    # backend/modules/ontology/extraction_review/settings.py.
    extraction_review_mode: str = Field(
        default="off",
        sa_column=Column(String(16), nullable=False, server_default="off"),
    )
    active_entity_graph_revision_id: Optional[uuid.UUID] = Field(default=None, index=True)


class ProjectCreate(SQLModel):
    name: str = Field(min_length=1, max_length=512)
    description: Optional[str] = Field(default=None, max_length=4096)

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be empty")
        return v


class ProjectRead(SQLModel):
    id: uuid.UUID
    name: str
    description: Optional[str]
    owner_id: uuid.UUID
    tenant_id: Optional[uuid.UUID] = None
    role: Optional[Literal["member", "admin"]] = None
    effective_capabilities: list[str] = Field(default_factory=list)
    # Exposed so the project-detail endpoint surfaces IRB status
    # in one round-trip; the admin UI colors the project card
    # based on ``is_active`` computed on the client.
    irb_metadata: Optional[dict[str, Any]] = None
    # FERPA protection flag. Displayed on project cards
    # as a "FERPA" badge; the actual disclosure logging happens
    # server-side regardless of whether the client surfaces it.
    ferpa_protected: bool = False
    active_entity_graph_revision_id: Optional[uuid.UUID] = None


def get_project_tenant_id(session: Session, project_id: uuid.UUID) -> Optional[uuid.UUID]:
    """Return ``Project.tenant_id`` for ``project_id`` or ``None`` when the
    row is missing. Canonical source of tenancy for any object owned by
    a project — bind child rows to this rather than the actor contextvar."""
    project_row = session.get(Project, project_id)
    return project_row.tenant_id if project_row is not None else None
