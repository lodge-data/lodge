import { defineSourceText } from "@/lib/i18n";
import {
  IconAdjustmentsHorizontal,
  IconPalette,
  IconPencil,
} from "@tabler/icons-react";
import { Popover as PopoverPrimitive } from "radix-ui";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";

export interface NetworkControlSlots {
  filter: HTMLDivElement | null;
  legend: HTMLDivElement | null;
  region: HTMLDivElement | null;
}

interface NetworkPaneControlsProps {
  showFilters: boolean;
  showLegend: boolean;
  /** Names the legend control: "Color and legend", or "Node size" when the
   *  host shows only the size toggle inside it. */
  legendLabel?: string;
  showRegions: boolean;
  filterOpen: boolean;
  onFilterOpenChange: (open: boolean) => void;
  onSlotChange: (
    key: keyof NetworkControlSlots,
    slot: HTMLDivElement | null,
  ) => void;
}

/** Discrete pane controls placed directly in the existing compact header. */
export function NetworkPaneControls({
  showFilters,
  showLegend,
  legendLabel = defineSourceText("Color and legend"),
  showRegions,
  filterOpen,
  onFilterOpenChange,
  onSlotChange,
}: NetworkPaneControlsProps) {
  const filterRef = useCallback(
    (node: HTMLDivElement | null) => onSlotChange("filter", node),
    [onSlotChange],
  );
  const legendRef = useCallback(
    (node: HTMLDivElement | null) => onSlotChange("legend", node),
    [onSlotChange],
  );
  const regionRef = useCallback(
    (node: HTMLDivElement | null) => onSlotChange("region", node),
    [onSlotChange],
  );

  return (
    <div className="flex shrink-0 items-center gap-0.5">
      {showFilters ? (
        <Control
          label={defineSourceText("Filters")}
          icon={<IconAdjustmentsHorizontal className="size-3.5" />}
          open={filterOpen}
          onOpenChange={onFilterOpenChange}
          slotRef={filterRef}
        />
      ) : null}
      {showLegend ? (
        <Control
          label={legendLabel}
          icon={<IconPalette className="size-3.5" />}
          slotRef={legendRef}
        />
      ) : null}
      {showRegions ? (
        <Control
          label={defineSourceText("Region results")}
          icon={<IconPencil className="size-3.5" />}
          slotRef={regionRef}
        />
      ) : null}
    </div>
  );
}

// A nested popover/select inside the panel portals its own content to
// document.body, so Radix reads it as "outside" the panel content and
// dismisses the panel -- detaching the nested trigger and re-anchoring the
// nested panel to a zero rect at the viewport corner. Dismissal has two
// independent channels: pointer interactions AND focus movement (opening a
// nested popover auto-focuses its portaled content, which fires
// focus-outside even though the triggering click was inside). Guard both;
// a genuine outside click still closes every layer.
function keepOpenInsidePopperContent(event: {
  target: EventTarget | null;
  preventDefault: () => void;
}) {
  const target = event.target as Element | null;
  if (target?.closest?.("[data-radix-popper-content-wrapper]")) {
    event.preventDefault();
  }
}

function Control({
  label,
  icon,
  open,
  onOpenChange,
  slotRef,
}: {
  label: string;
  icon: ReactNode;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  slotRef: (node: HTMLDivElement | null) => void;
}) {
  // The portal target is a stable DETACHED element rather than a
  // force-mounted popover body. forceMount kept an unpositioned, zero-height
  // Radix wrapper in the document from the first frame; whenever the popover
  // opened before floating-ui measured its trigger (embed frames replay
  // queued show_filters_panel commands synchronously, and every
  // networkEmbedConfigure remounts the pane), the panel rendered at the
  // viewport's top-left corner. The detached node gives the panel portals a
  // home at all times, and the popover content only exists once Radix has a
  // position for it.
  const [slot] = useState(() => {
    const node = document.createElement("div");
    node.className = "min-h-8";
    return node;
  });
  useEffect(() => {
    slotRef(slot);
    return () => slotRef(null);
  }, [slot, slotRef]);
  const adoptSlot = useCallback(
    (host: HTMLDivElement | null) => {
      if (host && slot.parentElement !== host) host.appendChild(slot);
    },
    [slot],
  );
  return (
    <PopoverPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <Tooltip>
        <TooltipTrigger asChild>
          <PopoverPrimitive.Trigger asChild>
            <button
              type="button"
              aria-label={label}
              className="rounded p-1 text-muted-foreground hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {icon}
            </button>
          </PopoverPrimitive.Trigger>
        </TooltipTrigger>
        <TooltipContent side="bottom">{label}</TooltipContent>
      </Tooltip>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          align="start"
          sideOffset={5}
          collisionPadding={8}
          onInteractOutside={keepOpenInsidePopperContent}
          onFocusOutside={keepOpenInsidePopperContent}
          className="z-50 max-h-[min(72vh,42rem)] w-[18rem] overflow-y-auto rounded-md border border-border bg-card text-card-foreground shadow-lg outline-none"
        >
          <div ref={adoptSlot} />
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  );
}
