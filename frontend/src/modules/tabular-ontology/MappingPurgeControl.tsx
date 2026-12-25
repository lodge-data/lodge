import { useCallback, useEffect, useState } from "react";
import { IconAlertTriangle, IconLoader2, IconTrash } from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  defineSourceText,
  defineText,
  formatNumber,
  useI18n,
} from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { useConfirm } from "@/providers/ConfirmProvider";

import {
  cancelTabularMappingPurgeRun,
  createTabularMappingPurgeRun,
  getTabularMappingPurgeRun,
  getTabularOntologyMapping,
  isTabularRunActive,
  type TabularMappingPurgeScope,
  type TabularOntologyMapping,
  type TabularOntologyMappingPurgeRun,
} from "./api";

export function MappingPurgeLoader({
  mappingId,
  onChanged,
}: {
  mappingId: string;
  onChanged: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [mapping, setMapping] = useState<TabularOntologyMapping | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reportError = useCallback(
    (message: string) => toast.error(message),
    [],
  );

  useEffect(() => {
    let disposed = false;
    setMapping(null);
    setError(null);
    void getTabularOntologyMapping(mappingId)
      .then((value) => {
        if (!disposed) setMapping(value);
      })
      .catch((cause) => {
        if (!disposed) {
          setError(
            cause instanceof Error
              ? cause.message
              : defineSourceText("Failed to load mapping cleanup"),
          );
        }
      });
    return () => {
      disposed = true;
    };
  }, [mappingId]);

  if (error) return <p className="text-xs text-destructive">{error}</p>;
  if (!mapping) {
    return (
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
        {i18nT("Loading mapping cleanup...")}
      </p>
    );
  }
  if (mapping.status === "active") {
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT("Retire this mapping before purging its outputs.")}
      </p>
    );
  }
  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Cleanup is mapping-wide and includes outputs left by failed or cancelled attempts.",
        )}{" "}
        {i18nT(
          "Link cleanup removes only the links no other source supports and keeps every record.",
        )}
      </p>
      <MappingPurgeControl
        mapping={mapping}
        onReload={async () => {
          setMapping(await getTabularOntologyMapping(mappingId));
          onChanged();
        }}
        onError={reportError}
      />
    </div>
  );
}

export function MappingPurgeControl({
  mapping,
  onReload,
  onError,
}: {
  mapping: TabularOntologyMapping;
  onReload: () => Promise<void>;
  onError: (message: string) => void;
}) {
  const { locale, t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [run, setRun] = useState<TabularOntologyMappingPurgeRun | null>(
    mapping.latest_purge_run ?? null,
  );

  useEffect(() => {
    const initial = mapping.latest_purge_run;
    setRun(initial ?? null);
    if (!initial || !isTabularRunActive(initial.status)) return;
    let disposed = false;
    const resume = async () => {
      let current = initial;
      try {
        while (!disposed && isTabularRunActive(current.status)) {
          await new Promise((resolve) => setTimeout(resolve, 1000));
          if (disposed) return;
          current = await getTabularMappingPurgeRun(current.id);
          if (!disposed) setRun(current);
        }
      } catch (cause) {
        if (!disposed) {
          onError(
            cause instanceof Error
              ? cause.message
              : defineSourceText("Failed to refresh purge progress"),
          );
        }
      }
    };
    void resume();
    return () => {
      disposed = true;
    };
  }, [mapping.latest_purge_run, onError]);

  if (mapping.status === "active") return null;
  if (mapping.status === "purged") {
    return (
      <span className="text-xs text-muted-foreground">
        {i18nT("Outputs purged")}
      </span>
    );
  }

  const watch = async (initial: TabularOntologyMappingPurgeRun) => {
    let current = initial;
    setRun(current);
    while (isTabularRunActive(current.status)) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      current = await getTabularMappingPurgeRun(current.id);
      setRun(current);
    }
    if (current.status === "failed") {
      throw new Error(
        current.error || defineSourceText("Mapping purge failed"),
      );
    }
    return current;
  };

  const preview = async (scope: TabularMappingPurgeScope) => {
    try {
      await watch(
        await createTabularMappingPurgeRun(mapping.id, { dryRun: true, scope }),
      );
    } catch (cause) {
      onError(cause instanceof Error ? cause.message : "Purge preview failed");
    }
  };

  const confirmPurge = (reviewed: TabularOntologyMappingPurgeRun) =>
    reviewed.scope === "links"
      ? confirm({
          title: defineText('Remove links from "{value0}"?', {
            value0: mapping.name,
          }),
          description: i18nT(
            "{deleted, plural, one {# link that only this mapping supports will be deleted.} other {# links that only this mapping supports will be deleted.}} {kept, plural, one {# link that another source also supports stays and loses only this mapping as a source.} other {# links that another source also supports stay and lose only this mapping as a source.}} Records, their sources, resolution decisions and merge history do not change.",
            {
              deleted: reviewed.counts.relationships_deleted ?? 0,
              kept: reviewed.counts.relationships_kept ?? 0,
            },
          ),
          confirmLabel: i18nT("Remove links"),
          variant: "destructive",
          requireText: mapping.name,
        })
      : confirm({
          title: defineText('Purge outputs from "{value0}"?', {
            value0: mapping.name,
          }),
          description: i18nT(
            "{entities} entities will be archived and {relationships} relationships deleted. Objects supported by another mapping or document are preserved.",
            {
              entities: formatCount(reviewed.counts.entities_archived, locale),
              relationships: formatCount(
                reviewed.counts.relationships_deleted,
                locale,
              ),
            },
          ),
          confirmLabel: i18nT("Purge mapping outputs"),
          variant: "destructive",
          requireText: mapping.name,
        });

  const purge = async () => {
    if (!run || run.status !== "completed" || !run.dry_run) return;
    if (!(await confirmPurge(run))) return;
    try {
      const finished = await watch(
        await createTabularMappingPurgeRun(mapping.id, {
          dryRun: false,
          scope: run.scope,
          confirmMappingName: mapping.name,
          previewRunId: run.id,
        }),
      );
      if (finished.status === "completed") {
        toast.success(
          finished.scope === "links"
            ? i18nT(
                "{count, plural, one {Removed # link from {name}} other {Removed # links from {name}}}",
                {
                  count: finished.counts.relationships_deleted ?? 0,
                  name: mapping.name,
                },
              )
            : i18nT("Purged outputs from {value0}", { value0: mapping.name }),
        );
        await onReload();
      }
    } catch (cause) {
      onError(cause instanceof Error ? cause.message : "Mapping purge failed");
    }
  };

  const cancel = async () => {
    if (!run) return;
    try {
      setRun(await cancelTabularMappingPurgeRun(run.id));
    } catch (cause) {
      onError(
        cause instanceof Error ? cause.message : "Failed to cancel purge",
      );
    }
  };

  if (run && isTabularRunActive(run.status)) {
    const stalled = run.status === "stalled";
    return (
      <div
        className={cn(
          "flex items-center gap-1 text-xs",
          stalled
            ? "text-amber-700 dark:text-amber-500"
            : "text-muted-foreground",
        )}
      >
        {stalled ? (
          <IconAlertTriangle className="h-3.5 w-3.5" />
        ) : (
          <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
        )}
        <span>
          {stalled
            ? i18nT("Stalled at {value0}", { value0: purgeStage(run.stage) })
            : purgeStage(run.stage)}
        </span>
        <Button
          type="button"
          variant="ghost"
          size="xs"
          onClick={() => void cancel()}
          disabled={Boolean(run.cancel_requested_at)}
        >
          {i18nT("Cancel")}
        </Button>
      </div>
    );
  }
  if (run?.status === "completed" && run.dry_run) {
    const links = run.scope === "links";
    return (
      <div className="flex flex-wrap items-center gap-2 text-xs">
        {links
          ? i18nRich(
              "<tag0>{deleted, plural, one {# link to remove} other {# links to remove}} · {kept, plural, one {# shared link kept} other {# shared links kept}} · records unchanged</tag0>",
              {
                deleted: run.counts.relationships_deleted ?? 0,
                kept: run.counts.relationships_kept ?? 0,
                tag0: (chunks) => (
                  <span className="text-muted-foreground">{chunks}</span>
                ),
              },
            )
          : i18nRich(
              "<tag0>{value0} entities · {value1} relationships</tag0>",
              {
                value0: formatCount(run.counts.entities_archived, locale),
                value1: formatCount(run.counts.relationships_deleted, locale),
                tag0: (chunks) => (
                  <span className="text-muted-foreground">{chunks}</span>
                ),
              },
            )}
        <Button
          type="button"
          variant="destructive"
          size="xs"
          onClick={() => void purge()}
        >
          <IconTrash className="h-3.5 w-3.5" />
          {links ? i18nT("Remove links") : i18nT("Purge")}
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="xs"
          onClick={() => setRun(null)}
        >
          {i18nT("Back")}
        </Button>
      </div>
    );
  }
  const linksRemoved =
    run?.status === "completed" && !run.dry_run && run.scope === "links";
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      {linksRemoved ? (
        <span className="text-muted-foreground">
          {i18nT(
            "{count, plural, one {# link removed} other {# links removed}}",
            { count: run.counts.relationships_deleted ?? 0 },
          )}
        </span>
      ) : null}
      <Button
        type="button"
        variant="outline"
        size="xs"
        onClick={() => void preview("links")}
      >
        {i18nT("Preview link cleanup")}
      </Button>
      <Button
        type="button"
        variant="outline"
        size="xs"
        onClick={() => void preview("all")}
      >
        {i18nT("Preview purge")}
      </Button>
    </div>
  );
}

function purgeStage(stage: string): string {
  return stage.replaceAll("_", " ");
}

function formatCount(value: number | undefined, locale: string): string {
  return formatNumber(value ?? 0, locale);
}
