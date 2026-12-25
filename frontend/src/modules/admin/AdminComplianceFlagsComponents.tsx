/* eslint-disable react-refresh/only-export-components */
import {
  IconAlertTriangle,
  IconBook2,
  IconFlag,
  IconShieldLock,
} from "@tabler/icons-react";
import type { ComponentType, ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { formatTimestamp } from "@/lib/formatTimestamp";
import { AdminMetricTile } from "./adminUxControls";
import {
  CLASSIFICATION_LABELS,
  EMPTY_IRB,
  IRB_CONSENT_BASES,
  IRB_REVIEW_TYPES,
  type ComplianceView,
  type EditState,
  type ExportClassification,
  type ExportControlsRow,
  type IrbConsentBasis,
  type IrbEditState,
  type IrbMetadata,
  type IrbReviewType,
  type IrbStatus,
  type ProjectRow,
  deriveIrbStatus,
  projectNeedsComplianceAction,
} from "./AdminComplianceFlagsTypes";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function ComplianceViewButton({
  view,
  active,
  count,
  onClick,
  children,
}: {
  view: ComplianceView;
  active: ComplianceView;
  count: number;
  onClick: (view: ComplianceView) => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={() => onClick(view)}
      className={`rounded border px-3 py-1.5 text-xs ${
        active === view
          ? "selection-glass font-medium text-foreground"
          : "border-border text-muted-foreground hover:bg-surface-hover hover:text-foreground"
      }`}
    >
      {children}
      <span className="ml-1 rounded bg-muted px-1 text-caption">{count}</span>
    </button>
  );
}

export function SummaryTile({
  label,
  value,
}: {
  label: string;
  value: number;
  tone?: "warn" | "good";
}) {
  return <AdminMetricTile label={label} value={value} />;
}

export function IrbStatusBadge({
  status,
  meta,
}: {
  status: IrbStatus;
  meta: IrbMetadata | null;
}) {
  const { t: i18nT } = useI18n();
  const labelMap: Record<IrbStatus, { label: string; cls: string }> = {
    active: {
      label: i18nT("Active"),
      cls: "border-emerald-500/30 bg-emerald-500/10 text-emerald-700",
    },
    expired: {
      label: i18nT("Expired"),
      cls: "border-destructive/30 bg-destructive/10 text-destructive",
    },
    pending: {
      label: i18nT("Pending"),
      cls: "border-amber-500/30 bg-amber-500/10 text-amber-700",
    },
    incomplete: {
      label: i18nT("Incomplete"),
      cls: "border-amber-500/30 bg-amber-500/10 text-amber-700",
    },
    unset: {
      label: i18nT("Unset"),
      cls: "border-border bg-muted text-muted-foreground",
    },
  };
  const entry = labelMap[status];
  return (
    <span
      className={`inline-flex w-fit items-center rounded border px-2 py-0.5 text-xs font-medium ${entry.cls}`}
    >
      {entry.label}
      {meta?.protocol_number
        ? i18nT("· {value0}", { value0: meta.protocol_number })
        : ""}
    </span>
  );
}

function ProjectStatusChip({
  children,
  tone,
}: {
  children: ReactNode;
  tone?: "amber" | "red" | "green";
}) {
  const cls =
    tone === "red"
      ? "border-destructive/30 bg-destructive/10 text-destructive"
      : tone === "green"
        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700"
        : tone === "amber"
          ? "border-amber-500/30 bg-amber-500/10 text-amber-700"
          : "border-border bg-muted text-muted-foreground";
  return (
    <span
      className={`inline-flex items-center rounded border px-2 py-0.5 text-xs font-medium ${cls}`}
    >
      {children}
    </span>
  );
}

export function ComplianceProjectCard({
  project,
  exportRow,
  irb,
  onToggleFerpa,
  onEditExport,
  onClearExport,
  onEditIrb,
  onClearIrb,
}: {
  project: ProjectRow;
  exportRow: ExportControlsRow | undefined;
  irb: IrbMetadata | null;
  onToggleFerpa: (project: ProjectRow) => void;
  onEditExport: (
    project: ProjectRow,
    exportRow: ExportControlsRow | undefined,
  ) => void;
  onClearExport: (project: ProjectRow) => void;
  onEditIrb: (project: ProjectRow, irb: IrbMetadata | null) => void;
  onClearIrb: (project: ProjectRow) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const classification = exportRow?.classification ?? null;
  const irbStatus = deriveIrbStatus(irb);
  const needsAction = projectNeedsComplianceAction({ project, exportRow, irb });
  const exportRestricted = classification !== null && classification !== "none";
  return (
    <article className="rounded border border-border bg-card p-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold text-foreground">
              {project.name}
            </h2>
            {needsAction ? (
              <ProjectStatusChip tone="amber">
                <IconAlertTriangle className="mr-1 h-3 w-3" />
                {i18nRich("Needs action")}
              </ProjectStatusChip>
            ) : null}
          </div>
          <div className="mt-1 font-mono text-caption text-muted-foreground">
            {project.id.slice(0, 8)}
          </div>
        </div>
        <div className="flex flex-wrap gap-1">
          <Button
            size="sm"
            variant="outline"
            onClick={() => onToggleFerpa(project)}
          >
            {project.ferpa_protected
              ? i18nT("Remove FERPA")
              : i18nT("Set FERPA")}
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => onEditExport(project, exportRow)}
          >
            {exportRestricted ? i18nT("Edit export") : i18nT("Set export")}
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => onEditIrb(project, irb)}
          >
            {irb ? i18nT("Edit IRB") : i18nT("Add IRB")}
          </Button>
        </div>
      </div>

      <div className="mt-3 grid gap-2 text-xs md:grid-cols-3">
        <ControlFact
          icon={IconBook2}
          label={defineSourceText("FERPA")}
          value={project.ferpa_protected ? defineSourceText("Protected") : defineSourceText("Off")}
          detail={
            project.ferpa_protected
              ? defineSourceText("Protected reads are disclosure-logged.")
              : defineSourceText("FERPA disclosure logging is not enabled.")
          }
          tone={project.ferpa_protected ? "amber" : undefined}
        />
        <ControlFact
          icon={IconFlag}
          label={defineSourceText("Export controls")}
          value={
            exportRestricted
              ? i18nT(CLASSIFICATION_LABELS[classification])
              : defineSourceText("Unrestricted")
          }
          detail={
            exportRestricted
              ? defineSourceText("Reads require US-person certification.")
              : defineSourceText("No export-control gate is active.")
          }
          tone={exportRestricted ? "red" : undefined}
        />
        <ControlFact
          icon={IconShieldLock}
          label={defineSourceText("IRB / ethics")}
          value={irbStatus}
          detail={irbSummary(irb, irbStatus)}
          tone={irbTone(irbStatus)}
        />
      </div>

      {exportRestricted && !exportRow?.justification ? (
        <div className="mt-3 rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-800">
          {i18nT("Export-controlled project is missing a justification.")}
        </div>
      ) : null}

      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        {exportRow?.declared_at ? (
          <span>
            {i18nRich("Classification declared {value0}", {
              value0: formatTimestamp(exportRow.declared_at),
            })}
          </span>
        ) : (
          <span>{i18nT("No export-control declaration recorded.")}</span>
        )}
        {exportRestricted ? (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => onClearExport(project)}
          >
            {i18nT("Clear export classification")}
          </Button>
        ) : null}
        {irb ? (
          <Button size="sm" variant="ghost" onClick={() => onClearIrb(project)}>
            {i18nT("Clear IRB metadata")}
          </Button>
        ) : null}
      </div>
    </article>
  );
}

function ControlFact({
  icon: Icon,
  label,
  value,
  detail,
  tone,
}: {
  icon: ComponentType<{ className?: string }>;
  label: string;
  value: string;
  detail: string;
  tone?: "amber" | "red" | "green";
}) {
  return (
    <div className="rounded border border-border bg-muted/20 px-3 py-2">
      <div className="flex items-center gap-1 text-caption uppercase tracking-wide text-muted-foreground">
        <Icon className="h-3 w-3" />
        {label}
      </div>
      <div className="mt-1">
        <ProjectStatusChip tone={tone}>{value}</ProjectStatusChip>
      </div>
      <div className="mt-1 text-muted-foreground">{detail}</div>
    </div>
  );
}

function irbSummary(meta: IrbMetadata | null, status: IrbStatus) {
  if (!meta) return defineSourceText("No IRB gate is configured.");
  if (status === "active") return defineSourceText("Regulated reads may proceed.");
  if (status === "expired") return defineSourceText("Expired protocol blocks regulated reads.");
  if (status === "pending")
    return defineSourceText("Future approval date blocks regulated reads.");
  if (status === "incomplete") return defineSourceText("Missing approval or expiration date.");
  return defineSourceText("No IRB gate is configured.");
}

function irbTone(status: IrbStatus) {
  if (status === "active") return "green" as const;
  if (status === "expired") return "red" as const;
  if (status === "pending" || status === "incomplete") return "amber" as const;
  return undefined;
}

export function ExportControlsEditor({
  edit,
  setEdit,
  onCancel,
  onSave,
}: {
  edit: EditState;
  setEdit: (edit: EditState | null) => void;
  onCancel: () => void;
  onSave: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="m-3 rounded border border-border bg-card p-3">
      <h2 className="mb-1 text-sm font-semibold">
        {i18nT("Set export-controls classification")}
      </h2>
      <p className="mb-3 text-xs text-muted-foreground">
        {i18nT(
          "Restricted projects require US-person certification for reads. The justification is recorded for audit review.",
        )}
      </p>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1 text-xs">
          <span className="text-muted-foreground">
            {i18nT("Classification")}
          </span>
          <select
            value={edit.classification}
            onChange={(event) =>
              setEdit({
                ...edit,
                classification: event.target.value as ExportClassification,
              })
            }
            className="rounded border border-border bg-background px-2 py-1 text-sm"
          >
            <option value="ITAR">{i18nT("ITAR")}</option>
            <option value="EAR">{i18nT("EAR")}</option>
            <option value="other">{i18nT("Other")}</option>
            <option value="none">{i18nT("None (unrestricted)")}</option>
          </select>
        </label>
        <label className="col-span-full flex flex-col gap-1 text-xs">
          <span className="text-muted-foreground">
            {i18nT("Justification")}
          </span>
          <input
            type="text"
            value={edit.justification}
            onChange={(event) =>
              setEdit({ ...edit, justification: event.target.value })
            }
            placeholder={i18nT("e.g. ITAR Cat. XI: encryption research data")}
            className="rounded border border-border bg-background px-2 py-1 text-sm"
          />
        </label>
      </div>
      <div className="mt-3 flex justify-end gap-2">
        <Button size="sm" variant="ghost" onClick={onCancel}>
          {i18nT("Cancel")}
        </Button>
        <Button size="sm" onClick={onSave}>
          {i18nT("Save classification")}
        </Button>
      </div>
    </div>
  );
}

export function IrbEditor({
  editIrb,
  setEditIrb,
  onCancel,
  onSave,
}: {
  editIrb: IrbEditState;
  setEditIrb: (edit: IrbEditState | null) => void;
  onCancel: () => void;
  onSave: () => void;
}) {
  const { t: i18nT } = useI18n();
  const update = (patch: Partial<IrbMetadata>) =>
    setEditIrb({
      ...editIrb,
      metadata: { ...editIrb.metadata, ...patch },
    });
  return (
    <div className="m-3 rounded border border-border bg-card p-3">
      <h2 className="mb-1 text-sm font-semibold">
        {i18nT("Set IRB / ethics metadata")}
      </h2>
      <p className="mb-3 text-xs text-muted-foreground">
        {i18nT(
          "Expired, pending, or incomplete protocols block regulated reads.",
        )}
      </p>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <TextField
          label={defineSourceText("Protocol number")}
          value={editIrb.metadata.protocol_number}
          onChange={(protocol_number) => update({ protocol_number })}
          placeholder={i18nT("IRB-2026-001")}
        />
        <SelectField
          label={defineSourceText("Review type")}
          value={editIrb.metadata.review_type}
          options={IRB_REVIEW_TYPES}
          onChange={(review_type) =>
            update({ review_type: review_type as IrbReviewType | null })
          }
        />
        <DateField
          label={defineSourceText("Approval date")}
          value={editIrb.metadata.approval_date}
          onChange={(approval_date) => update({ approval_date })}
        />
        <DateField
          label={defineSourceText("Expiration date")}
          value={editIrb.metadata.expiration_date}
          onChange={(expiration_date) => update({ expiration_date })}
        />
        <TextField
          label={defineSourceText("Institution")}
          value={editIrb.metadata.institution}
          onChange={(institution) => update({ institution })}
          placeholder={i18nT("Univ of Example IRB-A")}
        />
        <TextField
          label={defineSourceText("Principal investigator")}
          value={editIrb.metadata.principal_investigator}
          onChange={(principal_investigator) =>
            update({ principal_investigator })
          }
          placeholder={i18nT("Dr. Example")}
        />
        <SelectField
          label={defineSourceText("Consent basis")}
          value={editIrb.metadata.consent_basis}
          options={IRB_CONSENT_BASES}
          onChange={(consent_basis) =>
            update({ consent_basis: consent_basis as IrbConsentBasis | null })
          }
        />
        <TextField
          label={defineSourceText("Notes")}
          value={editIrb.metadata.notes}
          onChange={(notes) => update({ notes })}
          placeholder={i18nT("Protocol short title, study arm refs, etc.")}
        />
      </div>
      <div className="mt-3 flex justify-end gap-2">
        <Button size="sm" variant="ghost" onClick={onCancel}>
          {i18nT("Cancel")}
        </Button>
        <Button size="sm" onClick={onSave}>
          {i18nT("Save IRB metadata")}
        </Button>
      </div>
    </div>
  );
}

function TextField({
  label,
  value,
  onChange,
  placeholder,
}: {
  label: string;
  value: string | null;
  onChange: (value: string | null) => void;
  placeholder?: string;
}) {
  return (
    <label className="flex flex-col gap-1 text-xs">
      <span className="text-muted-foreground">{label}</span>
      <input
        type="text"
        value={value ?? ""}
        onChange={(event) => onChange(event.target.value || null)}
        placeholder={placeholder}
        className="rounded border border-border bg-background px-2 py-1 text-sm"
      />
    </label>
  );
}

function DateField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string | null;
  onChange: (value: string | null) => void;
}) {
  return (
    <label className="flex flex-col gap-1 text-xs">
      <span className="text-muted-foreground">{label}</span>
      <input
        type="date"
        value={value ?? ""}
        onChange={(event) => onChange(event.target.value || null)}
        className="rounded border border-border bg-background px-2 py-1 text-sm"
      />
    </label>
  );
}

function SelectField({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string | null;
  options: string[];
  onChange: (value: string | null) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <label className="flex flex-col gap-1 text-xs">
      <span className="text-muted-foreground">{label}</span>
      <select
        value={value ?? ""}
        onChange={(event) => onChange(event.target.value || null)}
        className="rounded border border-border bg-background px-2 py-1 text-sm"
      >
        <option value="">{i18nT("None")}</option>
        {options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    </label>
  );
}

export function editIrbState(
  project: ProjectRow,
  irb: IrbMetadata | null,
): IrbEditState {
  return {
    projectId: project.id,
    metadata: irb ?? EMPTY_IRB,
  };
}
