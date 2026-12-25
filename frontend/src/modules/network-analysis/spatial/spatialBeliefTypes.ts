export interface SpatialConstraintAudit {
  relationship_id: string;
  relationship_type: string;
  kind: "support" | "containment" | "separation";
  status: "satisfied" | "violated" | "unevaluated";
  reason: string | null;
  reference_entity_id: string;
  position_tolerance_m: number;
  clearance_m: number;
  subject_geometry_basis: "declared_box" | "source_visual_aabb" | null;
  reference_geometry_basis: "declared_box" | "source_visual_aabb" | null;
  metrics: Record<string, number>;
}

export interface SpatialBeliefEvidence {
  transform_id: string;
  claim_fingerprint: string | null;
  source_locator: Record<string, unknown> | null;
  observed_at: string | null;
  confidence: number | null;
  position_m: number[];
  residual_m: number | null;
  orientation_residual_degrees: number | null;
  included: boolean;
  constraint_status?: "satisfied" | "violated" | "unevaluated";
  constraints?: SpatialConstraintAudit[];
}

export interface SpatialBeliefAudit {
  method: string;
  status: "corroborated" | "conflicted";
  evidence_count: number;
  included_evidence_count: number;
  tolerance_m: number | null;
  max_residual_m: number;
  max_orientation_residual_degrees: number;
  evidence: SpatialBeliefEvidence[];
}

export interface SpatialBeliefDetail {
  as_of: string;
  entity_id: string;
  selected_transform_id: string | null;
  selected_constraints: SpatialConstraintAudit[];
  belief: SpatialBeliefAudit | null;
}
