import {
  IconBook2,
  IconLoader2,
  IconPlus,
  IconRefresh,
  IconSearch,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { Separator } from "@/components/ui/separator";
import { formatNumber } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  type GlossaryTerm,
  LabeledInput,
  STATUS_LABELS,
  SummaryTile,
  TermRow,
} from "./AdminGlossaryComponents";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

interface ListResponse {
  terms: GlossaryTerm[];
  statuses: string[];
}

interface FormState {
  term: string;
  definition: string;
  parent_id: string;
  status: string;
}

const EMPTY_FORM: FormState = {
  term: "",
  definition: "",
  parent_id: "",
  status: "approved",
};

type UsageFilter = "all" | "used" | "unused";

export function AdminGlossary() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [terms, setTerms] = useState<GlossaryTerm[]>([]);
  const [statuses, setStatuses] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [usageFilter, setUsageFilter] = useState<UsageFilter>("all");
  const [scopeFilter, setScopeFilter] = useState("all");
  const [openDetails, setOpenDetails] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<ListResponse>("/admin/glossary");
      setTerms(data.terms);
      setStatuses(data.statuses);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load glossary"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const termById = useMemo(() => new Map(terms.map((t) => [t.id, t])), [terms]);
  const childCountByParent = useMemo(() => {
    const counts = new Map<string, number>();
    for (const term of terms) {
      if (!term.parent_id) continue;
      counts.set(term.parent_id, (counts.get(term.parent_id) ?? 0) + 1);
    }
    return counts;
  }, [terms]);

  const summary = useMemo(() => {
    const approved = terms.filter((t) => t.status === "approved").length;
    const proposed = terms.filter((t) => t.status === "proposed").length;
    const deprecated = terms.filter((t) => t.status === "deprecated").length;
    const unused = terms.filter((t) => t.usage_count === 0).length;
    const usedAssets = terms.reduce((total, t) => total + t.usage_count, 0);
    return { approved, proposed, deprecated, unused, usedAssets };
  }, [terms]);

  const filteredTerms = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return terms
      .filter((term) => {
        if (statusFilter !== "all" && term.status !== statusFilter)
          return false;
        if (usageFilter === "used" && term.usage_count === 0) return false;
        if (usageFilter === "unused" && term.usage_count > 0) return false;
        if (scopeFilter === "global" && term.project_id) return false;
        if (scopeFilter === "project" && !term.project_id) return false;
        if (!needle) return true;
        const parent = term.parent_id ? termById.get(term.parent_id)?.term : "";
        return [term.term, term.definition, parent, term.project_name]
          .filter(Boolean)
          .some((value) => value!.toLowerCase().includes(needle));
      })
      .sort((a, b) => {
        const statusRank = statusOrder(a.status) - statusOrder(b.status);
        if (statusRank !== 0) return statusRank;
        return a.term.localeCompare(b.term);
      });
  }, [query, scopeFilter, statusFilter, termById, terms, usageFilter]);

  const submit = useCallback(async () => {
    if (!form.term.trim()) {
      toast.error(i18nT("Term is required"));
      return;
    }
    setBusy(true);
    try {
      await apiFetch("/admin/glossary", {
        method: "POST",
        body: JSON.stringify({
          term: form.term.trim(),
          definition: form.definition.trim() || null,
          parent_id: form.parent_id || null,
          status: form.status,
        }),
      });
      toast.success(i18nT('Created "{value0}"', { value0: form.term.trim() }));
      setForm(EMPTY_FORM);
      setCreating(false);
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Create failed"));
    } finally {
      setBusy(false);
    }
  }, [form.definition, form.parent_id, form.status, form.term, i18nT, load]);

  const transition = useCallback(
    async (term: GlossaryTerm, nextStatus: string) => {
      try {
        await apiFetch(`/admin/glossary/${term.id}/transition`, {
          method: "POST",
          body: JSON.stringify({ new_status: nextStatus }),
        });
        toast.success(
          i18nT("{value0} moved to {value1}", {
            value0: term.term,
            value1: i18nT(STATUS_LABELS[nextStatus] ?? nextStatus),
          }),
        );
        await load();
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Status update failed"),
        );
      }
    },
    [i18nT, load],
  );

  const remove = useCallback(
    async (term: GlossaryTerm) => {
      const usageText =
        term.usage_count > 0
          ? i18nT(
              " It is currently attached to {count, plural, one {# asset} other {# assets}}.",
              { count: term.usage_count },
            )
          : "";
      if (
        !(await confirm({
          title: defineText('Delete "{value0}"?', { value0: term.term }),
          description: defineText(
            "Children will become root terms and glossary assignments will be removed.{value0}",
            { value0: usageText },
          ),
        }))
      ) {
        return;
      }
      try {
        await apiFetch(`/admin/glossary/${term.id}`, { method: "DELETE" });
        toast.success(i18nT('Deleted "{value0}"', { value0: term.term }));
        await load();
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Delete failed"),
        );
      }
    },
    [confirm, i18nT, load],
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex min-w-0 items-center gap-3">
          <IconBook2 className="h-5 w-5 shrink-0 text-muted-foreground" />
          <div className="min-w-0">
            <h1 className="text-lg font-semibold text-foreground">
              {i18nT("Glossary")}
            </h1>
            <p className="truncate text-xs text-muted-foreground">
              {i18nT(
                "Controlled terms that explain assets and power search filters.",
              )}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-1">
          <CompactIconButton
            label={defineSourceText("Refresh glossary")}
            onClick={load}
            disabled={loading}
          >
            <IconRefresh className={cn("h-4 w-4", loading && "animate-spin")} />
          </CompactIconButton>
          <Button size="sm" onClick={() => setCreating((v) => !v)}>
            <IconPlus className="h-4 w-4" />
            {i18nT("New term")}
          </Button>
        </div>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="flex-1 space-y-3 overflow-y-auto p-3">
        <div className="grid grid-cols-2 gap-2 lg:grid-cols-5">
          <SummaryTile label={defineSourceText("Approved")} value={summary.approved} tone="good" />
          <SummaryTile
            label={defineSourceText("Needs review")}
            value={summary.proposed}
            tone="warn"
          />
          <SummaryTile
            label={defineSourceText("Deprecated")}
            value={summary.deprecated}
            tone="neutral"
          />
          <SummaryTile
            label={defineSourceText("Unused terms")}
            value={summary.unused}
            tone="warn"
          />
          <SummaryTile
            label={defineSourceText("Asset links")}
            value={summary.usedAssets}
            tone="neutral"
          />
        </div>

        {creating && (
          <section
            className="rounded border border-border bg-muted/20 p-3"
            data-testid="glossary-form"
          >
            <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide">
              <IconPlus className="h-3.5 w-3.5" />
              {i18nT("New term")}
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <LabeledInput label={defineSourceText("Term")}>
                <input
                  type="text"
                  value={form.term}
                  onChange={(e) => setForm({ ...form, term: e.target.value })}
                  className="mt-0.5 w-full rounded border border-border bg-background px-2 py-1 text-xs"
                  data-testid="gl-term"
                />
              </LabeledInput>
              <LabeledInput label={defineSourceText("Parent")}>
                <select
                  value={form.parent_id}
                  onChange={(e) =>
                    setForm({ ...form, parent_id: e.target.value })
                  }
                  className="mt-0.5 w-full rounded border border-border bg-background px-2 py-1 text-xs"
                  data-testid="gl-parent"
                >
                  <option value="">{i18nT("Root term")}</option>
                  {terms.map((term) => (
                    <option key={term.id} value={term.id}>
                      {term.term}
                    </option>
                  ))}
                </select>
              </LabeledInput>
              <LabeledInput label={defineSourceText("Definition")} className="sm:col-span-2">
                <textarea
                  value={form.definition}
                  onChange={(e) =>
                    setForm({ ...form, definition: e.target.value })
                  }
                  className="mt-0.5 h-16 w-full rounded border border-border bg-background px-2 py-1 text-xs"
                  data-testid="gl-definition"
                />
              </LabeledInput>
              <LabeledInput label={defineSourceText("Starting status")}>
                <select
                  value={form.status}
                  onChange={(e) => setForm({ ...form, status: e.target.value })}
                  className="mt-0.5 w-full rounded border border-border bg-background px-2 py-1 text-xs"
                  data-testid="gl-status"
                >
                  {statuses.map((status) => (
                    <option key={status} value={status}>
                      {i18nT(STATUS_LABELS[status] ?? status)}
                    </option>
                  ))}
                </select>
              </LabeledInput>
            </div>
            <div className="mt-2 flex justify-end gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setForm(EMPTY_FORM);
                  setCreating(false);
                }}
              >
                {i18nT("Cancel")}
              </Button>
              <Button
                size="sm"
                onClick={submit}
                disabled={busy}
                data-testid="gl-submit"
              >
                {busy ? (
                  <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <IconPlus className="h-3.5 w-3.5" />
                )}{" "}
                {i18nRich("Create")}
              </Button>
            </div>
          </section>
        )}

        <section className="space-y-2">
          <div className="grid grid-cols-1 gap-2 lg:grid-cols-[minmax(12rem,1fr)_9rem_9rem_9rem]">
            <div className="relative">
              <IconSearch className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={i18nT("Search terms, definitions, parents...")}
                className="h-8 w-full rounded border border-border bg-background pl-7 pr-2 text-xs"
              />
            </div>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="h-8 rounded border border-border bg-background px-2 text-xs"
            >
              <option value="all">{i18nT("All statuses")}</option>
              {statuses.map((status) => (
                <option key={status} value={status}>
                  {i18nT(STATUS_LABELS[status] ?? status)}
                </option>
              ))}
            </select>
            <select
              value={usageFilter}
              onChange={(e) => setUsageFilter(e.target.value as UsageFilter)}
              className="h-8 rounded border border-border bg-background px-2 text-xs"
            >
              <option value="all">{i18nT("All usage")}</option>
              <option value="used">{i18nT("Used on assets")}</option>
              <option value="unused">{i18nT("Unused")}</option>
            </select>
            <select
              value={scopeFilter}
              onChange={(e) => setScopeFilter(e.target.value)}
              className="h-8 rounded border border-border bg-background px-2 text-xs"
            >
              <option value="all">{i18nT("All scopes")}</option>
              <option value="global">{i18nT("Global")}</option>
              <option value="project">{i18nT("Project")}</option>
            </select>
          </div>

          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>
              {i18nRich("{value0} of {value1} terms", {
                value0: formatNumber(filteredTerms.length),
                value1: formatNumber(terms.length),
              })}
            </span>
            {loading && (
              <span className="inline-flex items-center gap-1">
                <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
                {i18nRich("Loading")}
              </span>
            )}
          </div>

          {filteredTerms.length === 0 ? (
            <div className="rounded border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
              {loading
                ? i18nT("Loading glossary terms...")
                : i18nT("No terms match the current filters.")}
            </div>
          ) : (
            <div className="space-y-1" data-testid="glossary-tree">
              {filteredTerms.map((term) => (
                <TermRow
                  key={term.id}
                  term={term}
                  parent={
                    term.parent_id ? termById.get(term.parent_id) : undefined
                  }
                  childCount={childCountByParent.get(term.id) ?? 0}
                  detailsOpen={openDetails === term.id}
                  onToggleDetails={() =>
                    setOpenDetails((current) =>
                      current === term.id ? null : term.id,
                    )
                  }
                  onTransition={transition}
                  onDelete={remove}
                />
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function statusOrder(status: string): number {
  if (status === "proposed") return 0;
  if (status === "approved") return 1;
  if (status === "deprecated") return 2;
  return 3;
}
