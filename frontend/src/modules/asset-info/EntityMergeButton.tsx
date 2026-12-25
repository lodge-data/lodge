import {
  IconCheck,
  IconGitMerge,
  IconInfoCircle,
  IconLoader2,
  IconSearch,
  IconX,
} from "@tabler/icons-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";
import { cannotLinkConflicts, describeCannotLink } from "./cannotLinkOverride";
import {
  EntityContextPreview,
  type EntityDetailPreview,
} from "./EntityContextPreview";

interface EntityOption {
  id: string;
  canonical_name: string;
  entity_type: string;
  mention_count: number;
}

interface EntitySearchResponse {
  results: EntityOption[];
}

interface EntityMergeResponse {
  keeper_entity_id: string;
  retired_entity_ids: string[];
  canonical_name: string;
}

interface EntityMergeButtonProps {
  projectId: string | undefined;
  currentEntityId: string | undefined;
  currentName: string;
  currentEntityType: string;
  currentMentionCount: number;
  onMerged: (keeperEntityId: string) => void | Promise<void>;
}

export function EntityMergeButton({
  projectId,
  currentEntityId,
  currentName,
  currentEntityType,
  currentMentionCount,
  onMerged,
}: EntityMergeButtonProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const current = useMemo<EntityOption | null>(
    () =>
      currentEntityId
        ? {
            id: currentEntityId,
            canonical_name: currentName,
            entity_type: currentEntityType,
            mention_count: currentMentionCount,
          }
        : null,
    [currentEntityId, currentEntityType, currentMentionCount, currentName],
  );
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState(currentName);
  const [results, setResults] = useState<EntityOption[]>([]);
  const [selected, setSelected] = useState<EntityOption[]>([]);
  const [keeperId, setKeeperId] = useState(currentEntityId ?? "");
  const [canonicalName, setCanonicalName] = useState(currentName);
  const [loading, setLoading] = useState(false);
  const [inspectedId, setInspectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<EntityDetailPreview | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [merging, setMerging] = useState(false);

  const selectedIds = useMemo(
    () => new Set(selected.map((entity) => entity.id)),
    [selected],
  );
  const mergeSet = current ? [current, ...selected] : selected;
  const keeper = mergeSet.find((entity) => entity.id === keeperId) ?? current;

  useEffect(() => {
    if (!open || !projectId || query.trim().length < 1) {
      setResults([]);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setLoading(true);
      const params = new URLSearchParams({
        project_id: projectId,
        q: query.trim(),
        limit: "50",
      });
      void apiFetch<EntitySearchResponse>(`/network/search?${params}`, {
        signal: controller.signal,
      })
        .then((response) => {
          setResults(
            response.results.filter(
              (row) =>
                row.id !== currentEntityId &&
                row.entity_type === currentEntityType,
            ),
          );
        })
        .catch((error) => {
          if (!controller.signal.aborted) {
            toast.error(
              error instanceof Error ? error.message : i18nT("Search failed"),
            );
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, 200);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [currentEntityId, currentEntityType, i18nT, open, projectId, query]);

  useEffect(() => {
    if (!open || !inspectedId) {
      setDetail(null);
      return;
    }
    const controller = new AbortController();
    setDetailLoading(true);
    void apiFetch<EntityDetailPreview>(
      `/ontology/entities/${encodeURIComponent(inspectedId)}?relationship_limit=20&facet_limit=20`,
      { signal: controller.signal },
    )
      .then(setDetail)
      .catch((error) => {
        if (!controller.signal.aborted) {
          toast.error(
            error instanceof Error
              ? error.message
              : i18nT("Failed to load entity details"),
          );
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false);
      });
    return () => controller.abort();
  }, [i18nT, inspectedId, open]);

  function toggle(entity: EntityOption) {
    setSelected((existing) =>
      existing.some((row) => row.id === entity.id)
        ? existing.filter((row) => row.id !== entity.id)
        : [...existing, entity],
    );
  }

  function chooseKeeper(entity: EntityOption) {
    setKeeperId(entity.id);
    setCanonicalName(entity.canonical_name);
  }

  async function mergeSelected() {
    if (!projectId || !current || !keeper || selected.length === 0) return;
    const duplicateIds = mergeSet
      .filter((entity) => entity.id !== keeper.id)
      .map((entity) => entity.id);
    const finalName = canonicalName.trim();
    if (!finalName) {
      toast.error(i18nT("Enter the surviving entity name"));
      return;
    }
    const approved = await confirm({
      title: defineText('Merge {value0} duplicate{value1} into "{value2}"?', {
        value0: duplicateIds.length,
        value1: duplicateIds.length === 1 ? "" : "s",
        value2: finalName,
      }),
      description: defineText(
        "{value0} will survive. All selected sources, profile values, and relationships will move to it in one transaction.",
        { value0: keeper.canonical_name },
      ),
      confirmLabel: i18nT("Merge selected"),
      requireText: finalName,
    });
    if (!approved) return;
    const postMerge = (overrideIds: string[]) =>
      apiFetch<EntityMergeResponse>(
        "/admin/entity-resolution-decisions/manual-merge-bulk",
        {
          method: "POST",
          body: JSON.stringify({
            project_id: projectId,
            keeper_entity_id: keeper.id,
            duplicate_entity_ids: duplicateIds,
            canonical_name: finalName,
            note: defineSourceText("Operator merged {value0} selected duplicate entities into {value1} from the entity profile.", { value0: duplicateIds.length, value1: finalName }),
            override_cannot_link_decision_ids: overrideIds,
          }),
        },
      );
    setMerging(true);
    try {
      let response: EntityMergeResponse;
      try {
        response = await postMerge([]);
      } catch (error) {
        const conflicts = cannotLinkConflicts(error);
        if (!conflicts) throw error;
        // A person kept some of these records apart. Merging anyway is a new
        // decision of the person merging, recorded against each cannot-link.
        const override = await confirm({
          title: defineText(
            "A person marked {value0} of these pairs as different entities",
            { value0: conflicts.length },
          ),
          description: defineText(
            "{value0} Merging overrides these decisions and records you as the person who overrode them.",
            { value0: conflicts.map(describeCannotLink).join(" ") },
          ),
          confirmLabel: i18nT("Override and merge"),
          variant: "destructive",
        });
        if (!override) return;
        response = await postMerge(
          conflicts.map((conflict) => conflict.decision_id),
        );
      }
      toast.success(
        i18nT("{value0} duplicates merged", {
          value0: response.retired_entity_ids.length,
        }),
      );
      setOpen(false);
      setSelected([]);
      await onMerged(response.keeper_entity_id);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Merge failed"),
      );
    } finally {
      setMerging(false);
    }
  }

  return (
    <>
      <Button
        variant="outline"
        size="sm"
        disabled={!projectId || !currentEntityId}
        onClick={() => setOpen(true)}
      >
        <IconGitMerge className="size-4" aria-hidden="true" />
        {i18nRich("Merge duplicates")}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{i18nT("Merge duplicate entities")}</DialogTitle>
            <DialogDescription>
              {i18nT(
                "Select records for the same real-world entity, choose the survivor, and set its final name.",
              )}
            </DialogDescription>
          </DialogHeader>

          <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_15rem]">
            <div className="min-w-0 space-y-2">
              <div className="relative">
                <IconSearch
                  className="pointer-events-none absolute left-3 top-2.5 size-4 text-muted-foreground"
                  aria-hidden="true"
                />
                <Input
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  className="pl-9"
                  aria-label={i18nT("Search duplicate entities")}
                  autoFocus
                />
              </div>
              <div className="h-64 overflow-y-auto border border-border">
                {loading ? (
                  <div className="flex h-full items-center justify-center">
                    <IconLoader2
                      className="size-5 animate-spin"
                      aria-label={i18nT("Searching")}
                    />
                  </div>
                ) : results.length > 0 ? (
                  results.map((result) => {
                    const isSelected = selectedIds.has(result.id);
                    return (
                      <div
                        key={result.id}
                        className="flex w-full items-center gap-3 border-b border-border px-3 py-2 text-left last:border-b-0 hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <button
                          type="button"
                          className="flex min-w-0 flex-1 items-center gap-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                          aria-pressed={isSelected}
                          onClick={() => toggle(result)}
                        >
                          <span className="flex size-4 shrink-0 items-center justify-center border border-border">
                            {isSelected && <IconCheck className="size-3" />}
                          </span>
                          <EntityLabel entity={result} />
                        </button>
                        <Button
                          variant="ghost"
                          size="icon"
                          className="size-7 shrink-0"
                          aria-label={i18nT("Inspect {value0}", {
                            value0: result.canonical_name,
                          })}
                          onClick={() => setInspectedId(result.id)}
                        >
                          <IconInfoCircle className="size-4" />
                        </Button>
                      </div>
                    );
                  })
                ) : (
                  <p className="px-3 py-8 text-center text-sm text-muted-foreground">
                    {i18nRich("No matching {value0} entities.", {
                      value0: currentEntityType,
                    })}
                  </p>
                )}
              </div>
              <EntityContextPreview detail={detail} loading={detailLoading} />
            </div>

            <div className="min-w-0 space-y-2">
              <p className="text-xs font-medium text-muted-foreground">
                {i18nRich("Merge set · {value0}", { value0: mergeSet.length })}
              </p>
              <div className="max-h-40 overflow-y-auto border border-border">
                {mergeSet.map((entity) => (
                  <div
                    key={entity.id}
                    className="flex items-center gap-2 border-b border-border px-2 py-1.5 last:border-b-0"
                  >
                    <button
                      type="button"
                      className="size-4 shrink-0 rounded-full border border-border p-0.5"
                      aria-label={i18nT("Keep {value0}", {
                        value0: entity.canonical_name,
                      })}
                      aria-pressed={keeperId === entity.id}
                      onClick={() => chooseKeeper(entity)}
                    >
                      {keeperId === entity.id && (
                        <span className="block size-full rounded-full bg-foreground" />
                      )}
                    </button>
                    <EntityLabel entity={entity} compact />
                    {entity.id !== currentEntityId && (
                      <button
                        type="button"
                        className="ml-auto shrink-0 text-muted-foreground hover:text-foreground"
                        aria-label={i18nT("Remove {value0}", {
                          value0: entity.canonical_name,
                        })}
                        onClick={() => toggle(entity)}
                      >
                        <IconX className="size-3.5" />
                      </button>
                    )}
                  </div>
                ))}
              </div>
              <label className="block space-y-1 text-xs text-muted-foreground">
                {i18nRich("Final name")}
                <Input
                  value={canonicalName}
                  onChange={(event) => setCanonicalName(event.target.value)}
                  disabled={!keeper}
                  className="text-foreground"
                />
              </label>
            </div>
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>
              {i18nT("Cancel")}
            </Button>
            <Button
              disabled={selected.length === 0 || merging}
              onClick={() => void mergeSelected()}
            >
              {merging && <IconLoader2 className="size-4 animate-spin" />}{" "}
              {i18nT("Merge selected")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

function EntityLabel({
  entity,
  compact = false,
}: {
  entity: EntityOption;
  compact?: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <span className="min-w-0">
      <span className="block truncate text-sm font-medium">
        {entity.canonical_name}
      </span>
      <span className="block text-xs text-muted-foreground">
        {compact
          ? i18nT("{value0} mentions", { value0: entity.mention_count })
          : i18nT("{value0} · {value1} mentions", {
              value0: entity.entity_type,
              value1: entity.mention_count,
            })}
      </span>
    </span>
  );
}
