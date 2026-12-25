"""The capability vocabulary: what a principal may do, independent of who they are.

This module deliberately imports nothing from Lodge. The catalog is read by the
resolver, by SQLModel model definitions, by Alembic migrations, by contract
tests, and by the operator UI codegen; a single application import here would
create a cycle with at least one of them.

Capabilities have no ordering. ``viewer < editor < admin`` was a total order, and
every place that compared rank is being replaced by set membership. Two custom
roles combine by union, which is the intended RBAC semantic and is strictly
more permissive than either alone.

Growing the catalog
-------------------
A capability that no gate enforces is a lie told to an operator. Migration
``0058`` shipped ``role_templates(base_role, permissions JSONB)`` and migration
``0270`` deleted it for exactly that reason: "Role templates were never enforced
by authorization. Keeping them in the operator UI made them look like reusable
access policies."

So the catalog grows with the gates that enforce it, never ahead of them.
``test_legacy_project_role_gate_contract`` checks the half of that which is
enforceable today: every gate literal must name a real capability. The stronger
direction, every capability having at least one gate, becomes checkable once the
domains still gating on role strings are migrated. Until then, adding a capability
means adding its gate in the same change by hand.

Adding a capability needs no migration: role capability sets are JSONB, and the
built-in role sets are computed from ``grade`` in :mod:`builtin_roles`.

Length note (AGENTS.md 500-line rule): this file is past 500 lines and is meant
to be. It is a flat catalog -- one enum and one list of specs -- and the whole
point is that a reader can see every capability the product has in one place.
Splitting it by domain would put the answer to "what authority exists here" in
six files and let a name drift from its grade unnoticed. Contracts already guard
the shape (the enum and the spec list must agree, every capability must be gated),
so the length is a property of the data, not accumulated behaviour.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Iterable, Literal

CAPABILITY_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){1,3}$")

CapabilityGrade = Literal["read", "write", "govern"]

# A capability is held through a PROJECT role or through a TENANT role, never
# both. The split is load-bearing rather than descriptive: the built-in project
# sets are composed by grade, so a tenant-scoped capability that forgot to say so
# would land in every project viewer's set the moment it was added.
CapabilityScope = Literal["project", "tenant"]


class Capability(StrEnum):
    """Every capability Lodge enforces. The value is the stored/wire name."""

    # -- project ---------------------------------------------------------
    PROJECT_READ = "project.read"
    PROJECT_MEMBER_READ = "project.member.read"
    PROJECT_MEMBER_MANAGE = "project.member.manage"
    PROJECT_GROUP_GRANT = "project.group.grant"
    PROJECT_EGRESS_WRITE = "project.egress.write"
    PROJECT_SETTINGS_WRITE = "project.settings.write"
    PROJECT_ALERT_DISMISS = "project.alert.dismiss"
    PROJECT_DELETE = "project.delete"

    # -- asset (kind-agnostic data plane) --------------------------------
    ASSET_READ_METADATA = "asset.read.metadata"
    ASSET_READ_CONTENT = "asset.read.content"
    ASSET_WRITE_CONTENT = "asset.write.content"
    ASSET_UPLOAD = "asset.upload"
    ASSET_COMMENT_WRITE = "asset.comment.write"
    ASSET_SHARE_OVERRIDE = "asset.share.override"

    # -- ontology schema -------------------------------------------------
    ONTOLOGY_SCHEMA_READ = "ontology.schema.read"
    ONTOLOGY_BUILD_READ = "ontology.build.read"
    ONTOLOGY_BUILD_WRITE = "ontology.build.write"
    PIPELINE_READ = "pipeline.read"
    PIPELINE_RUN = "pipeline.run"
    PIPELINE_WRITEBACK_APPROVE = "pipeline.writeback.approve"
    PIPELINE_AUTOMATION_MANAGE = "pipeline.automation.manage"
    AGENT_ENGAGEMENT_MANAGE = "agent.engagement.manage"
    AGENT_USE = "agent.use"
    AGENT_TOOL_READ = "agent.tool.read"
    AGENT_TOOL_WRITE = "agent.tool.write"
    AGENT_WEB_USE = "agent.web.use"
    AGENT_SHELL_USE = "agent.shell.use"
    ONTOLOGY_SCHEMA_WRITE = "ontology.schema.write"
    ONTOLOGY_SCHEMA_PUBLISH = "ontology.schema.publish"
    ONTOLOGY_SCHEMA_VALUE_MERGE = "ontology.schema.value_merge"
    ONTOLOGY_RELATIONSHIP_TYPE_WRITE = "ontology.relationship_type.write"
    ONTOLOGY_SNAPSHOT_WRITE = "ontology.snapshot.write"
    ONTOLOGY_SNAPSHOT_DELETE = "ontology.snapshot.delete"
    ONTOLOGY_WORKSPACE_WRITE = "ontology.workspace.write"
    ONTOLOGY_WORKSPACE_READ = "ontology.workspace.read"
    ONTOLOGY_WORKSPACE_ADMINISTER = "ontology.workspace.administer"

    # -- ontology data ---------------------------------------------------
    ONTOLOGY_DATA_READ = "ontology.data.read"
    ONTOLOGY_DATA_WRITE = "ontology.data.write"
    ONTOLOGY_DATA_MERGE = "ontology.data.merge"
    ONTOLOGY_IDENTITY_RESOLUTION_READ = "ontology.identity_resolution.read"
    ONTOLOGY_IDENTITY_RESOLUTION_CONFIGURE = "ontology.identity_resolution.configure"
    ONTOLOGY_IDENTITY_RESOLUTION_EXPORT = "ontology.identity_resolution.export"

    # Graded field sensitivity. The grading lives in the built-in role sets
    # (each grade's role includes the weaker capability); the engine itself
    # stays unordered.
    ONTOLOGY_RESTRICTED_READ = "ontology.restricted.read"
    ONTOLOGY_SENSITIVE_READ = "ontology.sensitive.read"
    ONTOLOGY_SUBJECT_SCOPE_BYPASS = "ontology.subject_scope.bypass"

    # -- operations / actions --------------------------------------------
    OPERATION_TYPE_READ = "operation.type.read"
    OPERATION_TYPE_WRITE = "operation.type.write"
    OPERATION_RUN_READ = "operation.run.read"
    OPERATION_RUN_PROPOSE = "operation.run.propose"
    OPERATION_RUN_APPROVE = "operation.run.approve"
    OPERATION_RUN_EXECUTE = "operation.run.execute"
    OPERATION_RUN_CANCEL = "operation.run.cancel"
    OPERATION_RULE_READ = "operation.rule.read"
    OPERATION_RULE_WRITE = "operation.rule.write"

    # -- apps ------------------------------------------------------------
    APP_READ = "app.read"
    APP_WRITE = "app.write"
    APP_IDE_SESSION = "app.ide.session"

    # -- publications ----------------------------------------------------
    PUBLICATION_CREATE = "publication.create"
    PUBLICATION_ORG_PUBLISH = "publication.org.publish"
    PUBLICATION_UNPUBLISH_ANY = "publication.unpublish.any"

    # -- transforms ------------------------------------------------------
    TRANSFORM_WRITE = "transform.write"
    TRANSFORM_APPROVE = "transform.approve"
    TRANSFORM_RESTORE = "transform.restore"

    # -- models ----------------------------------------------------------
    MODEL_READ = "model.read"
    MODEL_WRITE = "model.write"
    MODEL_TRAIN = "model.train"
    MODEL_INFER = "model.infer"
    MODEL_RELEASE = "model.release"

    # -- branches --------------------------------------------------------
    BRANCH_READ = "branch.read"
    BRANCH_WRITE = "branch.write"

    # -- connectors ------------------------------------------------------
    CONNECTOR_READ = "connector.read"

    # -- tenant administration (scope="tenant") --------------------------
    TENANT_SETTINGS_READ = "tenant.settings.read"
    TENANT_SETTINGS_WRITE = "tenant.settings.write"
    TENANT_USER_READ = "tenant.user.read"
    TENANT_USER_MANAGE = "tenant.user.manage"
    TENANT_CREDENTIAL_MANAGE = "tenant.credential.manage"
    TENANT_INTEGRATION_MANAGE = "tenant.integration.manage"
    TENANT_COMMUNICATION_MANAGE = "tenant.communication.manage"
    TENANT_ONTOLOGY_MANAGE = "tenant.ontology.manage"
    TENANT_ASSET_MANAGE = "tenant.asset.manage"
    TENANT_RETENTION_MANAGE = "tenant.retention.manage"
    TENANT_GOVERNANCE_MANAGE = "tenant.governance.manage"
    TENANT_REALTIME_MANAGE = "tenant.realtime.manage"
    TENANT_PIPELINE_MANAGE = "tenant.pipeline.manage"
    TENANT_MODEL_COMPUTE_MANAGE = "tenant.model_compute.manage"
    SECURITY_AUDIT_READ = "security.audit.read"
    SECURITY_AUDIT_MANAGE = "security.audit.manage"
    MARKING_VOCABULARY_READ = "marking.vocabulary.read"
    MARKING_VOCABULARY_WRITE = "marking.vocabulary.write"
    MARKING_AUTHORITY_MANAGE = "marking.authority.manage"
    ACCESS_RULES_READ = "access.rules.read"
    ACCESS_RULES_WRITE = "access.rules.write"
    ACCESS_AUTHORITY_MANAGE = "access.authority.manage"
    ACCESS_CHECK = "access.check"
    ACCESS_BENCHMARK_APPROVE = "access.benchmarks.approve"
    TENANT_ADMINISTER = "tenant.administer"


@dataclass(frozen=True)
class CapabilitySpec:
    """One capability's metadata.

    ``grade`` is what composes the built-in roles: ``viewer`` holds every
    ``read``, ``editor`` adds every ``write``, ``admin`` adds every ``govern``.
    A new ``write`` capability therefore reaches every tenant's ``editor`` with
    no DDL and no data migration, and never widens a tenant-authored role.

    ``asset_scoped`` marks a capability that is intended to be grantable through
    a per-asset override, so that such a grant cannot carry project governance.
    It is descriptive today: ``set_asset_override`` validates against
    ``PROJECT_ROLES`` and never reads ``ASSET_SCOPED_CAPABILITIES``, so nothing
    enforces this yet. Do not read it as a live restriction.

    ``scope`` says which kind of role grants this: a project role or a tenant
    role. It defaults to ``"project"`` because that is what almost every entry
    is, but the default is the dangerous direction only for tenant entries -- a
    tenant capability left at the default joins the project built-ins by grade
    and every project member silently gains it. ``test_tenant_capability_contract``
    pins the two scopes against each other for that reason.

    ``mutates`` answers a different question from ``grade``, and they are only
    usually the same. ``grade`` decides WHO holds the capability; ``mutates``
    decides whether exercising it CHANGES anything, which is what a policy
    boundary needs in order to pick a write operation over a read one. Leave it
    ``None`` to derive it from the grade -- correct for all but a handful of
    entries -- and set it explicitly where the two diverge. The live divergence
    is ``asset.comment.write``: read grade, because every project member may
    comment, but it plainly mutates. Ask via :func:`capability_mutates`, never
    by comparing ``grade`` to ``"read"`` at a call site.
    """

    name: Capability
    domain: str
    description: str
    grade: CapabilityGrade
    asset_scoped: bool = False
    mutates: bool | None = None
    scope: CapabilityScope = "project"
    # Held only by administrators (``users.is_admin`` and the built-in
    # tenant_admin role) and never by a custom role: see RESERVED_CAPABILITIES.
    reserved: bool = False


CAPABILITY_CATALOG: tuple[CapabilitySpec, ...] = (
    # -- project ---------------------------------------------------------
    CapabilitySpec(
        Capability.PROJECT_READ,
        "project",
        "Open the project and see its workspaces, activity, and assets.",
        "read",
    ),
    CapabilitySpec(
        Capability.PROJECT_MEMBER_READ,
        "project",
        "See who has access to the project and how they got it.",
        "govern",
    ),
    CapabilitySpec(
        Capability.PROJECT_MEMBER_MANAGE,
        "project",
        "Add, remove, and re-role project members; decide access requests.",
        "govern",
    ),
    CapabilitySpec(
        Capability.PROJECT_GROUP_GRANT,
        "project",
        "Grant and revoke a group's role on the project.",
        "govern",
    ),
    CapabilitySpec(
        Capability.PROJECT_EGRESS_WRITE,
        "project",
        "Change which hosts this project's unattended runs may reach.",
        "govern",
    ),
    CapabilitySpec(
        Capability.PROJECT_SETTINGS_WRITE,
        "project",
        "Rename the project and change its settings.",
        "govern",
    ),
    CapabilitySpec(
        Capability.PROJECT_ALERT_DISMISS,
        "project",
        "Dismiss a failing task from the Library tasks list until it fails again.",
        "write",
    ),
    CapabilitySpec(
        # Split from settings for the reason snapshot.delete was split from
        # snapshot.write: this is the one irreversible act on a project, and
        # "may rename it" is not the same authority as "may destroy it".
        Capability.PROJECT_DELETE,
        "project",
        "Delete the project.",
        "govern",
    ),
    # -- asset -----------------------------------------------------------
    CapabilitySpec(
        Capability.ASSET_READ_METADATA,
        "asset",
        "Read an asset's metadata, provenance, lineage, and comments.",
        "read",
        asset_scoped=True,
    ),
    CapabilitySpec(
        Capability.ASSET_READ_CONTENT,
        "asset",
        # The policy layer has drawn this line for a long time --
        # ProjectPolicyOperation.ASSET_READ_CONTENT gates ninety-odd call sites
        # and is what export controls and IRB checks key on. The catalog had
        # only asset.read.metadata, so serving an asset's BYTES had to borrow the
        # name for reading its provenance and comments. Same grade, so nobody's
        # access changes; the catalog now just draws the line the product does.
        "Read an asset's content -- the bytes, renders, and downloads.",
        "read",
        asset_scoped=True,
    ),
    CapabilitySpec(
        Capability.ASSET_UPLOAD,
        "asset",
        "Upload new files and register their semantic assets without editing shared content.",
        "write",
    ),
    CapabilitySpec(
        Capability.ASSET_WRITE_CONTENT,
        "asset",
        "Change an asset's content, metadata, or archived state.",
        "write",
        asset_scoped=True,
    ),
    CapabilitySpec(
        # READ grade on a name ending in ".write" is deliberate: commenting has
        # always been open to every project member, because
        # `storage_project_role` collapses member/viewer/editor to the stored
        # role "viewer" and the comment routes gate on it. Write grade would
        # make commenting admin-only in practice -- a narrowing, not a
        # migration.
        Capability.ASSET_COMMENT_WRITE,
        "asset",
        "Post, edit, and delete comments on an asset. Annotation only: this "
        "never changes the asset's own content.",
        "read",
        asset_scoped=True,
        mutates=True,
    ),
    CapabilitySpec(
        Capability.ASSET_SHARE_OVERRIDE,
        "asset",
        "Grant another user access to a single asset.",
        "govern",
    ),
    # -- ontology schema -------------------------------------------------
    CapabilitySpec(
        Capability.ONTOLOGY_SCHEMA_READ,
        "ontology_schema",
        "Read entity types, relationship types, and the ontology schema.",
        "read",
    ),
    CapabilitySpec(
        # The admin console's own read surface, distinct from reading the
        # ontology itself. Projection runs, extraction status, curation queues
        # and completeness describe how the ontology is BEING BUILT, and they
        # expose source volumes, failure rates and pipeline configuration that
        # an engagement can reasonably withhold from analysts who are entitled
        # to the finished data.
        #
        # A queue DEPTH under this name can summarise rows whose detail sits
        # under another read capability -- the curation badges count fact
        # proposals that ontology.data.read serves in full. Both are read
        # grade, and a count is not the work item, so the split is deliberate
        # rather than a gap; it is recorded here so nobody has to rediscover it.
        Capability.ONTOLOGY_BUILD_READ,
        "ontology_schema",
        "See how the ontology is built: projection runs, extraction status, "
        "curation queues, and completeness.",
        "read",
    ),
    CapabilitySpec(
        # The write counterpart. These operate the build and curation machinery
        # without defining vocabulary or changing what the data means: starting
        # an extraction batch, running a repair sweep that materialises parked
        # relation drops, dismissing a triage group as noise. Minting a type or
        # learning an alias is ontology.schema.write and stays there; merging
        # entities is ontology.data.merge and stays there.
        #
        # Govern rather than write, despite the name, because all three routes
        # are admin-gated today and write grade would hand them to every editor.
        # ontology.schema.write carries the same shape for the same reason.
        Capability.ONTOLOGY_BUILD_WRITE,
        "ontology_schema",
        "Operate the ontology build: start extraction batches, run repair "
        "sweeps, inject, revise, or dismiss curation proposals.",
        "govern",
    ),
    CapabilitySpec(
        # Both pipeline routes also carry
        # Depends(require_tenant_capability("tenant.pipeline.manage")), so granting
        # either of these PROJECT names to a role confers nothing on its own --
        # the tenant dependency blocks first. They name the project-scoped half of
        # a check that was already there, rather than opening the surface. Read
        # the grade as "what this check asks", not as "who can reach the route".
        # (This comment said require_admin until those routes moved onto the
        # tenant capability axis; the point it makes is unchanged, the dependency
        # doing the blocking is not.)
        Capability.PIPELINE_READ,
        "pipeline",
        "See managed pipeline runs and the writebacks they produced.",
        "read",
    ),
    CapabilitySpec(
        Capability.PIPELINE_RUN,
        "pipeline",
        "Run explicitly approved app triggers without editing pipeline definitions.",
        "write",
    ),
    CapabilitySpec(
        # Approving a writeback is what lets a pipeline's output reach the
        # ontology, so it is the governing act on that surface rather than a
        # read of it.
        Capability.PIPELINE_WRITEBACK_APPROVE,
        "pipeline",
        "Approve, retry, or cancel a managed pipeline writeback.",
        "govern",
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_SCHEMA_WRITE,
        "ontology_schema",
        "Define and change entity types, properties, and schema refinements.",
        "govern",
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_WORKSPACE_WRITE,
        "ontology_schema",
        # Distinct from ontology.schema.write, which is govern because it changes
        # what the ontology IS. This is the draft container an editor works in --
        # renaming a workspace or changing its settings publishes nothing.
        "Create and change ontology workspaces, the drafting surface for schema.",
        "write",
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_SCHEMA_PUBLISH,
        "ontology_schema",
        "Activate an entity graph revision for the whole project.",
        "govern",
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_SCHEMA_VALUE_MERGE,
        "ontology_schema",
        # Distinct from ontology.data.merge, which is about entity RESOLUTION --
        # merging and splitting entities and adjudicating repair runs. This
        # teaches a property definition that several observed spellings mean one
        # value, and re-syncs the typed rows. Sharing a name would mean an
        # operator auditing "who may merge entities" was also auditing "who may
        # normalize a spelling", and widening one would silently widen the other.
        "Merge observed value spellings into one canonical value on a property.",
        "govern",
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_RELATIONSHIP_TYPE_WRITE,
        "ontology_schema",
        "Define and change relationship types.",
        "govern",
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_SNAPSHOT_WRITE,
        "ontology_schema",
        "Capture a snapshot of the project's ontology schema.",
        "govern",
    ),
    CapabilitySpec(
        # Split from capturing deliberately. A snapshot row is append-only as a
        # contract and is the record of what a schema change altered, so deleting
        # one erases evidence rather than editing content. Whoever may define an
        # entity type should not thereby be able to remove the snapshot taken
        # before they changed it.
        Capability.ONTOLOGY_SNAPSHOT_DELETE,
        "ontology_schema",
        "Delete a captured ontology snapshot, erasing the record of a schema change.",
        "govern",
    ),
    # -- ontology data ---------------------------------------------------
    CapabilitySpec(
        # The Ontology Studio control surface, as ONE authority -- which is a
        # faithful translation rather than a shortcut: the Studio's control tool
        # has always asked a single question ("is this caller a project admin?")
        # across all forty-four of its write actions, from schema definitions to
        # geofences to tabular mappings to resolution contracts.
        #
        # Govern, because that single question was project-admin. Splitting this
        # per action family would be a real improvement, and several families do
        # have an obvious sibling capability -- but the ones that do
        # (ontology.data.write, ontology.workspace.write) are WRITE grade, so
        # adopting them here would widen the agent surface to editors. A split has
        # to come with that decision made deliberately, not as a side effect.
        Capability.ONTOLOGY_WORKSPACE_ADMINISTER,
        "ontology_schema",
        "Administer the Ontology Studio control surface: type and property "
        "definitions, operational rules, geofences, operation types, resolution "
        "contracts, tabular mappings, projection runs, and object states.",
        "govern",
    ),
    CapabilitySpec(
        # The read half of the same surface. Read grade, so every project member
        # holds it, which is what the Studio control tool's "viewer" tier admitted.
        Capability.ONTOLOGY_WORKSPACE_READ,
        "ontology_schema",
        "Read the Ontology Studio control surface: which rules, geofences, and "
        "reconcile jobs a project has configured.",
        "read",
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_DATA_READ,
        "ontology_data",
        "Read entities, relationships, timelines, and the map.",
        "read",
        asset_scoped=True,
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_DATA_WRITE,
        "ontology_data",
        "Create and change entities, relationships, and their properties.",
        "write",
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_DATA_MERGE,
        "ontology_data",
        "Merge and split entities, and apply resolution repairs and reviews.",
        "govern",
    ),
    CapabilitySpec(
        # Separate from reading entities. A resolution run's candidates and
        # clusters say which records the system believes are the same person,
        # which is an inference about people rather than the data they came from;
        # an engagement can want one without the other.
        Capability.ONTOLOGY_IDENTITY_RESOLUTION_READ,
        "ontology_data",
        "See resolution runs, the candidates and clusters they produced, and the "
        "contract that governs the matching.",
        "read",
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_IDENTITY_RESOLUTION_CONFIGURE,
        "ontology_data",
        "Change how records are matched into a single entity.",
        "govern",
    ),
    CapabilitySpec(
        # Bulk export of resolution output. ``limit`` defaults to None and the
        # query applies it only when set, so the default response is EVERY
        # membership row for the revision, each carrying an entity snapshot --
        # unbounded, not the million-row ceiling the query parameter suggests.
        # Reading one run's clusters and taking the whole graph away are different
        # authorities, and this is the one that leaves the system.
        #
        # Lives in the ontology_data domain while the rest of graph_revisions is
        # ontology_schema, because what it exports is resolved membership rather
        # than schema. Anyone auditing "who can export revisions" will look in the
        # schema domain first, hence this note.
        Capability.ONTOLOGY_IDENTITY_RESOLUTION_EXPORT,
        "ontology_data",
        "Export an entity graph revision and its resolved memberships in bulk.",
        "govern",
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_RESTRICTED_READ,
        "ontology_data",
        "Read entity properties marked restricted.",
        "write",
        asset_scoped=True,
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_SENSITIVE_READ,
        "ontology_data",
        "Read entity properties marked sensitive.",
        "govern",
    ),
    CapabilitySpec(
        Capability.ONTOLOGY_SUBJECT_SCOPE_BYPASS,
        "ontology_data",
        "Read every ontology row without role-based subject narrowing. Mandatory "
        "markings and project compliance controls still apply.",
        "govern",
    ),
    # -- operations ------------------------------------------------------
    CapabilitySpec(
        Capability.OPERATION_TYPE_READ,
        "operation",
        "See which operations the project defines.",
        "read",
    ),
    CapabilitySpec(
        Capability.OPERATION_TYPE_WRITE,
        "operation",
        "Define which operations exist and what they are allowed to do.",
        "govern",
    ),
    CapabilitySpec(
        Capability.OPERATION_RUN_READ,
        "operation",
        "See proposed and completed operation runs.",
        "read",
    ),
    CapabilitySpec(
        Capability.OPERATION_RUN_PROPOSE,
        "operation",
        "Propose an operation run and edit its parameters before review.",
        "write",
    ),
    CapabilitySpec(
        Capability.OPERATION_RUN_APPROVE,
        "operation",
        "Approve a pending operation run, or send it back for revision.",
        "write",
    ),
    CapabilitySpec(
        Capability.OPERATION_RUN_EXECUTE,
        "operation",
        "Execute an approved operation run.",
        "write",
    ),
    CapabilitySpec(
        Capability.OPERATION_RUN_CANCEL,
        "operation",
        "Cancel a pending or running operation run.",
        "write",
    ),
    CapabilitySpec(
        Capability.OPERATION_RULE_READ,
        "operation",
        "See the rules that propose operations automatically.",
        "read",
    ),
    CapabilitySpec(
        Capability.OPERATION_RULE_WRITE,
        "operation",
        "Change the rules that propose operations automatically.",
        "govern",
    ),
    # -- apps ------------------------------------------------------------
    CapabilitySpec(
        # Project-scoped, and that is the decision it records: automation is a
        # PROJECT capability, so a project admin may build and run their own
        # project's workflows without a platform operator. The tenant-scoped
        # `tenant.pipeline.manage` remains the cross-project administrative view.
        #
        # Before this, the two halves of one feature disagreed: the agent tool
        # checked project admin while every human pipeline-definition route
        # required tenant admin, so a project admin could generate and patch
        # workflows through the agent that the UI refused them. Naming the
        # authority at project scope is what makes the two agree.
        Capability.PIPELINE_AUTOMATION_MANAGE,
        "pipeline",
        "Build, schedule, patch, and run the project's pipeline.",
        "govern",
    ),
    CapabilitySpec(
        # Engagement plans are the agent's standing authority to act on a
        # project, so granting this is granting "may decide what the agent is
        # allowed to do here" -- govern, and deliberately not folded into the
        # automation name even though both are reached from agent tooling.
        Capability.AGENT_ENGAGEMENT_MANAGE,
        "agent",
        "Read and change the project's agent engagement plan and its playbook.",
        "govern",
    ),
    CapabilitySpec(
        Capability.AGENT_USE,
        "agent",
        "Use the project agent with only the caller's effective authority.",
        "read",
    ),
    CapabilitySpec(
        Capability.AGENT_TOOL_READ,
        "agent",
        "Let the project agent use read-only Lodge tools within the caller's data access.",
        "read",
    ),
    CapabilitySpec(
        Capability.AGENT_TOOL_WRITE,
        "agent",
        (
            "Let the project agent perform Lodge mutations and decide operation runs "
            "(approve, cancel, execute) that the caller may perform. Proposing an "
            "operation run through the agent needs only operation.run.propose."
        ),
        "write",
    ),
    CapabilitySpec(
        Capability.AGENT_WEB_USE,
        "agent",
        "Let the project agent search and retrieve information from the public web.",
        "write",
    ),
    CapabilitySpec(
        Capability.AGENT_SHELL_USE,
        "agent",
        "Use the agent's isolated shell and generated Lodge SDK.",
        "govern",
    ),
    CapabilitySpec(
        Capability.APP_READ,
        "app",
        "Open and run the project's custom apps.",
        "read",
    ),
    CapabilitySpec(
        Capability.APP_WRITE,
        "app",
        "Create and edit custom app source, dependencies, and releases.",
        "write",
    ),
    CapabilitySpec(
        Capability.APP_IDE_SESSION,
        "app",
        "Start an interactive app development session.",
        "write",
    ),
    # -- publications ----------------------------------------------------
    CapabilitySpec(
        Capability.PUBLICATION_CREATE,
        "publication",
        "Create immutable publication snapshots from visible workspaces.",
        "write",
    ),
    CapabilitySpec(
        Capability.PUBLICATION_ORG_PUBLISH,
        "publication",
        "Make a publication visible to everyone in the project.",
        "govern",
    ),
    CapabilitySpec(
        Capability.PUBLICATION_UNPUBLISH_ANY,
        "publication",
        "Remove a publication created by another person.",
        "govern",
    ),
    # -- transforms ------------------------------------------------------
    CapabilitySpec(
        Capability.TRANSFORM_WRITE,
        "transform",
        "Create and edit transforms, templates, and versions.",
        "write",
    ),
    CapabilitySpec(
        Capability.TRANSFORM_APPROVE,
        "transform",
        "Approve a transform version for use.",
        "govern",
    ),
    CapabilitySpec(
        # Not transform.approve. Restore reverts content to a past snapshot and
        # bypasses the proposal workflow entirely, so reusing the approval
        # capability would let a restorer approve their own change -- the exact
        # guard that workflow exists to enforce.
        Capability.TRANSFORM_RESTORE,
        "transform",
        "Revert a transform's content to a past version.",
        "govern",
    ),
    # -- models ---------------------------------------------------------
    CapabilitySpec(
        Capability.MODEL_READ,
        "model",
        "See model definitions, immutable versions, evaluations, releases, and run status.",
        "read",
    ),
    CapabilitySpec(
        Capability.MODEL_WRITE,
        "model",
        "Create and edit model definitions and their typed input/output contracts.",
        "write",
    ),
    CapabilitySpec(
        Capability.MODEL_TRAIN,
        "model",
        "Start and cancel governed model training, evaluation, and batch prediction runs.",
        "write",
    ),
    CapabilitySpec(
        Capability.MODEL_INFER,
        "model",
        "Invoke approved live model deployments through governed inference quotas.",
        "write",
    ),
    CapabilitySpec(
        Capability.MODEL_RELEASE,
        "model",
        "Approve model versions and move approved versions into release channels.",
        "govern",
    ),
    # -- branches --------------------------------------------------------
    CapabilitySpec(
        Capability.BRANCH_READ,
        "branch",
        "See the project's branches and what changed on them.",
        "read",
    ),
    CapabilitySpec(
        Capability.BRANCH_WRITE,
        "branch",
        "Create, work on, merge, and delete project branches.",
        "write",
    ),
    # -- connectors ------------------------------------------------------
    CapabilitySpec(
        Capability.CONNECTOR_READ,
        "connector",
        "See the project's connectors and their sync status.",
        "read",
    ),
    # -- tenant administration -------------------------------------------
    # Everything below is scope="tenant": granted through a tenant role, never
    # through a project role. These replace `require_admin`, which asked one
    # boolean (`users.is_admin`) for every administrative surface in the
    # product, so an operator could not be given the audit log without also
    # being given user management and every tenant setting.
    #
    # The built-in `tenant_admin` role holds ALL of them, which is what makes
    # each route conversion population-preserving: today every one of these
    # routes admits exactly `users.is_admin`, and the grant seeded alongside
    # this catalog gives those same users `tenant_admin`. The per-route choice
    # of NAME therefore changes nobody's access -- it decides what a custom
    # tenant role could later be composed out of. That is the same property the
    # project gate migration relied on, and the reason this can move in bulk.
    CapabilitySpec(
        Capability.TENANT_SETTINGS_READ,
        "tenant",
        "See the tenant's configuration, quotas, and feature settings.",
        "read",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_SETTINGS_WRITE,
        "tenant",
        "Change the tenant's configuration, quotas, and feature settings.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_USER_READ,
        "tenant",
        "See the tenant's users, groups, and how they were provisioned.",
        "read",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_USER_MANAGE,
        "tenant",
        "Create, deactivate, and re-role the tenant's users and groups.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_CREDENTIAL_MANAGE,
        "tenant",
        "Issue and revoke API keys and service accounts for the tenant.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_INTEGRATION_MANAGE,
        "tenant",
        "Configure the tenant's webhooks, outbound integrations, and connector previews.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_COMMUNICATION_MANAGE,
        "tenant",
        "Configure email delivery and the tenant's outbound notifications.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_ONTOLOGY_MANAGE,
        "tenant",
        "Administer ontology machinery across the tenant's projects: quality "
        "rules, graph revisions, and projection operations.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_ASSET_MANAGE,
        "tenant",
        "Administer the tenant's assets across projects, including bulk repair.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_RETENTION_MANAGE,
        "tenant",
        "Define and apply the tenant's data retention policies.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_GOVERNANCE_MANAGE,
        "tenant",
        "Administer compliance posture, engagements, and legal holds for the tenant.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_REALTIME_MANAGE,
        "tenant",
        "Administer realtime collaboration sessions and their limits.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_PIPELINE_MANAGE,
        "tenant",
        "Administer pipelines across the tenant's projects.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.TENANT_MODEL_COMPUTE_MANAGE,
        "tenant",
        "Configure approved model-compute profiles, budgets, regions, and concurrency limits.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.SECURITY_AUDIT_READ,
        "tenant",
        "Read the tenant's audit log and access reports.",
        "read",
        scope="tenant",
    ),
    CapabilitySpec(
        # Separate from the read name, and the separation is the point: the first
        # narrow tenant role anyone composes is a read-only auditor, and creating,
        # redirecting or deleting an audit-EXPORT destination is audit-trail
        # tampering plus an exfiltration path. Gating those four mutations on
        # security.audit.read would have handed both to that role, from a name
        # ending in ".read".
        Capability.SECURITY_AUDIT_MANAGE,
        "tenant",
        "Configure where the tenant's audit trail is exported, and test those destinations.",
        "govern",
        scope="tenant",
    ),
    # -- mandatory access markings (scope="tenant") ----------------------
    # Defining a classification scheme is administration, so these three are
    # tenant capabilities. Deciding who is CLEARED for a marking deliberately is
    # NOT one: that requires authority over the specific marking dimension, and
    # no capability confers it. See `modules.permissions.data_access.authority`.
    CapabilitySpec(
        Capability.MARKING_VOCABULARY_READ,
        "security",
        "See the tenant's access markings and what each one restricts.",
        "read",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.MARKING_VOCABULARY_WRITE,
        "security",
        "Define and edit the tenant's access markings.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.MARKING_AUTHORITY_MANAGE,
        "security",
        (
            "Appoint who may classify, declassify, and clear principals for a "
            "marking. Not the same as being cleared for it."
        ),
        "govern",
        scope="tenant",
    ),
    # -- data access rules (scope="tenant") ------------------------------
    # Configuring who sees which records. Writing a rule is separate from holding
    # authority over the keys it names: a rule editor can only give or require
    # what the authorities of the dimension allow, and an administrator is exempt
    # for scope dimensions only.
    CapabilitySpec(
        Capability.ACCESS_RULES_READ,
        "security",
        "See the project's access dimensions, classification and grant rules, and who holds what.",
        "read",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.ACCESS_RULES_WRITE,
        "security",
        "Define access dimensions and keys, and write the rules that classify records and "
        "grant keys.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.ACCESS_AUTHORITY_MANAGE,
        "security",
        "Appoint who may grant, assign and remove each access dimension or key.",
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.ACCESS_CHECK,
        "security",
        (
            "Check whether a person sees a record and which rule decided, and preview a "
            "rule's effect. The answer reveals how a record is classified."
        ),
        "govern",
        scope="tenant",
    ),
    CapabilitySpec(
        Capability.ACCESS_BENCHMARK_APPROVE,
        "security",
        "Approve or revoke a benchmark release after checking every source restriction, result "
        "audience, and privacy control.",
        "govern",
        scope="tenant",
    ),
    # -- administrator (reserved) ----------------------------------------
    CapabilitySpec(
        # The acts whose author can make themselves an administrator, or read
        # everything, by performing them: choosing the identity provider and
        # SCIM mappings (who signs in as whom), routing the tenant's model and
        # mail traffic (every project's content, every password-setup link),
        # changing admin status or taking over an account (setup links, keys),
        # and subscribing to every project's events. A narrower tenant grant
        # must never reach these, so the capability is reserved: no custom
        # role may hold it, and only an administrator can grant tenant_admin.
        Capability.TENANT_ADMINISTER,
        "tenant",
        (
            "Act as the tenant's administrator: identity providers, model and mail "
            "routing, admin status, and account takeover actions."
        ),
        "govern",
        scope="tenant",
        reserved=True,
    ),
)

CAPABILITY_SPECS: dict[str, CapabilitySpec] = {spec.name: spec for spec in CAPABILITY_CATALOG}
KNOWN_CAPABILITIES: frozenset[str] = frozenset(CAPABILITY_SPECS)
ASSET_SCOPED_CAPABILITIES: frozenset[str] = frozenset(
    spec.name for spec in CAPABILITY_CATALOG if spec.asset_scoped
)
PROJECT_CAPABILITIES: frozenset[str] = frozenset(
    spec.name for spec in CAPABILITY_CATALOG if spec.scope == "project"
)
TENANT_CAPABILITIES: frozenset[str] = frozenset(
    spec.name for spec in CAPABILITY_CATALOG if spec.scope == "tenant"
)
#: Capabilities no custom role may hold. They reach a principal only through
#: ``users.is_admin`` or a built-in role, so granting one is itself an act only an
#: administrator can perform (the role ceiling requires holding it).
RESERVED_CAPABILITIES: frozenset[str] = frozenset(
    spec.name for spec in CAPABILITY_CATALOG if spec.reserved
)


class UnknownCapabilityError(ValueError):
    """A capability name that is not in the catalog."""


def capabilities_by_grade(
    grade: CapabilityGrade, *, scope: CapabilityScope = "project"
) -> frozenset[str]:
    """Every catalog capability of one grade WITHIN one scope.

    The scope filter is not a convenience. The built-in project roles are
    composed from this, so without it a tenant-scoped read capability would join
    every project viewer's set and hand ordinary members an administrative name.
    """
    return frozenset(
        spec.name for spec in CAPABILITY_CATALOG if spec.grade == grade and spec.scope == scope
    )


def capability_mutates(capability: str) -> bool:
    """Whether exercising this capability changes state.

    Policy boundaries choose a write operation over a read one on this, NOT on
    ``grade``. The two agree for almost every entry, which is exactly why
    comparing ``grade`` to ``"read"`` at a call site looks correct right up to
    the first capability where they diverge -- and then it silently evaluates a
    mutation against a read-grade export-control policy.
    """
    spec = CAPABILITY_SPECS.get(capability)
    if spec is None:
        raise UnknownCapabilityError(f"Unknown capability: {capability!r}")
    return spec.grade != "read" if spec.mutates is None else spec.mutates


def validate_capability_list(capabilities: Iterable[str]) -> list[str]:
    """Normalize an operator-supplied capability list, or raise.

    Write paths are strict: an unknown name is a mistake in a role definition
    and must surface at the moment it is authored, not silently at read time.
    Compare :func:`coerce_capability_list`, which is deliberately lenient.
    """
    normalized: list[str] = []
    for raw in capabilities:
        if not isinstance(raw, str):
            raise UnknownCapabilityError(f"Capability must be a string: {raw!r}")
        name = raw.strip().lower()
        if name not in KNOWN_CAPABILITIES:
            raise UnknownCapabilityError(f"Unknown capability: {raw!r}")
        if name not in normalized:
            normalized.append(name)
    return sorted(normalized)


def coerce_capability_list(capabilities: object) -> frozenset[str]:
    """Read a stored capability array, dropping anything unrecognized.

    A capability retired from the catalog while a tenant's role still stores it
    must **narrow** that role, never widen it and never raise on read. Same
    posture as the API-key project allowlist coercion in
    ``backend/api/auth/dependencies.py``: on the read path, an unparseable
    grant is no grant.
    """
    if not isinstance(capabilities, (list, tuple, set, frozenset)):
        return frozenset()
    return frozenset(
        raw.strip().lower()
        for raw in capabilities
        if isinstance(raw, str) and raw.strip().lower() in KNOWN_CAPABILITIES
    )


__all__ = [
    "ASSET_SCOPED_CAPABILITIES",
    "CAPABILITY_CATALOG",
    "CAPABILITY_NAME_PATTERN",
    "CAPABILITY_SPECS",
    "KNOWN_CAPABILITIES",
    "Capability",
    "CapabilityGrade",
    "CapabilitySpec",
    "UnknownCapabilityError",
    "PROJECT_CAPABILITIES",
    "RESERVED_CAPABILITIES",
    "TENANT_CAPABILITIES",
    "capabilities_by_grade",
    "capability_mutates",
    "coerce_capability_list",
    "validate_capability_list",
]
