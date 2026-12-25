import {
  IconChartBubble,
  IconFlame,
  IconMap2,
  IconPointFilled,
} from "@tabler/icons-react";
import { Popover as PopoverPrimitive } from "radix-ui";

import { HeaderIconButton } from "../HeaderIconButton";
import {
  GEO_MAP_MODE_ORDER,
  GEO_MAP_MODES,
  type GeoMapMode,
} from "./geoMapMode";
import { GEO_REGION_LEVELS, type GeoRegionLevel } from "./geoRegions";
import { defineSourceText, useI18n, type LocalizedText } from "@/lib/i18n";

const MODE_ICON: Record<GeoMapMode, typeof IconPointFilled> = {
  points: IconPointFilled,
  clusters: IconChartBubble,
  heat: IconFlame,
  regions: IconMap2,
};

const REGION_LEVEL_NAMES: Record<GeoRegionLevel, { label: LocalizedText; hint: LocalizedText }> = {
  auto: {
    label: defineSourceText("Auto"),
    hint: defineSourceText("Countries when zoomed out, states when zoomed in"),
  },
  mixed: {
    label: defineSourceText("Mixed"),
    hint: defineSourceText("States for the countries holding most entities, countries elsewhere"),
  },
  country: { label: defineSourceText("Countries"), hint: defineSourceText("Every entity by country") },
  state: {
    label: defineSourceText("States"),
    hint: defineSourceText("Every entity by state or province"),
  },
};

/** The regions mode's settings, shown in the popover under its button. The
 *  readings (ramp, counts) are in the map key. Absent when the pane does not
 *  draw regions. */
export interface GeoRegionsControl {
  level: GeoRegionLevel;
  onLevelChange: (level: GeoRegionLevel) => void;
  /** Write each filled region's count on it. */
  showCounts: boolean;
  onShowCountsChange: (show: boolean) => void;
}

export interface GeoMapModeControlProps {
  value: GeoMapMode;
  onChange: (mode: GeoMapMode) => void;
  regions?: GeoRegionsControl;
}

/**
 * How the map draws its entities, as four icon-only buttons in the pane
 * header. The regions button is also the way into that mode's settings: a
 * click selects the mode and opens them, like the colour control does, so a
 * mode with choices never needs a second place to make them.
 *
 * Buttons rather than a select: an operator switches between them repeatedly
 * while reading one region, so a menu would put two clicks on the
 * most-repeated gesture on the pane. The active one is marked with
 * ``aria-pressed`` as well as with the accent, because "which mode am I in"
 * must not be a colour-only fact.
 */
export function GeoMapModeControl({ value, onChange, regions }: GeoMapModeControlProps) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="flex shrink-0 items-center gap-0.5"
      role="group"
      aria-label={i18nT("Map display")}
      data-testid="geo-map-mode-control"
    >
      {GEO_MAP_MODE_ORDER.map((mode) => {
        const spec = GEO_MAP_MODES[mode];
        const Icon = MODE_ICON[mode];
        const active = value === mode;
        const button = (
          <HeaderIconButton
            key={mode}
            label={defineSourceText("{value0}: {value1}", { value0: i18nT(spec.label), value1: i18nT(spec.hint) })}
            variant={active ? "secondary" : "ghost"}
            aria-pressed={active}
            data-testid={`geo-map-mode-${mode}`}
            onClick={() => onChange(mode)}
          >
            <Icon className="h-3.5 w-3.5" />
          </HeaderIconButton>
        );
        if (mode !== "regions" || !regions) return button;
        return (
          // Uncontrolled, with the button as the trigger: a click selects the
          // mode (the button's own handler) and Radix toggles the popover, so
          // the same button opens and closes it, like the colour control.
          <PopoverPrimitive.Root key={mode}>
            <PopoverPrimitive.Trigger asChild>{button}</PopoverPrimitive.Trigger>
            <PopoverPrimitive.Portal>
              <PopoverPrimitive.Content
                align="end"
                sideOffset={5}
                collisionPadding={8}
                className="z-50 w-[16rem] rounded-md border border-border bg-card p-2 text-card-foreground shadow-lg outline-none"
                data-testid="geo-regions-settings"
              >
                <RegionsSettings regions={regions} />
              </PopoverPrimitive.Content>
            </PopoverPrimitive.Portal>
          </PopoverPrimitive.Root>
        );
      })}
    </div>
  );
}

function RegionsSettings({ regions }: { regions: GeoRegionsControl }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex flex-col gap-1.5">
      <div className="text-caption uppercase tracking-wide text-muted-foreground">
        {i18nT("Fill by")}
      </div>
      <div role="radiogroup" aria-label={i18nT("Region level")} className="flex flex-col gap-0.5">
        {GEO_REGION_LEVELS.map((level) => {
          const active = level === regions.level;
          const names = REGION_LEVEL_NAMES[level];
          return (
            <button
              key={level}
              type="button"
              role="radio"
              aria-checked={active}
              data-testid={`geo-region-level-${level}`}
              onClick={() => regions.onLevelChange(level)}
              className={
                active
                  ? "rounded border selection-glass px-1.5 py-1 text-left"
                  : "rounded border border-transparent px-1.5 py-1 text-left hover:bg-surface-hover"
              }
            >
              <span className={active ? "block text-caption font-medium text-primary" : "block text-caption text-foreground"}>
                {i18nT(names.label)}
              </span>
              <span className="block text-caption text-muted-foreground">{i18nT(names.hint)}</span>
            </button>
          );
        })}
      </div>
      <button
        type="button"
        aria-pressed={regions.showCounts}
        data-testid="geo-region-counts-toggle"
        onClick={() => regions.onShowCountsChange(!regions.showCounts)}
        className={
          regions.showCounts
            ? "mt-1 rounded border selection-glass px-1.5 py-1 text-left text-caption font-medium text-foreground"
            : "mt-1 rounded border border-border px-1.5 py-1 text-left text-caption text-muted-foreground hover:bg-surface-hover hover:text-foreground"
        }
      >
        {i18nT("Show counts on the map")}
      </button>
      <p className="mt-1 text-caption text-muted-foreground">
        {i18nT("Click a region to select its entities. Boundaries: Natural Earth.")}
      </p>
    </div>
  );
}
