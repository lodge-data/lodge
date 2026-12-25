import {
  IconDownload,
  IconFileSearch,
  IconRefresh,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import {
  MultiSelectPopover,
  type MultiSelectOption,
} from "@/components/ui/multi-select-popover";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { cn } from "@/lib/utils";
import {
  AuditInspector,
  CATEGORY_LABELS,
  EVENT_OPTIONS,
  IntegrityCard,
  OUTCOME_OPTIONS,
  detailSummary,
  eventLabel,
  exportAuditEvents,
  formatDate,
  outcomeClass,
  targetLabel,
  toIsoOrNull,
  type AuditChainVerifyResponse,
  type AuditLogEntry,
} from "./AdminAuditLogComponents";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { ActionTooltip } from "./UserManagementComponents";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface PaginatedAuditResponse {
  events: AuditLogEntry[];
  total: number;
  offset: number;
  limit: number;
}

const PAGE_SIZE = 50;

export function AdminAuditLog() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [searchParams, setSearchParams] = useSearchParams();
  // Chain verification walks the whole deployment's log, so it is an operator
  // control; a tenant reader sees only their own tenant's events.
  const { systemAdmin } = useAdminCan();
  const [entries, setEntries] = useState<AuditLogEntry[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [chain, setChain] = useState<AuditChainVerifyResponse | null>(null);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedCategories, setSelectedCategories] = useState<string[]>([]);
  const [selectedEvents, setSelectedEvents] = useState<string[]>([]);
  const [selectedOutcomes, setSelectedOutcomes] = useState<string[]>([]);
  const [actorEmailInput, setActorEmailInput] = useState(
    searchParams.get("actor_email") || "",
  );
  const [targetType, setTargetType] = useState("");
  const [targetId, setTargetId] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");

  const categoryOptions = useMemo<MultiSelectOption[]>(
    () =>
      Object.entries(CATEGORY_LABELS).map(([value, label]) => ({
        value,
        label: i18nT(label),
      })),
    [i18nT],
  );
  const eventOptions = useMemo<MultiSelectOption[]>(
    () =>
      EVENT_OPTIONS.map((option) => ({
        ...option,
        label: i18nT(option.label),
      })),
    [i18nT],
  );
  const selected =
    entries.find((entry) => entry.id === selectedId) ?? entries[0] ?? null;

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      params.set("offset", String(offset));
      params.set("limit", String(PAGE_SIZE));
      selectedEvents.forEach((value) => params.append("event_types", value));
      selectedCategories.forEach((value) => params.append("categories", value));
      selectedOutcomes.forEach((value) => params.append("outcomes", value));
      if (actorEmailInput.trim())
        params.set("actor_email", actorEmailInput.trim());
      if (targetType.trim()) params.set("target_type", targetType.trim());
      if (targetId.trim()) params.set("target_id", targetId.trim());
      const sinceIso = toIsoOrNull(since);
      if (sinceIso) params.set("since", sinceIso);
      const untilIso = toIsoOrNull(until);
      if (untilIso) params.set("until", untilIso);
      const data = await apiFetch<PaginatedAuditResponse>(
        `/admin/audit?${params.toString()}`,
      );
      setEntries(data.events);
      setTotal(data.total);
      setSelectedId((current) =>
        current && data.events.some((entry) => entry.id === current)
          ? current
          : (data.events[0]?.id ?? null),
      );
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load audit log"),
      );
    } finally {
      setLoading(false);
    }
  }, [
    actorEmailInput,
    offset,
    selectedCategories,
    selectedEvents,
    selectedOutcomes,
    since,
    targetId,
    targetType,
    until,
  ]);

  const verify = useCallback(async () => {
    if (!systemAdmin) return;
    setVerifying(true);
    try {
      setChain(await apiFetch<AuditChainVerifyResponse>("/admin/audit/verify"));
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Audit verification failed"),
      );
    } finally {
      setVerifying(false);
    }
  }, [i18nT, systemAdmin]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    verify();
  }, [verify]);

  useEffect(() => {
    setOffset(0);
  }, [
    actorEmailInput,
    selectedCategories,
    selectedEvents,
    selectedOutcomes,
    since,
    targetId,
    targetType,
    until,
  ]);

  function clearFilters() {
    setSelectedCategories([]);
    setSelectedEvents([]);
    setSelectedOutcomes([]);
    setActorEmailInput("");
    setTargetType("");
    setTargetId("");
    setSince("");
    setUntil("");
    setSearchParams(new URLSearchParams());
  }

  const filtered =
    selectedCategories.length +
      selectedEvents.length +
      selectedOutcomes.length >
      0 ||
    actorEmailInput ||
    targetType ||
    targetId ||
    since ||
    until;

  return (
    <div className="flex h-full flex-col bg-background">
      <div className="flex items-center justify-between gap-2 px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <IconFileSearch className="h-5 w-5 shrink-0 text-muted-foreground" />
          <div className="min-w-0">
            <h1 className="text-base font-semibold text-foreground">
              {i18nT("Audit Log")}
            </h1>
            <p className="truncate text-xs text-muted-foreground">
              {i18nRich(
                "{value0} matching events · immutable system-boundary record",
                { value0: total.toLocaleString(getActiveLocale()) },
              )}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-1">
          <ActionTooltip label={defineSourceText("Export current page")}>
            <Button
              size="sm"
              variant="outline"
              onClick={() => exportAuditEvents(entries)}
              disabled={entries.length === 0}
              aria-label={i18nT("Export current audit page")}
            >
              <IconDownload size={14} />
            </Button>
          </ActionTooltip>
          <ActionTooltip label={defineSourceText("Refresh audit events")}>
            <Button
              size="sm"
              variant="outline"
              onClick={load}
              disabled={loading}
              aria-label={i18nT("Refresh audit events")}
            >
              <IconRefresh
                size={14}
                className={loading ? "animate-spin" : ""}
              />
            </Button>
          </ActionTooltip>
        </div>
      </div>
      <Separator />

      <div
        className={cn(
          "grid gap-2 border-b border-border bg-muted/10 p-3",
          systemAdmin && "lg:grid-cols-[18rem_1fr]",
        )}
      >
        {systemAdmin && (
          <IntegrityCard
            chain={chain}
            verifying={verifying}
            onVerify={verify}
          />
        )}
        <div className="grid gap-2 md:grid-cols-3 xl:grid-cols-6">
          <MultiSelectPopover
            options={categoryOptions}
            selected={selectedCategories}
            onChange={(next) => {
              setSelectedCategories(next);
              if (next.length > 0) setSelectedEvents([]);
            }}
            allLabel={defineSourceText("All categories")}
            ariaLabel={defineSourceText("Filter by audit category")}
          />
          <MultiSelectPopover
            options={eventOptions}
            selected={selectedEvents}
            onChange={(next) => {
              setSelectedEvents(next);
              if (next.length > 0) setSelectedCategories([]);
            }}
            allLabel={defineSourceText("All event types")}
            ariaLabel={defineSourceText("Filter by event type")}
          />
          <MultiSelectPopover
            options={OUTCOME_OPTIONS.map((option) => ({
              ...option,
              label: i18nT(option.label),
            }))}
            selected={selectedOutcomes}
            onChange={setSelectedOutcomes}
            allLabel={defineSourceText("All outcomes")}
            ariaLabel={defineSourceText("Filter by outcome")}
          />
          <Input
            value={actorEmailInput}
            onChange={(event) => setActorEmailInput(event.target.value)}
            placeholder={i18nT("Actor email")}
            className="h-7 text-xs"
          />
          <Input
            value={targetType}
            onChange={(event) => setTargetType(event.target.value)}
            placeholder={i18nT("Target type")}
            className="h-7 text-xs"
          />
          <Input
            value={targetId}
            onChange={(event) => setTargetId(event.target.value)}
            placeholder={i18nT("Target id")}
            className="h-7 text-xs"
          />
          <input
            type="datetime-local"
            value={since}
            onChange={(event) => setSince(event.target.value)}
            className="h-7 rounded border border-border bg-background px-2 text-xs"
            aria-label={i18nT("Since")}
          />
          <input
            type="datetime-local"
            value={until}
            onChange={(event) => setUntil(event.target.value)}
            className="h-7 rounded border border-border bg-background px-2 text-xs"
            aria-label={i18nT("Until")}
          />
          {filtered && (
            <Button
              size="sm"
              variant="ghost"
              onClick={clearFilters}
              className="h-7 justify-start text-xs"
            >
              <IconX size={13} />
              {i18nRich("Clear filters")}
            </Button>
          )}
        </div>
      </div>

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="grid min-h-0 flex-1 lg:grid-cols-[minmax(0,1fr)_24rem]">
        <div className="min-h-0 overflow-auto">
          <table className="w-full text-xs">
            <thead className="sticky top-0 z-10 bg-muted/40 text-left text-caption uppercase text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-semibold">{i18nT("When")}</th>
                <th className="px-3 py-2 font-semibold">{i18nT("Action")}</th>
                <th className="px-3 py-2 font-semibold">{i18nT("Actor")}</th>
                <th className="px-3 py-2 font-semibold">{i18nT("Target")}</th>
                <th className="px-3 py-2 font-semibold">{i18nT("Evidence")}</th>
              </tr>
            </thead>
            <tbody>
              {entries.length === 0 ? (
                <tr>
                  <td
                    colSpan={5}
                    className="p-8 text-center text-sm text-muted-foreground"
                  >
                    {loading
                      ? i18nT("Loading audit events...")
                      : i18nT("No audit events match the current filter")}
                  </td>
                </tr>
              ) : (
                entries.map((entry) => (
                  <tr
                    key={entry.id}
                    className={cn(
                      "cursor-pointer border-t border-border hover:bg-surface-hover",
                      selected?.id === entry.id && "bg-surface-selected",
                    )}
                    onClick={() => setSelectedId(entry.id)}
                  >
                    <td className="whitespace-nowrap px-3 py-2 font-mono text-caption text-muted-foreground">
                      {formatDate(entry.created_at)}
                    </td>
                    <td className="px-3 py-2">
                      <div className="font-medium text-foreground">
                        {eventLabel(entry.event_type, i18nT)}
                      </div>
                      <div className="mt-0.5 flex items-center gap-1.5">
                        <span
                          className={cn(
                            "rounded px-1.5 py-0.5 text-caption font-medium",
                            outcomeClass(entry.outcome),
                          )}
                        >
                          {entry.outcome}
                        </span>
                        <span className="font-mono text-caption text-muted-foreground">
                          {entry.event_type}
                        </span>
                      </div>
                    </td>
                    <td className="px-3 py-2">
                      {entry.actor_email ?? (
                        <span className="text-muted-foreground">
                          {i18nT("System")}
                        </span>
                      )}
                    </td>
                    <td
                      className="max-w-xs truncate px-3 py-2 text-muted-foreground"
                      title={targetLabel(entry)}
                    >
                      {targetLabel(entry)}
                    </td>
                    <td
                      className="max-w-sm truncate px-3 py-2 text-muted-foreground"
                      title={detailSummary(entry.details)}
                    >
                      {detailSummary(entry.details)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <AuditInspector entry={selected} />
      </div>

      <div className="flex items-center justify-between border-t border-border px-3 py-2 text-xs text-muted-foreground">
        <span>
          {i18nRich("Showing {value0} - {value1} of {value2}", {
            value0: entries.length === 0 ? 0 : offset + 1,
            value1: Math.min(offset + PAGE_SIZE, total),
            value2: total.toLocaleString(getActiveLocale()),
          })}
        </span>
        <div className="flex gap-1">
          <Button
            size="sm"
            variant="outline"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
          >
            {i18nT("Previous")}
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={offset + PAGE_SIZE >= total}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            {i18nT("Next")}
          </Button>
        </div>
      </div>
    </div>
  );
}
