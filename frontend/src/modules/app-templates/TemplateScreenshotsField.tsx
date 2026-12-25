import { useRef, useState, type ChangeEvent, type DragEvent } from "react";
import {
  IconArrowLeft,
  IconArrowRight,
  IconLoader2,
  IconPhotoPlus,
  IconTrash,
} from "@tabler/icons-react";

import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { IconAction } from "@/components/ui/icon-action";
import { ErrorNote } from "@/components/ui/section";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { dropEdgeAt, moveIdTo, type DropEdge } from "@/lib/dragReorder";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

import {
  addTemplateScreenshot,
  listTemplateScreenshots,
  MAX_TEMPLATE_SCREENSHOT_BYTES,
  MAX_TEMPLATE_SCREENSHOTS,
  projectScreenshotUrl,
  removeTemplateScreenshot,
  reorderTemplateScreenshots,
  TEMPLATE_SCREENSHOT_TYPES,
  type TemplateScreenshot,
} from "./api";
import { LoadFailure } from "./LoadFailure";
import { TemplateCover } from "./TemplateCover";

type DropTarget = { id: string; edge: DropEdge };

/**
 * The screenshots on the template's store listing: add, reorder and remove.
 * Drag a screenshot to reorder, or use its arrows from the keyboard. Each
 * change is saved at once and shows on the listing right away.
 */
export function TemplateScreenshotsField({
  projectId,
  appId,
  name,
  disabled,
}: {
  projectId: string;
  appId?: string;
  /** The template's name, for image descriptions. */
  name: string;
  disabled: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [attempt, setAttempt] = useState(0);
  const loaded = usePolledFetch(
    `${projectId}:${attempt}`,
    (signal) => listTemplateScreenshots(projectId, signal, appId),
    null,
  );
  // Set by every change, so the list shows what the server returned last.
  const [saved, setSaved] = useState<TemplateScreenshot[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dropTarget, setDropTarget] = useState<DropTarget | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const shots = saved ?? loaded.data;

  // ``optimistic`` shows at once while the change saves, and the list goes
  // back to what it was if the change fails.
  async function run(
    change: () => Promise<TemplateScreenshot[]>,
    optimistic?: TemplateScreenshot[],
  ) {
    const previous = shots;
    if (optimistic) setSaved(optimistic);
    setBusy(true);
    setError(null);
    try {
      setSaved(await change());
    } catch (failure) {
      if (optimistic) setSaved(previous);
      setError(
        extractErrorMessage(
          failure,
          i18nT("The screenshots could not be changed."),
        ),
      );
    } finally {
      setBusy(false);
    }
  }

  function addFiles(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (!shots || files.length === 0) return;
    const room = MAX_TEMPLATE_SCREENSHOTS - shots.length;
    const tooBig = files.find(
      (file) => file.size > MAX_TEMPLATE_SCREENSHOT_BYTES,
    );
    if (tooBig) {
      setError(
        i18nT("{value0} is larger than 4 MB. Pick a smaller image.", {
          value0: tooBig.name,
        }),
      );
      return;
    }
    if (files.length > room) {
      setError(
        i18nT(
          "A template has at most {value0} screenshots. You can add {value1} more.",
          { value0: MAX_TEMPLATE_SCREENSHOTS, value1: room },
        ),
      );
      return;
    }
    void run(async () => {
      let next = shots;
      for (const file of files) {
        next = [...next, await addTemplateScreenshot(projectId, file, appId)];
        setSaved(next);
      }
      return next;
    });
  }

  function reorder(next: TemplateScreenshot[]) {
    const ids = next.map((shot) => shot.id);
    void run(() => reorderTemplateScreenshots(projectId, ids, appId), next);
  }

  function move(index: number, offset: -1 | 1) {
    if (!shots) return;
    const next = [...shots];
    const [moved] = next.splice(index, 1);
    next.splice(index + offset, 0, moved);
    reorder(next);
  }

  // The order a drop would make, so the list shows it while dragging.
  function dropOrder(target: DropTarget | null): TemplateScreenshot[] | null {
    if (!shots || !draggingId || !target || target.id === draggingId) {
      return null;
    }
    const byId = new Map(shots.map((shot) => [shot.id, shot]));
    return moveIdTo([...byId.keys()], draggingId, target.id, target.edge).map(
      (id) => byId.get(id) as TemplateScreenshot,
    );
  }

  function targetOf(event: DragEvent<HTMLElement>): DropTarget | null {
    const tile = (event.target as Element).closest<HTMLElement>(
      "[data-screenshot-id]",
    );
    const id = tile?.dataset.screenshotId;
    if (!tile || !id) return null;
    return {
      id,
      edge: dropEdgeAt(tile.getBoundingClientRect(), event.clientX),
    };
  }

  function endDrag() {
    setDraggingId(null);
    setDropTarget(null);
  }

  function remove(id: string) {
    if (!shots) return;
    void run(async () => {
      await removeTemplateScreenshot(projectId, id, appId);
      return shots.filter((shot) => shot.id !== id);
    });
  }

  const locked = disabled || busy;
  const shown = dropOrder(dropTarget) ?? shots;
  return (
    <fieldset className="flex min-w-0 flex-col gap-2" disabled={locked}>
      <legend className="mb-1 text-label font-medium">
        {i18nT("Screenshots")}
      </legend>
      <p className="text-caption text-muted-foreground">
        {i18nT(
          "The first one is the cover on the store card. Everyone who can install the template sees them, and changes show right away.",
        )}
      </p>
      {loaded.error !== null && saved === null ? (
        <LoadFailure
          message={i18nT("Screenshots could not be loaded: {value0}", {
            value0: loaded.error,
          })}
          onRetry={() => setAttempt((value) => value + 1)}
        />
      ) : shown === null ? (
        <SkeletonRows label={i18nT("Loading screenshots")} count={1} />
      ) : (
        <ul
          className="grid grid-cols-2 gap-2 sm:grid-cols-3"
          aria-label={i18nT("Screenshots")}
          onDragOver={(event) => {
            if (!draggingId) return;
            // Every dragover must allow the drop, or the browser refuses it.
            event.preventDefault();
            event.dataTransfer.dropEffect = "move";
            const target = targetOf(event);
            if (!target || target.id === draggingId) return;
            setDropTarget((previous) =>
              previous?.id === target.id && previous.edge === target.edge
                ? previous
                : target,
            );
          }}
          onDrop={(event) => {
            if (!draggingId) return;
            event.preventDefault();
            const next = dropOrder(dropTarget);
            endDrag();
            if (next?.some((shot, index) => shot !== shots?.[index])) {
              reorder(next);
            }
          }}
        >
          {shown.map((shot, index) => (
            <li
              key={shot.id}
              data-screenshot-id={shot.id}
              draggable={!locked}
              onDragStart={(event) => {
                setDraggingId(shot.id);
                event.dataTransfer.effectAllowed = "move";
                event.dataTransfer.setData("text/plain", shot.id);
              }}
              onDragEnd={endDrag}
              className={cn(
                "flex min-w-0 flex-col overflow-hidden rounded-md border border-border",
                !locked && "cursor-grab",
                draggingId === shot.id && "opacity-40",
              )}
            >
              <TemplateCover
                src={projectScreenshotUrl(projectId, shot.id, appId)}
                name={name}
                alt={i18nT("Screenshot {value0} of {value1}", {
                  value0: index + 1,
                  value1: name,
                })}
              />
              <div className="flex items-center justify-between border-t border-border px-1">
                <span className="px-1 text-caption text-muted-foreground">
                  {index === 0 ? i18nT("Cover") : index + 1}
                </span>
                <div className="flex items-center">
                  <IconAction
                    label={i18nT("Move earlier")}
                    size="compact"
                    disabled={locked || index === 0}
                    onClick={() => move(index, -1)}
                  >
                    <IconArrowLeft size={14} />
                  </IconAction>
                  <IconAction
                    label={i18nT("Move later")}
                    size="compact"
                    disabled={locked || index === shown.length - 1}
                    onClick={() => move(index, 1)}
                  >
                    <IconArrowRight size={14} />
                  </IconAction>
                  <IconAction
                    label={i18nT("Remove screenshot")}
                    size="compact"
                    disabled={locked}
                    onClick={() => remove(shot.id)}
                  >
                    <IconTrash size={14} />
                  </IconAction>
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
      {shots !== null && shots.length < MAX_TEMPLATE_SCREENSHOTS ? (
        <div>
          <input
            ref={input}
            type="file"
            accept={TEMPLATE_SCREENSHOT_TYPES}
            multiple
            hidden
            data-testid="template-screenshot-input"
            onChange={addFiles}
          />
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => input.current?.click()}
            disabled={locked}
          >
            {busy ? (
              <IconLoader2 size={14} className="animate-spin" />
            ) : (
              <IconPhotoPlus size={14} />
            )}
            {i18nT("Add screenshots")}
          </Button>
        </div>
      ) : null}
      <ErrorNote>{error}</ErrorNote>
    </fieldset>
  );
}
