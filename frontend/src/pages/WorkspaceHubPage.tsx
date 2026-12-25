import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import {
  Navigate,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { getWorkspaceOpenPath } from "@/hooks/workspaceRegistry";
import { openWorkspaceInNewChat } from "@/modules/publishing/api";
import { AssetInfoCommonSections } from "@/modules/asset-info/AssetInfoCommonSections";
import { AssetInfoTabs } from "@/modules/asset-info/AssetInfoTabs";
import {
  AssetInfoLayout,
  AssetInfoSectionSkeleton,
  AssetInfoToolSkeleton,
  ErrorView,
  LoadingView,
  PropertiesCard,
} from "@/modules/asset-info/AssetInfoLayout";
import type { AssetKind } from "@/modules/workspace/api";
import {
  fetchWorkspaceMeta,
  type HubKind,
  listLinkedConversations,
  listWorkspaceSnapshots,
  type WorkspaceMeta,
  type WorkspaceSnapshot,
} from "@/modules/workspace-hub/api";
import { useOptionalConversations } from "@/providers/ConversationsProvider";
import type { ConversationSummary } from "@/providers/ConversationsProvider";
import { ActiveBranchesPill } from "@/modules/branches/ActiveBranchesPill";
import { ONTOLOGY_COLLAB_KINDS } from "@/modules/branches/branchCollabSummary";
import { defineSourceText, useI18n } from "@/lib/i18n";

const LazyDocumentWorkspacePreview = lazy(() =>
  import("@/modules/document-workspaces/DocumentWorkspacePreview").then(
    (module) => ({ default: module.DocumentWorkspacePreview }),
  ),
);
const LazyWorkflowAutomationInfoPanel = lazy(() =>
  import("@/modules/research-agent/workspaces/WorkflowAutomationInfoPanel").then(
    (module) => ({ default: module.WorkflowAutomationInfoPanel }),
  ),
);
const LazyWorkspaceHubActions = lazy(() =>
  import("./WorkspaceHubActions").then((module) => ({
    default: module.WorkspaceHubActions,
  })),
);
const LazyWorkspaceHubConversations = lazy(() =>
  import("./WorkspaceHubHistory").then((module) => ({
    default: module.WorkspaceHubConversations,
  })),
);
const LazyWorkspaceHubSnapshotHistory = lazy(() =>
  import("./WorkspaceHubHistory").then((module) => ({
    default: module.WorkspaceHubSnapshotHistory,
  })),
);

/** Bridge between ``HubKind`` (hub-page param) and ``AssetKind``
 *  (backend enum mirrored in citation/lineage APIs and used by
 *  ``AssetInfoLayout``'s colored-dot label).
 *
 *  Note: ``ASSET_KIND_META[k].chatKind`` is the inverse mapping
 *  (AssetKind → HubKind). Keep this map in sync if you add a HubKind. */
const HUB_KIND_TO_ASSET_KIND: Record<HubKind, AssetKind> = {
  network: "network_workspace",
  document_workspace: "document_workspace",
  transform: "transform",
  spreadsheet: "spreadsheet_workspace",
  publication: "published_dataset",
  workflow_automation: "workflow_automation",
  ontology: "ontology_studio",
  app: "app_workspace",
  video: "video_workspace",
};

interface WorkspaceHubPageProps {
  kind: HubKind;
}

export function WorkspaceHubPage({ kind }: WorkspaceHubPageProps) {
  const { t: i18nT } = useI18n();
  const { projectId: routeProjectId, workspaceId } = useParams<{
    projectId: string;
    workspaceId: string;
  }>();
  const navigate = useNavigate();
  const conversationsContext = useOptionalConversations();

  const [meta, setMeta] = useState<WorkspaceMeta | null>(null);
  const [snapshots, setSnapshots] = useState<WorkspaceSnapshot[] | null>(null);
  const [convs, setConvs] = useState<ConversationSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [opening, setOpening] = useState(false);

  // Meta is the only hard requirement and gates the profile shell.
  // History panes hydrate after the shell commits so they do not
  // compete with the first useful paint.
  //
  // No AbortSignal: ``apiFetch`` coalesces in-flight GET requests
  // across React StrictMode's mount → cleanup → re-mount cycle, so
  // a shared signal from the first mount aborts the second mount's
  // already-coalesced promise. An earlier coalescing bug hit the
  // workspace gallery the same way; same fix — gate state writes on a
  // ``cancelled`` boolean instead.
  useEffect(() => {
    if (!workspaceId) return;
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (cancelled) return;
      setMeta(null);
      setSnapshots(null);
      setConvs(null);
      setError(null);
    });
    fetchWorkspaceMeta(kind, workspaceId)
      .then((m) => {
        if (!cancelled) setMeta(m);
      })
      .catch((err) => {
        if (cancelled) return;
        if (err?.name === "AbortError") return;
        setError(err?.message ?? defineSourceText("Failed to load workspace"));
      });
    return () => {
      cancelled = true;
    };
  }, [kind, workspaceId]);

  useEffect(() => {
    if (!workspaceId || !meta?.id) return;
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (!cancelled) setSnapshots(null);
    });
    listWorkspaceSnapshots(kind, workspaceId)
      .then((s) => {
        if (!cancelled) setSnapshots(s);
      })
      .catch(() => {
        if (!cancelled) setSnapshots([]);
      });
    return () => {
      cancelled = true;
    };
  }, [kind, meta?.id, workspaceId]);

  // Conversations need the project_id. If it isn't on the meta yet,
  // wait — fetchWorkspaceMeta returns it.
  useEffect(() => {
    if (!workspaceId || !meta?.project_id) return;
    let cancelled = false;
    listLinkedConversations(meta.project_id, workspaceId)
      .then((c) => {
        if (!cancelled) setConvs(c);
      })
      .catch(() => {
        if (!cancelled) setConvs([]);
      });
    return () => {
      cancelled = true;
    };
  }, [meta?.project_id, workspaceId]);

  const handleNewChat = useCallback(async () => {
    if (!workspaceId || !meta) return;
    setOpening(true);
    try {
      const conv = await openWorkspaceInNewChat(kind, workspaceId);
      await conversationsContext?.refresh();
      const params = new URLSearchParams({
        conversation: conv.id,
        workspace_kind: kind,
        workspace_id: workspaceId,
      });
      navigate(`/projects/${conv.project_id}/research?${params.toString()}`);
    } catch (err) {
      void import("@/lib/toastAsync").then(({ showErrorToast }) =>
        showErrorToast(err instanceof Error ? err.message : "Failed to open"),
      );
      setOpening(false);
    }
  }, [conversationsContext, kind, meta, navigate, workspaceId]);

  const projectId = meta?.project_id ?? routeProjectId ?? undefined;
  const openHref = projectId && workspaceId ? getWorkspaceOpenPath(kind, projectId, workspaceId) : null;
  const assetKind = HUB_KIND_TO_ASSET_KIND[kind];

  if (!workspaceId) {
    return (
      <ErrorView message={defineSourceText("No workspace id in the URL.")} />
    );
  }
  if (error) return <ErrorView message={error} />;
  if (!meta) {
    return (
      <LoadingView
        label={defineSourceText("Loading workspace profile")}
        sections={[
          { titleWidth: "w-24", rows: 4, variant: "facts" },
          { titleWidth: "w-32", rows: 4 },
          {
            className: "xl:col-span-2",
            titleWidth: "w-36",
            rows: 5,
            variant: "preview",
          },
          {
            className: "xl:col-span-2",
            titleWidth: "w-32",
            rows: 4,
            variant: "timeline",
          },
        ]}
      />
    );
  }

  const actions = (
    <div className="flex items-center gap-2">
      <ActiveBranchesPill
        resourceKind={kind === "ontology" ? undefined : assetKind}
        resourceId={kind === "ontology" ? undefined : workspaceId}
        resourceKinds={kind === "ontology" ? ONTOLOGY_COLLAB_KINDS : undefined}
      />
      <LazyWorkspaceHubActions
        kind={kind}
        assetKind={assetKind}
        workspaceId={workspaceId}
        workspaceName={meta.name}
        projectId={projectId}
        openHref={openHref}
        onRenamed={(name) => {
          setMeta((current) =>
            current
              ? { ...current, name, updated_at: new Date().toISOString() }
              : current,
          );
        }}
      />
    </div>
  );

  return (
    <AssetInfoLayout
      kind={assetKind}
      projectId={projectId}
      title={meta.name}
      subtitle={meta.description}
      actions={actions}
    >
      {kind === "document_workspace" ? (
        <PropertiesCard
          title={i18nT("Preview")}
          fields={[]}
          className="xl:col-span-2"
        >
          <Suspense fallback={<AssetInfoToolSkeleton rows={5} />}>
            <LazyDocumentWorkspacePreview text={meta.body_text ?? ""} />
          </Suspense>
        </PropertiesCard>
      ) : null}

      {kind === "workflow_automation" ? (
        <Suspense
          fallback={
            <AssetInfoSectionSkeleton
              className="xl:col-span-2"
              titleWidth="w-36"
              rows={4}
            />
          }
        >
          <LazyWorkflowAutomationInfoPanel definitionId={workspaceId} />
        </Suspense>
      ) : null}

      <AssetInfoCommonSections
        projectId={projectId ?? undefined}
        assetKind={HUB_KIND_TO_ASSET_KIND[kind]}
        assetId={workspaceId}
      />

      <AssetInfoTabs
        label={defineSourceText("Workspace history")}
        className="xl:col-span-2"
        tabs={[
          {
            id: "chats",
            label: i18nT("Chats"),
            count: convs?.length ?? null,
            content: (
              <Suspense fallback={<AssetInfoToolSkeleton compact rows={3} />}>
                <LazyWorkspaceHubConversations
                  convs={convs}
                  onResume={(c) => {
                    if (!projectId) return;
                    navigate(
                      `/projects/${projectId}/research?conversation=${c.id}`,
                    );
                  }}
                  onNew={handleNewChat}
                  opening={opening}
                />
              </Suspense>
            ),
          },
          {
            id: "snapshots",
            label: i18nT("Snapshots"),
            count: snapshots?.length ?? null,
            content: (
              <Suspense fallback={<AssetInfoToolSkeleton compact rows={3} />}>
                <LazyWorkspaceHubSnapshotHistory snapshots={snapshots} />
              </Suspense>
            ),
          },
        ]}
      />
    </AssetInfoLayout>
  );
}

export function NetworkHubPage() {
  return <WorkspaceHubPage kind="network" />;
}

export function DocumentWorkspaceHubPage() {
  return <WorkspaceHubPage kind="document_workspace" />;
}

export function TransformHubPage() {
  return <WorkspaceHubPage kind="transform" />;
}

export function SpreadsheetHubPage() {
  return <WorkspaceHubPage kind="spreadsheet" />;
}

export function PublicationHubPage() {
  return <WorkspaceHubPage kind="publication" />;
}

export function WorkflowAutomationHubPage() {
  return <WorkspaceHubPage kind="workflow_automation" />;
}

/**
 * The Data Map's info page, except for links that name a `section`: those
 * point at a place inside the Data Map itself (the deep-link contract in
 * docs/architecture/ontology-studio-workbench-ux.md), so they open it there.
 */
export function OntologyStudioHubPage() {
  const { projectId, workspaceId } = useParams();
  const [searchParams] = useSearchParams();
  if (projectId && workspaceId && searchParams.get("section")) {
    const query = new URLSearchParams(searchParams);
    // Owned by the workspace address, so an inbound link cannot override them.
    query.delete("workspace_kind");
    query.delete("workspace_id");
    // Lets a Data Map that is already open move to the linked section.
    query.set("map_workspace_id", workspaceId);
    return (
      <Navigate
        to={`${getWorkspaceOpenPath("ontology", projectId, workspaceId)}&${query}`}
        replace
      />
    );
  }
  return <WorkspaceHubPage kind="ontology" />;
}

export function AppWorkspaceHubPage() {
  return <WorkspaceHubPage kind="app" />;
}

export function VideoWorkspaceHubPage() {
  return <WorkspaceHubPage kind="video" />;
}
