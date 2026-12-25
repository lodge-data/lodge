import {
  IconArrowBackUp,
  IconArrowForwardUp,
  IconArrowsMaximize,
  IconEyeOff,
  IconFocusCentered,
  IconLasso,
  IconPin,
  IconRefresh,
  IconRoute,
  IconViewfinder,
  IconX,
} from "@tabler/icons-react";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { FocusTunnelMode } from "./compact-ontology-pane-types";
import { HeaderIconButton } from "./HeaderIconButton";
import type { NetworkCanvasGroupAction } from "./types";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface CompactOntologyHeaderToolsProps {
  selectedGroupNodeIds: string[];
  refitGraph: () => void;
  lassoMode: boolean;
  handleToggleLassoMode: () => void;
  graphUndoHistoryLength: number;
  handleUndoGraphChange: () => void;
  graphRedoHistoryLength: number;
  handleRedoGraphChange: () => void;
  hasActionTarget: boolean;
  handleExpandGroup: () => void;
  focusTunnelMode: FocusTunnelMode;
  handleToggleFocusTunnel: () => void;
  runCanvasGroupAction: (type: NetworkCanvasGroupAction["type"]) => void;
  handleHideGroup: () => void;
  handleIsolateGroup: () => void;
  canShowPathOnly: boolean;
  pathOnly: boolean;
  handleTogglePathOnly: () => void;
  handleClearPath: () => void;
  handleFullReset: () => void;
}

export function CompactOntologyHeaderTools({
  selectedGroupNodeIds,
  refitGraph,
  lassoMode,
  handleToggleLassoMode,
  graphUndoHistoryLength,
  handleUndoGraphChange,
  graphRedoHistoryLength,
  handleRedoGraphChange,
  hasActionTarget,
  handleExpandGroup,
  focusTunnelMode,
  handleToggleFocusTunnel,
  runCanvasGroupAction,
  handleHideGroup,
  handleIsolateGroup,
  canShowPathOnly,
  pathOnly,
  handleTogglePathOnly,
  handleClearPath,
  handleFullReset,
}: CompactOntologyHeaderToolsProps) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex w-max shrink-0 items-center gap-1">
      {selectedGroupNodeIds.length > 0 && (
        <Tooltip>
          <TooltipTrigger asChild>
            <span className="rounded border border-border bg-background px-1.5 py-0.5 text-caption tabular-nums text-muted-foreground">
              {selectedGroupNodeIds.length.toLocaleString(getActiveLocale())}
            </span>
          </TooltipTrigger>
          <TooltipContent side="bottom" sideOffset={4}>
            {i18nT("{value0} nodes selected", {
              value0:
                selectedGroupNodeIds.length.toLocaleString(getActiveLocale()),
            })}
          </TooltipContent>
        </Tooltip>
      )}
      <HeaderIconButton label={defineSourceText("Fit graph to view")} onClick={refitGraph}>
        <IconViewfinder className="size-3" />
      </HeaderIconButton>
      <HeaderIconButton
        label={
          lassoMode ? defineSourceText("Turn off lasso selection") : defineSourceText("Turn on lasso selection")
        }
        variant={lassoMode ? "secondary" : "ghost"}
        aria-pressed={lassoMode}
        onClick={handleToggleLassoMode}
      >
        <IconLasso className="size-3" />
      </HeaderIconButton>
      <HeaderIconButton
        label={defineSourceText("Undo graph change")}
        disabled={graphUndoHistoryLength === 0}
        onClick={handleUndoGraphChange}
      >
        <IconArrowBackUp className="size-3" />
      </HeaderIconButton>
      <HeaderIconButton
        label={defineSourceText("Redo graph change")}
        disabled={graphRedoHistoryLength === 0}
        onClick={handleRedoGraphChange}
      >
        <IconArrowForwardUp className="size-3" />
      </HeaderIconButton>
      <HeaderIconButton
        label={
          selectedGroupNodeIds.length > 0
            ? defineSourceText("Expand selected group one hop")
            : defineSourceText("Expand selected node one hop")
        }
        disabled={!hasActionTarget}
        onClick={handleExpandGroup}
      >
        <IconArrowsMaximize className="size-3" />
      </HeaderIconButton>
      <HeaderIconButton
        label={
          focusTunnelMode === "path"
            ? defineSourceText("Turn off focus tunnel")
            : focusTunnelMode === "one-hop"
              ? defineSourceText("Focus on current path")
              : defineSourceText("Focus on selected neighborhood")
        }
        variant={focusTunnelMode === "off" ? "ghost" : "secondary"}
        disabled={!hasActionTarget}
        onClick={handleToggleFocusTunnel}
      >
        <IconFocusCentered className="size-3" />
      </HeaderIconButton>
      <HeaderIconButton
        label={
          selectedGroupNodeIds.length > 0
            ? defineSourceText("Pin selected group")
            : defineSourceText("Pin selected node")
        }
        disabled={!hasActionTarget}
        onClick={() => runCanvasGroupAction("pin")}
      >
        <IconPin className="size-3" />
      </HeaderIconButton>
      <HeaderIconButton
        label={
          selectedGroupNodeIds.length > 0
            ? defineSourceText("Hide selected group")
            : defineSourceText("Hide selected node")
        }
        disabled={!hasActionTarget}
        onClick={handleHideGroup}
      >
        <IconEyeOff className="size-3" />
      </HeaderIconButton>
      <HeaderIconButton
        label={
          selectedGroupNodeIds.length > 0
            ? defineSourceText("Isolate selected group")
            : defineSourceText("Isolate selected node")
        }
        disabled={!hasActionTarget}
        onClick={handleIsolateGroup}
      >
        <IconFocusCentered className="size-3" />
      </HeaderIconButton>
      {canShowPathOnly && (
        <>
          <HeaderIconButton
            label={pathOnly ? defineSourceText("Show graph context") : defineSourceText("Show path only")}
            variant={pathOnly ? "secondary" : "ghost"}
            aria-pressed={pathOnly}
            onClick={handleTogglePathOnly}
          >
            <IconRoute className="size-3" />
          </HeaderIconButton>
          <HeaderIconButton label={defineSourceText("Clear path")} onClick={handleClearPath}>
            <IconX className="size-3" />
          </HeaderIconButton>
        </>
      )}
      <HeaderIconButton label={defineSourceText("Reset graph workspace")} onClick={handleFullReset}>
        <IconRefresh className="size-3" />
      </HeaderIconButton>
    </div>
  );
}
