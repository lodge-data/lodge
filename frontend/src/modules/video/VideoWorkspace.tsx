import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MutableRefObject,
} from "react";
import { Link } from "react-router-dom";
import type { WorkspaceCommandHandler } from "@/modules/research-agent/workspaceCommandTypes";
import { IconBookmarkPlus, IconDeviceFloppy, IconTrash } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { useLocatorTarget } from "@/modules/lineage/useLocatorTarget";
import {
  getVideoWorkspace,
  updateVideoTechnicalMetadata,
  updateVideoWorkspace,
  videoContentUrl,
  type VideoAnnotation,
  type VideoWorkspaceRecord,
} from "./api";
import { formatVideoTimecode } from "./format";

interface VideoWorkspaceProps {
  initialData: Record<string, unknown> | null;
  commandRef?: MutableRefObject<WorkspaceCommandHandler | null>;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  pushSnapshot?: (data: Record<string, unknown>) => void;
}

function newAnnotation(seconds: number, label: string): VideoAnnotation {
  return {
    id: crypto.randomUUID(),
    start_seconds: Math.max(0, seconds),
    end_seconds: null,
    label,
    note: "",
  };
}

export function VideoWorkspace({
  initialData,
  commandRef,
  contextRef,
  pushSnapshot,
}: VideoWorkspaceProps) {
  const { t: i18nT } = useI18n();
  const workspaceId = String(initialData?.workspace_id ?? initialData?.workspaceId ?? "");
  const locatorTarget = useLocatorTarget("video_workspace");
  const videoRef = useRef<HTMLVideoElement>(null);
  const [record, setRecord] = useState<VideoWorkspaceRecord | null>(null);
  const [transcript, setTranscript] = useState("");
  const [annotations, setAnnotations] = useState<VideoAnnotation[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    if (!workspaceId) return;
    let cancelled = false;
    getVideoWorkspace(workspaceId)
      .then((next) => {
        if (cancelled) return;
        setRecord(next);
        setTranscript(next.transcript_text);
        setAnnotations(next.annotations);
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setError(
            reason instanceof Error
              ? reason.message
              : i18nT("Failed to load video"),
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [i18nT, workspaceId]);

  useEffect(() => {
    if (!record || !locatorTarget) return;
    const annotationId =
      typeof locatorTarget.annotation_id === "string"
        ? locatorTarget.annotation_id
        : null;
    const annotation = annotationId
      ? annotations.find((item) => item.id === annotationId)
      : null;
    const seconds = Number(
      annotation?.start_seconds ?? locatorTarget.start_seconds,
    );
    if (annotation) setSelectedId(annotation.id);
    if (videoRef.current && Number.isFinite(seconds)) {
      videoRef.current.currentTime = Math.max(0, seconds);
    }
  }, [annotations, locatorTarget, record]);

  const save = useCallback(async () => {
    if (!record) return;
    setSaving(true);
    try {
      const next = await updateVideoWorkspace(record.id, {
        transcript_text: transcript,
        annotations,
      });
      setRecord(next);
      setDirty(false);
      pushSnapshot?.({
        workspace_id: next.id,
        video_id: next.video_id,
        current_time_seconds: videoRef.current?.currentTime ?? 0,
        selected_annotation_id: selectedId,
      });
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : i18nT("Failed to save video workspace"),
      );
    } finally {
      setSaving(false);
    }
  }, [annotations, i18nT, pushSnapshot, record, selectedId, transcript]);

  useEffect(() => {
    if (contextRef) {
      contextRef.current = () => ({
        workspace_id: workspaceId,
        video_id: record?.video_id,
        current_time_seconds: videoRef.current?.currentTime ?? 0,
        transcript_text: transcript,
        annotations,
      });
    }
    if (commandRef) {
      commandRef.current = (command) => {
        const seconds = Number(command.seek_seconds);
        if (videoRef.current && Number.isFinite(seconds)) {
          videoRef.current.currentTime = Math.max(0, seconds);
        }
      };
    }
    return () => {
      if (contextRef) contextRef.current = null;
      if (commandRef) commandRef.current = null;
    };
  }, [annotations, commandRef, contextRef, record?.video_id, transcript, workspaceId]);

  if (error && !record) {
    return <div className="p-4 text-sm text-destructive">{error}</div>;
  }
  if (!record) {
    return <div className="grid h-full place-items-center text-sm text-muted-foreground">{i18nT("Loading video workspace…")}</div>;
  }

  const selected = annotations.find((item) => item.id === selectedId) ?? null;
  const updateAnnotation = (id: string, patch: Partial<VideoAnnotation>) => {
    setAnnotations((current) =>
      // An edited marker becomes the editor's: the pipeline step that placed
      // it replaces only markers still carrying its source.
      current.map((item) => (item.id === id ? { ...item, ...patch, source: null } : item)),
    );
    setDirty(true);
  };

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-col bg-background">
      <header className="flex h-9 shrink-0 items-center gap-2 border-b px-2">
        <span className="min-w-0 flex-1 truncate text-xs font-semibold">{record.name}</span>
        <span className="text-caption text-muted-foreground">{annotations.length} {i18nT("markers")}</span>
        <Button size="sm" onClick={() => void save()} disabled={!dirty || saving}>
          <IconDeviceFloppy className="size-3.5" />
          {saving ? i18nT("Saving…") : i18nT("Save")}
        </Button>
      </header>
      {error ? <div className="border-b border-destructive/40 bg-destructive/10 px-3 py-1 text-xs text-destructive">{error}</div> : null}
      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <section className="flex min-h-0 min-w-0 flex-col bg-black">
          <div className="relative m-2 min-h-0 flex-1 overflow-hidden">
            <video
              ref={videoRef}
              src={videoContentUrl(record.project_id, record.source_file_id)}
              controls
              playsInline
              preload="metadata"
              className="absolute inset-0 h-full w-full bg-black object-contain"
              aria-label={record.name}
              onLoadedMetadata={() => {
                const media = videoRef.current;
                if (!media || !Number.isFinite(media.duration)) return;
                if (
                  record.duration_seconds == null ||
                  Math.abs(record.duration_seconds - media.duration) > 0.01 ||
                  record.width !== media.videoWidth ||
                  record.height !== media.videoHeight
                ) {
                  void updateVideoTechnicalMetadata(
                    record.project_id,
                    record.video_id,
                    {
                      duration_seconds: media.duration,
                      width: media.videoWidth,
                      height: media.videoHeight,
                    },
                  )
                    .then((video) =>
                      setRecord((current) =>
                        current
                          ? {
                              ...current,
                              duration_seconds: video.duration_seconds,
                              width: video.width,
                              height: video.height,
                            }
                          : current,
                      ),
                    )
                    .catch((reason: unknown) =>
                      setError(
                        reason instanceof Error
                          ? reason.message
                          : i18nT("Failed to save video metadata"),
                      ),
                    );
                }
              }}
              onError={() => setError(i18nT("This browser cannot decode the video's format or codec."))}
            />
          </div>
          <div className="flex h-10 shrink-0 items-center gap-2 border-t border-white/10 px-2 text-white">
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                const seconds = videoRef.current?.currentTime ?? 0;
                const annotation = newAnnotation(
                  seconds,
                  i18nT("Note at {value0}", { value0: formatVideoTimecode(seconds) }),
                );
                setAnnotations((current) => [...current, annotation].sort((a, b) => a.start_seconds - b.start_seconds));
                setSelectedId(annotation.id);
                setDirty(true);
              }}
            >
              <IconBookmarkPlus className="size-3.5" />
              {i18nT("Add marker")}
            </Button>
            <span className="text-caption text-white/60">
              {record.width && record.height ? `${record.width}×${record.height}`: record.content_type}
            </span>
          </div>
        </section>
        <aside className="grid min-h-0 grid-rows-[minmax(10rem,0.9fr)_minmax(12rem,1.1fr)] border-l">
          <section className="min-h-0 overflow-auto border-b">
            <div className="sticky top-0 z-10 border-b bg-background px-2 py-1 text-caption font-semibold text-muted-foreground">{i18nT("Timeline")}</div>
            {annotations.length === 0 ? (
              <p className="p-3 text-xs text-muted-foreground">{i18nT("Play the video and add a marker at the moment that matters.")}</p>
            ) : (
              <div className="divide-y">
                {annotations.map((annotation) => (
                  <button
                    key={annotation.id}
                    type="button"
                    onClick={() => {
                      setSelectedId((current) =>
                        current === annotation.id ? null : annotation.id,
                      );
                      if (videoRef.current) videoRef.current.currentTime = annotation.start_seconds;
                    }}
                    className={cn("grid w-full grid-cols-[3.5rem_minmax(0,1fr)] gap-2 px-2 py-1.5 text-left hover:bg-surface-hover", selectedId === annotation.id && "bg-muted")}
                  >
                    <span className="font-mono text-caption text-violet-400">{formatVideoTimecode(annotation.start_seconds)}</span>
                    <span className="truncate text-xs">{annotation.label}</span>
                  </button>
                ))}
              </div>
            )}
          </section>
          <section className="min-h-0 overflow-auto p-2">
            {selected ? (
              <div className="grid gap-2">
                {selected.source ? (
                  <p className="text-caption text-muted-foreground">
                    {i18nT("Placed by a pipeline step, which replaces it on its next run. Editing it makes it yours to keep.")}
                  </p>
                ) : null}
                {selected.entity_id ? (
                  <Link
                    to={`/projects/${record.project_id}/entities/${selected.entity_id}`}
                    className="w-fit text-xs text-primary underline underline-offset-2 focus-visible:outline focus-visible:outline-2"
                  >
                    {i18nT("Open linked record")}
                  </Link>
                ) : null}
                <div className="flex items-center gap-1">
                  <input
                    value={selected.label}
                    onChange={(event) => updateAnnotation(selected.id, { label: event.target.value })}
                    className="h-7 min-w-0 flex-1 rounded-sm border bg-background px-2 text-xs"
                    aria-label={i18nT("Marker label")}
                  />
                  <LightweightTooltip label={i18nT("Remove marker")}>
                    <Button
                      size="icon-xs"
                      variant="ghost"
                      aria-label={i18nT("Remove marker")}
                      onClick={() => {
                        setAnnotations((current) => current.filter((item) => item.id !== selected.id));
                        setSelectedId(null);
                        setDirty(true);
                      }}
                    >
                      <IconTrash className="size-3.5" />
                    </Button>
                  </LightweightTooltip>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <label className="grid gap-1 text-caption text-muted-foreground">
                    {i18nT("Start (seconds)")}
                    <input
                      type="number"
                      min={0}
                      step="any"
                      value={selected.start_seconds}
                      onChange={(event) => {
                        const seconds = event.currentTarget.valueAsNumber;
                        if (Number.isFinite(seconds)) {
                          updateAnnotation(selected.id, {
                            start_seconds: Math.max(0, seconds),
                          });
                        }
                      }}
                      className="h-7 rounded-sm border bg-background px-2 text-xs text-foreground"
                    />
                  </label>
                  <label className="grid gap-1 text-caption text-muted-foreground">
                    {i18nT("End (seconds)")}
                    <input
                      type="number"
                      min={selected.start_seconds}
                      step="any"
                      value={selected.end_seconds ?? ""}
                      onChange={(event) => {
                        if (event.currentTarget.value === "") {
                          updateAnnotation(selected.id, { end_seconds: null });
                          return;
                        }
                        const seconds = event.currentTarget.valueAsNumber;
                        if (Number.isFinite(seconds)) {
                          updateAnnotation(selected.id, {
                            end_seconds: Math.max(selected.start_seconds, seconds),
                          });
                        }
                      }}
                      className="h-7 rounded-sm border bg-background px-2 text-xs text-foreground"
                    />
                  </label>
                </div>
                <textarea
                  value={selected.note}
                  onChange={(event) => updateAnnotation(selected.id, { note: event.target.value })}
                  placeholder={i18nT("What happens here?")}
                  className="min-h-24 resize-y rounded-sm border bg-background p-2 text-xs leading-5"
                  aria-label={i18nT("Marker note")}
                />
              </div>
            ) : (
              <div className="grid h-full min-h-0 grid-rows-[auto_minmax(0,1fr)] gap-1">
                <label htmlFor="video-transcript" className="text-caption font-semibold text-muted-foreground">{i18nT("Transcript")}</label>
                <textarea
                  id="video-transcript"
                  value={transcript}
                  onChange={(event) => {
                    setTranscript(event.target.value);
                    setDirty(true);
                  }}
                  placeholder={i18nT("Paste or author the complete transcript…")}
                  className="h-full min-h-40 resize-none rounded-sm border bg-background p-2 text-xs leading-5"
                />
              </div>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
