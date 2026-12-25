import { useEffect, useState } from "react";

import { useI18n } from "@/lib/i18n";
import { listVideos, type VideoAsset } from "@/modules/video/api";

import { COMPACT_SELECT_CLASS } from "./inspectorConfigFields";

export function VideoPicker({
  projectId,
  value,
  onChange,
}: {
  projectId: string;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  const [videos, setVideos] = useState<VideoAsset[]>([]);
  const [error, setError] = useState(false);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(false);
    listVideos(projectId, { signal: controller.signal })
      .then((rows) => setVideos(rows.filter((row) => row.archived_at === null)))
      .catch(() => {
        if (!controller.signal.aborted) setError(true);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [projectId]);

  return (
    <div className="min-w-0 space-y-1">
      <select
        aria-label={i18nT("Video")}
        value={typeof value === "string" ? value : ""}
        disabled={loading || error}
        onChange={(event) => onChange(event.target.value || undefined)}
        className={COMPACT_SELECT_CLASS}
      >
        <option value="">{loading ? i18nT("Loading…") : i18nT("Choose a video")}</option>
        {videos.map((video) => (
          <option key={video.id} value={video.id}>
            {video.name}
          </option>
        ))}
      </select>
      {error ? (
        <p role="alert" className="text-xs text-destructive">
          {i18nT("Could not load this project's videos.")}
        </p>
      ) : null}
    </div>
  );
}
