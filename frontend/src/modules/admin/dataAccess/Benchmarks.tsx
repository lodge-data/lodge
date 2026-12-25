import { defineSourceText as i18nT } from "@/lib/i18n";
import { useCallback, useEffect, useState } from "react";
import { IconPlus } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type AccessKey,
  type Dimension,
  type Options,
} from "./api";
import { BenchmarkFields } from "./BenchmarkFields";
import { jobActive as active, type BenchmarkJob } from "./benchmarkJobs";
import { BenchmarkApproval } from "./BenchmarkHistory";
import {
  newBenchmark,
  type BenchmarkDefinition,
  type SavedBenchmark,
} from "./benchmarkTypes";
import { EmptyState } from "@/components/ui/empty-state";
import { Field, fieldClass } from "@/components/ui/field";
import { InlineRename } from "@/components/ui/inline-rename";
import { ListPane, ListPaneItem } from "@/components/ui/list-pane";
import { Detail, PageHeader, Pane } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";

type Tone = "neutral" | "accent" | "warn" | "danger" | "good";
const statusOf = (
  rule: SavedBenchmark | null,
): { label: string; tone: Tone } =>
  !rule
    ? { label: i18nT("Draft"), tone: "neutral" }
    : rule.revoked_at
      ? { label: i18nT("Withdrawn"), tone: "danger" }
      : rule.approved_at
        ? { label: i18nT("Approved"), tone: "good" }
        : { label: i18nT("Pending approval"), tone: "warn" };

export function AccessBenchmarks({
  context,
  editable,
  approve,
  options,
}: {
  context: AccessContext;
  editable: boolean;
  approve: boolean;
  options: Options;
}) {
  const [rules, setRules] = useState<SavedBenchmark[]>([]);
  const [selected, setSelected] = useState<SavedBenchmark | null>(null);
  const [definition, setDefinition] = useState<BenchmarkDefinition>(
    newBenchmark(""),
  );
  const [policy, setPolicy] = useState("");
  const [name, setName] = useState("");
  const [dimensions, setDimensions] = useState<Dimension[]>([]);
  const [keys, setKeys] = useState<AccessKey[]>([]);
  const [sourceNames, setSourceNames] = useState<Record<string, string>>({});
  const [jobs, setJobs] = useState<BenchmarkJob[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [formKey, setFormKey] = useState(0);
  const load = useCallback(async () => {
    const data = await accessRequest<{
      rules: SavedBenchmark[];
      disclosure_policy: string;
    }>(context, "/benchmarks");
    setRules(data.rules);
    setPolicy(data.disclosure_policy);
    setSelected((previous) =>
      previous
        ? (data.rules.find((item) => item.id === previous.id) ?? null)
        : null,
    );
    return data;
  }, [context]);
  useEffect(() => {
    let live = true;
    void (async () => {
      const [data, vocabulary] = await Promise.all([
        accessRequest<{ rules: SavedBenchmark[]; disclosure_policy: string }>(
          context,
          "/benchmarks",
        ),
        accessRequest<{ dimensions: Dimension[] }>(context, "/dimensions"),
      ]);
      const complete: AccessKey[] = [];
      for (const dimension of vocabulary.dimensions) {
        let next = 0;
        while (live) {
          const page = await accessRequest<{
            keys: AccessKey[];
            total: number;
          }>(
            context,
            `/dimensions/${dimension.id}/keys?limit=200&offset=${next}`,
          );
          complete.push(
            ...page.keys.map((key) => ({ ...key, dimension_id: dimension.id })),
          );
          next += page.keys.length;
          if (next >= page.total || page.keys.length === 0) break;
        }
      }
      if (!live) return;
      setRules(data.rules);
      setPolicy(data.disclosure_policy);
      setDefinition(newBenchmark(data.disclosure_policy));
      setDimensions(vocabulary.dimensions);
      setKeys(complete);
    })().catch((e) => {
      if (live) setError(messageOf(e));
    });
    return () => {
      live = false;
    };
  }, [context]);
  const selectedId = selected?.id;
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    setJobs([]);
    setTotal(0);
    if (!selectedId) return;
    const poll = async () => {
      try {
        const data = await accessRequest<{
          jobs: BenchmarkJob[];
          total: number;
        }>(
          context,
          `/benchmarks/${selectedId}/releases?limit=25&offset=${offset}`,
        );
        if (!live) return;
        setJobs(data.jobs);
        setTotal(data.total);
        if (data.jobs.some(active)) timer = setTimeout(() => void poll(), 1500);
        else await load();
      } catch (e) {
        if (live) setError(messageOf(e));
      }
    };
    void poll();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [context, selectedId, offset, refresh, load]);
  useEffect(() => {
    let live = true;
    void (async () => {
      const names: Record<string, string> = {};
      const grouped = new Map<string, BenchmarkDefinition["sources"]>();
      for (const source of definition.sources)
        grouped.set(source.kind, [...(grouped.get(source.kind) ?? []), source]);
      for (const [kind, sources] of grouped) {
        for (let start = 0; start < sources.length; start += 50) {
          const query = new URLSearchParams({ kind });
          for (const source of sources.slice(start, start + 50))
            query.append("selected", source.id);
          const data = await accessRequest<{
            sources: { id: string; name: string }[];
          }>(context, `/sources?${query}`);
          for (const source of data.sources)
            names[`${kind}:${source.id}`] = source.name;
        }
      }
      if (live) setSourceNames((previous) => ({ ...previous, ...names }));
    })().catch((e) => {
      if (live) setError(messageOf(e));
    });
    return () => {
      live = false;
    };
  }, [context, definition.sources]);
  const open = (rule: SavedBenchmark | null) => {
    setSelected(rule);
    setName(rule?.name ?? "");
    setDefinition(
      rule ? structuredClone(rule.definition) : newBenchmark(policy),
    );
    setOffset(0);
    setError("");
    setFormKey((value) => value + 1);
  };
  const act = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const save = async (form: HTMLFormElement) => {
    const fields = new FormData(form);
    const numeric = (key: string) => {
      const value = Number(fields.get(key));
      if (!Number.isFinite(value))
        throw new Error(
          i18nT("Enter a valid number for every privacy control"),
        );
      return value;
    };
    const properties = new Set([
      definition.protectedunit.property,
      ...definition.group_by,
      ...definition.cohort.conditions.map((condition) => condition.path[0]),
      ...(definition.metric.operation === "count"
        ? []
        : [definition.metric.property ?? ""]),
    ]);
    const draft = {
      ...definition,
      sources: definition.sources.map((source) => ({
        ...source,
        properties: [...new Set([...source.properties, ...properties])],
      })),
      privacy: {
        ...definition.privacy,
        min_distinct_units: numeric("min_distinct_units"),
        max_contributions_per_unit: numeric("max_contributions_per_unit"),
        max_dominance: numeric("max_dominance"),
        min_changed_units: numeric("min_changed_units"),
        value_bounds:
          definition.metric.operation === "count"
            ? null
            : [numeric("lower"), numeric("upper")],
      },
    };
    const saved = await accessRequest<SavedBenchmark>(
      context,
      selected ? `/benchmarks/${selected.id}` : "/benchmarks",
      selected ? "PUT" : "POST",
      {
        name,
        definition: draft,
        ...(selected ? { expected_version: selected.current_version } : {}),
      },
    );
    await load();
    open(saved);
  };
  const run = (action: "approve" | "releases" | "revoke") =>
    act(async () => {
      if (!selected) return;
      await accessRequest(
        context,
        `/benchmarks/${selected.id}/${action}`,
        "POST",
        { expected_version: selected.current_version },
      );
      await load();
      setRefresh((value) => value + 1);
    });
  const [query, setQuery] = useState("");
  const visible = rules.filter((rule) =>
    rule.name.toLowerCase().includes(query.trim().toLowerCase()),
  );
  const status = statusOf(selected);
  const running = jobs.some(active);
  const showForm = selected !== null || editable;
  return (
    <Pane>
      <ListPane
        label={i18nT("Benchmarks")}
        query={query}
        onQuery={setQuery}
        action={
          editable && (
            <Button
              size="sm"
              variant="ghost"
              className="h-6 gap-1 px-1.5 text-xs"
              disabled={busy}
              onClick={() => open(null)}
            >
              <IconPlus size={13} />
              {i18nT("New")}
            </Button>
          )
        }
      >
        {visible.map((rule) => {
          const item = statusOf(rule);
          return (
            <ListPaneItem
              key={rule.id}
              selected={selected?.id === rule.id}
              onSelect={() => !busy && open(rule)}
              title={rule.name}
              meta={<Pill tone={item.tone}>{item.label}</Pill>}
            />
          );
        })}
        {rules.length > 0 && visible.length === 0 && (
          <p className="px-2.5 py-2 text-xs text-muted-foreground">
            {i18nT("No benchmarks match.")}
          </p>
        )}
        {rules.length === 0 && (
          <p className="px-2.5 py-2 text-xs text-muted-foreground">
            {i18nT("No shared benchmarks.")}
          </p>
        )}
      </ListPane>
      <Detail>
        {!showForm ? (
          <EmptyState
            title={i18nT("Select a benchmark")}
            description={i18nT(
              "A benchmark shares one calculated number, such as a team average, without sharing the records behind it.",
            )}
          />
        ) : (
          <form
            key={formKey}
            className="flex flex-col gap-5"
            onSubmit={(event) => {
              event.preventDefault();
              const form = event.currentTarget;
              void act(() => save(form));
            }}
          >
            <ErrorNote>{error}</ErrorNote>
            <PageHeader
              title={
                selected ? (
                  <InlineRename
                    value={name}
                    label={i18nT("Benchmark name")}
                    disabled={!editable || busy}
                    onSave={setName}
                  />
                ) : (
                  i18nT("New benchmark")
                )
              }
              meta={
                <>
                  <Pill tone={status.tone}>{status.label}</Pill>
                  {selected && (
                    <span className="text-caption text-muted-foreground">
                      {i18nT("Version {version}", {
                        version: selected.current_version,
                      })}
                    </span>
                  )}
                  {selected && name !== selected.name && (
                    <Pill>{i18nT("New name not saved yet")}</Pill>
                  )}
                </>
              }
              description={i18nT(
                "An approved benchmark releases one calculated number to a chosen audience. Saving creates a version, and an approver must approve each version before it is released.",
              )}
              actions={
                <>
                  {selected &&
                    approve &&
                    !selected.approved_at &&
                    !selected.revoked_at && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={busy || running}
                        onClick={() => void run("approve")}
                      >
                        {i18nT("Review and approve")}
                      </Button>
                    )}
                  {selected &&
                    approve &&
                    selected.approved_at &&
                    !selected.revoked_at && (
                      <>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={busy || running}
                          onClick={() => void run("releases")}
                        >
                          {i18nT("Publish result")}
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          disabled={busy}
                          onClick={() => void run("revoke")}
                        >
                          {i18nT("Withdraw approval")}
                        </Button>
                      </>
                    )}
                  {editable && (
                    <Button size="sm" disabled={busy || !policy}>
                      {selected
                        ? i18nT("Save new version")
                        : i18nT("Save benchmark")}
                    </Button>
                  )}
                </>
              }
            />
            <fieldset
              disabled={!editable || busy}
              className="m-0 flex min-w-0 flex-col gap-5 border-0 p-0"
            >
              <BenchmarkFields
                context={context}
                options={options}
                value={definition}
                onChange={setDefinition}
                dimensions={dimensions}
                keys={keys}
                sourceNames={sourceNames}
                nameField={
                  selected ? undefined : (
                    <Field
                      label={i18nT("Name")}
                      help={i18nT(
                        "Shown to the people who can see the result.",
                      )}
                    >
                      <input
                        className={fieldClass}
                        required
                        maxLength={200}
                        aria-label={i18nT("Benchmark name")}
                        value={name}
                        onChange={(event) => setName(event.target.value)}
                      />
                    </Field>
                  )
                }
                rememberSource={(kind, id, label) =>
                  setSourceNames((previous) => ({
                    ...previous,
                    [`${kind}:${id}`]: label,
                  }))
                }
              />
            </fieldset>
            {selected && (
              <BenchmarkApproval
                benchmark={selected}
                jobs={jobs}
                total={total}
                offset={offset}
                onOffset={setOffset}
                canCancel={approve}
                busy={busy}
                onCancel={(job) =>
                  void act(async () => {
                    await accessRequest(
                      context,
                      `/benchmarks/${selected.id}/releases/${job.id}/cancel`,
                      "POST",
                    );
                    setRefresh((value) => value + 1);
                  })
                }
              />
            )}
          </form>
        )}
      </Detail>
    </Pane>
  );
}
