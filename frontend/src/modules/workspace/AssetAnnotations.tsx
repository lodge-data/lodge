import { useRef, useState } from "react";
import { IconNote } from "@tabler/icons-react";
import { toast } from "sonner";
import {
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
} from "@/components/ui/hover-card";
import { useI18n } from "@/lib/i18n";
import { AssetNoteEditor } from "@/modules/notes/AssetNoteEditor";
import {
  createAssetTag,
  deleteAssetTagByLabel,
  type AssetKind,
  type AssetTagView,
} from "./api";
import { TagChip, TagDot } from "./TagChip";
import { TagEditor } from "./TagEditor";

/** Dots shown in the collapsed form before the rest become a "+N" count. */
const MAX_DOTS = 5;

export interface AssetAnnotationPatch {
  tags?: AssetTagView[];
  note?: string | null;
}

/** An asset's tags plus a button that shows its whole note, on hover or on
 * click for keyboard and touch. With ``maxTags`` (single-line rows), the
 * tags past the cap are counted on the button and listed in its card, so
 * none is dropped; ``maxTags={0}`` is the collapsed form, a colored dot per
 * tag (up to MAX_DOTS, then a count) and the note icon. ``singleLine``
 * keeps the chips on one line for fixed-height rows; each chip's and dot's
 * full label is its tooltip. */
export function AssetAnnotationSummary({
  name,
  tags,
  note,
  maxTags,
  singleLine = false,
  tabIndex,
}: {
  name: string;
  tags: AssetTagView[];
  note: string | null | undefined;
  maxTags?: number;
  singleLine?: boolean;
  /** -1 inside grids whose rows own keyboard focus. */
  tabIndex?: number;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  // Hover cards also open on focus, and a dialog autofocuses its first
  // button, which put the note over the contract form on open. Only a
  // pointer over the button (or a click) opens it.
  const pointerOver = useRef(false);
  const shown = maxTags === undefined ? tags : tags.slice(0, maxTags);
  const hidden = tags.slice(shown.length);
  if (tags.length === 0 && !note) return null;
  return (
    <span
      className={`flex min-w-0 items-center gap-1 ${singleLine ? "" : "flex-wrap"}`}
    >
      {shown.length > 0 ? (
        <span
          className={`flex min-w-0 gap-1 ${singleLine ? "overflow-hidden" : "flex-wrap"}`}
        >
          {shown.map((tag) => (
            <TagChip key={tag.label} tag={tag} compact />
          ))}
        </span>
      ) : null}
      {note || hidden.length > 0 ? (
        <HoverCard
          openDelay={150}
          open={open}
          onOpenChange={(next) => {
            if (next && !pointerOver.current) return;
            setOpen(next);
          }}
        >
          <HoverCardTrigger asChild>
            <button
              type="button"
              aria-label={
                note
                  ? i18nT("Note on {value0}", { value0: name })
                  : i18nT("All tags on {value0}", { value0: name })
              }
              className="inline-flex shrink-0 items-center gap-0.5 rounded p-0.5 text-caption text-muted-foreground hover:text-foreground"
              aria-expanded={open}
              tabIndex={tabIndex}
              onPointerEnter={() => {
                pointerOver.current = true;
              }}
              onPointerLeave={() => {
                pointerOver.current = false;
              }}
              onClick={(event) => {
                // Rows open or select on click; this toggles the card instead.
                event.stopPropagation();
                setOpen((current) => !current);
              }}
              data-testid="asset-note-hover"
            >
              {hidden.length > 0 && shown.length === 0 ? (
                <>
                  <span className="flex items-center gap-0.5 px-0.5">
                    {hidden.slice(0, MAX_DOTS).map((tag) => (
                      <TagDot key={tag.label} tag={tag} />
                    ))}
                  </span>
                  {hidden.length > MAX_DOTS ? (
                    <span>
                      {i18nT("+{value0}", { value0: hidden.length - MAX_DOTS })}
                    </span>
                  ) : null}
                </>
              ) : hidden.length > 0 ? (
                <span>{i18nT("+{value0}", { value0: hidden.length })}</span>
              ) : null}
              {note ? <IconNote className="h-3.5 w-3.5" /> : null}
            </button>
          </HoverCardTrigger>
          <HoverCardContent
            align="start"
            className="max-h-80 w-96 space-y-2 overflow-y-auto text-xs"
          >
            {hidden.length > 0 ? (
              <span className="flex flex-wrap gap-1">
                {hidden.map((tag) => (
                  <TagChip key={tag.label} tag={tag} compact />
                ))}
              </span>
            ) : null}
            {note ? (
              <p className="whitespace-pre-wrap break-words">{note}</p>
            ) : null}
          </HoverCardContent>
        </HoverCard>
      ) : null}
    </span>
  );
}

function byLabel(tags: AssetTagView[]): AssetTagView[] {
  return [...tags].sort((a, b) => a.label.localeCompare(b.label));
}

/** Add and remove tags and edit the note for one asset. Each saved change is
 * reported as a patch so the listing can update without a full refetch. */
export function AssetAnnotationEditor({
  projectId,
  kind,
  assetId,
  tags,
  onChanged,
}: {
  projectId: string;
  kind: AssetKind;
  assetId: string;
  tags: AssetTagView[];
  onChanged: (patch: AssetAnnotationPatch) => void;
}) {
  const { t: i18nT } = useI18n();

  const add = async (label: string, color?: string) => {
    try {
      // The server gives the tag the color its label already has.
      const created = await createAssetTag(projectId, {
        asset_kind: kind,
        asset_id: assetId,
        label,
        color,
      });
      onChanged({ tags: byLabel([...tags, { label, color: created.color }]) });
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to add tag"),
      );
    }
  };

  const remove = async (label: string) => {
    try {
      await deleteAssetTagByLabel(projectId, kind, assetId, label);
      onChanged({ tags: tags.filter((tag) => tag.label !== label) });
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to remove tag"),
      );
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-1">
        {tags.map((tag) => (
          <TagChip
            key={tag.label}
            tag={tag}
            compact
            onRemove={() => void remove(tag.label)}
          />
        ))}
        <TagEditor
          projectId={projectId}
          existingLabels={tags.map((tag) => tag.label)}
          onAdd={add}
          compact
        />
      </div>
      <AssetNoteEditor
        projectId={projectId}
        assetKind={kind}
        assetId={assetId}
        onChange={(body) => onChanged({ note: body?.trim() ? body : null })}
        bare
      />
    </div>
  );
}
