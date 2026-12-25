"""NSF Data Management Plan renderer.

Renders an NSF DMP template (PAPPG Chapter II.C.2.j, five sections)
from a :class:`~backend.modules.dmp.context.DmpContext`. Shape is:

- Project Summary (NSF convention, not numbered)
- 1. Types of Data Produced
- 2. Data and Metadata Standards
- 3. Policies for Access and Sharing
- 4. Policies for Re-use, Re-distribution, and Derivatives
- 5. Plans for Archiving and Preservation

The gather step lives in :mod:`backend.modules.dmp.context` and is
shared with the NIH renderer — identical source data, different
agency-specific prose + section ordering.
"""

from __future__ import annotations

from backend.modules.dmp.context import TODO_MARK, DmpContext, single_line


def render_nsf_dmp_markdown(ctx: DmpContext) -> str:
    """Produce the NSF DMP body as deterministic markdown."""
    parts: list[str] = []
    parts.append(f"# Data Management Plan — {ctx.project_name}")
    parts.append("")
    parts.append(
        f"_Generated {ctx.generated_on.isoformat()} from project "
        f"metadata. Edit before submission to NSF._"
    )
    parts.append("")

    # Project summary — useful framing for the program officer; not a
    # numbered NSF section, but the standard NSF DMP convention.
    parts.append("## Project Summary")
    if ctx.project_description:
        parts.append(ctx.project_description)
    else:
        parts.append(f"{TODO_MARK}Provide a one-paragraph project summary.]")
    if ctx.project_owner_name:
        parts.append("")
        parts.append(f"**Principal Investigator:** {ctx.project_owner_name}")
    parts.append("")

    # Section 1 — Products of research
    parts.append("## 1. Types of Data Produced")
    parts.append(
        "This project will produce the following categories of data "
        "products, captured and managed within the Lodge research "
        "platform:"
    )
    parts.append("")
    if ctx.asset_counts:
        for kind_label, count in sorted(ctx.asset_counts.items()):
            parts.append(f"- **{kind_label}** — {count}")
    else:
        parts.append(
            f"- {TODO_MARK}List the data product categories the project "
            "will produce (datasets, documents, models, code, etc.).]"
        )
    parts.append("")
    parts.append(
        f"{TODO_MARK}For each category above, describe the data's "
        "format, expected volume, and the methods used to collect it.]"
    )
    parts.append("")

    # Section 2 — Standards
    parts.append("## 2. Data and Metadata Standards")
    parts.append(
        "Tabular datasets are stored with column-typed schemas and "
        "schema-history snapshots taken on every ingest. Documents are "
        "indexed with extracted text, content hashes, and chunk-level "
        "embeddings. Network and operational artifacts use Lodge's "
        "internal schema versions, captured in each published "
        "dataset's `schema_version` field."
    )
    parts.append("")
    parts.append(
        f"{TODO_MARK}If the field has discipline-standard schemas "
        "(DDI, ISA-Tab, FITS, etc.), name them here and describe how "
        "exports conform.]"
    )
    parts.append("")

    # Section 3 — Access and sharing
    parts.append("## 3. Policies for Access and Sharing")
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
            parts.append(f"Approval is valid through **{ctx.irb.expiration_date.isoformat()}**.")
    elif ctx.irb is not None:
        parts.append(
            f"{TODO_MARK}IRB metadata is partially populated; complete "
            "the protocol number and approval window before submission.]"
        )
    else:
        parts.append(
            f"{TODO_MARK}Describe whether the project involves human "
            "subjects, the IRB protocol number, and consent basis.]"
        )
    parts.append("")
    parts.append(
        "Access to project data within Lodge is governed by "
        "per-project membership roles (viewer / editor / admin), "
        "optional per-asset overrides, and group-based grants. "
        "Published datasets carry an explicit visibility flag "
        "controlling whether they are exposed beyond the project."
    )
    parts.append("")
    parts.append(
        f"{TODO_MARK}Describe the public data-sharing channel "
        "(institutional repository, dbGaP, ICPSR, Zenodo, etc.) and "
        "the embargo period if any.]"
    )
    parts.append("")

    # Section 4 — Re-use, redistribution, derivatives
    parts.append("## 4. Policies for Re-use, Re-distribution, and Derivatives")
    if ctx.publications:
        parts.append(
            "Published datasets carry citation-ready metadata "
            "(DOI, license, publisher) and are versioned via the "
            "publication lineage chain. Current published artifacts:"
        )
        parts.append("")
        for pub in ctx.publications:
            line = f"- **{pub.label}**"
            if pub.publication_year:
                line += f" ({pub.publication_year})"
            if pub.doi:
                line += f" — DOI: `{pub.doi}`"
            if pub.license:
                line += f" — License: {pub.license}"
            if pub.publisher:
                line += f" — Publisher: {pub.publisher}"
            parts.append(line)
            if pub.description:
                parts.append(f"  {pub.description}")
    else:
        parts.append(
            "No datasets have been published yet. Each dataset "
            "released as part of this project will carry citation-"
            "ready metadata (DOI, license, publisher)."
        )
    parts.append("")
    parts.append(
        f"{TODO_MARK}State the default license (e.g. CC-BY-4.0, CC0-1.0) and any embargo terms.]"
    )
    parts.append("")

    # Section 5 — Archiving and preservation
    parts.append("## 5. Plans for Archiving and Preservation")
    parts.append(
        "Project assets are persisted in the Lodge PostgreSQL "
        "instance with continuous archiving and point-in-time "
        "recovery. Published datasets are write-once and form an "
        "auditable lineage DAG; an in-process derivation never "
        "overwrites a previously published version."
    )
    parts.append("")
    parts.append(
        f"{TODO_MARK}Name the long-term archival destination "
        "(institutional archive, ICPSR, Dataverse, OSF, etc.) and "
        "the minimum retention period.]"
    )
    parts.append("")

    # Trailer — leaves a single, scannable instruction so a PI never
    # accidentally submits a draft.
    parts.append("---")
    parts.append("")
    parts.append(
        f"_Search this document for `{TODO_MARK[:-1]}` markers and "
        "complete each one before submitting to NSF._"
    )
    return "\n".join(parts)


__all__ = ["render_nsf_dmp_markdown"]
