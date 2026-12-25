import {
  IconArrowsDiff,
  IconFileText,
  IconPaperclip,
  IconPlayerPlayFilled,
  IconTrash,
} from "@tabler/icons-react";
import { useMemo, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { AssetInfoSection } from "@/modules/asset-info/AssetInfoLayout";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { showErrorToast, showSuccessToast } from "@/lib/toastBus";
import {
  deleteCitation,
  postCitation,
  type Citation,
} from "@/modules/lineage/api";
import { emitCitationChanged } from "@/modules/lineage/citationEvents";
import { useAuth } from "@/providers/AuthProvider";
import { useConfirm } from "@/providers/ConfirmProvider";
import { Section } from "./EntityDetailPanelParts";
import {
  entityMediaCitations,
  entityMediaKind,
  entityMediaUrl,
  operationalMediaMetadata,
} from "./entityMedia";
import {
  EntityMediaUploadDialog,
  type EntityMediaUploadValues,
} from "./EntityMediaUploadDialog";
import { useI18n, defineSourceText } from "@/lib/i18n";

const MAX_ENTITY_MEDIA_BYTES = 50 * 1024 * 1024;
const ENTITY_MEDIA_PROPERTY = "media";
const ALLOWED_ENTITY_MEDIA_TYPES = new Set([
  "image/gif",
  "image/jpeg",
  "image/png",
  "image/webp",
  "application/pdf",
  "video/mp4",
  "video/quicktime",
  "video/webm",
]);

export function EntityMediaSection({
  entityId,
  projectId,
  citations,
  surface = "inspector",
}: {
  entityId: string;
  projectId: string;
  citations: Citation[] | null;
  surface?: "inspector" | "profile";
}) {
  const { t: i18nT } = useI18n();
  const inputRef = useRef<HTMLInputElement>(null);
  const confirm = useConfirm();
  const { user } = useAuth();
  const [busy, setBusy] = useState(false);
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [selected, setSelected] = useState<Citation | null>(null);
  const [comparison, setComparison] = useState<[Citation, Citation] | null>(
    null,
  );
  const media = entityMediaCitations(citations ?? []);
  const comparisons = useMemo(() => comparisonPairs(media), [media]);

  const chooseFile = (file: File) => {
    if (!ALLOWED_ENTITY_MEDIA_TYPES.has(file.type)) {
      showErrorToast(
        "Choose a PDF, PNG, JPEG, WebP, GIF, MP4, MOV, or WebM file",
      );
      return;
    }
    if (file.size > MAX_ENTITY_MEDIA_BYTES) {
      showErrorToast("Media must be 50 MB or smaller");
      return;
    }
    setPendingFile(file);
  };

  const upload = async (values: EntityMediaUploadValues) => {
    const file = pendingFile;
    if (!file) return;
    setBusy(true);
    try {
      const body = new FormData();
      body.append("file", file);
      appendMediaMetadata(body, values);
      const uploaded = await apiFetch<{ id: string }>(
        `/projects/${projectId}/files/upload`,
        { method: "POST", body },
      );
      await postCitation({
        citing_asset: { kind: "entity", id: entityId },
        cited_asset: { kind: "file", id: uploaded.id },
        edge_type: "evidence_for",
        citing_locator: { property: ENTITY_MEDIA_PROPERTY },
      });
      emitCitationChanged();
      setPendingFile(null);
      showSuccessToast("Media attached to entity");
    } catch (error) {
      showErrorToast(
        error instanceof Error ? error.message : "Could not attach media",
      );
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  const unlink = async (citation: Citation) => {
    const ok = await confirm({
      title: i18nT("Unlink media?"),
      description: i18nT(
        "The file stays recoverable in project Files, but it will no longer appear on this entity.",
      ),
      confirmLabel: i18nT("Unlink"),
      variant: "destructive",
    });
    if (!ok) return;
    try {
      await deleteCitation(citation.edge_id);
      emitCitationChanged(citation.edge_id);
      if (selected?.edge_id === citation.edge_id) setSelected(null);
      showSuccessToast("Media unlinked");
    } catch (error) {
      showErrorToast(
        error instanceof Error ? error.message : "Could not unlink media",
      );
    }
  };

  const fileInput = (
    <input
      ref={inputRef}
      type="file"
      accept="application/pdf,image/png,image/jpeg,image/webp,image/gif,video/mp4,video/quicktime,video/webm,.pdf,.mov"
      className="sr-only"
      onChange={(event) => {
        const file = event.target.files?.[0];
        if (file) chooseFile(file);
      }}
    />
  );

  const content = (
    <>
      {fileInput}
      {media.length === 0 ? (
        <button
          type="button"
          className="flex h-16 w-full items-center justify-center rounded border border-dashed border-border text-caption text-muted-foreground hover:border-selection-border-strong hover:text-foreground"
          disabled={busy}
          onClick={() => inputRef.current?.click()}
        >
          {i18nT("Attach document, image, or video evidence")}
        </button>
      ) : (
        <div
          className={
            surface === "profile"
              ? "grid max-h-[28rem] grid-cols-[repeat(auto-fill,minmax(12rem,1fr))] gap-2 overflow-y-auto"
              : "grid max-h-52 grid-cols-2 gap-1.5 overflow-y-auto"
          }
        >
          {comparisons.length > 0 ? (
            <div
              className={`${surface === "profile" ? "col-span-full" : "col-span-2"} flex min-w-0 gap-1 overflow-x-auto pb-0.5`}
            >
              {comparisons.map((pair) => (
                <Button
                  key={pair[0]}
                  type="button"
                  size="xs"
                  variant="outline"
                  className="shrink-0"
                  onClick={() => setComparison([pair[1], pair[2]])}
                >
                  <IconArrowsDiff className="size-3" />
                  {pair[0]}
                </Button>
              ))}
            </div>
          ) : null}
          {media.map((citation) => (
            <MediaThumbnail
              key={citation.edge_id}
              citation={citation}
              projectId={projectId}
              label={mediaCaption(citation)}
              large={surface === "profile"}
              canUnlink={
                citation.emitter_kind === "user_direct" &&
                user?.user_id != null &&
                citation.created_by === user.user_id
              }
              onOpen={() => setSelected(citation)}
              onUnlink={() => void unlink(citation)}
            />
          ))}
        </div>
      )}
    </>
  );

  return (
    <>
      {surface === "profile" ? (
        <AssetInfoSection
          title={i18nT("Media")}
          action={
            <AttachButton
              busy={busy}
              onClick={() => inputRef.current?.click()}
            />
          }
          className="xl:col-span-2"
        >
          {content}
        </AssetInfoSection>
      ) : media.length === 0 ? (
        // Nothing attached: one quiet attach control, not a titled section
        // around an empty drop box.
        <div className="mt-3 border-t border-border pt-2">
          {fileInput}
          <Button
            type="button"
            size="xs"
            variant="ghost"
            className="-ml-1.5 text-muted-foreground"
            disabled={busy}
            onClick={() => inputRef.current?.click()}
          >
            <IconPaperclip className="size-3.5" />
            {i18nT("Attach evidence")}
          </Button>
        </div>
      ) : (
        <Section
          title={i18nT("Assets")}
          action={
            <AttachButton
              busy={busy}
              onClick={() => inputRef.current?.click()}
            />
          }
        >
          {content}
        </Section>
      )}

      <MediaDialog
        citation={selected}
        projectId={projectId}
        onClose={() => setSelected(null)}
      />
      <ComparisonDialog
        comparison={comparison}
        projectId={projectId}
        onClose={() => setComparison(null)}
      />
      <EntityMediaUploadDialog
        file={pendingFile}
        busy={busy}
        onClose={() => setPendingFile(null)}
        onSubmit={(values) => void upload(values)}
      />
    </>
  );
}

function AttachButton({
  busy,
  onClick,
}: {
  busy: boolean;
  onClick: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          size="icon-xs"
          variant="ghost"
          aria-label={i18nT("Attach media")}
          disabled={busy}
          onClick={onClick}
        >
          <IconPaperclip className="size-3.5" />
        </Button>
      </TooltipTrigger>
      <TooltipContent side="left">{i18nT("Attach evidence")}</TooltipContent>
    </Tooltip>
  );
}

function MediaThumbnail({
  citation,
  projectId,
  label,
  large,
  canUnlink,
  onOpen,
  onUnlink,
}: {
  citation: Citation;
  projectId: string;
  label: string;
  large: boolean;
  canUnlink: boolean;
  onOpen: () => void;
  onUnlink: () => void;
}) {
  const { t: i18nT } = useI18n();
  const metadata = operationalMediaMetadata(citation);
  const kind = entityMediaKind(citation);
  const source = entityMediaUrl(projectId, citation.other_id);
  return (
    <div className="group relative min-w-0 overflow-hidden rounded border border-border bg-muted/20">
      <button
        type="button"
        className={`block w-full bg-muted/20 ${large ? "h-40" : "h-20"}`}
        aria-label={i18nT("Open {value0}", { value0: label })}
        onClick={onOpen}
      >
        {kind === "video" ? (
          <span className="relative block h-full w-full bg-black">
            <video
              src={source}
              muted
              playsInline
              preload="metadata"
              className="h-full w-full object-cover"
              aria-label={label}
            />
            <span className="pointer-events-none absolute inset-0 grid place-items-center">
              <span className="grid size-7 place-items-center rounded-full bg-black/70 text-white">
                <IconPlayerPlayFilled className="size-3.5" />
              </span>
            </span>
          </span>
        ) : kind === "image" ? (
          <img
            src={source}
            alt={label}
            className="h-full w-full object-cover"
          />
        ) : (
          <span className="grid h-full place-items-center text-muted-foreground">
            <IconFileText className="size-8" aria-hidden />
          </span>
        )}
      </button>
      <div className="grid min-w-0 gap-0.5 border-t border-border px-1.5 py-1">
        <div className="line-clamp-2 text-caption leading-4 text-foreground">
          {label}
        </div>
        <MediaMetadataLine metadata={metadata} />
      </div>
      {canUnlink ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              size="icon-xs"
              variant="secondary"
              className="absolute right-1 top-1 opacity-0 shadow group-hover:opacity-100 group-focus-within:opacity-100"
              aria-label={i18nT("Unlink {value0}", { value0: label })}
              onClick={onUnlink}
            >
              <IconTrash className="size-3" />
            </Button>
          </TooltipTrigger>
          <TooltipContent side="left">{i18nT("Unlink media")}</TooltipContent>
        </Tooltip>
      ) : null}
    </div>
  );
}

function MediaDialog({
  citation,
  projectId,
  onClose,
}: {
  citation: Citation | null;
  projectId: string;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const metadata = citation ? operationalMediaMetadata(citation) : {};
  const kind = citation ? entityMediaKind(citation) : "unsupported";
  return (
    <Dialog
      open={citation !== null}
      onOpenChange={(open) => !open && onClose()}
    >
      <DialogContent className="max-h-[90vh] p-3 sm:max-w-4xl">
        <DialogHeader className="pr-8">
          <DialogTitle className="truncate text-sm">
            {citation ? mediaLabel(citation) : i18nT("Entity media")}
          </DialogTitle>
          <DialogDescription className="sr-only">
            {i18nT("Media attached to this entity as project evidence.")}
          </DialogDescription>
        </DialogHeader>
        {citation ? (
          <figure className="grid min-h-0 gap-2">
            {kind === "video" ? (
              <video
                src={entityMediaUrl(projectId, citation.other_id)}
                controls
                playsInline
                preload="metadata"
                className="max-h-[70vh] w-full rounded bg-black object-contain"
                aria-label={mediaLabel(citation)}
              />
            ) : kind === "image" ? (
              <img
                src={entityMediaUrl(projectId, citation.other_id)}
                alt={mediaLabel(citation)}
                className="max-h-[70vh] w-full rounded object-contain"
              />
            ) : kind === "document" ? (
              <iframe
                src={entityMediaUrl(projectId, citation.other_id)}
                title={mediaLabel(citation)}
                className="h-[70vh] w-full rounded border border-border bg-background"
              />
            ) : (
              <a
                href={entityMediaUrl(projectId, citation.other_id)}
                target="_blank"
                rel="noreferrer"
                className="flex h-40 items-center justify-center rounded border border-border text-sm text-primary hover:underline"
              >
                {i18nT("Open attached file")}
              </a>
            )}
            <figcaption className="grid gap-1 border-t border-border pt-2">
              <p className="whitespace-pre-wrap text-xs leading-5 text-foreground">
                {metadata.caption || mediaLabel(citation)}
              </p>
              <MediaMetadataLine metadata={metadata} />
            </figcaption>
          </figure>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function ComparisonDialog({
  comparison,
  projectId,
  onClose,
}: {
  comparison: [Citation, Citation] | null;
  projectId: string;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Dialog
      open={comparison !== null}
      onOpenChange={(open) => !open && onClose()}
    >
      <DialogContent className="max-h-[90vh] p-3 sm:max-w-5xl">
        <DialogHeader className="pr-8">
          <DialogTitle className="text-sm">
            {i18nT("Before and after")}
          </DialogTitle>
          <DialogDescription className="sr-only">
            {i18nT("Side-by-side operational imagery comparison.")}
          </DialogDescription>
        </DialogHeader>
        {comparison ? (
          <div className="grid min-h-0 grid-cols-2 gap-2">
            {comparison.map((citation) => {
              const metadata = operationalMediaMetadata(citation);
              return (
                <figure key={citation.edge_id} className="min-w-0">
                  <img
                    src={entityMediaUrl(projectId, citation.other_id)}
                    alt={mediaLabel(citation)}
                    className="max-h-[70vh] w-full rounded border border-border object-contain"
                  />
                  <figcaption className="mt-1 truncate text-caption text-muted-foreground">
                    {metadata.role === "before"
                      ? i18nT("Before")
                      : i18nT("After")}{" "}
                    · {metadata.caption || mediaLabel(citation)}
                  </figcaption>
                </figure>
              );
            })}
          </div>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function mediaLabel(citation: Citation): string {
  return citation.other_name || defineSourceText("Attached media");
}

function mediaCaption(citation: Citation): string {
  const metadata = operationalMediaMetadata(citation);
  const prefix =
    metadata.role === "before"
      ? "Before · "
      : metadata.role === "after"
        ? "After · "
        : "";
  return `${prefix}${metadata.caption || mediaLabel(citation)}`;
}

function MediaMetadataLine({
  metadata,
}: {
  metadata: ReturnType<typeof operationalMediaMetadata>;
}) {
  const fields = [
    metadata.source_class ? capitalize(metadata.source_class) : null,
    metadata.source_label || null,
    formatCapturedAt(metadata.captured_at),
  ].filter((value): value is string => Boolean(value));
  return fields.length > 0 ? (
    <div
      className="truncate text-caption text-muted-foreground"
      title={fields.join(" · ")}
    >
      {fields.join(" · ")}
    </div>
  ) : null;
}

function formatCapturedAt(value: string | undefined): string | null {
  if (!value) return null;
  const capturedAt = new Date(value);
  return Number.isNaN(capturedAt.getTime())
    ? value
    : capturedAt.toLocaleString([], {
        dateStyle: "medium",
        timeStyle: "short",
      });
}

function capitalize(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function comparisonPairs(media: Citation[]): [string, Citation, Citation][] {
  const groups = new Map<
    string,
    Partial<Record<"before" | "after", Citation>>
  >();
  for (const citation of media) {
    if (entityMediaKind(citation) !== "image") continue;
    const metadata = operationalMediaMetadata(citation);
    if (
      !metadata.collection_id ||
      (metadata.role !== "before" && metadata.role !== "after")
    )
      continue;
    const group = groups.get(metadata.collection_id) ?? {};
    group[metadata.role] = citation;
    groups.set(metadata.collection_id, group);
  }
  return [...groups.entries()].flatMap(([id, group]) =>
    group.before && group.after ? [[id, group.before, group.after]] : [],
  );
}

function appendMediaMetadata(body: FormData, values: EntityMediaUploadValues) {
  if (values.caption.trim())
    body.append("media_caption", values.caption.trim());
  if (values.capturedAt)
    body.append("media_captured_at", new Date(values.capturedAt).toISOString());
  if (values.sourceLabel.trim())
    body.append("media_source_label", values.sourceLabel.trim());
  body.append("media_source_class", values.sourceClass);
  body.append("media_role", values.role);
  if (values.collectionId.trim())
    body.append("media_collection_id", values.collectionId.trim());
}
