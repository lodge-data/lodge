import { useEffect, useState } from "react";
import { IconPlayerPlay } from "@tabler/icons-react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { getViewAs } from "@/api/viewAs";
import { Button } from "@/components/ui/button";
import { AssetInfoCommonSections } from "@/modules/asset-info/AssetInfoCommonSections";
import {
  AssetInfoLayout,
  ErrorView,
  LoadingView,
  PropertiesCard,
} from "@/modules/asset-info/AssetInfoLayout";
import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";
import {
  openVideoWorkspace,
  type VideoAsset,
} from "@/modules/video/api";
import { formatVideoDuration } from "@/modules/video/format";
import { useI18n } from "@/lib/i18n";

export function VideoInfoPage() {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  const { projectId, assetId } = useParams<{
    projectId: string;
    assetId: string;
  }>();
  const [opening, setOpening] = useState(false);
  const [openError, setOpenError] = useState<string | null>(null);
  const state = useAssetFetch<VideoAsset>(
    projectId && assetId ? `/projects/${projectId}/videos/${assetId}` : null,
  );

  if (state.status === "loading") {
    return <LoadingView label={i18nT("Loading video")} sections={[]} />;
  }
  if (state.status === "error") return <ErrorView message={i18nT(state.message)} />;
  const video = state.data;

  const openWorkspace = async () => {
    if (!projectId || !assetId) return;
    setOpening(true);
    try {
      const workspace = await openVideoWorkspace(projectId, assetId);
      navigate(`/projects/${projectId}/workspaces/video/${workspace.id}/standalone`);
    } catch (reason) {
      setOpenError(
        reason instanceof Error ? reason.message : i18nT("Failed to open video"),
      );
    } finally {
      setOpening(false);
    }
  };

  return (
    <AssetInfoLayout
      kind="video"
      projectId={projectId}
      title={video.name}
      subtitle={video.content_type}
      actions={
        <Button size="sm" onClick={() => void openWorkspace()} disabled={opening}>
          <IconPlayerPlay className="size-3.5" />
          {opening ? i18nT("Opening…") : i18nT("Open workspace")}
        </Button>
      }
    >
      {openError ? (
        <div className="border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {openError}
        </div>
      ) : null}
      <PropertiesCard
        title={i18nT("Video")}
        fields={[
          { label: i18nT("Duration"), value: formatVideoDuration(video.duration_seconds, "—") },
          {
            label: i18nT("Dimensions"),
            value:
              video.width && video.height ? `${video.width} × ${video.height}` : "—",
          },
          { label: i18nT("Content type"), value: video.content_type, mono: true },
          { label: i18nT("Source file"), value: video.source_file_id, mono: true },
        ]}
      />
      <AssetInfoCommonSections
        projectId={projectId}
        assetKind="video"
        assetId={assetId}
      />
    </AssetInfoLayout>
  );
}

export function VideoOpenRedirectPage() {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  const location = useLocation();
  const { projectId, assetId } = useParams<{
    projectId: string;
    assetId: string;
  }>();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!projectId || !assetId) return;
    // Opening finds or creates the video's workspace, a change a view-as
    // session may not make. The video's own page shows it instead.
    if (getViewAs()) {
      navigate(
        `/projects/${projectId}/videos/${assetId}${location.search}${location.hash}`,
        { replace: true },
      );
      return;
    }
    let cancelled = false;
    openVideoWorkspace(projectId, assetId)
      .then((workspace) => {
        if (!cancelled) {
          navigate(
            `/projects/${projectId}/workspaces/video/${workspace.id}/standalone${location.search}${location.hash}`,
            { replace: true },
          );
        }
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setError(
            reason instanceof Error
              ? reason.message
              : i18nT("Failed to open video"),
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [assetId, i18nT, location.hash, location.search, navigate, projectId]);

  return error ? (
    <ErrorView message={error} />
  ) : (
    <LoadingView label={i18nT("Opening video")} sections={[]} />
  );
}
