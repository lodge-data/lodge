/**
 * Transform editor — used both as the standalone /transforms/{id}
 * detail page (via TransformDetailPage) and inside the agent's
 * workspace pane (via TransformWorkspace).
 *
 * The two surfaces want the same editor + tabs + metadata sidebar
 * but disagree on chrome:
 * - Standalone page wants AssetInfoLayout's title bar + sidebar.
 * - Agent pane has its own header (provided by WorkspacePanel) and
 *   sizes the editor to fill whatever viewport the user gave the
 *   pane.
 *
 * The ``embedded`` prop controls layout: when true, render only
 * the inner editor and let the parent supply chrome + sizing.
 */

import { IconExternalLink } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { Disclosure } from "@/components/ui/disclosure";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { getTransformKindLogo } from "@/modules/workspace/runtimeLogos";
import { realtimeUiState, useBrowserOnline } from "@/modules/realtime/status";
import { useTheme } from "@/providers/ThemeProvider";
import { ErrorView, LoadingView } from "@/modules/asset-info/AssetInfoLayout";
import {
  checkpointRealtimeDocument,
  fetchTransform,
  fetchTransformInputIssues,
  runTransform,
  updateTransformSource,
  type RunTransformResult,
  type TransformInputIssue,
} from "./api";
import { useTransformRealtimeSource } from "./useTransformRealtimeSource";
import {
  RunErrorMessage,
  StatusMessage,
} from "./transformEditor/RunErrorMessage";
import { TransformEditorTabs } from "./transformEditor/TransformEditorTabs";
import { TransformEditorToolbar } from "./transformEditor/TransformEditorToolbar";
import {
  TabularOntologyMappingPanelBoundary,
  TransformApprovalPanelBoundary,
  TransformLineagePanelBoundary,
  TransformTestsPanelBoundary,
} from "./transformEditor/TransformLazyPanels";
import { TransformMetadataSidebar } from "./transformEditor/TransformMetadataSidebar";
import { TransformSourcePanel } from "./transformEditor/TransformSourcePanel";
import type {
  LoadState,
  PersistAction,
  TransformEditorProps,
  TransformEditorTab,
} from "./transformEditor/types";
import { isTransformSummary } from "./transformEditor/utils";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

export function TransformEditor({
  transformId,
  projectId,
  embedded = false,
}: TransformEditorProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { resolved: colorScheme } = useTheme();
  const [state, setState] = useState<LoadState>({ status: "loading" });
  const [activeTab, setActiveTab] = useState<TransformEditorTab>("editor");
  const [persisting, setPersisting] = useState<PersistAction | null>(null);
  const [running, setRunning] = useState(false);
  const [runResult, setRunResult] = useState<RunTransformResult | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [versionReloadKey, setVersionReloadKey] = useState(0);
  const [lineageReloadKey, setLineageReloadKey] = useState(0);
  const [inputIssues, setInputIssues] = useState<TransformInputIssue[]>([]);
  const mounted = useRef(true);
  const isOnline = useBrowserOnline();
  const entitlements = useProjectEntitlements(projectId);
  const canEdit = entitlements.has("transform.write");

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    if (!transformId) {
      setState({ status: "error", message: i18nT("Missing transform id") });
      return;
    }
    const controller = new AbortController();
    setState({ status: "loading" });
    setRunResult(null);
    setRunError(null);
    setInputIssues([]);
    fetchTransform(transformId, controller.signal)
      .then((transform) => {
        if (!controller.signal.aborted) {
          setState({ status: "ready", transform });
        }
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setState({
          status: "error",
          message:
            err instanceof Error
              ? err.message
              : defineText("Failed to load transform"),
        });
      });
    // Fetch input issues separately so a 4xx on the diagnostic
    // endpoint can't fail the editor load. Drift signals are
    // best-effort — render whatever the endpoint returned, fall
    // through silently on error.
    fetchTransformInputIssues(transformId, controller.signal)
      .then((issues) => {
        if (!controller.signal.aborted) setInputIssues(issues);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [i18nT, transformId]);

  const transform = state.status === "ready" ? state.transform : null;
  const realtime = useTransformRealtimeSource({
    transformId: transform ? transform.id : null,
    initialSource: transform?.source_code ?? "",
    readOnly: !canEdit,
  });
  const sourceChanged =
    transform !== null && realtime.source !== transform.source_code;

  const persistSource = useCallback(
    async (action: PersistAction) => {
      if (!transformId) throw new Error(defineSourceText("Missing transform id"));
      setPersisting(action);
      try {
        const saved = await updateTransformSource(
          transformId,
          realtime.sourceRef.current,
        );
        if (mounted.current) {
          setState({ status: "ready", transform: saved });
        }
        return saved;
      } finally {
        if (mounted.current) setPersisting(null);
      }
    },
    [realtime.sourceRef, transformId],
  );

  const saveSource = useCallback(async () => {
    try {
      const saved = await persistSource("save");
      toast.success(
        i18nT("Transform saved as v{value0}", { value0: saved.version }),
      );
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to save source"),
      );
    }
  }, [i18nT, persistSource]);

  const checkpointSource = useCallback(async () => {
    if (!realtime.collabDocumentId) {
      toast.error(i18nT("Realtime document is not ready yet"));
      return;
    }
    try {
      await persistSource("checkpoint");
      const version = await checkpointRealtimeDocument(
        realtime.collabDocumentId,
        "manual",
      );
      setVersionReloadKey((key) => key + 1);
      toast.success(
        i18nT("Checkpoint v{value0} captured", {
          value0: version.version_number,
        }),
      );
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to capture checkpoint"),
      );
    }
  }, [i18nT, persistSource, realtime.collabDocumentId]);

  const handleVersionRestored = useCallback(
    (restored: unknown) => {
      if (!isTransformSummary(restored)) return;
      setState({ status: "ready", transform: restored });
      realtime.resetSourceFromServer(restored.source_code);
      setRunResult(null);
      setRunError(null);
      toast.success(
        i18nT("Transform restored to v{value0}", { value0: restored.version }),
      );
    },
    [i18nT, realtime],
  );

  const runNow = useCallback(async () => {
    if (!transformId || !transform) return;
    setPersisting("run");
    setRunning(true);
    setRunResult(null);
    setRunError(null);
    try {
      if (realtime.sourceRef.current !== transform.source_code) {
        const saved = await updateTransformSource(
          transformId,
          realtime.sourceRef.current,
        );
        if (mounted.current) {
          setState({ status: "ready", transform: saved });
        }
      }
      const result = await runTransform(transformId);
      if (mounted.current) {
        setRunResult(result);
        setLineageReloadKey((key) => key + 1);
        toast.success(
          i18nT("Materialized {value0} rows", { value0: result.row_count }),
          {
            action: {
              label: i18nT("Open table"),
              onClick: () => {
                window.location.href = `/projects/${projectId}/tables/${result.output_datatable_id}`;
              },
            },
          },
        );
      }
    } catch (err) {
      if (mounted.current) {
        setRunError(err instanceof Error ? err.message : defineSourceText("Run failed"));
      }
    } finally {
      if (mounted.current) {
        setPersisting(null);
        setRunning(false);
      }
    }
  }, [transformId, transform, realtime.sourceRef, i18nT, projectId]);

  if (!projectId || !transformId) {
    return <ErrorView message={defineSourceText("Missing transform id")} />;
  }
  if (state.status === "loading") return <LoadingView />;
  if (state.status === "error")
    return <ErrorView message={i18nT(state.message)} />;

  const busy = persisting !== null || running;
  const editorReady = canEdit && realtime.synced && !busy;
  // Run executes server-side saved source — it does not require
  // the realtime session to be synced. Blocking on `editorReady`
  // here would prevent execution whenever the WebSocket is slow
  // or unavailable, even though the saved source is always valid.
  const canRun = canEdit && !busy && !state.transform.archived_at;
  const realtimeStatus = realtimeUiState({
    status: realtime.status,
    synced: realtime.synced,
    error: realtime.error,
    hasConnected: realtime.hasConnected,
    isOnline,
    saveStatus: sourceChanged ? "dirty" : "saved",
  });
  const outputDatatableId =
    runResult?.output_datatable_id ??
    (state.transform.output_asset_kind === "datatable"
      ? state.transform.output_asset_id
      : null);
  const outputDatatableName = runResult?.pg_table_name ?? "Output DataTable";

  // Page-level layout reserves 11rem for the AssetInfoLayout title +
  // breadcrumbs + sub-nav above. The embedded layout fills whatever
  // height the parent (agent workspace pane) gives it.
  const containerClass = embedded
    ? "flex h-full min-h-0 flex-col gap-4 p-4"
    : "flex h-[calc(100vh-11rem)] flex-col gap-4 md:min-h-[620px]";

  const TransformKindLogo = getTransformKindLogo(state.transform.kind);

  return (
    <div className={containerClass}>
      <TransformEditorTabs activeTab={activeTab} onChange={setActiveTab} />

      {activeTab === "tests" && (
        <TransformTestsPanelBoundary transformId={state.transform.id} />
      )}

      {activeTab === "versions" && (
        <TransformApprovalPanelBoundary
          transform={state.transform}
          versionReloadKey={versionReloadKey}
          onRestored={handleVersionRestored}
          onTransformUpdated={(updated) =>
            setState({ status: "ready", transform: updated })
          }
        />
      )}

      {activeTab === "lineage" && (
        <TransformLineagePanelBoundary
          projectId={projectId}
          transformId={state.transform.id}
          reloadKey={lineageReloadKey}
        />
      )}

      {activeTab === "editor" && (
        <>
          <TransformEditorToolbar
            realtimeStatus={realtimeStatus}
            TransformKindLogo={TransformKindLogo}
            transformKind={state.transform.kind}
            version={state.transform.version}
            sourceChanged={sourceChanged}
            archived={!!state.transform.archived_at}
            peers={realtime.peers}
            persisting={persisting}
            running={running}
            editorReady={editorReady}
            canRun={canRun}
            realtimeDocumentReady={!!realtime.collabDocumentId}
            canEdit={canEdit}
            onSaveSource={() => void saveSource()}
            onCheckpointSource={() => void checkpointSource()}
            onRun={() => void runNow()}
          />

          {realtime.error && (
            <StatusMessage tone="error" testId="transform-realtime-error">
              {realtime.error}
            </StatusMessage>
          )}
          {runResult && (
            <StatusMessage tone="success" testId="run-success">
              {i18nRich(
                "<tag1> Materialized {value0} rows into <tag0>{value1}</tag0> </tag1>",
                {
                  value0: runResult.row_count,
                  value1: runResult.pg_table_name,
                  tag0: (chunks) => <code>{chunks}</code>,
                  tag1: (chunks) => <span>{chunks}</span>,
                },
              )}
              <Link
                to={`/projects/${projectId}/tables/${runResult.output_datatable_id}`}
                className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-background px-2 py-0.5 text-xs font-medium text-emerald-700 underline-offset-2 hover:underline dark:text-emerald-200"
              >
                <IconExternalLink className="h-3 w-3" />
                {i18nT("Open materialized table")}
              </Link>
            </StatusMessage>
          )}
          {runError && <RunErrorMessage message={runError} />}
          <div
            // Embedded mode collapses to one column — the agent pane
            // is narrow and a 320px sidebar would push the editor too
            // tight. Standalone keeps the editor + sidebar split.
            className={
              embedded
                ? "grid min-h-0 flex-1 grid-cols-1 gap-4"
                : "grid min-h-0 flex-1 grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_320px]"
            }
          >
            <TransformSourcePanel
              transform={state.transform}
              source={realtime.source}
              editorReady={editorReady}
              colorScheme={colorScheme}
              peers={realtime.peers}
              setSource={realtime.setSource}
              publishCursor={realtime.publishCursor}
            />

            {!embedded && canEdit && (
              <TransformMetadataSidebar
                transform={state.transform}
                inputIssues={inputIssues}
                onTransformUpdated={(updated) => {
                  setState({ status: "ready", transform: updated });
                  setInputIssues([]);
                }}
                onRefreshInputIssues={(updatedTransformId) => {
                  void fetchTransformInputIssues(updatedTransformId)
                    .then(setInputIssues)
                    .catch(() => {});
                }}
              />
            )}
          </div>

          {outputDatatableId && (
            <Disclosure
              summary={defineSourceText("Tabular ontology mapping for {value0}", { value0: outputDatatableName })}
              mountOnOpen
              className="shrink-0"
            >
              <div className="max-h-[360px] overflow-auto">
                <TabularOntologyMappingPanelBoundary
                  projectId={projectId}
                  datatableId={outputDatatableId}
                  datatableName={outputDatatableName}
                />
              </div>
            </Disclosure>
          )}
        </>
      )}
    </div>
  );
}
