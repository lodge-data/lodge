import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { listPropertyDefinitions, loadMergeProposals, loadPropertyFacetsAndProposals, mergePropertyValues, MERGE_PROPOSALS_RETRY_MS, type PropertyDefinition, type PropertyFacet, type MergeProposal } from "./schemaApi";
import { Inspector, InspectorSection, SectionShell, DataTable, StatusChip, EmptyState, ErrorNote } from "./ui";

export function PropertiesPanel({ projectId, onBrowseRecords }: {
  projectId: string;
  onBrowseRecords: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [definitions, setDefinitions] = useState<PropertyDefinition[]>([]);
  const [facets, setFacets] = useState<PropertyFacet[]>([]);
  const [proposals, setProposals] = useState<MergeProposal[]>([]);
  const [proposalsPending, setProposalsPending] = useState(false);
  const [proposalsAttempt, setProposalsAttempt] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [checkedValues, setCheckedValues] = useState<string[]>([]);
  const [canonical, setCanonical] = useState("");
  const [merging, setMerging] = useState(false);

  const [valuesLoading, setValuesLoading] = useState(false);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        // Definitions are milliseconds; the facet/proposal aggregates scan
        // the whole typed-value table and trail in behind the first paint.
        const defs = await listPropertyDefinitions(projectId, signal);
        setDefinitions(defs);
        setLoading(false);
        setValuesLoading(true);
        const extras = await loadPropertyFacetsAndProposals(projectId, signal);
        setFacets(extras.facets);
        setProposals(extras.proposals);
        setProposalsPending(extras.proposalsPending);
      } catch (err) {
        if ((err as { name?: string } | null)?.name === "AbortError") return;
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Unable to load details"),
        );
      } finally {
        setLoading(false);
        setValuesLoading(false);
      }
    },
    [projectId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  // A large project's suggestions are computed in the background: ask again
  // until they are ready, without reloading the rest of the panel.
  useEffect(() => {
    if (!proposalsPending) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      loadMergeProposals(projectId, controller.signal)
        .then((next) => {
          setProposals(next.proposals);
          setProposalsPending(next.pending);
          if (next.pending) setProposalsAttempt((attempt) => attempt + 1);
        })
        .catch((err: unknown) => {
          if ((err as { name?: string } | null)?.name === "AbortError") return;
          setProposalsPending(false);
          setError(
            err instanceof Error
              ? err.message
              : defineSourceText("Unable to load merge suggestions"),
          );
        });
    }, MERGE_PROPOSALS_RETRY_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [projectId, proposalsPending, proposalsAttempt]);

  const selectedFacet = facets.find((f) => f.name === selected) ?? null;
  const selectedProposals = proposals.filter(
    (p) => p.property_name === selected,
  );
  const proposalCount = (name: string) =>
    proposals.filter((p) => p.property_name === name).length;

  const runMerge = async () => {
    if (!selected || !canonical || checkedValues.length < 2) return;
    setMerging(true);
    try {
      const result = await mergePropertyValues(
        projectId,
        selected,
        canonical,
        checkedValues,
      );
      toast.success(
        i18nT(
          "Merged spellings: {aliases} into \"{canonical}\"; items updated: {entities}; link values updated: {relationships}",
          {
            aliases: result.aliases_learned,
            canonical,
            entities: result.entities_resynced,
            relationships: result.relationships_resynced,
          },
        ),
      );
      setCheckedValues([]);
      setCanonical("");
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Merge failed"));
    } finally {
      setMerging(false);
    }
  };

  const inspector = selected ? (
    <Inspector
      title={selected}
      subtitle={defineSourceText(
        "observed values — check duplicates and merge into one canonical spelling",
      )}
      onClose={() => {
        setSelected(null);
        setCheckedValues([]);
        setCanonical("");
      }}
      actions={
        <Button
          size="sm"
          className="h-7 px-2.5 text-xs"
          disabled={merging || checkedValues.length < 2 || !canonical}
          onClick={() => void runMerge()}
        >
          {merging
            ? i18nT("Merging…")
            : i18nT("Merge{count}", {
                count: checkedValues.length ? ` ${checkedValues.length}` : "",
              })}
        </Button>
      }
    >
      {selectedProposals.length ? (
        <InspectorSection label={defineSourceText("Suggested merges")}>
          {selectedProposals.map((proposal, index) => (
            <button
              key={index}
              type="button"
              className="mb-1 block w-full rounded border border-amber-500/40 bg-amber-500/5 px-2 py-1.5 text-left text-xs hover:border-amber-500/70"
              onClick={() => {
                setCheckedValues(proposal.values.map((v) => v.value));
                setCanonical(proposal.suggested_canonical);
              }}
            >
              <span className="font-medium">
                {proposal.values.map((v) => v.value).join(" · ")}
              </span>
              <span className="block text-muted-foreground">
                {proposal.reason.replaceAll("_", " ")} → “
                {proposal.suggested_canonical}”
              </span>
            </button>
          ))}
        </InspectorSection>
      ) : null}
      <InspectorSection
        label={defineSourceText("Top values ({value0})", {
          value0: selectedFacet?.values.length ?? 0,
        })}
      >
        {(selectedFacet?.values ?? []).map((entry) => (
          <label
            key={entry.value}
            className="flex items-center gap-2 py-0.5 text-xs"
          >
            <input
              type="checkbox"
              checked={checkedValues.includes(entry.value)}
              onChange={(e) =>
                setCheckedValues(
                  e.target.checked
                    ? [...checkedValues, entry.value]
                    : checkedValues.filter((v) => v !== entry.value),
                )
              }
            />
            <span className="min-w-0 flex-1 truncate">{entry.value}</span>
            <span className="tabular-nums text-muted-foreground">
              {entry.count}
            </span>
            <input
              type="radio"
              name="canonical"
              title={i18nT("canonical spelling")}
              disabled={!checkedValues.includes(entry.value)}
              checked={canonical === entry.value}
              onChange={() => setCanonical(entry.value)}
            />
          </label>
        ))}
        {!selectedFacet?.values.length ? (
          <p className="text-xs text-muted-foreground">
            {selectedFacet?.pending
              ? i18nT("Computing…")
              : selectedFacet?.count
                ? i18nT("Browse source items for this detail's values.")
                : i18nT("No values found for this detail yet.")}
          </p>
        ) : null}
      </InspectorSection>
    </Inspector>
  ) : undefined;

  return (
    <SectionShell inspector={inspector}>
      {error ? <ErrorNote message={error} /> : null}
      <p className="flex flex-wrap items-center gap-x-2 px-3 py-1 text-xs text-muted-foreground">
        <span>{i18nT("Suggestion preview: up to 50,000 distinct values.")}</span>
        <button
          type="button"
          className="underline underline-offset-2 hover:text-foreground focus-visible:outline focus-visible:outline-2"
          onClick={onBrowseRecords}
        >
          {i18nT("Browse source items")}
        </button>
      </p>
      <DataTable
        columns={[
          {
            key: "name",
            header: defineSourceText("Detail"),
            render: (def: PropertyDefinition) => (
              <span className="font-medium">{def.name}</span>
            ),
          },
          {
            key: "values",
            header: defineSourceText("Observed values"),
            className: "w-36 text-right",
            render: (def) => {
              if (valuesLoading) {
                return <span className="text-muted-foreground">…</span>;
              }
              const facet = facets.find((f) => f.name === def.name);
              if (facet?.pending) return <span className="text-muted-foreground">…</span>;
              return (
                <span className="tabular-nums">
                  {facet?.count ?? facet?.values.length ?? 0}
                </span>
              );
            },
          },
          {
            key: "proposals",
            header: defineSourceText("Merge suggestions"),
            className: "w-40",
            render: (def) =>
              valuesLoading ? (
                <span className="text-muted-foreground">…</span>
              ) : proposalsPending ? (
                <span className="text-muted-foreground">{i18nT("Computing…")}</span>
              ) : proposalCount(def.name) > 0 ? (
                <StatusChip tone="warning">
                  {i18nRich("{value0} suggested", {
                    value0: proposalCount(def.name),
                  })}
                </StatusChip>
              ) : (
                <span className="text-muted-foreground">—</span>
              ),
          },
        ]}
        rows={definitions}
        rowKey={(def) => def.name}
        selectedKey={selected}
        onRowClick={(def) => {
          setSelected(def.name);
          setCheckedValues([]);
          setCanonical("");
        }}
        loading={loading}
        empty={
          <EmptyState
            title={i18nT("No details yet")}
            hint={defineSourceText(
              "Details appear here when they are found in your files.",
            )}
          />
        }
      />
    </SectionShell>
  );
}
