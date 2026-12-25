import { useEditorSession } from "@/hooks/useEditorSession";
import { useEffect, useMemo, useState } from "react";
import { IconBrain, IconPlus } from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { handoffWheelAtBoundary } from "@/lib/scrollChain";
import { cn } from "@/lib/utils";
import { useAuth } from "@/providers/AuthProvider";
import { MappingStatusBanner } from "./MappingStatusBanner";
import { pollRunUntilTerminal } from "./materializationProgress";
import { useTabularMappingContext } from "./useTabularMappingContext";
import { TabularOntologyMappingList } from "./TabularOntologyMappingList";
import { TabularOntologyMappingWalkthrough } from "./TabularOntologyMappingWalkthrough";
import {
  approveTabularOntologyProposal,
  cancelTabularMaterializationRun,
  createTabularOntologyMapping,
  createTabularOntologyProposal,
  materializeTabularOntologyMapping,
  type TabularOntologyMapping,
  type TabularOntologyProposal,
  type TabularOntologyRun,
} from "./api";
import {
  blankMappingDraft,
  draftFromMapping,
  draftFromProposal,
  mappingConfigFromDraft,
  validateMappingDraft,
  type TabularMappingDraft,
} from "./mappingDraft";
import { isOntologySourceColumn } from "./mappingColumns";
import { relationshipTargetCandidates } from "./mappingDraftRelationships";
import { useRelationshipTargetContext } from "./foreignRelationshipTargets";
import { formatNumber } from "@/lib/format";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface TabularOntologyMappingPanelProps {
  projectId: string;
  datatableId: string;
  datatableName: string;
  mappings?: TabularOntologyMapping[];
  onMappingActivated?: (
    mapping: TabularOntologyMapping,
  ) => void | Promise<void>;
  onMappingsReloaded?: (mappings: TabularOntologyMapping[]) => void;
  compact?: boolean;
  startNew?: boolean;
  className?: string;
}

export function TabularOntologyMappingPanel({
  projectId,
  datatableId,
  datatableName,
  mappings: controlledMappings,
  onMappingActivated,
  onMappingsReloaded,
  compact = false,
  startNew = false,
  className,
}: TabularOntologyMappingPanelProps) {
  const { t: i18nT } = useI18n();
  // Creating, editing, materializing, repairing and purging a mapping (and
  // reading its run history) are gated on tenant.ontology.manage, which the
  // tenant administrator holds. A project member reads mapping status only,
  // so the panel renders no control whose request would be refused.
  const canManageMappings = useAuth().user?.is_admin === true;
  const [draft, setDraft] = useState<TabularMappingDraft>(() =>
    blankMappingDraft(datatableName),
  );
  const [aiProposal, setAiProposal] = useState<TabularOntologyProposal | null>(
    null,
  );
  const [busy, setBusy] = useState<"ai" | "activate" | "materialize" | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);
  const [materializingId, setMaterializingId] = useState<string | null>(null);
  const [walkthroughOpen, setWalkthroughOpen] = useState(false);
  const [walkthroughStep, setWalkthroughStep] = useState(0);
  const [startedInitialWalkthrough, setStartedInitialWalkthrough] =
    useState(false);

  const {
    loadedMappings,
    projectMappings,
    selectedTable,
    loading,
    mappingStatusUnknown,
    mappingError,
    contextError,
    contextLoading,
    targetsLoading,
    reloadMappings,
    retryContext,
  } = useTabularMappingContext(
    projectId,
    datatableId,
    walkthroughOpen,
    onMappingsReloaded,
  );

  const mappings = useMemo(() => {
    if (controlledMappings === undefined) return loadedMappings;
    const byId = new Map(
      loadedMappings.map((mapping) => [mapping.id, mapping]),
    );
    for (const mapping of controlledMappings) byId.set(mapping.id, mapping);
    return [...byId.values()];
  }, [controlledMappings, loadedMappings]);
  const availableColumns = useMemo(
    () =>
      (selectedTable?.columns ?? [])
        .map((column) => column.name)
        .filter(
          (name): name is string =>
            typeof name === "string" && isOntologySourceColumn(name),
        ),
    [selectedTable],
  );

  useEffect(() => {
    if (
      !startNew ||
      !canManageMappings ||
      startedInitialWalkthrough ||
      selectedTable === null ||
      loading ||
      mappingError ||
      mappingStatusUnknown ||
      mappings.some((mapping) => mapping.status === "active")
    )
      return;
    setStartedInitialWalkthrough(true);
    setAiProposal(null);
    setError(null);
    setDraft(blankMappingDraft(datatableName));
    setWalkthroughStep(0);
    setWalkthroughOpen(true);
  }, [
    datatableName,
    selectedTable,
    startNew,
    startedInitialWalkthrough,
    loading,
    mappingError,
    mappingStatusUnknown,
    mappings,
    canManageMappings,
  ]);

  useEditorSession(true, JSON.stringify([projectId, datatableId]), () => {
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      setDraft(blankMappingDraft(datatableName));
      setAiProposal(null);
      setError(null);
      setWalkthroughOpen(false);
      setWalkthroughStep(0);
      setStartedInitialWalkthrough(false);
    });
    return () => {
      cancelled = true;
    };
  });

  const activeMappingCount = mappings.filter(
    (mapping) => mapping.status === "active",
  ).length;
  const relationshipTargets = useRelationshipTargetContext(
    projectId,
    walkthroughOpen,
  );
  const candidateTargetMappings = useMemo(
    () =>
      relationshipTargetCandidates(projectMappings, {
        datatableId,
        draftEntityType: draft.entity_type,
      }),
    [datatableId, draft.entity_type, projectMappings],
  );
  const draftErrors = useMemo(
    () => validateMappingDraft(draft, availableColumns),
    [availableColumns, draft],
  );
  const aiWarnings = aiProposal?.warnings ?? [];

  const fillWithAI = async () => {
    setBusy("ai");
    setError(null);
    try {
      const result = await createTabularOntologyProposal(
        projectId,
        datatableId,
        {
          refreshProfile: true,
          useLLM: true,
          requireLLM: true,
        },
      );
      if (result.proposal?.proposed_by !== "llm") {
        throw new Error(
          defineSourceText("AI did not return a usable mapping."),
        );
      }
      setAiProposal(result);
      setDraft(draftFromProposal(result, datatableName));
      toast.success(i18nT("AI filled the mapping draft"));
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("AI mapping generation failed"),
      );
    } finally {
      setBusy(null);
    }
  };

  const activate = async () => {
    if (draftErrors.length > 0) {
      setError(draftErrors[0]);
      return;
    }
    setBusy("activate");
    setError(null);
    try {
      const mappingConfig = mappingConfigFromDraft(draft);
      const mapping = aiProposal
        ? await approveTabularOntologyProposal(aiProposal.id, mappingConfig)
        : await createTabularOntologyMapping(
            projectId,
            datatableId,
            mappingConfig,
          );
      toast.success(
        i18nT("Activated ontology mapping for {value0}", {
          value0: datatableName,
        }),
      );
      setAiProposal(null);
      setDraft(draftFromMapping(mapping, datatableName));
      setWalkthroughOpen(false);
      if (controlledMappings === undefined) {
        await reloadMappings();
      }
      await onMappingActivated?.(mapping);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to activate mapping"),
      );
    } finally {
      setBusy(null);
    }
  };

  const [activeRun, setActiveRun] = useState<TabularOntologyRun | null>(null);

  const materialize = async (mapping: TabularOntologyMapping) => {
    setBusy("materialize");
    setMaterializingId(mapping.id);
    setError(null);
    try {
      // The POST now QUEUES the run and returns immediately, so the
      // response carries no counts yet -- reporting them here would claim
      // "Materialized 0 entities" before the worker has read a row. Poll
      // the run until it reaches a terminal status and report the truth.
      const queued = await materializeTabularOntologyMapping(mapping.id);
      setActiveRun(queued);
      const finished = await pollRunUntilTerminal(queued.id, setActiveRun);
      if (finished.status === "failed") {
        setError(finished.error || defineSourceText("Materialization failed"));
      } else if (finished.status === "cancelled") {
        setError(defineSourceText("Materialization cancelled"));
      } else if (finished.property_index?.status === "failed") {
        setError(
          finished.property_index.error ||
            defineSourceText(
              "Materialization succeeded, but property indexing failed",
            ),
        );
      } else if (finished.property_index?.status === "cancelled") {
        setError(defineSourceText("Property indexing cancelled"));
      } else if (finished.status === "completed_with_errors") {
        toast.warning(
          i18nT(
            "Materialized {entities} entities from {table}; {failedRows} rows skipped",
            {
              entities: finished.entity_count,
              table: datatableName,
              failedRows: finished.failed_row_count,
            },
          ),
        );
      } else if (finished.status === "completed") {
        toast.success(
          i18nT("Materialized {value0} entities from {value1}", {
            value0: formatNumber(finished.entity_count),
            value1: datatableName,
          }),
        );
      } else {
        throw new Error(
          defineSourceText("Materialization ended with an unknown status"),
        );
      }
      await reloadMappings();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to materialize mapping"),
      );
    } finally {
      setBusy(null);
      setMaterializingId(null);
    }
  };

  const cancelMaterialization = async () => {
    if (!activeRun || activeRun.cancel_requested_at) return;
    try {
      const updated = await cancelTabularMaterializationRun(activeRun.id);
      setActiveRun(updated);
      toast.success(
        updated.status === "cancelled"
          ? i18nT("Materialization cancelled")
          : i18nT("Cancellation requested"),
      );
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to cancel materialization"),
      );
    }
  };

  return (
    <>
      <section
        className={cn(
          "rounded-md border border-border bg-background p-3",
          compact ? "space-y-3" : "space-y-4",
          !compact && "max-h-[32rem] overflow-auto",
          className,
        )}
        data-testid="tabular-ontology-mapping-panel"
        onWheel={handoffWheelAtBoundary}
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2 text-sm font-medium">
              <IconBrain className="h-4 w-4 text-muted-foreground" />
              {i18nT("Tabular ontology mapping")}
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              {i18nT(
                "Configure how rows in this DataTable become ontology entities. Manual editing is the source of truth; AI can fill the draft when an agent model is configured.",
              )}
            </p>
          </div>
          {!mappingStatusUnknown && canManageMappings && (
            <Button
              type="button"
              size="sm"
              onClick={() => {
                setAiProposal(null);
                setError(null);
                setDraft(blankMappingDraft(datatableName));
                setWalkthroughStep(0);
                setWalkthroughOpen(true);
              }}
              disabled={busy !== null || loading || selectedTable === null}
            >
              <IconPlus className="h-4 w-4" />
              {i18nT("New mapping")}
            </Button>
          )}
        </div>

        <MappingStatusBanner
          mappingStatusUnknown={mappingStatusUnknown}
          activeMappingCount={activeMappingCount}
          loading={loading}
          error={mappingError}
          onRetry={() => void reloadMappings()}
        />

        {contextLoading && (
          <p className="text-xs text-muted-foreground">
            {i18nT("Loading table columns…")}
          </p>
        )}
        {contextError && (
          <div role="alert" className="text-xs text-destructive">
            {contextError}
            <Button variant="ghost" size="xs" onClick={retryContext}>
              {i18nT("Retry")}
            </Button>
          </div>
        )}

        {!mappingStatusUnknown && (
          <TabularOntologyMappingList
            mappings={mappings}
            projectId={projectId}
            activeRun={activeRun}
            busy={busy !== null}
            editingDisabled={selectedTable === null}
            materializingId={materializingId}
            canManage={canManageMappings}
            onEdit={(mapping) => {
              setAiProposal(null);
              setDraft(draftFromMapping(mapping, datatableName));
              setWalkthroughStep(0);
              setWalkthroughOpen(true);
            }}
            onMaterialize={(mapping) => void materialize(mapping)}
            onCancelMaterialization={() => void cancelMaterialization()}
            onReload={reloadMappings}
            onError={setError}
          />
        )}

        {error && (
          <div
            className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive"
            role="alert"
          >
            {error}
          </div>
        )}
      </section>
      <TabularOntologyMappingWalkthrough
        open={walkthroughOpen}
        step={walkthroughStep}
        tableId={datatableId}
        datatableName={datatableName}
        draft={draft}
        availableColumns={availableColumns}
        candidateTargetMappings={candidateTargetMappings}
        relationshipTargets={relationshipTargets}
        aiProposal={aiProposal}
        aiWarnings={aiWarnings}
        canActivate={
          draftErrors.length === 0 &&
          !targetsLoading &&
          !contextError &&
          selectedTable !== null
        }
        busy={busy}
        error={
          error ??
          contextError ??
          (targetsLoading ? i18nT("Loading relationship targets…") : null) ??
          (walkthroughStep === 5 && draftErrors.length > 0
            ? draftErrors[0]
            : null)
        }
        onOpenChange={setWalkthroughOpen}
        onStepChange={setWalkthroughStep}
        onDraftChange={(next) => {
          setDraft(next);
          setError(null);
        }}
        onFillWithAI={() => void fillWithAI()}
        onActivate={() => void activate()}
      />
    </>
  );
}
