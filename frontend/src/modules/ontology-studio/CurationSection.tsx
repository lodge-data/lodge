import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  IconCheck,
  IconExternalLink,
  IconFileSearch,
  IconHistory,
  IconLoader2,
  IconPlugConnected,
  IconRestore,
  IconShieldCheck,
  IconX,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { formatDateTime } from "@/lib/format";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  UNBOUND_KIND_FILTERS,
  VOCABULARY_UPDATED_TOAST,
  displayNameFromSurface,
  isParseFailureKind,
  isPropertyKind,
  isRelationshipKind,
  kindLabel,
  typeNameFromSurface,
  type RawObservationGroup,
  type RawObservationGroupList,
  type UnboundKindFilter,
} from "@/modules/admin/ontologyCuration/unboundTypes";

import {
  fetchCurationCounts,
  isSectionTab,
  type CurationCounts,
  type CurationSubTab,
  type StudioSection,
  type StudioNavigatePayload,
  type StudioSectionProps,
} from "./api";
import { UnboundInspector } from "./UnboundInspector";
import { ExtractionReviewTab } from "./ExtractionReviewTab";
import { SubTabBar, type SubTabDef } from "./SubTabBar";
import {
  DataTable,
  EmptyState,
  ErrorNote,
  FieldRow,
  Inspector,
  InspectorSection,
  SectionShell,
  StatusChip,
  ToolbarSpacer,
  type Column,
  type StatusTone,
} from "./ui";
import { lifecycleTone } from "./uiHelpers";
import { useNavSyncedTab } from "./useNavSyncedTab";
import {
  defineText,
  defineSourceText,
  useI18n,
  getActiveLocale,
} from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

function isCurationSubTab(value: string | undefined): value is CurationSubTab {
  return isSectionTab("curation", value);
}

// A small select styled to match the studio toolbars; native <select> keeps the
// keyboard/a11y behavior the old admin bodies relied on.
function ToolbarSelect({
  value,
  onChange,
  options,
  ariaLabel,
}: {
  value: string;
  onChange: (value: string) => void;
  options: ReadonlyArray<{ value: string; label: LocalizedText }>;
  ariaLabel: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <select
      aria-label={ariaLabel}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      className="h-7 rounded border border-border bg-background px-2 text-xs"
    >
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {i18nT(option.label)}
        </option>
      ))}
    </select>
  );
}

/**
 * The curation queues: fact proposals, document extractions held for review,
 * unbound raw types, and graph revisions.
 * Resolution configuration, execution, and decisions live together in the
 * Resolution Workbench. A single cheap counts fetch feeds the badges; each queue
 * refetches it after a decision so the badges never go stale mid-session.
 */
export function CurationSection({
  projectId,
  refreshToken,
  requestRefresh,
  navigatePayload,
  onNavigate,
  shared,
  onCurationCounts,
}: StudioSectionProps) {
  const { t: i18nT } = useI18n();
  const navTab = navigatePayload?.tab;
  const [activeTab, setActiveTab] = useNavSyncedTab(
    navTab,
    isCurationSubTab,
    "facts",
  );
  // Seed the badges from the counts the shell already fetched, then keep them
  // fresh: the shell's poll pushes new values through `shared`, and each queue
  // refetches after a decision so the badges never go stale mid-session.
  const [counts, setCounts] = useState<CurationCounts | null>(
    shared.curationCounts,
  );
  const [lastShared, setLastShared] = useState(shared.curationCounts);
  if (shared.curationCounts !== lastShared) {
    setLastShared(shared.curationCounts);
    if (shared.curationCounts) setCounts(shared.curationCounts);
  }

  const loadCounts = useCallback(() => {
    if (!projectId) return;
    fetchCurationCounts(projectId)
      .then((next) => {
        setCounts(next);
        onCurationCounts(next);
      })
      .catch(() => {}); // badges are best-effort chrome; keep last good values
  }, [onCurationCounts, projectId]);

  const tabs: readonly SubTabDef<CurationSubTab>[] = [
    {
      key: "facts",
      label: i18nT("Facts"),
      icon: IconShieldCheck,
      count: counts?.facts_pending ?? null,
    },
    {
      key: "extracted",
      label: i18nT("From files"),
      icon: IconFileSearch,
      count: counts?.extractions_pending ?? null,
    },
    {
      key: "unbound",
      label: i18nT("New kinds found in your files"),
      icon: IconPlugConnected,
      count: counts?.unbound_groups ?? null,
    },
    { key: "revisions", label: i18nT("Revisions"), icon: IconHistory },
  ];

  return (
    <div className="flex h-full min-h-0 flex-col">
      <SubTabBar tabs={tabs} active={activeTab} onSelect={setActiveTab} />
      <div className="flex min-h-0 flex-1 flex-col">
        {activeTab === "extracted" ? (
          <ExtractionReviewTab
            projectId={projectId}
            refreshToken={refreshToken}
            onChanged={loadCounts}
          />
        ) : null}
        {activeTab === "facts" ? (
          <FactsTab
            projectId={projectId}
            refreshToken={refreshToken}
            onChanged={loadCounts}
            onNavigate={onNavigate}
          />
        ) : null}
        {activeTab === "unbound" ? (
          <UnboundTab
            projectId={projectId}
            refreshToken={refreshToken}
            onChanged={loadCounts}
          />
        ) : null}
        {activeTab === "revisions" ? (
          <RevisionsTab
            projectId={projectId}
            refreshToken={refreshToken}
            requestRefresh={requestRefresh}
          />
        ) : null}
      </div>
    </div>
  );
}

// ===========================================================================
// Facts tab: graph fact-proposal review
// ===========================================================================

type ProposalStatus =
  "proposed" | "accepted" | "rejected" | "superseded" | "manual_asserted";

interface GraphFactProposal {
  id: string;
  project_id: string;
  fact_kind: "relationship" | "profile_fact";
  status: ProposalStatus;
  title: LocalizedText;
  rationale: string | null;
  proposed_payload: Record<string, unknown>;
  evidence: {
    locator: Record<string, unknown> | null;
    summary: string | null;
  };
  projection_run_id: string | null;
  projector_id: string | null;
  write_scope: string | null;
  target_entity_id: string | null;
  from_entity_id: string | null;
  to_entity_id: string | null;
  relationship_type: string | null;
  relationship_id: string | null;
  property_name: string | null;
  proposed_value: unknown;
  decision_note: string | null;
  created_at: string;
  decided_at: string | null;
}

const FACT_STATUS_OPTIONS = [
  { value: "proposed", label: defineText("Proposed") },
  { value: "accepted", label: defineText("Accepted") },
  { value: "rejected", label: defineText("Rejected") },
  { value: "superseded", label: defineText("Superseded") },
  { value: "manual_asserted", label: defineText("Manual asserted") },
  { value: "all", label: defineText("All statuses") },
] as const;

const FACT_KIND_OPTIONS = [
  { value: "all", label: defineText("All facts") },
  { value: "relationship", label: defineText("Links") },
  { value: "profile_fact", label: defineText("Profile facts") },
] as const;

function humanize(value: string): string {
  return value.replace(/_/g, " ");
}

function valueLabel(value: unknown): string {
  if (value == null || value === "") return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

// The subject -> predicate -> object statement a proposal asserts. Relationships
// read from -> type -> to; profile facts read entity -> property -> value.
function factStatement(item: GraphFactProposal): {
  subject: string;
  predicate: string;
  object: string;
} {
  if (item.fact_kind === "relationship") {
    return {
      subject: item.from_entity_id?.slice(0, 8) ?? "?",
      predicate: humanize(item.relationship_type ?? "related to"),
      object: item.to_entity_id?.slice(0, 8) ?? "?",
    };
  }
  return {
    subject: item.target_entity_id?.slice(0, 8) ?? "entity",
    predicate: item.property_name ?? "property",
    object: valueLabel(item.proposed_value),
  };
}

function Statement({ item }: { item: GraphFactProposal }) {
  const { subject, predicate, object } = factStatement(item);
  return (
    <span className="inline-flex flex-wrap items-center gap-1 text-xs">
      <span className="font-mono">{subject}</span>
      <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
        {predicate}
      </span>
      {object ? <span className="break-all">{object}</span> : null}
    </span>
  );
}

function FactsTab({
  projectId,
  refreshToken,
  onChanged,
  onNavigate,
}: {
  projectId: string;
  refreshToken: number;
  onChanged: () => void;
  onNavigate: (section: StudioSection, payload?: StudioNavigatePayload) => void;
}) {
  const { t: i18nT } = useI18n();
  const [status, setStatus] = useState<ProposalStatus | "all">("proposed");
  const [factKind, setFactKind] = useState<
    "all" | "relationship" | "profile_fact"
  >("all");
  const [items, setItems] = useState<GraphFactProposal[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [actingId, setActingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({
        project_id: projectId,
        limit: "200",
      });
      if (status !== "all") params.set("status", status);
      if (factKind !== "all") params.set("fact_kind", factKind);
      const response = await apiFetch<{ items: GraphFactProposal[] }>(
        `/admin/ontology/fact-proposals?${params}`,
      );
      setItems(response.items ?? []);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load fact proposals"),
      );
    } finally {
      setLoading(false);
    }
  }, [factKind, projectId, status]);

  useEffect(() => {
    void load();
  }, [load, refreshToken]);

  const selected = useMemo(
    () => items.find((item) => item.id === selectedId) ?? null,
    [items, selectedId],
  );

  const statusCounts = useMemo(() => {
    const next: Record<string, number> = {};
    for (const item of items) next[item.status] = (next[item.status] ?? 0) + 1;
    return next;
  }, [items]);

  const decide = useCallback(
    async (
      item: GraphFactProposal,
      action: "accept" | "reject" | "supersede",
    ) => {
      setActingId(item.id);
      try {
        await apiFetch(`/admin/ontology/fact-proposals/${item.id}/${action}`, {
          method: "POST",
          body: JSON.stringify({
            note: defineSourceText("{value0} from studio review", {
              value0: action,
            }),
          }),
        });
        toast.success(i18nT("Proposal {value0}ed", { value0: action }));
        await load();
        onChanged();
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Decision failed"),
        );
      } finally {
        setActingId(null);
      }
    },
    [i18nT, load, onChanged],
  );

  const columns: Array<Column<GraphFactProposal>> = [
    {
      key: "fact",
      header: defineSourceText("Fact"),
      className: "max-w-[16rem]",
      render: (item) => (
        <div className="min-w-0">
          <div className="truncate font-medium">{i18nT(item.title)}</div>
          <div className="text-[11px] text-muted-foreground">
            {humanize(item.fact_kind)}
          </div>
        </div>
      ),
    },
    {
      key: "statement",
      header: defineSourceText("Statement"),
      render: (item) => <Statement item={item} />,
    },
    {
      key: "status",
      header: defineSourceText("Status"),
      render: (item) => (
        <StatusChip tone={lifecycleTone(item.status)}>
          {humanize(item.status)}
        </StatusChip>
      ),
    },
    {
      key: "created",
      header: defineSourceText("Created"),
      className: "whitespace-nowrap text-muted-foreground tabular-nums",
      render: (item) => formatDateTime(item.created_at),
    },
    {
      key: "actions",
      header: "",
      className: "w-20 text-right",
      render: (item) =>
        item.status === "proposed" ? (
          <div
            className="flex justify-end gap-1"
            onClick={(event) => event.stopPropagation()}
          >
            <Button
              variant="ghost"
              size="sm"
              className="h-7 px-2"
              disabled={actingId === item.id}
              aria-label={i18nT("Accept proposal")}
              onClick={() => void decide(item, "accept")}
            >
              {actingId === item.id ? (
                <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <IconCheck className="h-3.5 w-3.5" />
              )}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              className="h-7 px-2"
              disabled={actingId === item.id}
              aria-label={i18nT("Reject proposal")}
              onClick={() => void decide(item, "reject")}
            >
              <IconX className="h-3.5 w-3.5" />
            </Button>
          </div>
        ) : null,
    },
  ];

  return (
    <SectionShell
      toolbar={
        <>
          <ToolbarSelect
            ariaLabel={defineSourceText("Proposal status")}
            value={status}
            onChange={(value) => setStatus(value as ProposalStatus | "all")}
            options={FACT_STATUS_OPTIONS}
          />
          <ToolbarSelect
            ariaLabel={defineSourceText("Fact kind")}
            value={factKind}
            onChange={(value) =>
              setFactKind(value as "all" | "relationship" | "profile_fact")
            }
            options={FACT_KIND_OPTIONS}
          />
          <ToolbarSpacer />
          <div className="flex gap-2 text-[11px] text-muted-foreground">
            {Object.entries(statusCounts).map(([key, value]) => (
              <span key={key} className="tabular-nums">
                {humanize(key)} {value}
              </span>
            ))}
          </div>
        </>
      }
      inspector={
        selected ? (
          <FactInspector
            item={selected}
            acting={actingId === selected.id}
            onDecide={decide}
            onClose={() => setSelectedId(null)}
            onOpenRun={(runId) =>
              onNavigate("extraction", { tab: "runs", runId })
            }
          />
        ) : undefined
      }
    >
      {error ? <ErrorNote message={error} /> : null}
      <DataTable
        columns={columns}
        rows={items}
        rowKey={(item) => item.id}
        onRowClick={(item) => setSelectedId(item.id)}
        selectedKey={selected?.id ?? null}
        loading={loading}
        empty={
          <EmptyState
            icon={IconShieldCheck}
            title={i18nT("No matching proposals")}
            hint={defineSourceText(
              "Projection runs propose graph facts here for review before they land.",
            )}
          />
        }
      />
    </SectionShell>
  );
}

function FactInspector({
  item,
  acting,
  onDecide,
  onClose,
  onOpenRun,
}: {
  item: GraphFactProposal;
  acting: boolean;
  onDecide: (
    item: GraphFactProposal,
    action: "accept" | "reject" | "supersede",
  ) => void;
  onClose: () => void;
  onOpenRun: (runId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const payload = useMemo(() => {
    try {
      return JSON.stringify(item.proposed_payload, null, 2);
    } catch {
      return String(item.proposed_payload);
    }
  }, [item.proposed_payload]);
  const { subject, predicate, object } = factStatement(item);
  return (
    <Inspector
      title={i18nT(item.title)}
      subtitle={`${humanize(item.fact_kind)} · ${subject} ${predicate} ${object}`.trim()}
      onClose={onClose}
      actions={
        <StatusChip tone={lifecycleTone(item.status)}>
          {humanize(item.status)}
        </StatusChip>
      }
    >
      {item.status === "proposed" ? (
        <div className="mb-4 flex gap-2">
          <Button
            size="sm"
            disabled={acting}
            onClick={() => onDecide(item, "accept")}
          >
            {acting ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconCheck className="h-3.5 w-3.5" />
            )}{" "}
            {i18nT("{value0} Accept", { value0: " " })}
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={acting}
            onClick={() => onDecide(item, "reject")}
          >
            <IconX className="h-3.5 w-3.5" />
            {i18nT("Reject")}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            disabled={acting}
            onClick={() => onDecide(item, "supersede")}
          >
            {i18nT("Supersede")}
          </Button>
        </div>
      ) : null}

      {item.rationale ? (
        <InspectorSection label={defineSourceText("Rationale")}>
          <p className="text-xs leading-relaxed">{item.rationale}</p>
        </InspectorSection>
      ) : null}

      {item.evidence.summary ? (
        <InspectorSection label={defineSourceText("Evidence")}>
          <p className="text-xs leading-relaxed">{item.evidence.summary}</p>
        </InspectorSection>
      ) : null}

      <InspectorSection label={defineSourceText("Source run")}>
        {item.projection_run_id ? (
          <button
            type="button"
            onClick={() => onOpenRun(item.projection_run_id as string)}
            className="inline-flex items-center gap-1 text-xs font-medium text-primary underline-offset-2 hover:underline"
          >
            <IconExternalLink className="h-3.5 w-3.5" />
            {item.projector_id ?? i18nT("projection")} ·{" "}
            {item.projection_run_id.slice(0, 8)}
          </button>
        ) : (
          <p className="text-xs text-muted-foreground">
            {i18nT("Asserted manually.")}
          </p>
        )}
        {item.write_scope ? (
          <p className="mt-1 truncate font-mono text-[10px] text-muted-foreground">
            {item.write_scope}
          </p>
        ) : null}
      </InspectorSection>

      <InspectorSection label={defineSourceText("Payload")}>
        <pre className="max-h-56 overflow-auto rounded border border-border bg-muted/30 p-2 font-mono text-[10px] leading-relaxed">
          {payload}
        </pre>
      </InspectorSection>

      <InspectorSection label={defineSourceText("Timeline")}>
        <FieldRow label={defineSourceText("Proposed")}>
          {formatDateTime(item.created_at)}
        </FieldRow>
        {item.decided_at ? (
          <FieldRow label={defineSourceText("Decided")}>
            {formatDateTime(item.decided_at)}
          </FieldRow>
        ) : null}
        {item.decision_note ? (
          <FieldRow label={defineSourceText("Note")}>
            {item.decision_note}
          </FieldRow>
        ) : null}
      </InspectorSection>
    </Inspector>
  );
}

// ===========================================================================
// Unbound tab: raw-observation groups awaiting binding
// ===========================================================================

interface TypeProposal {
  observation_kind: string;
  normalized_name: string;
  display_name: string;
  observation_count: number;
  document_count: number;
}

const GROUP_LIMIT = 200;

function groupKey(group: RawObservationGroup): string {
  return `${group.observation_kind}:${group.normalized_name}`;
}

function unboundKindTone(kind: string): StatusTone {
  if (isParseFailureKind(kind)) return "warning";
  if (isPropertyKind(kind)) return "info";
  return "neutral";
}

function UnboundTab({
  projectId,
  refreshToken,
  onChanged,
}: {
  projectId: string;
  refreshToken: number;
  onChanged: () => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [kindFilter, setKindFilter] = useState<UnboundKindFilter>("all");
  const [groups, setGroups] = useState<RawObservationGroup[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [proposals, setProposals] = useState<TypeProposal[]>([]);
  const [dismissing, setDismissing] = useState(false);
  const [sweeping, setSweeping] = useState(false);
  const [promoteGroup, setPromoteGroup] = useState<RawObservationGroup | null>(
    null,
  );

  const load = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({
        project_id: projectId,
        limit: String(GROUP_LIMIT),
      });
      const filter = UNBOUND_KIND_FILTERS.find((f) => f.key === kindFilter);
      for (const kind of filter?.kinds ?? []) {
        params.append("observation_kind", kind);
      }
      const response = await apiFetch<RawObservationGroupList>(
        `/admin/ontology/raw-observations?${params}`,
      );
      setGroups(response.groups ?? []);
      setTruncated(response.truncated ?? false);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load new kinds"),
      );
    } finally {
      setLoading(false);
    }
  }, [kindFilter, projectId]);

  useEffect(() => {
    void load();
  }, [load, refreshToken]);

  useEffect(() => {
    if (!projectId) return;
    let cancelled = false;
    apiFetch<{ proposals: TypeProposal[] }>(
      `/admin/ontology/type-proposals?project_id=${projectId}`,
    )
      .then((response) => {
        if (!cancelled) setProposals(response.proposals ?? []);
      })
      .catch(() => {
        if (!cancelled) setProposals([]);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, refreshToken, groups.length]);

  const selected = useMemo(
    () => groups.find((group) => groupKey(group) === selectedKey) ?? null,
    [groups, selectedKey],
  );

  const reload = useCallback(() => {
    setSelectedKey(null);
    setPromoteGroup(null);
    void load();
    onChanged();
  }, [load, onChanged]);

  async function handleRecoverParked() {
    setSweeping(true);
    try {
      const report = await apiFetch<{
        rebound: number;
        edges_created: number;
        skipped_missing_endpoint: number;
        observations_scanned: number;
      }>("/admin/ontology/raw-observations/rebind-sweep", {
        method: "POST",
        body: JSON.stringify({ project_id: projectId }),
      });
      if (report.edges_created > 0 || report.rebound > 0) {
        toast.success(
          i18nT(
            "Links recovered: {value0}; matching observations: {value1}. No AI cost.",
            {
              value0: report.edges_created.toLocaleString(getActiveLocale()),
              value1: report.rebound.toLocaleString(getActiveLocale()),
            },
          ),
        );
      } else {
        toast.info(
          report.observations_scanned > 0
            ? i18nT(
                "No waiting links match the current kinds yet. Choose a kind for them first.",
              )
            : i18nT("Nothing parked to recover."),
        );
      }
      reload();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Recovery sweep failed"),
      );
    } finally {
      setSweeping(false);
    }
  }

  async function handleDismiss(group: RawObservationGroup) {
    const ok = await confirm({
      title: defineText('Dismiss "{value0}"?', { value0: group.display_name }),
      description: defineText(
        "Marks all {value0} observation(s) in this group as reviewed noise. They stay stored for audit but leave this queue.",
        { value0: group.count.toLocaleString(getActiveLocale()) },
      ),
      confirmLabel: i18nT("Dismiss"),
    });
    if (!ok) return;
    setDismissing(true);
    try {
      const response = await apiFetch<{ updated: number }>(
        "/admin/ontology/raw-observations/dismiss",
        {
          method: "POST",
          body: JSON.stringify({
            project_id: projectId,
            observation_kind: group.observation_kind,
            normalized_name: group.normalized_name,
          }),
        },
      );
      toast.success(
        i18nT("Dismissed {value0} observation(s)", {
          value0: response.updated.toLocaleString(getActiveLocale()),
        }),
      );
      reload();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to dismiss group"),
      );
    } finally {
      setDismissing(false);
    }
  }

  const columns: Array<Column<RawObservationGroup>> = [
    {
      key: "name",
      header: defineSourceText("Name"),
      className: "max-w-[18rem]",
      render: (group) => (
        <span className="truncate font-medium">{group.display_name}</span>
      ),
    },
    {
      key: "kind",
      header: defineSourceText("Kind"),
      render: (group) => (
        <StatusChip tone={unboundKindTone(group.observation_kind)}>
          {kindLabel(group.observation_kind)}
        </StatusChip>
      ),
    },
    {
      key: "seen",
      header: defineSourceText("Seen"),
      className: "text-right font-mono tabular-nums",
      render: (group) => group.count.toLocaleString(getActiveLocale()),
    },
    {
      key: "last",
      header: defineSourceText("Last seen"),
      className: "whitespace-nowrap text-muted-foreground",
      render: (group) => formatDateTime(group.last_seen),
    },
  ];

  return (
    <SectionShell
      toolbar={
        <>
          <ToolbarSelect
            ariaLabel={defineSourceText("Observation kind")}
            value={kindFilter}
            onChange={(value) => setKindFilter(value as UnboundKindFilter)}
            options={UNBOUND_KIND_FILTERS.map((filter) => ({
              value: filter.key,
              label: filter.label,
            }))}
          />
          <Button
            variant="outline"
            size="sm"
            className="h-7 px-2 text-xs"
            onClick={() => void handleRecoverParked()}
            disabled={sweeping}
          >
            {sweeping ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : null}{" "}
            {i18nT("{value0} Recover parked items", { value0: " " })}
          </Button>
          <ToolbarSpacer />
          <span className="text-[11px] text-muted-foreground">
            {i18nT(
              "{count, plural, one {# group} other {# groups}}{limitSummary}",
              {
                count: groups.length,
                limitSummary: truncated
                  ? i18nT(" · showing the {limit} largest", {
                      limit: GROUP_LIMIT,
                    })
                  : "",
              },
            )}
          </span>
        </>
      }
      inspector={
        selected ? (
          <UnboundInspector
            key={groupKey(selected)}
            projectId={projectId}
            group={selected}
            tone={unboundKindTone(selected.observation_kind)}
            busy={dismissing}
            onClose={() => setSelectedKey(null)}
            onPromote={() => setPromoteGroup(selected)}
            onDismiss={handleDismiss}
            onBound={reload}
          />
        ) : undefined
      }
    >
      {proposals.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2 border-b border-border bg-muted/20 px-3 py-2">
          <span className="text-[11px] font-medium text-muted-foreground">
            {i18nT("Promotion candidates:")}
          </span>
          {proposals.slice(0, 6).map((proposal) => (
            <button
              key={`${proposal.observation_kind}:${proposal.normalized_name}`}
              type="button"
              className="rounded border border-border bg-background px-2 py-0.5 font-mono text-xs hover:bg-muted/40"
              title={i18nT(
                "{value0} observation(s) across {value1} document(s)",
                {
                  value0: proposal.observation_count,
                  value1: proposal.document_count,
                },
              )}
              onClick={() =>
                setPromoteGroup({
                  observation_kind: proposal.observation_kind,
                  normalized_name: proposal.normalized_name,
                  display_name: proposal.display_name,
                  count: proposal.observation_count,
                  first_seen: "",
                  last_seen: "",
                  sample_contexts: [],
                  sample_source_asset_ids: [],
                })
              }
            >
              {proposal.display_name}
              <span className="ml-1 text-muted-foreground">
                {proposal.observation_count}
              </span>
            </button>
          ))}
        </div>
      ) : null}
      {error ? <ErrorNote message={error} /> : null}
      <DataTable
        columns={columns}
        rows={groups}
        rowKey={groupKey}
        onRowClick={(group) => setSelectedKey(groupKey(group))}
        selectedKey={selected ? groupKey(selected) : null}
        loading={loading}
        empty={
          <EmptyState
            icon={IconPlugConnected}
            title={i18nT("Nothing waiting for review")}
            hint={defineSourceText(
              "New kinds found in your files appear here for review.",
            )}
          />
        }
      />
      {promoteGroup ? (
        <PromoteTypeDialog
          projectId={projectId}
          group={promoteGroup}
          onClose={() => setPromoteGroup(null)}
          onDone={reload}
        />
      ) : null}
    </SectionShell>
  );
}

// Creates a vocabulary type prefilled from the raw surface, then binds the whole
// group to it. Relationship kinds create wildcard many-to-many types.
function PromoteTypeDialog({
  projectId,
  group,
  onClose,
  onDone,
}: {
  projectId: string;
  group: RawObservationGroup;
  onClose: () => void;
  onDone: () => void;
}) {
  const { t: i18nT } = useI18n();
  const relationship = isRelationshipKind(group.observation_kind);
  const [name, setName] = useState(() =>
    typeNameFromSurface(group.display_name),
  );
  const [displayName, setDisplayName] = useState(() =>
    displayNameFromSurface(group.display_name),
  );
  const [description, setDescription] = useState("");
  const [saving, setSaving] = useState(false);

  async function promote() {
    const typeName = name.trim();
    if (!typeName || !displayName.trim()) return;
    setSaving(true);
    try {
      const result = await apiFetch<{
        created: boolean;
        bound: number;
        recovered_edges: number;
      }>("/admin/ontology/type-proposals/approve", {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId,
          observation_kind: group.observation_kind,
          normalized_name: group.normalized_name,
          name: typeName,
          display_name: displayName.trim(),
          description: description.trim() || null,
        }),
      });
      const recovered =
        result.recovered_edges > 0
          ? ` Recovered ${result.recovered_edges.toLocaleString(getActiveLocale())} parked relationship(s).`
          : "";
      toast.success(VOCABULARY_UPDATED_TOAST, {
        description: i18nT(
          'Created "{typeName}" and bound {count} observations.{recovered}',
          { typeName, count: result.bound, recovered },
        ),
      });
      onClose();
      onDone();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to promote type"),
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle className="text-sm">
            {i18nT('Promote " {value0} " to a {value1} {value2} type', {
              value0: group.display_name,
              value1: " ",
              value2: relationship ? i18nT("link") : i18nT("item"),
            })}
          </DialogTitle>
        </DialogHeader>
        <div className="space-y-2 text-sm">
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">
              {i18nT("Identifier")}
            </span>
            <Input
              className="h-8 font-mono text-sm"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">
              {i18nT("Display name")}
            </span>
            <Input
              className="h-8 text-sm"
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">
              {i18nT("Description (optional)")}
            </span>
            <textarea
              className="min-h-16 rounded border border-border bg-background px-2 py-1 text-sm"
              value={description}
              onChange={(event) => setDescription(event.target.value)}
            />
          </label>
          {relationship ? (
            <p className="rounded border border-border bg-muted/20 px-2 py-1 text-[11px] text-muted-foreground">
              {i18nT(
                "Created to connect any kinds. Choose specific kinds in Blueprint.",
              )}
            </p>
          ) : null}
        </div>
        <DialogFooter>
          <Button
            variant="outline"
            size="sm"
            onClick={onClose}
            disabled={saving}
          >
            {i18nT("Cancel")}
          </Button>
          <Button
            size="sm"
            onClick={() => void promote()}
            disabled={saving || !name.trim() || !displayName.trim()}
          >
            {saving ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : null}{" "}
            {i18nT("{value0} Promote and bind {value1} observation(s)", {
              value0: " ",
              value1: group.count.toLocaleString(getActiveLocale()),
            })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// ===========================================================================
// Revisions tab: entity-graph revision history + activation
// ===========================================================================

interface EntityGraphRevision {
  id: string;
  project_id: string;
  revision_number: number;
  status: string;
  label: string | null;
  source_kind: string;
  graph_signature: string | null;
  activated_at: string | null;
  deactivated_at: string | null;
  created_at: string;
  metadata_json: Record<string, unknown>;
}

function membershipCount(revision: EntityGraphRevision): number | null {
  const value = revision.metadata_json?.membership_count;
  return typeof value === "number" ? value : null;
}

function RevisionsTab({
  projectId,
  refreshToken,
  requestRefresh,
}: {
  projectId: string;
  refreshToken: number;
  requestRefresh: () => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [revisions, setRevisions] = useState<EntityGraphRevision[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [activatingId, setActivatingId] = useState<string | null>(null);
  const [activationStage, setActivationStage] = useState<string | null>(null);
  const pollRef = useRef<number | null>(null);

  const load = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ project_id: projectId });
      const rows = await apiFetch<EntityGraphRevision[]>(
        `/admin/entity-graph-revisions?${params}`,
      );
      setRevisions(rows ?? []);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load graph revisions"),
      );
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load, refreshToken]);

  useEffect(
    () => () => {
      if (pollRef.current !== null) window.clearInterval(pollRef.current);
    },
    [],
  );

  const selected = useMemo(
    () => revisions.find((revision) => revision.id === selectedId) ?? null,
    [revisions, selectedId],
  );

  const activate = useCallback(
    async (revision: EntityGraphRevision) => {
      const force = revision.status === "active";
      const ok = await confirm({
        title: force
          ? defineText("Re-run activation for revision {value0}?", {
              value0: revision.revision_number,
            })
          : defineText("Activate revision {value0}?", {
              value0: revision.revision_number,
            }),
        description: force
          ? defineText(
              "Re-runs the full activation (read model refresh, projection invalidation) to repair the active revision.",
            )
          : defineText(
              "Supersedes the currently active revision and refreshes the entity read model. Activation fails with a conflict if the revision references revoked hard-identifier evidence.",
            ),
        confirmLabel: force
          ? defineText("Re-run activation")
          : defineText("Activate"),
      });
      if (!ok) return;
      setActivatingId(revision.id);
      setActivationStage("starting");
      // Stages stream out-of-band while the activation transaction is open.
      pollRef.current = window.setInterval(() => {
        apiFetch<{ status: string; stage?: string; stages_completed?: number }>(
          `/admin/entity-graph-revisions/${revision.id}/progress`,
        )
          .then((p) => {
            if (p.status === "running" && p.stage) {
              setActivationStage(`${p.stage} · ${p.stages_completed ?? 0}`);
            }
          })
          .catch(() => undefined); // progress is best-effort
      }, 750);
      try {
        const params = force ? "?force=true" : "";
        await apiFetch(
          `/admin/entity-graph-revisions/${revision.id}/activate${params}`,
          { method: "POST" },
        );
        toast.success(
          force
            ? i18nT("Re-ran activation for revision {value0}.", {
                value0: revision.revision_number,
              })
            : i18nT("Activated revision {value0}.", {
                value0: revision.revision_number,
              }),
        );
        await load();
        // Activating a revision swaps the live graph, so refresh studio-wide
        // status and validation pills too.
        requestRefresh();
      } catch (err) {
        toast.error(
          err instanceof Error
            ? err.message
            : i18nT("Failed to activate revision"),
        );
      } finally {
        if (pollRef.current !== null) {
          window.clearInterval(pollRef.current);
          pollRef.current = null;
        }
        setActivationStage(null);
        setActivatingId(null);
      }
    },
    [confirm, i18nT, load, requestRefresh],
  );

  const columns: Array<Column<EntityGraphRevision>> = [
    {
      key: "number",
      header: "#",
      className: "font-medium tabular-nums",
      render: (revision) => revision.revision_number,
    },
    {
      key: "status",
      header: defineSourceText("Status"),
      render: (revision) => (
        <StatusChip tone={lifecycleTone(revision.status)}>
          {revision.status}
        </StatusChip>
      ),
    },
    {
      key: "source",
      header: defineSourceText("Source"),
      render: (revision) => (
        <span title={revision.label ?? undefined}>{revision.source_kind}</span>
      ),
    },
    {
      key: "members",
      header: defineSourceText("Members"),
      className: "text-right tabular-nums",
      render: (revision) => membershipCount(revision) ?? "—",
    },
    {
      key: "from",
      header: defineSourceText("Active from"),
      className: "whitespace-nowrap text-muted-foreground",
      render: (revision) =>
        revision.activated_at ? formatDateTime(revision.activated_at) : "—",
    },
    {
      key: "until",
      header: defineSourceText("Active until"),
      className: "whitespace-nowrap text-muted-foreground",
      render: (revision) =>
        revision.status === "active"
          ? "now"
          : revision.deactivated_at
            ? formatDateTime(revision.deactivated_at)
            : "—",
    },
  ];

  return (
    <SectionShell
      inspector={
        selected ? (
          <RevisionInspector
            revision={selected}
            activating={activatingId === selected.id}
            activationStage={
              activatingId === selected.id ? activationStage : null
            }
            onClose={() => setSelectedId(null)}
            onActivate={() => void activate(selected)}
          />
        ) : undefined
      }
    >
      {error ? <ErrorNote message={error} /> : null}
      <DataTable
        columns={columns}
        rows={revisions}
        rowKey={(revision) => revision.id}
        onRowClick={(revision) => setSelectedId(revision.id)}
        selectedKey={selectedId}
        loading={loading}
        empty={
          <EmptyState
            icon={IconHistory}
            title={i18nT("No graph revisions yet")}
            hint={defineSourceText(
              "Resolution runs and manual merges produce activatable graph revisions here.",
            )}
          />
        }
      />
    </SectionShell>
  );
}

function RevisionInspector({
  revision,
  activating,
  activationStage,
  onClose,
  onActivate,
}: {
  revision: EntityGraphRevision;
  activating: boolean;
  activationStage: string | null;
  onClose: () => void;
  onActivate: () => void;
}) {
  const { t: i18nT } = useI18n();
  const isActive = revision.status === "active";
  const members = membershipCount(revision);
  return (
    <Inspector
      title={i18nT("Revision {value0}", { value0: revision.revision_number })}
      subtitle={revision.label ?? revision.source_kind}
      onClose={onClose}
      actions={
        <StatusChip tone={lifecycleTone(revision.status)}>
          {revision.status}
        </StatusChip>
      }
    >
      <div className="mb-4">
        <Button
          size="sm"
          variant={isActive ? "outline" : "default"}
          disabled={activating}
          onClick={onActivate}
        >
          {activating ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconRestore className="h-3.5 w-3.5" />
          )}
          {isActive ? i18nT("Re-run activation") : i18nT("Activate revision")}
        </Button>
        {activating && activationStage ? (
          <p
            aria-live="polite"
            className="mt-1.5 truncate font-mono text-[11px] text-muted-foreground"
          >
            {activationStage}
          </p>
        ) : null}
      </div>

      <InspectorSection label={defineSourceText("Details")}>
        <FieldRow label={defineSourceText("Source")}>
          {revision.source_kind}
        </FieldRow>
        <FieldRow label={defineSourceText("Members")}>
          {members ?? "—"}
        </FieldRow>
        <FieldRow label={defineSourceText("Signature")}>
          <span className="font-mono text-[11px]">
            {revision.graph_signature?.slice(0, 16) ?? "—"}
          </span>
        </FieldRow>
      </InspectorSection>

      <InspectorSection label={defineSourceText("Timeline")}>
        <FieldRow label={defineSourceText("Created")}>
          {formatDateTime(revision.created_at)}
        </FieldRow>
        <FieldRow label={defineSourceText("Active from")}>
          {revision.activated_at ? formatDateTime(revision.activated_at) : "—"}
        </FieldRow>
        <FieldRow label={defineSourceText("Active until")}>
          {isActive
            ? i18nT("now")
            : revision.deactivated_at
              ? formatDateTime(revision.deactivated_at)
              : "—"}
        </FieldRow>
      </InspectorSection>
    </Inspector>
  );
}
