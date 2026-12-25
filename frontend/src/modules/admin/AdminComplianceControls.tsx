import {
  IconAlertTriangle,
  IconArrowRight,
  IconCheck,
  IconCircleDashed,
  IconDownload,
  IconHandStop,
  IconRefresh,
  IconShieldCheck,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { formatTimestamp } from "@/lib/formatTimestamp";
import { AdminMetricTile } from "./adminUxControls";
import { ActionTooltip } from "./UserManagementComponents";
import {
  defineSourceText,
  defineText,
  useI18n,
  getActiveLocale,
} from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

type ControlStatus =
  | "implemented"
  | "degraded"
  | "not_implemented"
  | "manual_attestation";
type ControlView = "needs_action" | "manual" | "ready" | "all";

interface ControlEvidenceItem {
  id: string;
  criterion: string;
  category: string;
  title: LocalizedText;
  status: ControlStatus;
  summary: string;
  evidence: Record<string, unknown>;
  last_evidence_at: string | null;
}

interface ControlsResponse {
  collected_at: string;
  controls: ControlEvidenceItem[];
  summary: Record<ControlStatus, number>;
}

const STATUS_META: Record<
  ControlStatus,
  { label: LocalizedText; className: string; icon: typeof IconCheck }
> = {
  implemented: {
    label: defineText("Ready"),
    className: "border-emerald-500/30 bg-emerald-500/10 text-emerald-700",
    icon: IconCheck,
  },
  degraded: {
    label: defineText("Needs review"),
    className: "border-amber-500/30 bg-amber-500/10 text-amber-700",
    icon: IconAlertTriangle,
  },
  not_implemented: {
    label: defineText("Needs action"),
    className: "border-destructive/30 bg-destructive/10 text-destructive",
    icon: IconX,
  },
  manual_attestation: {
    label: defineText("Manual evidence"),
    className: "border-border bg-muted/40 text-muted-foreground",
    icon: IconHandStop,
  },
};

const CATEGORY_LABEL: Record<string, LocalizedText> = {
  access_control: defineText("Access control"),
  audit_logging: defineText("Audit logging"),
  encryption: defineText("Encryption"),
  monitoring: defineText("Monitoring"),
  backup_recovery: defineText("Backup & recovery"),
  incident_response: defineText("Incident response"),
  data_lifecycle: defineText("Data lifecycle"),
  change_management: defineText("Change management"),
};

const CONTROL_ACTIONS: Record<string, { label: LocalizedText; href: string }> =
  {
    cc6_1_authentication: {
      label: defineText("Open Users"),
      href: "/admin/users",
    },
    cc6_2_privileged_access: {
      label: defineText("Open Audit Log"),
      href: "/admin/audit",
    },
    cc7_2_audit_chain_integrity: {
      label: defineText("Open Audit Log"),
      href: "/admin/audit",
    },
    cc6_7_encryption_object_storage: {
      label: defineText("Open Storage"),
      href: "/admin/storage",
    },
    cc6_7_encryption_secrets: {
      label: defineText("Open Security Review"),
      href: "/admin/security-review",
    },
    cc6_7_encryption_in_transit: {
      label: defineText("Open Config"),
      href: "/admin/config",
    },
    cc7_1_synthetic_monitoring: {
      label: defineText("Open Scheduled Tasks"),
      href: "/admin/scheduled-tasks",
    },
    cc4_1_observability: {
      label: defineText("Open Observability"),
      href: "/admin/observability",
    },
    a1_2_base_backups: { label: defineText("Open DR"), href: "/admin/dr" },
    a1_3_pitr_drill: { label: defineText("Open DR"), href: "/admin/dr" },
    a1_3_object_storage_drill: {
      label: defineText("Open DR"),
      href: "/admin/dr",
    },
    cc7_3_dr_alerts: {
      label: defineText("Open Scheduled Tasks"),
      href: "/admin/scheduled-tasks",
    },
    c1_2_retention: {
      label: defineText("Open Retention"),
      href: "/admin/retention-policies",
    },
    cc8_1_change_management: {
      label: defineText("Open Config"),
      href: "/admin/config",
    },
  };

function isNeedsAction(control: ControlEvidenceItem) {
  return control.status === "degraded" || control.status === "not_implemented";
}

function statusRank(status: ControlStatus): number {
  if (status === "not_implemented") return 0;
  if (status === "degraded") return 1;
  if (status === "manual_attestation") return 2;
  return 3;
}

function humanizeKey(key: string): string {
  return key
    .replace(/_/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "None";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString(getActiveLocale());
  if (typeof value === "string") return value;
  return "Available in JSON export";
}

function readinessAnswer(summary: ControlsResponse["summary"]) {
  const needsAction = summary.degraded + summary.not_implemented;
  if (needsAction > 0) {
    return defineSourceText(
      "{count, plural, one {# control needs action} other {# controls need action}}",
      { count: needsAction },
    );
  }
  if (summary.manual_attestation > 0) {
    return defineSourceText(
      "{count, plural, one {# manual attestation remaining} other {# manual attestations remaining}}",
      { count: summary.manual_attestation },
    );
  }
  return "SOC 2 controls are ready";
}

function filterControls(controls: ControlEvidenceItem[], view: ControlView) {
  const filtered = controls.filter((control) => {
    if (view === "needs_action") return isNeedsAction(control);
    if (view === "manual") return control.status === "manual_attestation";
    if (view === "ready") return control.status === "implemented";
    return true;
  });
  return filtered.sort(
    (a, b) =>
      statusRank(a.status) - statusRank(b.status) ||
      a.category.localeCompare(b.category) ||
      a.criterion.localeCompare(b.criterion),
  );
}

function StatusBadge({ status }: { status: ControlStatus }) {
  const { t: i18nT } = useI18n();
  const meta = STATUS_META[status];
  const Icon = meta.icon;
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-xs font-medium ${meta.className}`}
    >
      <Icon size={12} />
      {i18nT(meta.label)}
    </span>
  );
}

function SummaryTile({
  label,
  count,
}: {
  label: LocalizedText;
  count: number;
  status: ControlStatus;
}) {
  const { t: i18nT } = useI18n();
  return <AdminMetricTile label={i18nT(label)} value={count} />;
}

function ViewButton({
  view,
  active,
  count,
  children,
  onClick,
}: {
  view: ControlView;
  active: ControlView;
  count: number;
  children: React.ReactNode;
  onClick: (view: ControlView) => void;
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

function EvidenceDetails({ evidence }: { evidence: Record<string, unknown> }) {
  const { t: i18nT } = useI18n();
  const entries = Object.entries(evidence);
  if (entries.length === 0) {
    return (
      <span className="text-xs text-muted-foreground">
        {i18nT("No programmatic evidence is available for this control.")}
      </span>
    );
  }
  return (
    <dl className="grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-3">
      {entries.map(([key, value]) => (
        <div
          key={key}
          className="min-w-0 rounded border border-border bg-muted/20 px-2 py-1.5"
        >
          <dt className="text-caption uppercase tracking-wide text-muted-foreground">
            {humanizeKey(key)}
          </dt>
          <dd className="break-words text-foreground">{formatValue(value)}</dd>
        </div>
      ))}
    </dl>
  );
}

function ControlCard({ control }: { control: ControlEvidenceItem }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const action = CONTROL_ACTIONS[control.id] ?? {
    label: i18nT("Open Evidence"),
    href: "/admin/evidence",
  };
  return (
    <article className="rounded border border-border bg-card p-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-xs text-muted-foreground">
              {control.criterion}
            </span>
            <h2 className="text-sm font-semibold text-foreground">
              {i18nT(control.title)}
            </h2>
            <StatusBadge status={control.status} />
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            {control.summary}
          </p>
        </div>
        <Button
          asChild
          size="sm"
          variant={isNeedsAction(control) ? "default" : "outline"}
        >
          <Link to={action.href}>
            {i18nT(action.label)}
            <IconArrowRight className="ml-1 h-3.5 w-3.5" />
          </Link>
        </Button>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span>{i18nT(CATEGORY_LABEL[control.category] ?? control.category)}</span>
        <span>·</span>
        <span>
          {i18nRich("Evidence {value0}", {
            value0: control.last_evidence_at
              ? formatTimestamp(control.last_evidence_at)
              : i18nT("not recorded"),
          })}
        </span>
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          className="ml-auto rounded border border-border px-2 py-1 hover:bg-surface-hover hover:text-foreground"
        >
          {expanded ? i18nT("Hide evidence") : i18nT("Show evidence")}
        </button>
      </div>
      {expanded ? (
        <div className="mt-3 border-t border-border pt-3">
          <EvidenceDetails evidence={control.evidence} />
        </div>
      ) : null}
    </article>
  );
}

export function AdminComplianceControls() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [data, setData] = useState<ControlsResponse | null>(null);
  const [view, setView] = useState<ControlView>("needs_action");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await apiFetch<ControlsResponse>(
        "/admin/compliance/controls",
      );
      setData(response);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const visibleControls = useMemo(
    () => filterControls(data?.controls ?? [], view),
    [data, view],
  );

  const downloadJson = () => {
    if (!data) return;
    const blob = new Blob([JSON.stringify(data, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `lodge-soc2-controls-${data.collected_at.replace(/[:.]/g, "-")}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const needsActionCount = data
    ? data.summary.degraded + data.summary.not_implemented
    : 0;

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconShieldCheck className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("SOC 2 Controls")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={downloadJson}
            disabled={!data}
          >
            <IconDownload className="mr-1 h-3.5 w-3.5" />
            {i18nT("Download JSON")}
          </Button>
          <ActionTooltip label={defineSourceText("Refresh controls")}>
            <Button
              size="icon"
              variant="outline"
              onClick={load}
              disabled={loading}
              aria-label={i18nT("Refresh controls")}
            >
              <IconRefresh
                className={`h-4 w-4 ${loading ? "animate-spin" : ""}`}
              />
            </Button>
          </ActionTooltip>
        </div>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      {!data && !error ? (
        <div className="flex-1 p-3">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <IconCircleDashed className="animate-spin" size={14} />
            {i18nT("Loading SOC 2 controls...")}
          </div>
        </div>
      ) : null}

      {data ? (
        <>
          <div className="grid gap-3 border-b border-border bg-muted/20 p-3 lg:grid-cols-[minmax(0,1fr)_auto]">
            <div>
              <div className="text-xs font-semibold text-muted-foreground">
                {i18nT("Readiness answer")}
              </div>
              <div className="mt-1 text-xl font-semibold text-foreground">
                {readinessAnswer(data.summary)}
              </div>
              <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
                {i18nT(
                  "This is the operator readiness board. Fix Needs action controls, record manual attestations, then export the machine-readable evidence packet for audit review.",
                )}
              </p>
              <div className="mt-2 text-xs text-muted-foreground">
                {i18nRich("Collected at {value0}", {
                  value0: formatTimestamp(data.collected_at),
                })}
              </div>
            </div>
            <div className="grid min-w-96 grid-cols-4 gap-2">
              <SummaryTile
                label={defineSourceText("Ready")}
                count={data.summary.implemented}
                status="implemented"
              />
              <SummaryTile
                label={defineSourceText("Review")}
                count={data.summary.degraded}
                status="degraded"
              />
              <SummaryTile
                label={defineSourceText("Action")}
                count={data.summary.not_implemented}
                status="not_implemented"
              />
              <SummaryTile
                label={defineSourceText("Manual")}
                count={data.summary.manual_attestation}
                status="manual_attestation"
              />
            </div>
          </div>

          <div className="flex flex-wrap gap-2 border-b border-border bg-background px-3 py-2">
            <ViewButton
              view="needs_action"
              active={view}
              count={needsActionCount}
              onClick={setView}
            >
              {i18nT("Needs action")}
            </ViewButton>
            <ViewButton
              view="manual"
              active={view}
              count={data.summary.manual_attestation}
              onClick={setView}
            >
              {i18nT("Manual")}
            </ViewButton>
            <ViewButton
              view="ready"
              active={view}
              count={data.summary.implemented}
              onClick={setView}
            >
              {i18nT("Ready")}
            </ViewButton>
            <ViewButton
              view="all"
              active={view}
              count={data.controls.length}
              onClick={setView}
            >
              {i18nT("All")}
            </ViewButton>
          </div>

          <div className="flex-1 overflow-auto p-3">
            {visibleControls.length === 0 ? (
              <div className="rounded border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
                {i18nT("No controls in this view.")}
              </div>
            ) : (
              <div className="grid gap-3">
                {visibleControls.map((control) => (
                  <ControlCard key={control.id} control={control} />
                ))}
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}
