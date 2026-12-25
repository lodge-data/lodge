"""NIH Data Management and Sharing Plan (DMSP) renderer.

Renders the NIH DMSP template per NOT-OD-21-013 (effective 2023-01-25).
Output follows the six canonical elements the NIH DMS plan format
specification requires:

1. Data Type
2. Related Tools, Software and/or Code
3. Standards
4. Data Preservation, Access, and Associated Timelines
5. Access, Distribution, or Reuse Considerations
6. Oversight of Data Management and Sharing

Reads from the shared :class:`~backend.modules.dmp.context.DmpContext`
so NSF + NIH render from the same project snapshot — the only
difference is presentation and section ordering.
"""

from __future__ import annotations

from backend.modules.dmp.context import TODO_MARK, DmpContext, single_line


def render_nih_dmsp_markdown(ctx: DmpContext) -> str:
    """Produce the NIH DMSP body as deterministic markdown."""
    parts: list[str] = []
    parts.append(f"# Data Management and Sharing Plan — {ctx.project_name}")
    parts.append("")
    parts.append(
        f"_Generated {ctx.generated_on.isoformat()} from project "
        f"metadata. Edit before submission to NIH (see NOT-OD-21-013)._"
    )
    parts.append("")

    # NIH requires the project summary to be distinct from the DMSP
    # body itself (goes in the application narrative, not the DMSP),
    # but including a brief framing line is the common institutional
    # practice so the reviewer has context for the six elements.
    if ctx.project_description:
        parts.append("## Project Context")
        parts.append(ctx.project_description)
        if ctx.project_owner_name:
            parts.append("")
            parts.append(f"**Principal Investigator:** {ctx.project_owner_name}")
        parts.append("")
    elif ctx.project_owner_name:
        parts.append(f"**Principal Investigator:** {ctx.project_owner_name}")
        parts.append("")

    # Element 1 — Data Type
    parts.append("## Element 1: Data Type")
    parts.append(
        "This section describes the types and estimated amount of "
        "scientific data to be generated and/or used in the project, "
        "which scientific data will be preserved and shared, and the "
        "metadata, documentation, and other relevant data that will "
        "accompany them."
    )
    parts.append("")
    if ctx.asset_counts:
        parts.append(
            "Data products currently managed within the Lodge research platform for this project:"
        )
        parts.append("")
        for kind_label, count in sorted(ctx.asset_counts.items()):
            parts.append(f"- **{kind_label}** — {count}")
    else:
        parts.append(
            f"{TODO_MARK}Enumerate the data types the project will "
            "generate and which will be preserved and shared.]"
        )
    parts.append("")
    parts.append(
        f"{TODO_MARK}For each data type above, state the expected "
        "volume, the rationale for preservation/sharing or the "
        "rationale for withholding, and the accompanying metadata "
        "and documentation.]"
    )
    parts.append("")

    # Element 2 — Related Tools, Software and/or Code
    parts.append("## Element 2: Related Tools, Software and/or Code")
    parts.append(
        "Specify the tools, software, and code — including version "
        "numbers — needed to access and manipulate the shared "
        "scientific data. Identify whether specialized proprietary "
        "tools are required and, if so, how access will be provided."
    )
    parts.append("")
    parts.append(
        f"{TODO_MARK}List the analysis pipelines, execution "
        "environments, and any custom code the project depends on. "
        "State where code will be archived (Zenodo, GitHub + "
        "release tag, institutional repo) and under what license.]"
    )
    parts.append("")

    # Element 3 — Standards
    parts.append("## Element 3: Standards")
    parts.append(
        "Lodge captures tabular data with column-typed schemas and "
        "an append-only schema-history log. Documents are stored with "
        "content hashes and extracted-text embeddings. Each published "
        "dataset carries a `schema_version` field; network and "
        "operational artifacts use Lodge's internal schema "
        "identifiers. Citation metadata for released datasets follows "
        "Dublin Core / DataCite / DDI conventions."
    )
    parts.append("")
    parts.append(
        f"{TODO_MARK}Name any discipline-specific data + metadata "
        "standards the project conforms to (e.g. BRAIN Initiative "
        "DANDI, CDEs, NEXUS, DICOM). State common data elements "
        "applied to phenotypic / clinical datasets, if applicable.]"
    )
    parts.append("")

    # Element 4 — Data Preservation, Access, and Associated Timelines
    parts.append("## Element 4: Data Preservation, Access, and Associated Timelines")
    if ctx.publications:
        parts.append("Current published datasets with persistent identifiers:")
        parts.append("")
        for pub in ctx.publications:
            line = f"- **{pub.label}**"
            if pub.publication_year:
                line += f" ({pub.publication_year})"
            if pub.doi:
                line += f" — DOI: `{pub.doi}`"
            if pub.publisher:
                line += f" — Publisher: {pub.publisher}"
            parts.append(line)
            if pub.description:
                parts.append(f"  {pub.description}")
        parts.append("")
    parts.append(
        "Project data is persisted in the Lodge PostgreSQL "
        "instance with continuous archiving and point-in-time "
        "recovery. Published artifacts are write-once and form an "
        "auditable lineage DAG, so a citation-pinned version never "
        "silently changes."
    )
    parts.append("")
    parts.append(
        f"{TODO_MARK}Name the designated NIH-supported repository or "
        "generalist repository (e.g. dbGaP, BioStudies, "
        "ClinicalTrials.gov, Dryad, Figshare, Zenodo). State the "
        "timeline for preservation + release (typically no later "
        "than time of associated publication or end of award), and "
        "the minimum retention period.]"
    )
    parts.append("")

    # Element 5 — Access, Distribution, or Reuse Considerations
    parts.append("## Element 5: Access, Distribution, or Reuse Considerations")
    if ctx.irb is not None and ctx.irb.protocol_number:
        protocol = single_line(ctx.irb.protocol_number)
        review_type = single_line(ctx.irb.review_type)
        institution = single_line(ctx.irb.institution)
        consent_basis = single_line(ctx.irb.consent_basis) or "[TODO: specify]"
        parts.append(
            f"This project operates under IRB protocol "
            f"**{protocol}**"
            + (f" ({review_type})" if review_type else "")
            + (f" approved by {institution}" if institution else "")
            + f". Consent basis: {consent_basis}."
        )
        if ctx.irb.expiration_date:
            parts.append(
                f"IRB approval is valid through **{ctx.irb.expiration_date.isoformat()}**."
            )
    elif ctx.irb is not None:
        parts.append(
            f"{TODO_MARK}IRB metadata is partially populated; complete "
            "the protocol number and approval window before submission.]"
        )
    else:
        parts.append(
            f"{TODO_MARK}Describe whether the project involves human "
            "subjects data, the IRB protocol number, and consent "
            "provisions. If the project is exempt or not-human-"
            "subjects research, state the determination here.]"
        )
    parts.append("")
    parts.append(
        "Access within Lodge is governed by per-project "
        "membership roles (viewer / editor / admin), asset-level "
        "overrides, and group-based grants. Each published dataset "
        "carries an explicit visibility flag controlling exposure "
        "beyond the project."
    )
    parts.append("")
    parts.append(
        f"{TODO_MARK}Describe factors affecting access, distribution, "
        "and reuse. Identify any applicable protections (HIPAA, "
        "Certificate of Confidentiality, Tribal sovereignty, dbGaP "
        "controlled access) and any restrictions on reuse.]"
    )
    parts.append("")

    # Element 6 — Oversight of Data Management and Sharing
    parts.append("## Element 6: Oversight of Data Management and Sharing")
    parts.append(
        "Compliance with this plan is monitored through Lodge's "
        "audit log: every write emits a structured DomainEvent "
        "(actor, verb, asset, timestamp) retained append-only. "
        "Publication events (`report.created`, `publication.created`) "
        "and permission changes (`project.member.*`, "
        "`asset.share.*`) flow through the same channel."
    )
    parts.append("")
    parts.append(
        f"{TODO_MARK}Identify the individuals (by role or by name) "
        "responsible for oversight: the PI, a designated Data "
        "Manager, the institution's Research Data Officer. State "
        "how frequently the plan will be reviewed (typically "
        "annually or at award renewal).]"
    )
    parts.append("")

    # Trailer
    parts.append("---")
    parts.append("")
    parts.append(
        f"_Search this document for `{TODO_MARK[:-1]}` markers and "
        "complete each one before submitting to NIH._"
    )
    return "\n".join(parts)


__all__ = ["render_nih_dmsp_markdown"]
