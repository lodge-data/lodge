import { defineSourceText } from "@/lib/i18n";
import { lazy, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import {
  AssetInfoLayout,
  ErrorView,
  LoadingView,
} from "@/modules/asset-info/AssetInfoLayout";
import { AssetInfoCommonSections } from "@/modules/asset-info/AssetInfoCommonSections";
import {
  fetchTransform,
  type TransformSummary,
} from "@/modules/transforms/api";
import { TransformEditor } from "@/modules/transforms/TransformEditor";

const LazyTransformInfoActions = lazy(() =>
  import("@/modules/asset-info/TransformInfoActions").then((module) => ({
    default: module.TransformInfoActions,
  })),
);

/**
 * Page-level transform editor. Wraps :class:`TransformEditor` in
 * the AssetInfoLayout chrome (title bar, breadcrumbs, sub-nav) and
 * sources its ids from the URL.
 *
 * The agent's workspace pane uses ``TransformEditor`` directly with
 * ``embedded`` so it gets the same editor + tabs without the page
 * chrome — see modules/research-agent/workspaces/TransformWorkspace.
 *
 * One small redundancy: this wrapper fetches the transform once
 * to populate the AssetInfoLayout title, and TransformEditor fetches
 * it again to populate its own state. The two are short-circuited by
 * the apiFetch GET cache in practice, and keeping the editor's fetch
 * self-contained means the embedded surface (which has no
 * AssetInfoLayout) can render without prop-drilling the loaded row.
 */
export function TransformDetailPage() {
  // Route param is ``workspaceId`` to match WorkspaceHubPage's
  // expected shape (PR feat/hub-pages renamed the segment so the
  // hub page can read the URL the same way for every kind).
  const { projectId, workspaceId: transformId } = useParams<{
    projectId: string;
    workspaceId: string;
  }>();

  const [transform, setTransform] = useState<TransformSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!transformId) return;
    let cancelled = false;
    const controller = new AbortController();
    queueMicrotask(() => {
      if (!cancelled) {
        setTransform(null);
        setError(null);
      }
    });
    fetchTransform(transformId, controller.signal)
      .then((row) => {
        if (!cancelled) setTransform(row);
      })
      .catch((err) => {
        if (cancelled || err?.name === "AbortError") return;
        setError(
          err instanceof Error ? err.message : defineSourceText("Failed to load transform"),
        );
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [transformId]);

  if (!projectId || !transformId) {
    return <ErrorView message={defineSourceText("Missing URL params")} />;
  }
  if (error) return <ErrorView message={error} />;
  if (transform === null) return <LoadingView headerActions="actions" />;

  const actions = <LazyTransformInfoActions assetId={transformId} />;

  return (
    <AssetInfoLayout
      kind="transform"
      projectId={projectId}
      title={transform.display_name}
      subtitle={transform.description}
      actions={actions}
    >
      <div className="xl:col-span-2">
        <TransformEditor transformId={transformId} projectId={projectId} />
      </div>
      <AssetInfoCommonSections
        projectId={projectId}
        assetKind="transform"
        assetId={transformId}
      />
    </AssetInfoLayout>
  );
}
