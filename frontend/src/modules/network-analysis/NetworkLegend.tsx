import { IconChevronDown, IconChevronUp, IconX } from "@tabler/icons-react";
import { memo, useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { drawShape, shapeForKey } from "./network-shape-utils";
import type { LegendEntry, ShapeMode } from "./types";
import { useI18n } from "@/lib/i18n";

interface NetworkLegendProps {
  entries: LegendEntry[];
  shapeMode: ShapeMode;
  spotlightKeys: Set<string>;
  onToggleSpotlight: (key: string) => void;
  onClearSpotlight: () => void;
}

const ShapeSwatch = memo(function ShapeSwatch({
  shape,
  color,
  size = 12,
}: {
  shape: string;
  color: string;
  size?: number;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    const px = (size + 2) * 2;
    canvas.width = px * dpr;
    canvas.height = px * dpr;
    canvas.style.width = `${px}px`;
    canvas.style.height = `${px}px`;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, px, px);
    ctx.fillStyle = color;
    drawShape(ctx, shape, px / 2, px / 2, size / 2);
  }, [shape, color, size]);
  return <canvas ref={ref} />;
});

export function NetworkLegend({
  entries,
  shapeMode,
  spotlightKeys,
  onToggleSpotlight,
  onClearSpotlight,
}: NetworkLegendProps) {
  const { t: i18nT } = useI18n();
  const [collapsed, setCollapsed] = useState(false);

  if (entries.length === 0) return null;

  const hasSpotlight = spotlightKeys.size > 0;

  return (
    <div className="pointer-events-auto absolute right-3 top-3 z-10 w-56 overflow-hidden rounded-md border border-border bg-card/95 text-xs shadow-lg backdrop-blur">
      <div className="flex items-center justify-between border-b border-border px-2 py-1.5">
        <span className="font-medium text-foreground">
          {i18nT("Legend")}
          <span className="ml-1 text-caption text-muted-foreground">
            ({entries.length})
          </span>
        </span>
        <div className="flex items-center gap-1">
          {hasSpotlight && (
            <button
              onClick={onClearSpotlight}
              title={i18nT("Clear spotlight")}
              className="rounded p-0.5 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
            >
              <IconX size={12} />
            </button>
          )}
          <button
            onClick={() => setCollapsed((v) => !v)}
            className="rounded p-0.5 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
          >
            {collapsed ? (
              <IconChevronDown size={12} />
            ) : (
              <IconChevronUp size={12} />
            )}
          </button>
        </div>
      </div>
      {!collapsed && (
        <ul className="max-h-64 overflow-y-auto py-1">
          {entries.map((entry) => {
            const active = spotlightKeys.has(entry.key);
            const shape =
              shapeMode === "entity_type" ? shapeForKey(entry.key) : "circle";
            return (
              <li key={entry.key}>
                <button
                  onClick={() => onToggleSpotlight(entry.key)}
                  className={cn(
                    "flex w-full items-center gap-2 px-2 py-1 text-left transition-colors",
                    active
                      ? "bg-accent text-foreground"
                      : hasSpotlight
                        ? "text-muted-foreground hover:bg-surface-hover"
                        : "text-foreground hover:bg-surface-hover",
                  )}
                >
                  <span className="flex h-4 w-4 shrink-0 items-center justify-center">
                    <ShapeSwatch shape={shape} color={entry.color} />
                  </span>
                  <span className="flex-1 truncate capitalize">
                    {entry.label}
                  </span>
                  <span className="text-caption text-muted-foreground">
                    {entry.count}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
