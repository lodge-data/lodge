import {
  IconArrowRight,
  IconCheck,
  IconDownload,
  IconFileCertificate,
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
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

interface AuditChainEvidence {
  status: "verified" | "tampered" | "truncated" | "error";
  total_rows: number;
  verified: boolean;
  verified_rows: number;
  first_tamper_id: string | null;
  first_tamper_reason: string | null;
}

interface RetentionEvidence {
  policy_count: number;
  enabled_count: number;
  scheduled_task_enabled: boolean;
  last_applied_at: string | null;
}

interface ObjectStorageEvidence {
  encrypted: boolean;
}

interface SecretsEvidence {
  webhook_secrets_encrypted: boolean;
  api_key_hashing: boolean;
}

interface AuthEvidence {
  oidc_enabled: boolean;
  saml_enabled: boolean;
  scim_enabled: boolean;
  api_key_active_count: number;
  service_account_count: number;
}

interface ObservabilityEvidence {
  metrics_enabled: boolean;
  sentry_configured: boolean;
  otel_enabled: boolean;
}

interface ComplianceEvidence {
  collected_at: string;
  audit_chain: AuditChainEvidence;
  retention: RetentionEvidence;
  object_storage: ObjectStorageEvidence;
  secrets: SecretsEvidence;
  auth: AuthEvidence;
  observability: ObservabilityEvidence;
}

type EvidenceStatus = "ready" | "review" | "missing";

interface EvidenceItem {
  id: string;
  title: LocalizedText;
  status: EvidenceStatus;
  answer: string;
  details: Array<[string, string]>;
  actionLabel: LocalizedText;
  actionHref: string;
}

function buildEvidenceItems(data: ComplianceEvidence): EvidenceItem[] {
  return [
    {
      id: "audit-chain",
      title: defineText("Audit chain integrity"),
      status: data.audit_chain.verified ? "ready" : "review",
      answer: data.audit_chain.verified
        ? "Tamper-evident audit chain verified"
        : `Audit chain ${data.audit_chain.status}`,
      details: [
        [
          "Rows verified",
          `${data.audit_chain.verified_rows} / ${data.audit_chain.total_rows}`,
        ],
        ["First issue", data.audit_chain.first_tamper_reason ?? "None"],
      ],
      actionLabel: defineText("Open Audit Log"),
      actionHref: "/admin/audit",
    },
    {
      id: "retention",
      title: defineText("Retention posture"),
      status:
        data.retention.scheduled_task_enabled &&
        data.retention.enabled_count > 0
          ? "ready"
          : "review",
      answer:
        data.retention.enabled_count > 0
          ? `${data.retention.enabled_count} retention policy${data.retention.enabled_count === 1 ? "" : "ies"} enabled`
          : "No enabled retention policies",
      details: [
        ["Policies", String(data.retention.policy_count)],
        ["Last applied", formatTimestamp(data.retention.last_applied_at)],
      ],
      actionLabel: defineText("Open Retention"),
      actionHref: "/admin/retention-policies",
    },
    {
      id: "object-storage",
      title: defineText("Object storage"),
      status: data.object_storage.encrypted ? "ready" : "review",
      answer: data.object_storage.encrypted
        ? "Object storage encryption configured"
        : "Object storage encryption not configured",
      details: [
        [
          "At-rest encryption",
          data.object_storage.encrypted ? "Enabled" : "Disabled",
        ],
      ],
      actionLabel: defineText("Open Storage"),
      actionHref: "/admin/storage",
    },
    {
      id: "secrets",
      title: defineText("Secret storage"),
      status:
        data.secrets.webhook_secrets_encrypted && data.secrets.api_key_hashing
          ? "ready"
          : "review",
      answer: "Webhook secrets and API keys have storage evidence",
      details: [
        [
          "Webhook secrets",
          data.secrets.webhook_secrets_encrypted ? "Encrypted" : "Plaintext",
        ],
        ["API keys", data.secrets.api_key_hashing ? "Hashed" : "Plaintext"],
      ],
      actionLabel: defineText("Open API Keys"),
      actionHref: "/admin/api-keys",
    },
    {
      id: "auth",
      title: defineText("Auth posture"),
      status:
        data.auth.oidc_enabled ||
        data.auth.saml_enabled ||
        data.auth.scim_enabled ||
        data.auth.api_key_active_count > 0 ||
        data.auth.service_account_count > 0
          ? "ready"
          : "review",
      answer:
        data.auth.oidc_enabled || data.auth.saml_enabled
          ? "Enterprise SSO is configured"
          : data.auth.scim_enabled
            ? "SCIM provisioning is configured"
            : "No enterprise auth evidence recorded",
      details: [
        ["OIDC", data.auth.oidc_enabled ? "Enabled" : "Disabled"],
        ["SAML", data.auth.saml_enabled ? "Enabled" : "Disabled"],
        ["SCIM", data.auth.scim_enabled ? "Enabled" : "Disabled"],
        ["Active API keys", String(data.auth.api_key_active_count)],
        ["Service accounts", String(data.auth.service_account_count)],
      ],
      actionLabel: defineText("Open Authentication"),
      actionHref: "/admin/authentication",
    },
    {
      id: "programmatic-access",
      title: defineText("Programmatic access"),
      status:
        data.auth.api_key_active_count > 0 ||
        data.auth.service_account_count > 0
          ? "ready"
          : "review",
      answer:
        data.auth.api_key_active_count > 0 ||
        data.auth.service_account_count > 0
          ? "Programmatic access controls have active evidence"
          : "No active API keys or service accounts",
      details: [
        ["Active API keys", String(data.auth.api_key_active_count)],
        ["Service accounts", String(data.auth.service_account_count)],
      ],
      actionLabel: defineText("Open Users"),
      actionHref: "/admin/users",
    },
    {
      id: "observability",
      title: defineText("Observability"),
      status:
        data.observability.metrics_enabled || data.observability.otel_enabled
          ? "ready"
          : "review",
      answer:
        data.observability.metrics_enabled || data.observability.otel_enabled
          ? "Telemetry evidence is available"
          : "Telemetry evidence is limited",
      details: [
        [
          "Metrics",
          data.observability.metrics_enabled ? "Enabled" : "Disabled",
        ],
        [
          "OpenTelemetry",
          data.observability.otel_enabled ? "Enabled" : "Disabled",
        ],
        [
          "Sentry",
          data.observability.sentry_configured
            ? "Configured"
            : "Not configured",
        ],
      ],
      actionLabel: defineText("Open Observability"),
      actionHref: "/admin/observability",
    },
  ];
}

function statusMeta(status: EvidenceStatus) {
  if (status === "ready") {
    return {
      label: defineText("Ready"),
      className: "border-emerald-500/30 bg-emerald-500/10 text-emerald-700",
      icon: IconCheck,
    };
  }
  if (status === "missing") {
    return {
      label: defineText("Missing"),
      className: "border-destructive/30 bg-destructive/10 text-destructive",
      icon: IconX,
    };
  }
  return {
    label: defineText("Needs review"),
    className: "border-amber-500/30 bg-amber-500/10 text-amber-700",
    icon: IconX,
  };
}

function EvidenceBadge({ status }: { status: EvidenceStatus }) {
  const { t: i18nT } = useI18n();
  const meta = statusMeta(status);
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

function EvidencePacketSummary({
  data,
  items,
}: {
  data: ComplianceEvidence;
  items: EvidenceItem[];
}) {
  const { t: i18nT } = useI18n();
  const needsReview = items.filter((item) => item.status !== "ready").length;
  const answer =
    needsReview === 0
      ? "Evidence packet is audit-ready"
      : i18nT(
          "{count, plural, one {# evidence area needs review} other {# evidence areas need review}}",
          { count: needsReview },
        );
  return (
    <div className="grid gap-3 border-b border-border bg-muted/20 p-3 md:grid-cols-[minmax(0,1fr)_auto]">
      <div>
        <div className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          {i18nT("Evidence packet")}
        </div>
        <div className="mt-1 text-xl font-semibold text-foreground">
          {i18nT(answer)}
        </div>
        <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
          {i18nT(
            "A machine-readable snapshot auditors can download or poll. Collection emits an audit event, so evidence access is itself part of the tamper-evident trail.",
          )}
        </p>
      </div>
      <div className="grid min-w-72 grid-cols-3 gap-2">
        <SummaryTile label={defineSourceText("Included")} value={items.length} />
        <SummaryTile
          label={defineSourceText("Ready")}
          value={items.length - needsReview}
          tone="good"
        />
        <SummaryTile
          label={defineSourceText("Review")}
          value={needsReview}
          tone={needsReview ? "bad" : undefined}
        />
      </div>
      <div className="text-xs text-muted-foreground md:col-span-2">
        {i18nT("Collected at {value0}", {
          value0: formatTimestamp(data.collected_at),
        })}
      </div>
    </div>
  );
}

function SummaryTile({
  label,
  value,
}: {
  label: LocalizedText;
  value: number;
  tone?: "good" | "bad";
}) {
  const { t: i18nT } = useI18n();
  return <AdminMetricTile label={i18nT(label)} value={value} />;
}

function EvidenceCard({ item }: { item: EvidenceItem }) {
  const { t: i18nT } = useI18n();
  return (
    <article className="rounded border border-border bg-card p-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold text-foreground">
              {i18nT(item.title)}
            </h2>
            <EvidenceBadge status={item.status} />
          </div>
          <p className="mt-1 text-sm text-muted-foreground">{item.answer}</p>
        </div>
        <Button asChild size="sm" variant="outline">
          <Link to={item.actionHref}>
            {i18nT(item.actionLabel)}
            <IconArrowRight className="ml-1 h-3.5 w-3.5" />
          </Link>
        </Button>
      </div>
      <dl className="mt-3 grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-3">
        {item.details.map(([label, value]) => (
          <div
            key={`${item.id}-${label}`}
            className="min-w-0 rounded border border-border bg-muted/20 px-2 py-1.5"
          >
            <dt className="text-caption uppercase tracking-wide text-muted-foreground">
              {label}
            </dt>
            <dd className="truncate text-foreground">{value}</dd>
          </div>
        ))}
      </dl>
    </article>
  );
}

export function AdminComplianceEvidence() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [data, setData] = useState<ComplianceEvidence | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const evidence = await apiFetch<ComplianceEvidence>(
        "/admin/compliance/evidence",
      );
      setData(evidence);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const items = useMemo(() => (data ? buildEvidenceItems(data) : []), [data]);

  const downloadJson = () => {
    if (!data) return;
    const blob = new Blob([JSON.stringify(data, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `lodge-compliance-evidence-${data.collected_at.replace(/[:.]/g, "-")}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconFileCertificate className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Compliance Evidence Packet")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <Button asChild size="sm" variant="outline">
            <Link to="/admin/compliance-controls">
              <IconShieldCheck className="mr-1 h-3.5 w-3.5" />
              {i18nRich("SOC 2 Controls")}
            </Link>
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={downloadJson}
            disabled={!data}
          >
            <IconDownload className="mr-1 h-3.5 w-3.5" />
            {i18nT("Download JSON")}
          </Button>
          <ActionTooltip label={defineSourceText("Refresh evidence packet")}>
            <Button
              size="icon"
              variant="outline"
              onClick={load}
              disabled={loading}
              aria-label={i18nT("Refresh evidence packet")}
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
        <div className="flex-1 p-3 text-sm text-muted-foreground">
          {i18nT("Loading evidence packet...")}
        </div>
      ) : null}

      {data ? (
        <>
          <EvidencePacketSummary data={data} items={items} />
          <div className="flex-1 overflow-auto p-3">
            <div className="mb-3 rounded border border-border bg-background px-3 py-2 text-xs text-muted-foreground">
              {i18nT(
                "This page is the exportable proof bundle. Use SOC 2 Controls for the human control-by-control readiness view, and use the links below to fix the operational source of each evidence item.",
              )}
            </div>
            <div className="grid gap-3">
              {items.map((item) => (
                <EvidenceCard key={item.id} item={item} />
              ))}
            </div>
          </div>
        </>
      ) : null}
    </div>
  );
}
