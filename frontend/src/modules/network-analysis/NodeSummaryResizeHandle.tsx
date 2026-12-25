import { IconArrowsDiagonal } from "@tabler/icons-react";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { useI18n } from "@/lib/i18n";
import type { useNodeSummaryResize } from "./useNodeSummaryResize";

export function NodeSummaryResizeHandle({ handleProps }: { handleProps: ReturnType<typeof useNodeSummaryResize>["handleProps"] }) {
  const { t: i18nT } = useI18n();
  const label = i18nT("Resize card: drag, or use the arrow keys");
  return <ShellTooltip label={label} className="absolute bottom-0 right-0">
    <button type="button" aria-label={label} data-testid="node-summary-resize-handle" {...handleProps}
      className="flex size-5 touch-none cursor-nwse-resize items-center justify-center bg-popover text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
      <IconArrowsDiagonal size={12} />
    </button>
  </ShellTooltip>;
}
