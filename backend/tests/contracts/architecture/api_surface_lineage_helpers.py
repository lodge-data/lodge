"""Lineage and provenance origins retain current capability and export-policy boundaries."""

from typing import Any


def lineage_boundary_helper_specs(spec: Any) -> tuple:
    return (
        spec(
            requirement="project_role",
            name="read_entity_history",
            module="backend/api/ontology/value_history.py",
            required_calls=frozenset({"read_entity_ref"}),
            rationale="Value history reads check ontology read in the value's project first.",
        ),
        spec(
            requirement="project_policy",
            name="read_entity_history",
            module="backend/api/ontology/value_history.py",
            required_calls=frozenset({"enforce_entity_content_read"}),
            rationale="Value history reads apply entity content and export controls.",
        ),
        spec(
            requirement="project_role",
            name="read_relationship_history",
            module="backend/api/ontology/value_history.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale="Value history reads check ontology read in the value's project first.",
        ),
        spec(
            requirement="project_policy",
            name="read_relationship_history",
            module="backend/api/ontology/value_history.py",
            required_calls=frozenset({"enforce_entity_content_read"}),
            rationale="Value history reads apply entity content and export controls.",
        ),
        spec(
            requirement="project_role",
            name="read_record_set_history",
            module="backend/api/ontology/value_history.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale="Value history reads check ontology read in the value's project first.",
        ),
        spec(
            requirement="project_policy",
            name="read_record_set_history",
            module="backend/api/ontology/value_history.py",
            required_calls=frozenset({"enforce_entity_content_read"}),
            rationale="Value history reads apply entity content and export controls.",
        ),
        spec(
            requirement="project_role",
            name="read_record_set_batch",
            module="backend/api/ontology/value_history.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale="Value history reads check ontology read in the value's project first.",
        ),
        spec(
            requirement="project_policy",
            name="read_record_set_batch",
            module="backend/api/ontology/value_history.py",
            required_calls=frozenset({"enforce_entity_content_read"}),
            rationale="Value history reads apply entity content and export controls.",
        ),
        spec(
            requirement="project_access",
            name="build_lineage_bundle_response",
            module="backend/api/asset_lineage_graph/bundle.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale="Lineage bundle routes delegate origin project/role/policy checks.",
        ),
        spec(
            requirement="project_policy",
            name="build_lineage_bundle_response",
            module="backend/api/asset_lineage_graph/bundle.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale="Lineage bundle routes delegate origin export-policy checks.",
        ),
        spec(
            requirement="project_role",
            name="build_lineage_bundle_response",
            module="backend/api/asset_lineage_graph/bundle.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale="Lineage bundle routes delegate origin viewer-role checks.",
        ),
        spec(
            requirement="project_access",
            name="run_asset_lineage_query",
            module="backend/api/asset_lineage_graph/query.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale="Asset lineage graph reads delegate origin access checks.",
        ),
        spec(
            requirement="project_policy",
            name="run_asset_lineage_query",
            module="backend/api/asset_lineage_graph/query.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale="Asset lineage graph reads delegate origin policy checks.",
        ),
        spec(
            requirement="project_role",
            name="run_asset_lineage_query",
            module="backend/api/asset_lineage_graph/query.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale="Asset lineage graph reads delegate origin role checks.",
        ),
        spec(
            requirement="project_access",
            name="run_asset_citations_query",
            module="backend/api/asset_lineage/citations.py",
            required_calls=frozenset({"verify_asset_capability"}),
            rationale="Citation list reads verify access to the requested asset project.",
        ),
        spec(
            requirement="project_policy",
            name="run_asset_citations_query",
            module="backend/api/asset_lineage/citations.py",
            required_calls=frozenset({"verify_project_export_controls"}),
            rationale="Citation list reads enforce metadata-read export policy.",
        ),
        spec(
            requirement="project_access",
            name="record_citation_correction",
            module="backend/api/asset_lineage/citations.py",
            required_calls=frozenset({"verify_asset_capability"}),
            rationale="Citation corrections verify access to the downstream project.",
        ),
        spec(
            requirement="project_policy",
            name="record_citation_correction",
            module="backend/api/asset_lineage/citations.py",
            required_calls=frozenset(
                {"verify_project_export_controls", "verify_project_irb_active"}
            ),
            rationale="Citation corrections enforce write policy before recording review state.",
        ),
        spec(
            requirement="project_role",
            name="record_citation_correction",
            module="backend/api/asset_lineage/citations.py",
            required_calls=frozenset({"verify_asset_capability"}),
            rationale=(
                "Citation corrections use project access as the edit boundary "
                "for the downstream asset."
            ),
        ),
        spec(
            requirement="project_access",
            name="run_trace_query",
            module="backend/api/asset_lineage/trace.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale=(
                "Trace origins require ordinary asset.read.metadata or the project tool's "
                "ontology.workspace.read/model.read capability under current project grants."
            ),
        ),
        spec(
            requirement="project_policy",
            name="run_trace_query",
            module="backend/api/asset_lineage/trace.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale="Trace reads enforce metadata-read export policy.",
        ),
        spec(
            requirement="project_role",
            name="run_trace_query",
            module="backend/api/asset_lineage/trace.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale=(
                "Trace origins require ordinary asset.read.metadata or the project tool's "
                "ontology.workspace.read/model.read capability under current project grants."
            ),
        ),
        spec(
            requirement="project_access",
            name="run_upstream_evidence_summary",
            module="backend/api/asset_lineage/trace.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale=(
                "Evidence summaries require ordinary asset.read.metadata or the project tool's "
                "ontology.workspace.read/model.read capability under current project grants."
            ),
        ),
        spec(
            requirement="project_policy",
            name="run_upstream_evidence_summary",
            module="backend/api/asset_lineage/trace.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale="Evidence summary reads enforce metadata-read export policy.",
        ),
        spec(
            requirement="project_role",
            name="run_upstream_evidence_summary",
            module="backend/api/asset_lineage/trace.py",
            required_calls=frozenset({"_verify_origin_asset_access"}),
            rationale=(
                "Evidence summaries require ordinary asset.read.metadata or the project tool's "
                "ontology.workspace.read/model.read capability under current project grants."
            ),
        ),
        spec(
            requirement="project_access",
            name="run_provenance_scan",
            module="backend/api/assets/provenance_scan.py",
            required_calls=frozenset({"verify_asset_capability"}),
            rationale=(
                "Provenance scans require the asset.read.metadata capability on the "
                "origin asset project."
            ),
        ),
        spec(
            requirement="project_policy",
            name="run_provenance_scan",
            module="backend/api/assets/provenance_scan.py",
            required_calls=frozenset({"verify_project_export_controls"}),
            rationale="Provenance scans enforce metadata-read export policy.",
        ),
        spec(
            requirement="project_role",
            name="run_provenance_scan",
            module="backend/api/assets/provenance_scan.py",
            required_calls=frozenset({"verify_asset_capability"}),
            rationale=(
                "Provenance scans require the asset.read.metadata capability on the "
                "origin asset project."
            ),
        ),
    )
