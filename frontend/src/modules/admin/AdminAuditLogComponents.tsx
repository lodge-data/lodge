/* eslint-disable react-refresh/only-export-components */
import {
  IconCircleCheck,
  IconCopy,
  IconExternalLink,
  IconFileSearch,
  IconShieldCheck,
} from "@tabler/icons-react";
import { toast } from "sonner";
import type { MultiSelectOption } from "@/components/ui/multi-select-popover";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { StructuredJsonViewer } from "./adminUxControls";
import { ActionTooltip } from "./UserManagementComponents";
import {
  defineSourceText,
  defineText,
  useI18n,
  getActiveLocale,
} from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export interface AuditLogEntry {
  id: string;
  created_at: string;
  actor_user_id: string | null;
  actor_email: string | null;
  event_type: string;
  outcome: string;
  target_type: string | null;
  target_id: string | null;
  ip_address: string | null;
  user_agent: string | null;
  details: Record<string, unknown>;
  prev_hash: string | null;
  row_hash: string | null;
}

export interface AuditChainVerifyResponse {
  ok: boolean;
  total_rows: number;
  verified_rows: number;
  first_tamper_id: string | null;
  first_tamper_reason: string | null;
}

export const EVENT_OPTIONS: Array<
  Omit<MultiSelectOption, "label"> & { label: LocalizedText }
> = [
  { value: "login.success", label: defineText("Login succeeded") },
  { value: "login.failure", label: defineText("Login failed") },
  { value: "logout", label: defineText("Logged out") },
  { value: "admin.user.create", label: defineText("User created") },
  { value: "admin.user.update", label: defineText("User updated") },
  { value: "admin.user.delete", label: defineText("User deleted") },
  { value: "admin.user.revoke_sessions", label: defineText("Sessions revoked") },
  { value: "asset.archive", label: defineText("Asset archived") },
  { value: "asset.restore", label: defineText("Asset restored") },
  { value: "backup.create", label: defineText("Backup created") },
  { value: "backup.delete", label: defineText("Backup deleted") },
  { value: "backup.upload", label: defineText("Backup uploaded") },
  { value: "backup.scheduled", label: defineText("Backup scheduled") },
  { value: "retention.purge.scheduled", label: defineText("Retention purge") },
  { value: "share.link.issued", label: defineText("Share link issued") },
  { value: "share.link.redeemed", label: defineText("Share link used") },
  { value: "share.link.redeem_failed", label: defineText("Share link failed") },
  { value: "model.runner.registered", label: defineText("GPU runner registered") },
  { value: "model.runner.disabled", label: defineText("GPU runner disabled") },
  { value: "model.runner.token_rotated", label: defineText("GPU runner token replaced") },
  { value: "model.version.approved", label: defineText("Model version approved") },
];

export const CATEGORY_LABELS: Record<string, LocalizedText> = {
  auth_failures: defineText("Auth failures"),
  auth_admin: defineText("User admin"),
  auth_sessions: defineText("Sessions"),
  asset_lifecycle: defineText("Asset lifecycle"),
  realtime_activity: defineText("Realtime"),
  share_access: defineText("Share access"),
  model_compute: defineText("Model compute"),
};

export const OUTCOME_OPTIONS: Array<
  Omit<MultiSelectOption, "label"> & { label: LocalizedText }
> = [
  { value: "success", label: defineText("Success") },
  { value: "failure", label: defineText("Failure") },
  { value: "denied", label: defineText("Denied") },
];

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(getActiveLocale());
}

export function eventLabel(
  eventType: string,
  translate: (text: LocalizedText) => string,
): string {
  const descriptor = EVENT_OPTIONS.find((option) => option.value === eventType)?.label;
  return (
    (descriptor ? translate(descriptor) : null) ?? humanize(eventType)
  );
}

export function humanize(value: string): string {
  return value
    .replace(/^admin\./, "")
    .replaceAll(".", " ")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (match) => match.toUpperCase());
}

export function outcomeClass(outcome: string): string {
  if (outcome === "success") {
    return "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300";
  }
  if (outcome === "failure") return "bg-destructive/15 text-destructive";
  if (outcome === "denied") {
    return "bg-amber-500/15 text-amber-700 dark:text-amber-300";
  }
  return "bg-muted text-muted-foreground";
}

export function targetLabel(entry: AuditLogEntry): string {
  if (!entry.target_type && !entry.target_id) return defineSourceText("System");
  if (!entry.target_id) return humanize(entry.target_type ?? "target");
  return `${humanize(entry.target_type ?? "Target")} ${entry.target_id}`;
}

export function detailSummary(details: Record<string, unknown>): string {
  const entries = Object.entries(details);
  if (entries.length === 0) return defineSourceText("No extra details");
  return entries
    .slice(0, 2)
    .map(([key, value]) => `${humanize(key)}: ${formatDetail(value)}`)
    .join(" · ");
}

export function toIsoOrNull(local: string): string | null {
  if (!local) return null;
  const parsed = new Date(local);
  return Number.isNaN(parsed.valueOf()) ? null : parsed.toISOString();
}

export function exportAuditEvents(entries: AuditLogEntry[]) {
  const csv = [
    [
      "created_at",
      "event",
      "outcome",
      "actor",
      "target_type",
      "target_id",
      "ip_address",
      "row_hash",
    ],
    ...entries.map((entry) => [
      entry.created_at,
      entry.event_type,
      entry.outcome,
      entry.actor_email ?? "",
      entry.target_type ?? "",
      entry.target_id ?? "",
      entry.ip_address ?? "",
      entry.row_hash ?? "",
    ]),
  ]
    .map((row) =>
      row.map((cell) => `"${String(cell).replaceAll('"', '""')}"`).join(","),
    )
    .join("\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "lodge-audit-events.csv";
  link.click();
  URL.revokeObjectURL(url);
}

export function IntegrityCard({
  chain,
  verifying,
  onVerify,
}: {
  chain: AuditChainVerifyResponse | null;
  verifying: boolean;
  onVerify: () => void;
}) {
  const { t: i18nT } = useI18n();
  const ok = chain?.ok === true;
  return (
    <div className="flex items-center justify-between gap-2 rounded border border-border bg-background px-3 py-2">
      <div className="min-w-0">
        <div className="flex items-center gap-1.5 text-sm font-medium">
          {ok ? (
            <IconShieldCheck size={16} className="text-emerald-600" />
          ) : (
            <IconFileSearch size={16} className="text-muted-foreground" />
          )}
          {chain
            ? ok
              ? i18nT("Audit chain verified")
              : i18nT("Audit chain needs review")
            : i18nT("Audit chain status")}
        </div>
        <p className="truncate text-xs text-muted-foreground">
          {chain
            ? i18nT("{value0} / {value1} rows verified", {
                value0: chain.verified_rows.toLocaleString(getActiveLocale()),
                value1: chain.total_rows.toLocaleString(getActiveLocale()),
              })
            : i18nT("Run verification to prove log integrity.")}
        </p>
      </div>
      <ActionTooltip label={defineSourceText("Verify audit chain")}>
        <Button
          size="sm"
          variant="outline"
          onClick={onVerify}
          disabled={verifying}
          aria-label={i18nT("Verify audit chain")}
        >
          <IconCircleCheck
            size={14}
            className={verifying ? "animate-spin" : ""}
          />
        </Button>
      </ActionTooltip>
    </div>
  );
}

export function AuditInspector({ entry }: { entry: AuditLogEntry | null }) {
  const { t: i18nT } = useI18n();
  if (!entry) {
    return (
      <aside className="hidden border-l border-border p-4 text-sm text-muted-foreground lg:block">
        {i18nT("Select an audit event to inspect evidence.")}
      </aside>
    );
  }
  return (
    <aside className="min-h-0 overflow-auto border-l border-border bg-muted/10 p-3">
      <div className="mb-3 flex items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-foreground">
            {eventLabel(entry.event_type, i18nT)}
          </h2>
          <p className="font-mono text-caption text-muted-foreground">
            {entry.event_type}
          </p>
        </div>
        <span
          className={cn(
            "rounded px-1.5 py-0.5 text-caption font-medium",
            outcomeClass(entry.outcome),
          )}
        >
          {entry.outcome}
        </span>
      </div>
      <InspectorField label={defineSourceText("When")} value={formatDate(entry.created_at)} />
      <InspectorField label={defineSourceText("Actor")} value={entry.actor_email ?? defineSourceText("System")} />
      <InspectorField label={defineSourceText("Target")} value={targetLabel(entry)} />
      <InspectorField label={defineSourceText("IP address")} value={entry.ip_address ?? "—"} />
      <InspectorField label={defineSourceText("User agent")} value={entry.user_agent ?? "—"} />
      <div className="mt-3 rounded border border-border bg-background p-2">
        <div className="mb-1 text-caption font-semibold uppercase text-muted-foreground">
          {i18nT("Hash evidence")}
        </div>
        <CopyRow label={defineSourceText("Previous")} value={entry.prev_hash} />
        <CopyRow label={defineSourceText("Row")} value={entry.row_hash} />
      </div>
      <div className="mt-3 rounded border border-border bg-background p-2">
        <div className="mb-1 flex items-center justify-between">
          <span className="text-caption font-semibold uppercase text-muted-foreground">
            {i18nT("Event details")}
          </span>
          {entry.target_id && (
            <IconExternalLink size={13} className="text-muted-foreground" />
          )}
        </div>
        <StructuredJsonViewer value={entry.details} />
      </div>
    </aside>
  );
}

function InspectorField({
  label,
  value,
}: {
  label: LocalizedText;
  value: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="border-t border-border py-2">
      <div className="text-caption font-semibold uppercase text-muted-foreground">
        {i18nT(label)}
      </div>
      <div className="mt-0.5 break-words text-xs text-foreground">{value}</div>
    </div>
  );
}

function CopyRow({
  label,
  value,
}: {
  label: LocalizedText;
  value: string | null;
}) {
  const { t: i18nT } = useI18n();
  async function copy() {
    if (!value) return;
    await navigator.clipboard.writeText(value);
    toast.success(i18nT("Copied hash"));
  }
  return (
    <div className="flex items-center justify-between gap-2 py-1 text-xs">
      <span className="text-muted-foreground">{i18nT(label)}</span>
      <button
        type="button"
        onClick={copy}
        disabled={!value}
        aria-label={i18nT("Copy {value0} hash", {
          value0: i18nT(label).toLowerCase(),
        })}
        className="inline-flex min-w-0 items-center gap-1 rounded px-1 py-0.5 font-mono text-caption hover:bg-surface-hover disabled:opacity-50"
      >
        <span className="truncate">{shortHash(value)}</span>
        <IconCopy size={11} />
      </button>
    </div>
  );
}

function formatDetail(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value)) {
    return defineSourceText("{count, plural, one {# item} other {# items}}", {
      count: value.length,
    });
  }
  return "details";
}

function shortHash(value: string | null): string {
  return value ? `${value.slice(0, 12)}...${value.slice(-8)}` : "—";
}
