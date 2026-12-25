import { useCallback, useEffect, useMemo, useState } from "react";
import { useSurfaceActive } from "@/components/ui/surface-activity";
import { useLatest } from "@/hooks/useLatest";
import { useLocation } from "react-router-dom";
import type { MutableRefObject } from "react";
import { IconLoader2, IconRefresh } from "@tabler/icons-react";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { ApprovalsToolbarButton } from "@/modules/approvals/ApprovalsToolbarButton";
import { usePendingApprovalCount } from "@/modules/approvals/usePendingApprovalCount";
import {
  fetchCurationCounts,
  fetchOntologyLiveStatus,
  fetchValidationReport,
  isExtractionBatchLive,
  isStudioSection,
  modeForSection,
  MODE_SECTIONS,
  type CurationCounts,
  type OntologyLiveStatus,
  type OntologyValidationReport,
  type StudioMode,
  type StudioNavigatePayload,
  type StudioSection,
} from "@/modules/ontology-studio/api";
import { ActionsSection } from "@/modules/ontology-studio/ActionsSection";
import { CurationSection } from "@/modules/ontology-studio/CurationSection";
import { ResolutionSection } from "@/modules/ontology-studio/ResolutionSection";
import { ExploreSection } from "@/modules/ontology-studio/ExploreSection";
import { AutomationsSection } from "@/modules/ontology-studio/AutomationsSection";
import { LibrarySection } from "@/modules/ontology-studio/LibrarySection";
import { OverviewSection } from "@/modules/ontology-studio/OverviewSection";
import { ExtractionSection } from "@/modules/ontology-studio/ExtractionSection";
import { SchemaSection } from "@/modules/ontology-studio/SchemaSection";
import { ValidationSection } from "@/modules/ontology-studio/ValidationSection";
import type { WorkspaceCommandHandler } from "../workspaceCommandTypes";
import { defineText, defineSourceText, useI18n } from "@/lib/i18n";
import {
  useProjectActiveWork,
  type ActiveWorkEntry,
} from "@/hooks/useProjectActiveWork";
import { OntologyStudioNav } from "@/modules/ontology-studio/OntologyStudioNav";
import { useOntologyStudioWorkspace } from "@/modules/ontology-studio/useOntologyStudioWorkspace";
import { apiContextScope } from "@/api/readScope";
import { StudioContentSkeleton } from "@/modules/ontology-studio/OntologyStudioLoadingSkeleton";
import { initialOntologyStudioDeepLink } from "./ontologyStudioDeepLink";

// Poll cadence for the header pills. The Runs section runs its own faster
// console poll; the shell only keeps the identity chrome truthful.
const STATUS_POLL_MS = 15_000;

interface OntologyStudioWorkspaceProps {
  initialData?: Record<string, unknown> | null;
  commandRef?: MutableRefObject<WorkspaceCommandHandler | null>;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  refreshRef?: MutableRefObject<(() => void) | null>;
  pushSnapshot?: (data: Record<string, unknown>) => void;
  conversationId?: string | null;
  activeWork?: ActiveWorkEntry[] | null;
}

function workspaceIdFrom(data?: Record<string, unknown> | null): string | null {
  const id = data?.workspace_id ?? data?.workspaceId;
  return typeof id === "string" && id.length > 0 ? id : null;
}

export function OntologyStudioWorkspace(props: OntologyStudioWorkspaceProps) {
  return (
    <ScopedOntologyStudioWorkspace
      key={`${apiContextScope()}:${workspaceIdFrom(props.initialData)}`}
      {...props}
    />
  );
}

function ScopedOntologyStudioWorkspace({
  initialData,
  commandRef,
  contextRef,
  refreshRef,
  pushSnapshot,
  activeWork,
}: OntologyStudioWorkspaceProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const workspaceId = workspaceIdFrom(initialData);
  const { workspace, loading, error, load } = useOntologyStudioWorkspace(
    workspaceId,
    pushSnapshot,
  );
  const [deepLink] = useState(() =>
    initialOntologyStudioDeepLink(window.location, workspaceId),
  );
  const [section, setSection] = useState<StudioSection>(deepLink.section);
  const [navigatePayload, setNavigatePayload] =
    useState<StudioNavigatePayload | null>(deepLink.payload);
  const location = useLocation();
  const activeRef = useLatest(useSurfaceActive());
  useEffect(() => {
    if (
      !activeRef.current ||
      !workspaceId ||
      new URLSearchParams(location.search).get("map_workspace_id") !==
        workspaceId
    )
      return;
    const target = initialOntologyStudioDeepLink(location, workspaceId);
    setSection(target.section);
    setNavigatePayload(target.payload);
  }, [activeRef, location, workspaceId]);
  const [refreshToken, setRefreshToken] = useState(0);
  const [status, setStatus] = useState<OntologyLiveStatus | null>(null);
  const [validation, setValidation] = useState<OntologyValidationReport | null>(
    null,
  );
  const [curationCounts, setCurationCounts] = useState<CurationCounts | null>(
    null,
  );
  const projectId = workspace?.project_id ?? null;
  // Conversation tabs supply their existing feed; standalone Studio polls it.
  const standaloneActiveWork = useProjectActiveWork(
    activeWork === undefined ? projectId : null,
  );
  const studioActiveWork =
    activeWork === undefined ? standaloneActiveWork : activeWork;

  // Header pills: live extraction state + validation soundness + curation
  // backlog. Best-effort chrome; failures leave the pill blank rather than
  // duplicating the error surfaces the owning sections already provide.
  useEffect(() => {
    if (!projectId || !workspaceId) return;
    const controller = new AbortController();
    let cancelled = false;
    const tick = async () => {
      try {
        // includeFunnel keeps the Overview section's pipeline card fed, since
        // it now reads status from this shared poll instead of its own fetch.
        const next = await fetchOntologyLiveStatus(projectId, {
          includeFunnel: true,
          signal: controller.signal,
        });
        if (!cancelled) setStatus(next);
      } catch {
        /* pill stays as-is */
      }
    };
    const refreshBadges = async () => {
      const [reportRes, countsRes] = await Promise.allSettled([
        fetchValidationReport(workspaceId, controller.signal),
        fetchCurationCounts(projectId, controller.signal),
      ]);
      if (cancelled) return;
      // Best-effort chrome: a failed leg leaves its pill/badge as-is.
      if (reportRes.status === "fulfilled") setValidation(reportRes.value);
      if (countsRes.status === "fulfilled") setCurationCounts(countsRes.value);
    };
    void tick();
    void refreshBadges();
    const interval = window.setInterval(() => void tick(), STATUS_POLL_MS);
    return () => {
      cancelled = true;
      controller.abort();
      window.clearInterval(interval);
    };
  }, [projectId, workspaceId, refreshToken]);

  const requestRefresh = useCallback(() => {
    setRefreshToken((token) => token + 1);
  }, []);

  const navigate = useCallback(
    (next: StudioSection, payload?: StudioNavigatePayload) => {
      setSection(next);
      setNavigatePayload(payload ?? null);
    },
    [],
  );

  // Derived, never stored: a deep link straight into a build section has to
  // arrive with Build chrome, and a second piece of state would be one more
  // thing that can disagree with the section actually rendered.
  const mode = modeForSection(section);

  // Switching mode lands on that mode's first section unless the reader is
  // already inside it.
  const setMode = useCallback(
    (next: StudioMode) => {
      if (modeForSection(section) === next) return;
      navigate(
        MODE_SECTIONS[next][0],
        next === "explore" ? { tab: "records" } : undefined,
      );
    },
    [navigate, section],
  );

  // The count an operator is answerable for. Carried on the Operate tab so
  // work waiting on a human stays visible from Build without opening anything.
  const pendingApprovalCount = usePendingApprovalCount(projectId ?? undefined);

  useEffect(() => {
    if (!contextRef) return;
    contextRef.current = () => ({
      workspace_type: "ontology",
      workspace_kind: "ontology",
      workspace_id: workspaceId,
      active_section: section,
      active_mode: mode,
      selected_object: navigatePayload?.entityType ?? null,
      selected_action: navigatePayload?.actionType ?? null,
      pending_approvals: pendingApprovalCount,
      validation_ok: validation?.ok ?? null,
      validation_errors: validation?.counts?.errors ?? null,
    });
    return () => {
      if (contextRef.current) contextRef.current = null;
    };
  }, [
    contextRef,
    mode,
    navigatePayload,
    pendingApprovalCount,
    section,
    validation,
    workspaceId,
  ]);

  useEffect(() => {
    if (!refreshRef) return;
    refreshRef.current = () => {
      void load();
      requestRefresh();
    };
    return () => {
      if (refreshRef.current) refreshRef.current = null;
    };
  }, [load, refreshRef, requestRefresh]);

  useEffect(() => {
    if (!commandRef) return;
    commandRef.current = async (command) => {
      const action = String(command.action ?? "");
      if (action === "reload" || command.reload === true) {
        await load();
        requestRefresh();
        return { ok: true, message: i18nT("Data Map reloaded") };
      }
      // Commands the retired Operations workspace answered. They keep working
      // verbatim so a saved agent plan written against that workspace does not
      // start failing on a surface that still exists under a different name.
      if (action === "select_object" && typeof command.object === "string") {
        navigate("schema", {
          tab: "entity-types",
          entityType: command.object,
        });
        return {
          ok: true,
          message: defineText("Opened {value0}", { value0: command.object }),
        };
      }
      if (action === "select_action" && typeof command.operation === "string") {
        navigate("actions", { actionType: command.operation });
        return {
          ok: true,
          message: defineText("Opened {value0}", { value0: command.operation }),
        };
      }
      if (action === "select_world" && typeof command.world === "string") {
        navigate("schema", { tab: "entity-types", entityType: command.world });
        return {
          ok: true,
          message: defineText("Opened {value0}", { value0: command.world }),
        };
      }
      if (action === "open_section") {
        const requestedTarget = command.section;
        const target =
          requestedTarget === "setup"
            ? "extraction"
            : requestedTarget === "rules"
              ? "automations"
              : requestedTarget === "map"
                ? typeof command.action_type === "string"
                  ? "actions"
                  : "schema"
                : requestedTarget;
        if (!isStudioSection(target)) {
          return {
            ok: false,
            message: defineText("Unknown studio section: {value0}", {
              value0: String(target),
            }),
          };
        }
        navigate(target, {
          tab:
            requestedTarget === "setup"
              ? "sources"
              : requestedTarget === "map" && target === "schema"
                ? "entity-types"
                : typeof command.tab === "string"
                  ? command.tab
                  : undefined,
          entityType:
            typeof command.entity_type === "string"
              ? command.entity_type
              : undefined,
        });
        return {
          ok: true,
          message: defineText("Opened {value0}", { value0: target }),
        };
      }
      return {
        ok: false,
        message: defineText("Unsupported Ontology command: {value0}", {
          value0: action,
        }),
      };
    };
    return () => {
      if (commandRef.current) commandRef.current = null;
    };
  }, [commandRef, i18nT, load, navigate, requestRefresh]);

  const batch = status?.batch ?? null;
  const batchLive = batch ? isExtractionBatchLive(batch.status) : false;
  const validationErrors = validation?.counts?.errors ?? 0;

  const sectionBody = useMemo(() => {
    if (!projectId || !workspaceId) return null;
    const props = {
      projectId,
      workspaceId,
      refreshToken,
      requestRefresh,
      navigatePayload,
      onNavigate: navigate,
      shared: { status, validation, curationCounts },
      onCurationCounts: setCurationCounts,
    };
    switch (section) {
      case "overview":
        return <OverviewSection {...props} />;
      case "runtime":
        return <ExploreSection {...props} />;
      case "actions":
        return <ActionsSection {...props} />;
      case "automations":
        return <AutomationsSection {...props} />;
      case "schema":
        return <SchemaSection {...props} />;
      case "validation":
        return <ValidationSection {...props} />;
      case "extraction":
        return <ExtractionSection {...props} />;
      case "curation":
        return <CurationSection {...props} />;
      case "resolution":
        return <ResolutionSection {...props} />;
      case "library":
        return <LibrarySection {...props} />;
    }
  }, [
    curationCounts,
    navigate,
    navigatePayload,
    projectId,
    refreshToken,
    requestRefresh,
    section,
    status,
    validation,
    workspaceId,
  ]);

  if (!workspaceId) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {i18nT("Open the Data Map to organize your data here.")}
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-background text-foreground">
      {error ? (
        <div className="m-3 rounded border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </div>
      ) : null}

      <OntologyStudioNav
        actions={
          <>
            <ApprovalsToolbarButton
              projectId={projectId ?? undefined}
              count={pendingApprovalCount}
            />
            {batch ? (
              <button
                type="button"
                onClick={() => navigate("extraction")}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs ${
                  batchLive
                    ? "border-blue-500/40 bg-blue-500/10 text-blue-600 dark:text-blue-400"
                    : "border-border bg-muted text-muted-foreground"
                }`}
              >
                {batchLive ? (
                  <IconLoader2 className="h-3 w-3 animate-spin" />
                ) : null}{" "}
                {i18nRich("Pulling from files: {value0}", {
                  value0: batch.status,
                })}
              </button>
            ) : null}
            {validation ? (
              <button
                type="button"
                onClick={() => navigate("validation")}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs ${
                  validation.ok
                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                    : "border-red-500/40 bg-red-500/10 text-red-600 dark:text-red-400"
                }`}
              >
                {validation.ok
                  ? i18nT("No problems")
                  : i18nT(
                      "{count, plural, one {# problem} other {# problems}}",
                      { count: validationErrors },
                    )}
              </button>
            ) : null}
            <CompactIconButton
              label={defineSourceText("Refresh Data Map")}
              onClick={() => {
                void load();
                requestRefresh();
              }}
              disabled={loading}
            >
              {loading ? (
                <IconLoader2 className="h-4 w-4 animate-spin" />
              ) : (
                <IconRefresh className="h-4 w-4" />
              )}
            </CompactIconButton>
          </>
        }
        mode={mode}
        section={section}
        workspaceId={workspaceId}
        activeWork={studioActiveWork ?? []}
        pendingApprovalCount={pendingApprovalCount}
        curationCounts={curationCounts}
        validationErrors={validationErrors}
        onMode={setMode}
        onNavigate={(target) =>
          navigate(
            target,
            target === "runtime" ? { tab: "records" } : undefined,
          )
        }
      >
        <main
          data-testid="ontology-studio-root"
          className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden"
        >
          {sectionBody ??
            (!error && (
              <StudioContentSkeleton
                section={section}
                operations={
                  section === "runtime" && navigatePayload?.tab !== "records"
                }
              />
            ))}
        </main>
      </OntologyStudioNav>
    </div>
  );
}
