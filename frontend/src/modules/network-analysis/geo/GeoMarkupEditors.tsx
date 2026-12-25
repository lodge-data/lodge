import { IconMessage, IconTrash } from "@tabler/icons-react";
import { useState, type ReactNode } from "react";

import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { GeoAnnotation, GeoAnnotationTone } from "./annotations/types";
import { formatAreaKm2, measureRing } from "./drawing/measure";
import {
  GEO_REGION_TONES,
  type DrawnPolygon,
  type GeoRegionTone,
} from "./drawing/types";
import { zoneRing } from "./drawing/zones";
import type {
  AnnotationMarkupControls,
  DrawingMarkupControls,
} from "./GeoMarkupToolbar";
import { resolveRegionName } from "./regionName";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function AnnotationEditor({
  annotation,
  onUpdate,
  onAddComment,
  onRemove,
}: {
  annotation: GeoAnnotation | null;
  onUpdate: AnnotationMarkupControls["onUpdate"];
  onAddComment: AnnotationMarkupControls["onAddComment"];
  onRemove: AnnotationMarkupControls["onRemove"];
}) {
  const { t: i18nT } = useI18n();
  const [comment, setComment] = useState("");
  const [commentsOpen, setCommentsOpen] = useState(false);
  const [label, setLabel] = useState(annotation?.label ?? "");
  const [description, setDescription] = useState(annotation?.description ?? "");
  if (!annotation) return null;
  const commit = (tone = annotation.tone ?? "amber") =>
    onUpdate(annotation.id, { label, description, tone });

  return (
    <div className="relative flex min-w-0 items-center gap-1 border-l border-border px-1.5 text-xs">
      <div className="flex items-center gap-1">
        <input
          aria-label={i18nT("Selected annotation label")}
          value={label}
          maxLength={512}
          onChange={(event) => setLabel(event.target.value)}
          onKeyDown={(event) => event.stopPropagation()}
          onKeyUp={(event) => event.stopPropagation()}
          onBlur={() => commit()}
          className="h-7 min-w-0 flex-1 border-0 bg-transparent px-1 font-medium outline-none focus:bg-surface-hover"
        />
        <TonePicker
          value={annotation.tone ?? "amber"}
          onChange={(tone) => commit(tone)}
        />
        <ToolButton
          label={defineSourceText("Comments on {value0}", { value0: annotation.label })}
          onClick={() => setCommentsOpen((open) => !open)}
        >
          <IconMessage className="size-3.5" />
        </ToolButton>
        <ToolButton
          label={defineSourceText("Delete {value0}", { value0: annotation.label })}
          onClick={() => onRemove(annotation.id)}
          destructive
        >
          <IconTrash className="size-3.5" />
        </ToolButton>
      </div>
      {commentsOpen ? (
        <div className="absolute right-0 top-full z-50 mt-1 w-72 rounded border border-border bg-card p-2 shadow-lg">
          <textarea
            aria-label={i18nT("Selected annotation note")}
            value={description}
            maxLength={2_000}
            onChange={(event) => setDescription(event.target.value)}
            onKeyDown={(event) => event.stopPropagation()}
            onKeyUp={(event) => event.stopPropagation()}
            onBlur={() => commit()}
            className="mb-2 min-h-16 w-full resize-y border border-border bg-background px-2 py-1 text-xs outline-none focus:border-ring"
            placeholder={i18nT("Operational context")}
          />
          <div className="max-h-32 overflow-y-auto">
            {annotation.comments?.map((entry) => (
              <div
                key={entry.id}
                className="border-l-2 border-border pl-2 text-caption"
              >
                <span className="font-medium">
                  {entry.author_name ?? i18nT("Collaborator")}
                </span>{" "}
                <span>{entry.body}</span>
              </div>
            ))}
            <div className="flex gap-1">
              <input
                aria-label={i18nT("Comment on annotation")}
                value={comment}
                maxLength={2_000}
                onChange={(event) => setComment(event.target.value)}
                onKeyDown={(event) => event.stopPropagation()}
                onKeyUp={(event) => event.stopPropagation()}
                className="h-7 min-w-0 flex-1 rounded border border-border bg-background px-2 text-xs"
                placeholder={i18nT("Add comment")}
              />
              <button
                type="button"
                disabled={!comment.trim()}
                onClick={() => {
                  onAddComment(annotation.id, comment);
                  setComment("");
                }}
                className="px-2 text-caption font-medium text-primary disabled:opacity-40"
              >
                {i18nT("Post")}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export function RegionEditor({
  zone,
  drawing,
}: {
  zone: DrawnPolygon | null;
  drawing: DrawingMarkupControls;
}) {
  const { t: i18nT } = useI18n();
  const [name, setName] = useState(zone?.name ?? "");
  if (!zone) return null;

  const commitName = () => {
    const nextName = resolveRegionName(zone.name, name);
    if (nextName === zone.name && !name.trim()) {
      setName(zone.name);
      return;
    }
    drawing.onRenameZone(zone.id, nextName);
    setName(nextName);
  };

  return (
    <div className="flex min-w-0 items-center gap-1 border-l border-border px-1.5 text-xs">
      <input
        aria-label={i18nT("Region name")}
        value={name}
        maxLength={512}
        onChange={(event) => setName(event.target.value)}
        onBlur={commitName}
        onKeyDown={(event) => {
          event.stopPropagation();
          if (event.key === "Enter") event.currentTarget.blur();
          if (event.key === "Escape") {
            setName(zone.name);
            event.currentTarget.blur();
          }
        }}
        onKeyUp={(event) => event.stopPropagation()}
        className="h-7 min-w-0 flex-1 border-0 bg-transparent px-1 font-medium outline-none focus:bg-surface-hover"
      />
      <span className="shrink-0 text-caption text-muted-foreground">
        {formatAreaKm2(measureRing(zoneRing(zone)).areaKm2)}
      </span>
      <RegionTonePicker
        value={zone.tone ?? (zone.use_as_filter ? "amber" : "slate")}
        onChange={(tone) => drawing.onSetZoneTone(zone.id, tone)}
      />
      <label className="flex shrink-0 items-center gap-1 px-1 text-caption text-muted-foreground">
        <input
          type="checkbox"
          checked={zone.use_as_filter}
          onChange={() => drawing.onToggleZone(zone.id)}
        />
        {i18nT("{value0} Filter", { value0: " " })}
      </label>
      {drawing.onSelectRegion ? (
        <button
          type="button"
          disabled={drawing.pendingZoneId === zone.id}
          onClick={() => drawing.onSelectRegion?.(zone)}
          className="h-7 shrink-0 px-1.5 text-caption font-medium hover:bg-surface-hover disabled:opacity-40"
        >
          {drawing.pendingZoneId === zone.id
            ? i18nT("Selecting…")
            : i18nT("Select inside")}
        </button>
      ) : null}
      <ToolButton
        label={defineSourceText("Delete {value0}", { value0: zone.name })}
        onClick={() => drawing.onDeleteZone(zone.id)}
        destructive
      >
        <IconTrash className="size-3.5" />
      </ToolButton>
    </div>
  );
}

function RegionTonePicker({
  value,
  onChange,
}: {
  value: GeoRegionTone;
  onChange: (tone: GeoRegionTone) => void;
}) {
  const { t: i18nT } = useI18n();
  const classes: Record<GeoRegionTone, string> = {
    amber: "bg-amber-400",
    blue: "bg-sky-400",
    red: "bg-red-400",
    green: "bg-emerald-400",
    slate: "bg-slate-400",
  };
  return (
    <div className="flex gap-0.5" aria-label={i18nT("Region color")}>
      {GEO_REGION_TONES.map((tone) => (
        <button
          key={tone}
          type="button"
          aria-label={i18nT("{value0} region", { value0: tone })}
          aria-pressed={value === tone}
          onClick={() => onChange(tone)}
          className={`size-3 rounded-full border ${value === tone ? "border-foreground" : "border-transparent"} ${classes[tone]}`}
        />
      ))}
    </div>
  );
}

function TonePicker({
  value,
  onChange,
}: {
  value: GeoAnnotationTone;
  onChange: (tone: GeoAnnotationTone) => void;
}) {
  const { t: i18nT } = useI18n();
  const classes: Record<GeoAnnotationTone, string> = {
    amber: "bg-amber-400",
    blue: "bg-sky-400",
    red: "bg-red-400",
    green: "bg-emerald-400",
  };
  return (
    <div className="flex gap-0.5" aria-label={i18nT("Annotation color")}>
      {(Object.keys(classes) as GeoAnnotationTone[]).map((tone) => (
        <button
          key={tone}
          type="button"
          aria-label={i18nT("{value0} annotation", { value0: tone })}
          aria-pressed={value === tone}
          onClick={() => onChange(tone)}
          className={`size-3 rounded-full border ${value === tone ? "border-foreground" : "border-transparent"} ${classes[tone]}`}
        />
      ))}
    </div>
  );
}

export function ToolButton({
  label,
  disabled,
  pressed,
  destructive = false,
  onClick,
  children,
}: {
  label: string;
  disabled?: boolean;
  pressed?: boolean;
  destructive?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          aria-pressed={pressed}
          disabled={disabled}
          onClick={onClick}
          className={`rounded p-1 disabled:opacity-30 ${pressed ? "bg-accent text-foreground" : ""} ${destructive ? "text-muted-foreground hover:bg-destructive/10 hover:text-destructive" : "text-muted-foreground hover:bg-surface-hover hover:text-foreground"}`}
        >
          {children}
        </button>
      </TooltipTrigger>
      <TooltipContent side="bottom">{label}</TooltipContent>
    </Tooltip>
  );
}
