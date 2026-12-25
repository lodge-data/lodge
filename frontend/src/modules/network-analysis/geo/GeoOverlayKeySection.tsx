import { IconCheck } from "@tabler/icons-react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { SectionTitle } from "./GeoMapLegendSections";
import type { GeoOverlay } from "./geoOverlays";

interface GeoOverlayKeySectionProps {
  overlays: readonly GeoOverlay[];
  active: readonly string[];
  onActiveChange?: (ids: string[]) => void;
}

/**
 * Overlay rows in the map key, nearest the viewer first: a switch for each,
 * and, while it is on, the overlay's own legend. It sits on the map rather
 * than only in the style dialog because a published app has no dialog, and
 * because a colour on the ground is read against its key.
 */
export function GeoOverlayKeySection({
  overlays,
  active,
  onActiveChange,
}: GeoOverlayKeySectionProps) {
  const { t: i18nT } = useI18n();
  return (
    <>
      <SectionTitle>{i18nT("Overlays")}</SectionTitle>
      <ul className="mt-1 grid grid-cols-1 gap-1.5" data-testid="geo-legend-overlays">
        {overlays.map((overlay) => {
          const on = active.includes(overlay.id);
          const toggle = () =>
            onActiveChange?.(
              on ? active.filter((id) => id !== overlay.id) : [...active, overlay.id],
            );
          return (
            <li key={overlay.id} className="min-w-0 text-caption">
              {onActiveChange ? (
                <button
                  type="button"
                  aria-pressed={on}
                  onClick={toggle}
                  className="flex w-full min-w-0 items-center gap-1.5 rounded-sm text-left hover:text-foreground"
                  data-testid={`geo-legend-overlay-${overlay.id}`}
                >
                  <span
                    aria-hidden
                    className={cn(
                      "flex size-3 shrink-0 items-center justify-center rounded-[3px] border",
                      on ? "border-primary bg-primary text-primary-foreground" : "border-border",
                    )}
                  >
                    {on ? <IconCheck size={9} stroke={3} /> : null}
                  </span>
                  <span className="min-w-0 truncate text-foreground/90">{overlay.label}</span>
                </button>
              ) : (
                <span className="block min-w-0 truncate text-foreground/90">{overlay.label}</span>
              )}
              {on && overlay.legend ? (
                <div className="mt-1 pl-[18px]" data-testid={`geo-legend-overlay-${overlay.id}-key`}>
                  {overlay.legend.title ? (
                    <div className="text-[9px] text-muted-foreground">{overlay.legend.title}</div>
                  ) : null}
                  <ul className="mt-0.5 grid grid-cols-1 gap-0.5">
                    {overlay.legend.stops.map((stop, index) => (
                      <li
                        key={`${index}-${stop.color}`}
                        className="flex min-w-0 items-center gap-1.5"
                      >
                        <span
                          aria-hidden
                          className="h-2.5 w-3.5 shrink-0 rounded-[2px] border border-border/60"
                          style={{ backgroundColor: stop.color }}
                        />
                        <span className="min-w-0 truncate text-foreground/90">{stop.label}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </li>
          );
        })}
      </ul>
    </>
  );
}
