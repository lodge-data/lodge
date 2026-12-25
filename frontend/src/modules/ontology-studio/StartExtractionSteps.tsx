import type { ReactNode } from "react";
import { IconFileText, IconTable } from "@tabler/icons-react";

import { Input } from "@/components/ui/input";
import { ConfigurationFieldLabel } from "@/components/workbench/ConfigurationWalkthrough";
import { formatNumber } from "@/lib/format";
import {
  defineSourceText,
  useI18n,
} from "@/lib/i18n";
import type { ExtractionScopeKind } from "@/modules/admin/ontologyCompleteness/extractionBatchApi";
import type { CompletenessAsset } from "@/modules/admin/ontologyCompleteness/types";

import { EXTRACTION_SCOPE_OPTIONS } from "./StartExtractionModel";

export type ExtractionSourceType = "documents" | "datatables";

export interface ExtractionExecutionSettingsProps {
  concurrency: number;
  chunkSize: number;
  rateStop: string;
  projectRelationships: boolean;
  onConcurrency: (value: number) => void;
  onChunkSize: (value: number) => void;
  onRateStop: (value: string) => void;
  onProjectRelationships: (value: boolean) => void;
}

export function SourceTypeStep({ value, documentDisabled, onChange }: {
  value: ExtractionSourceType;
  documentDisabled: boolean;
  onChange: (value: ExtractionSourceType) => void;
}) {
  const { t: i18nT } = useI18n();
  const options = [
    {
      value: "documents" as const,
      title: i18nT("Documents and prose"),
      hint: documentDisabled ? i18nT("A document extraction batch is already active") : i18nT("Find items and links in text"),
      Icon: IconFileText,
      disabled: documentDisabled,
    },
    {
      value: "datatables" as const,
      title: i18nT("Table rows"),
      hint: i18nT("Turn table rows into items and links"),
      Icon: IconTable,
      disabled: false,
    },
  ];
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-base font-semibold">{i18nT("Where should Lodge find items?")}</h3>
        <p className="mt-1 text-sm text-muted-foreground">{i18nT("The source type determines the contract you configure next.")}</p>
      </div>
      <div className="divide-y divide-border border border-border">
        {options.map((option) => (
          <label key={option.value} className={`flex gap-3 p-3 ${option.disabled ? "cursor-not-allowed opacity-50" : "cursor-pointer hover:bg-muted/40"}`}>
            <input type="radio" className="mt-1" disabled={option.disabled} checked={value === option.value} onChange={() => onChange(option.value)} />
            <option.Icon className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
            <span>
              <span className="block text-sm font-medium">{option.title}</span>
              <span className="block text-xs text-muted-foreground">{option.hint}</span>
            </span>
          </label>
        ))}
      </div>
    </div>
  );
}

export function DataTableStep({ tables, value, onChange, loading = false, error, onRetry }: {
  tables: CompletenessAsset[];
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  value: string;
  onChange: (value: string) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-base font-semibold">{i18nT("Which table should Lodge pull from?")}</h3>
        <p className="mt-1 text-sm text-muted-foreground">{i18nT("Use an active mapping to run extraction, or configure one for a new table.")}</p>
      </div>
      {loading ? <p role="status" className="text-sm text-muted-foreground">{i18nT("Loading tables…")}</p> : error ? <div role="alert" className="text-sm text-destructive">{error}<button type="button" className="ml-2 underline" onClick={onRetry}>{i18nT("Retry")}</button></div> : tables.length === 0 ? (
        <div className="border border-dashed border-border px-3 py-4 text-sm text-muted-foreground">{i18nT("No tables are available in this project yet.")}</div>
      ) : (
        <label className="grid gap-1.5 text-xs font-medium">
          {i18nT("Table")}
          <select
            aria-label={i18nT("Table")}
            className="h-9 w-full border border-border bg-background px-2 text-sm"
            value={value}
            onChange={(event) => onChange(event.target.value)}
          >
            <option value="">{i18nT("Choose a table")}</option>
            {tables.map((table) => (
              <option key={table.asset_id} value={table.asset_id}>
                {table.name} · {table.mapping_count > 0
                  ? i18nT("{count, plural, one {# existing mapping} other {# existing mappings}}", { count: table.mapping_count })
                  : i18nT("No mapping configured")}
              </option>
            ))}
          </select>
        </label>
      )}
    </div>
  );
}

export function ScopeStep({ selectedCount, counts, scope, onScope }: {
  selectedCount: number;
  counts: Partial<Record<ExtractionScopeKind, number>>;
  scope: ExtractionScopeKind;
  onScope: (scope: ExtractionScopeKind) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="space-y-4">
      <h3 className="text-base font-semibold">{i18nT("What should this run extract?")}</h3>
      <p className="text-xs text-muted-foreground">{i18nT("Only documents with configured, ready extraction contracts are included.")}</p>
      <div className="divide-y divide-border border border-border">
        {EXTRACTION_SCOPE_OPTIONS.map((option) => {
          const selected = option.value === "selected";
          const count = counts[option.value];
          const disabled = selected && selectedCount === 0;
          return (
            <label key={option.value} className={`flex gap-3 p-3 ${disabled ? "cursor-not-allowed opacity-50" : "cursor-pointer hover:bg-muted/40"}`}>
              <input type="radio" className="mt-1" disabled={disabled} checked={scope === option.value} onChange={() => onScope(option.value)} />
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-medium">{i18nT(option.label)}</span>
                <span className="block text-xs text-muted-foreground">{i18nT(option.hint)}</span>
              </span>
              <span className="text-xs tabular-nums text-muted-foreground">{count == null ? "" : formatNumber(count)}</span>
            </label>
          );
        })}
      </div>
    </div>
  );
}

export function ExecutionStep(props: ExtractionExecutionSettingsProps) {
  const { t: i18nT } = useI18n();
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-base font-semibold">{i18nT("How should it run?")}</h3>
        <p className="mt-1 text-sm text-muted-foreground">{i18nT("These settings apply only to this batch and remain visible on its run record.")}</p>
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        <KnobField label={defineSourceText("Concurrency")} help={defineSourceText("The maximum number of extraction chunks processed at the same time. Higher values finish sooner but consume more provider and worker capacity.")}>
          <Input type="number" min={1} max={12} value={props.concurrency} onChange={(event) => props.onConcurrency(clamp(Number(event.target.value), 1, 12))} />
        </KnobField>
        <KnobField label={defineSourceText("Chunk tokens")} help={defineSourceText("The target maximum size of each model input chunk. Larger chunks preserve more surrounding context but cost more and may take longer.")}>
          <Input type="number" min={1000} max={200000} step={500} value={props.chunkSize} onChange={(event) => props.onChunkSize(clamp(Number(event.target.value), 1000, 200000))} />
        </KnobField>
        <KnobField label={defineSourceText("Rate-limit stop")} help={defineSourceText("Stop dispatching new extraction work after this many rate-limit responses. Leave it off to use the normal retry policy without an early stop.")}>
          <Input type="number" min={0} placeholder={i18nT("Off")} value={props.rateStop} onChange={(event) => props.onRateStop(event.target.value)} />
        </KnobField>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={props.projectRelationships} onChange={(event) => props.onProjectRelationships(event.target.checked)} />
        {i18nT("Add links to the project")}
      </label>
    </div>
  );
}

export function ReviewRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[8rem_minmax(0,1fr)] gap-3 px-3 py-2.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="font-medium">{value}</dd>
    </div>
  );
}

function KnobField({ label, help, children }: { label: string; help: string; children: ReactNode }) {
  return (
    <label className="space-y-1 text-xs text-muted-foreground">
      <ConfigurationFieldLabel label={label} help={help} />
      {children}
    </label>
  );
}

function clamp(value: number, min: number, max: number): number {
  return Number.isFinite(value) ? Math.min(max, Math.max(min, Math.round(value))) : min;
}
