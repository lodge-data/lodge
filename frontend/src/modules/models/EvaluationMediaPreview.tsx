import { useEffect, useRef, useState } from "react";
import { IconPlayerTrackNext, IconPlayerTrackPrev } from "@tabler/icons-react";
import { fileContentUrl } from "@/api/browserUrls";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { useI18n } from "@/lib/i18n";
import {
  getVideo,
  videoContentUrl,
  type VideoAsset,
} from "@/modules/video/api";
import type { EvaluationMedia, EvaluationSeek } from "./evaluationTypes";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function EvaluationMediaPreview({
  projectId,
  media,
  row,
  seek,
}: {
  projectId: string;
  media: EvaluationMedia;
  row: Record<string, unknown>;
  seek?: EvaluationSeek;
}) {
  const { t } = useI18n();
  const assetId = row[media.asset_column];
  if (typeof assetId !== "string" || !UUID.test(assetId))
    return (
      <p className="mb-3 text-muted-foreground">
        {t("No source media recorded for this example.")}
      </p>
    );
  return media.kind === "image" ? (
    <EvaluationImage key={assetId} projectId={projectId} assetId={assetId} />
  ) : (
    <EvaluationVideo
      key={assetId}
      projectId={projectId}
      assetId={assetId}
      initialTime={media.time_column ? row[media.time_column] : undefined}
      seek={seek}
    />
  );
}

function EvaluationImage({
  projectId,
  assetId,
}: {
  projectId: string;
  assetId: string;
}) {
  const { t } = useI18n();
  const [failed, setFailed] = useState(false);
  return failed ? (
    <p role="alert" className="mb-3 text-destructive">
      {t("The evaluation image could not be loaded.")}
    </p>
  ) : (
    <img
      className="mb-3 max-h-80 w-full object-contain"
      alt={t("Evaluation image")}
      src={fileContentUrl(projectId, assetId)}
      onError={() => setFailed(true)}
    />
  );
}

function EvaluationVideo({
  projectId,
  assetId,
  initialTime,
  seek,
}: {
  projectId: string;
  assetId: string;
  initialTime: unknown;
  seek?: EvaluationSeek;
}) {
  const { t } = useI18n();
  const [video, setVideo] = useState<VideoAsset | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [time, setTime] = useState(0);
  const ref = useRef<HTMLVideoElement>(null);
  const target =
    seek?.seconds ??
    (typeof initialTime === "number" && Number.isFinite(initialTime)
      ? initialTime
      : 0);
  useEffect(() => {
    let cancelled = false;
    getVideo(projectId, assetId)
      .then((value) => {
        if (!cancelled) setVideo(value);
      })
      .catch((reason: unknown) => {
        if (!cancelled)
          setError(
            reason instanceof Error
              ? reason.message
              : t("Could not load source video"),
          );
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, assetId, t]);
  useEffect(() => {
    const element = ref.current;
    if (element && element.readyState >= 1)
      element.currentTime = Math.max(0, Math.min(target, element.duration));
  }, [seek, target]);
  if (error)
    return (
      <p role="alert" className="mb-3 text-destructive">
        {error}
      </p>
    );
  if (!video) return <p className="mb-3">{t("Loading source video…")}</p>;
  const rawRate =
    video.technical_metadata.fps ?? video.technical_metadata.frame_rate;
  const rate =
    typeof rawRate === "number"
      ? rawRate
      : typeof rawRate === "string" && /^\d+(\.\d+)?(\/\d+)?$/.test(rawRate)
        ? rawRate
            .split("/")
            .map(Number)
            .reduce((a, b) => a / b)
        : 0;
  const fps = Number.isFinite(rate) && rate > 0 ? rate : null;
  const step = (direction: number) => {
    const element = ref.current;
    if (!element || !Number.isFinite(element.duration)) return;
    element.pause();
    element.currentTime = Math.max(
      0,
      Math.min(
        element.duration,
        element.currentTime + direction * (fps ? 1 / fps : 0.1),
      ),
    );
  };
  return (
    <div className="mb-3">
      <video
        ref={ref}
        className="max-h-80 w-full bg-black"
        controls
        playsInline
        preload="metadata"
        aria-label={video.name}
        src={videoContentUrl(projectId, video.source_file_id)}
        onLoadedMetadata={() => {
          const element = ref.current;
          if (element && Number.isFinite(element.duration))
            element.currentTime = Math.max(
              0,
              Math.min(target, element.duration),
            );
        }}
        onTimeUpdate={() => setTime(ref.current?.currentTime ?? 0)}
        onError={() => setError(t("The source video could not be played."))}
      />
      <div className="flex h-8 items-center gap-1">
        {[-1, 1].map((direction) => {
          const label = fps
            ? direction < 0
              ? t("Back one frame")
              : t("Forward one frame")
            : direction < 0
              ? t("Back 0.1 seconds")
              : t("Forward 0.1 seconds");
          return (
            <LightweightTooltip key={direction} label={label}>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={label}
                onClick={() => step(direction)}
              >
                {direction < 0 ? (
                  <IconPlayerTrackPrev className="size-3.5" />
                ) : (
                  <IconPlayerTrackNext className="size-3.5" />
                )}
              </Button>
            </LightweightTooltip>
          );
        })}
        <span className="ml-auto tabular-nums">{time.toFixed(3)} s</span>
      </div>
    </div>
  );
}
