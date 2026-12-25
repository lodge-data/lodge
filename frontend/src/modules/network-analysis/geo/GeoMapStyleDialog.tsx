import { MAP_THEMES } from "./geoCartography";
import { cn } from "@/lib/utils";
import { selectGeoOverlayFrame, type GeoOverlay } from "./geoOverlays";
import { useEffect, useState } from "react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { defineSourceText, useI18n, type LocalizedText } from "@/lib/i18n";
import { BASEMAP_STYLE_FOR_THEME, fetchBasemapStyles, type GeoTheme } from "./geoBasemap";
import {
  GEO_PLACE_LABEL_OPTIONS,
  GEO_PLACE_LABEL_SIZES,
  type GeoPlaceLabelSize,
  type GeoPlaceLabels,
} from "./geoMapStyle";
import {
  THUMBNAIL_HEIGHT,
  THUMBNAIL_WIDTH,
  renderStyleThumbnail,
  thumbnailCamera,
  type ThumbnailCamera,
} from "./geoStyleThumbnail";

interface GeoMapStyleDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string;
  theme: GeoTheme;
  /** A configured style name, or null to follow the app theme. */
  basemapStyle: string | null;
  onBasemapStyleChange: (style: string | null) => void;
  placeLabels: GeoPlaceLabels;
  onPlaceLabelsChange: (labels: GeoPlaceLabels) => void;
  /** The deployment's overlays and the project's own; an empty list hides
   *  the section. */
  overlayCatalogue: readonly GeoOverlay[];
  activeOverlays: readonly string[];
  onOverlaysChange: (ids: string[]) => void;
  placeLabelSize: GeoPlaceLabelSize;
  onPlaceLabelSizeChange: (size: GeoPlaceLabelSize) => void;
  /** Where the pane is looking; every thumbnail is rendered there. */
  camera: Partial<ThumbnailCamera> | null;
}

/** A configured name as a title: ``osm-bright`` reads "Osm Bright". */
function styleTitle(style: string): string {
  return style.replace(/^lodge:/, "")
    .split(/[-_]/)
    .filter(Boolean)
    .map((word) => word[0]!.toUpperCase() + word.slice(1))
    .join(" ");
}

const LABEL_OPTION_NAMES: Record<GeoPlaceLabels, LocalizedText> = {
  hidden: defineSourceText("Hidden"),
  quiet: defineSourceText("Quiet"),
  normal: defineSourceText("Normal"),
};

const LABEL_SIZE_NAMES: Record<GeoPlaceLabelSize, LocalizedText> = {
  small: defineSourceText("Small"),
  normal: defineSourceText("Normal"),
  large: defineSourceText("Large"),
};

interface StyleChoice {
  style: string;
  /** A rendered picture of the style: undefined while rendering, null when it
   *  could not be drawn (the card then shows the name over a plain block). */
  thumbnail: string | null | undefined;
}

/** Every configured style, each with a real render at the camera, arriving
 *  one by one as they are painted. The catalogue is not cached (the
 *  deployment can change); the renders are, in ``renderStyleThumbnail``. */
function useStyleChoices(
  projectId: string,
  theme: GeoTheme,
  camera: ThumbnailCamera,
  open: boolean,
): StyleChoice[] | null {
  const [choices, setChoices] = useState<{ key: string; list: StyleChoice[] } | null>(null);
  const key = `${projectId}|${theme}|${camera.longitude}|${camera.latitude}|${camera.zoom}`;
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void (async () => {
      const catalog = await fetchBasemapStyles(projectId, { signal: controller.signal });
      if (controller.signal.aborted) return;
      // The theme's style first: it fills both the first card and "Follow
      // app theme", which is what most operators are looking at.
      const themeStyle = BASEMAP_STYLE_FOR_THEME[theme];
      const styles = [
        ...catalog.filter((style) => style === themeStyle),
        ...(catalog.includes(themeStyle) ? MAP_THEMES : []),
        ...catalog.filter((style) => style !== themeStyle),
      ];
      setChoices({ key, list: styles.map((style) => ({ style, thumbnail: undefined })) });
      for (const style of styles) {
        const thumbnail = await renderStyleThumbnail(projectId, style, theme, camera);
        if (controller.signal.aborted) return;
        setChoices((current) =>
          current && current.key === key
            ? {
                key,
                list: current.list.map((choice) =>
                  choice.style === style ? { style, thumbnail } : choice,
                ),
              }
            : current,
        );
      }
    })().catch(() => {
      if (!controller.signal.aborted) setChoices({ key, list: [] });
    });
    return () => controller.abort();
    // ``camera`` is already folded into ``key``.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, open, projectId, theme]);
  return choices?.key === key ? choices.list : null;
}

/** Radar frames are same-day, so the clock time is the whole answer. */
const FRAME_TIME_FORMAT = { timeStyle: "short" } as const;

export function GeoMapStyleDialog({
  open,
  onOpenChange,
  projectId,
  theme,
  basemapStyle,
  onBasemapStyleChange,
  placeLabels,
  onPlaceLabelsChange,
  placeLabelSize,
  onPlaceLabelSizeChange,
  overlayCatalogue,
  activeOverlays,
  onOverlaysChange,
  camera,
}: GeoMapStyleDialogProps) {
  const { t: i18nT, formatDateTime } = useI18n();
  const thumbCamera = thumbnailCamera(camera);
  const choices = useStyleChoices(projectId, theme, thumbCamera, open);
  const themeStyle = BASEMAP_STYLE_FOR_THEME[theme];
  const themeThumbnail = choices?.find((choice) => choice.style === themeStyle)?.thumbnail;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl gap-3 p-4" data-testid="geo-map-style-dialog">
        <DialogHeader className="space-y-0.5">
          <DialogTitle className="text-sm">{i18nT("Map style")}</DialogTitle>
          <DialogDescription className="text-xs">
            {i18nT("The ground the data is drawn on, shown at the map's current view. Themes come from this deployment's configured cartography.")}
          </DialogDescription>
        </DialogHeader>

        <fieldset className="min-w-0">
          <legend className="mb-1.5 text-caption uppercase tracking-wide text-muted-foreground">
            {i18nT("Theme")}
          </legend>
          {choices === null ? (
            <p className="text-xs text-muted-foreground">{i18nT("Loading styles...")}</p>
          ) : (
            <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
              <StyleCard
                label={i18nT("Follow app theme")}
                sublabel={styleTitle(themeStyle)}
                thumbnail={themeThumbnail}
                selected={basemapStyle === null}
                onSelect={() => onBasemapStyleChange(null)}
                testId="geo-map-style-theme"
              />
              {choices.map((choice) => (
                <StyleCard
                  key={choice.style}
                  label={styleTitle(choice.style)}
                  thumbnail={choice.thumbnail}
                  selected={basemapStyle === choice.style}
                  onSelect={() => onBasemapStyleChange(choice.style)}
                  testId={`geo-map-style-${choice.style}`}
                />
              ))}
            </div>
          )}
        </fieldset>

        <div className="grid gap-3 sm:grid-cols-2">
          <ChoiceRow
            legend={i18nT("Labels")}
            options={GEO_PLACE_LABEL_OPTIONS}
            value={placeLabels}
            name={(option) => i18nT(LABEL_OPTION_NAMES[option])}
            onSelect={onPlaceLabelsChange}
            testId="geo-place-labels"
          />
          <ChoiceRow
            legend={i18nT("Label size")}
            options={GEO_PLACE_LABEL_SIZES}
            value={placeLabelSize}
            name={(option) => i18nT(LABEL_SIZE_NAMES[option])}
            onSelect={onPlaceLabelSizeChange}
            testId="geo-place-label-size"
            disabled={placeLabels === "hidden"}
          />
        </div>
        {overlayCatalogue.length > 0 ? (
          <fieldset className="min-w-0">
            <legend className="mb-1.5 text-caption uppercase tracking-wide text-muted-foreground">
              {i18nT("Overlays")}
            </legend>
            <div className="grid gap-2 sm:grid-cols-2">
              {overlayCatalogue.map((overlay) => {
                const on = activeOverlays.includes(overlay.id);
                const latest =
                  overlay.kind === "tiles" ? selectGeoOverlayFrame(overlay.frames, null) : null;
                return (
                  <button
                    key={overlay.id}
                    type="button"
                    aria-pressed={on}
                    data-testid={`geo-overlay-${overlay.id}`}
                    onClick={() =>
                      onOverlaysChange(
                        on
                          ? activeOverlays.filter((id) => id !== overlay.id)
                          : [...activeOverlays, overlay.id],
                      )
                    }
                    className={cn(
                      "rounded-md border px-2.5 py-2 text-left text-xs transition-colors",
                      on ? "selection-glass" : "border-border hover:bg-surface-hover",
                    )}
                  >
                    <span className="block font-medium">{overlay.label}</span>
                    <span className="block text-caption text-muted-foreground">
                      {overlay.kind === "image"
                        ? i18nT("Project overlay")
                        : latest
                        ? i18nT("Latest frame {value0}", {
                            value0: formatDateTime(
                              latest.time * 1000,
                              FRAME_TIME_FORMAT,
                            ),
                          })
                        : i18nT("No frames available")}
                    </span>
                  </button>
                );
              })}
            </div>
          </fieldset>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function ChoiceRow<T extends string>({
  legend,
  options,
  value,
  name,
  onSelect,
  testId,
  disabled = false,
}: {
  legend: string;
  options: readonly T[];
  value: T;
  name: (option: T) => string;
  onSelect: (option: T) => void;
  testId: string;
  disabled?: boolean;
}) {
  return (
    <fieldset className="min-w-0" disabled={disabled}>
      <legend className="mb-1.5 text-caption uppercase tracking-wide text-muted-foreground">
        {legend}
      </legend>
      <div role="radiogroup" className="flex gap-1" data-testid={testId}>
        {options.map((option) => {
          const active = option === value;
          return (
            <button
              key={option}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => onSelect(option)}
              className={
                active
                  ? "flex-1 rounded border selection-glass px-1.5 py-1 text-caption font-medium text-foreground"
                  : "flex-1 rounded border border-border px-1.5 py-1 text-caption text-muted-foreground hover:bg-surface-hover hover:text-foreground disabled:opacity-50"
              }
            >
              {name(option)}
            </button>
          );
        })}
      </div>
    </fieldset>
  );
}

function StyleCard({
  label,
  sublabel,
  thumbnail,
  selected,
  onSelect,
  testId,
}: {
  label: string;
  sublabel?: string;
  thumbnail: string | null | undefined;
  selected: boolean;
  onSelect: () => void;
  testId: string;
}) {
  const { t: i18nT } = useI18n();
  const placeholder = thumbnail === undefined ? i18nT("Rendering...") : "";
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      data-testid={testId}
      onClick={onSelect}
      className={
        selected
          ? "flex flex-col gap-1 rounded border selection-glass p-1 text-left"
          : "flex flex-col gap-1 rounded border border-border p-1 text-left hover:border-foreground/40"
      }
    >
      {thumbnail ? (
        <img
          src={thumbnail}
          alt=""
          width={THUMBNAIL_WIDTH}
          height={THUMBNAIL_HEIGHT}
          className="aspect-[8/5] w-full rounded-sm object-cover"
        />
      ) : (
        <div
          aria-hidden
          className="flex aspect-[8/5] w-full items-center justify-center rounded-sm bg-muted text-caption text-muted-foreground"
        >
          {placeholder}
        </div>
      )}
      <span className="truncate text-caption font-medium text-foreground">{label}</span>
      {sublabel ? (
        <span className="truncate text-caption text-muted-foreground">{sublabel}</span>
      ) : null}
    </button>
  );
}
