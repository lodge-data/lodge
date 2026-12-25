import type { LocalizedText } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
export interface ProjectRow {
  id: string;
  name: string;
  owner_id: string;
  ferpa_protected: boolean;
}

export type ExportClassification = "none" | "ITAR" | "EAR" | "other";

export interface ExportControlsRow {
  project_id: string;
  classification: ExportClassification | null;
  justification: string | null;
  declared_by: string | null;
  declared_at: string | null;
}

export type IrbReviewType =
  | "Exempt"
  | "Expedited"
  | "FullBoard"
  | "NotHumanSubjects"
  | "Other";
export type IrbConsentBasis =
  | "InformedConsent"
  | "WaiverOfConsent"
  | "PublicData"
  | "Deidentified"
  | "Other";

export interface IrbMetadata {
  protocol_number: string | null;
  review_type: IrbReviewType | null;
  institution: string | null;
  principal_investigator: string | null;
  approval_date: string | null;
  expiration_date: string | null;
  consent_basis: IrbConsentBasis | null;
  notes: string | null;
}

export type IrbStatus = "active" | "expired" | "pending" | "incomplete" | "unset";
export type ComplianceView = "needs_action" | "ferpa" | "export" | "irb" | "all";

export interface EditState {
  projectId: string;
  classification: ExportClassification;
  justification: string;
}

export interface IrbEditState {
  projectId: string;
  metadata: IrbMetadata;
}

export const CLASSIFICATION_LABELS: Record<ExportClassification, LocalizedText> = {
  none: defineText("None"),
  ITAR: defineText("ITAR"),
  EAR: defineText("EAR"),
  other: defineText("Other"),
};

export const IRB_REVIEW_TYPES: IrbReviewType[] = [
  "Exempt",
  "Expedited",
  "FullBoard",
  "NotHumanSubjects",
  "Other",
];

export const IRB_CONSENT_BASES: IrbConsentBasis[] = [
  "InformedConsent",
  "WaiverOfConsent",
  "PublicData",
  "Deidentified",
  "Other",
];

export const EMPTY_IRB: IrbMetadata = {
  protocol_number: null,
  review_type: null,
  institution: null,
  principal_investigator: null,
  approval_date: null,
  expiration_date: null,
  consent_basis: null,
  notes: null,
};

export function deriveIrbStatus(meta: IrbMetadata | null): IrbStatus {
  if (!meta) return "unset";
  if (!meta.approval_date || !meta.expiration_date) return "incomplete";
  const today = new Date().toISOString().slice(0, 10);
  if (meta.approval_date > today) return "pending";
  if (meta.expiration_date <= today) return "expired";
  return "active";
}

export function projectNeedsComplianceAction(args: {
  project: ProjectRow;
  exportRow: ExportControlsRow | undefined;
  irb: IrbMetadata | null;
}) {
  const classification = args.exportRow?.classification ?? null;
  const irbStatus = deriveIrbStatus(args.irb);
  return (
    (classification !== null && classification !== "none" && !args.exportRow?.justification) ||
    irbStatus === "expired" ||
    irbStatus === "pending" ||
    irbStatus === "incomplete"
  );
}
