import {
  IconArrowsDiagonal,
  IconArrowsDiagonalMinimize2,
  IconX,
} from "@tabler/icons-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Group, Panel, usePanelRef } from "react-resizable-panels";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { ResizeHandle } from "@/components/ui/resize-handle";
import { useI18n } from "@/lib/i18n";
import type { ModelRun } from "./api";
import { ModelRunConsole } from "./ModelRunConsole";
import { ModelStudioSkeleton } from "./ModelStudioSkeleton";

/** Run output is a dock, with its own scrolling and room returned to the editor when closed. */
export function ModelCodeOutput({
  children,
  open,
  onClose,
  runs,
  runsLoading = false,
  onRunChanged,
}: {
  children: ReactNode;
  open: boolean;
  onClose: () => void;
  runs: ModelRun[];
  runsLoading?: boolean;
  onRunChanged: (run: ModelRun) => void;
}) {
  const { t } = useI18n();
  const [maximized, setMaximized] = useState(false);
  const editor = usePanelRef();
  const output = usePanelRef();
  const restoredSize = useRef(30);
  const previouslyOpen = useRef(false);
  useEffect(() => {
    if (!open) {
      if (previouslyOpen.current) {
        output.current?.collapse();
        editor.current?.expand();
      }
      previouslyOpen.current = false;
      return;
    }
    previouslyOpen.current = true;
    if (maximized) {
      editor.current?.collapse();
      output.current?.resize("100%");
    } else {
      editor.current?.expand();
      output.current?.resize(`${restoredSize.current}%`);
    }
  }, [open, maximized, editor, output]);
  function resize(maximize: boolean) {
    if (maximize)
      restoredSize.current = output.current?.getSize().asPercentage ?? 30;
    setMaximized(maximize);
  }
  return (
    <Group orientation="vertical" className="min-h-0 flex-1">
      <Panel
        id="model-editor"
        minSize="25%"
        collapsible
        collapsedSize="0%"
        panelRef={editor}
      >
        {children}
      </Panel>
      <ResizeHandle
        key={open && !maximized ? "visible" : "hidden"}
        orientation="vertical"
        className={!open || maximized ? "hidden" : undefined}
      />
      <Panel
        id="model-run-output"
        panelRef={output}
        defaultSize="0%"
        collapsible
        collapsedSize="0%"
        minSize="96px"
        maxSize="100%"
      >
        {open ? (
          <section
            className="flex h-full min-h-0 flex-col"
            aria-label={t("Run output")}
            data-testid="model-output-dock"
          >
            <div className="flex h-7 shrink-0 items-center gap-1 border-b px-2 text-xs">
              <span className="min-w-0 flex-1 truncate font-medium">
                {t("Run output")}
              </span>
              <CompactIconButton
                label={
                  maximized ? t("Restore output size") : t("Maximize output")
                }
                onClick={() => resize(!maximized)}
              >
                {maximized ? (
                  <IconArrowsDiagonalMinimize2 className="h-3.5 w-3.5" />
                ) : (
                  <IconArrowsDiagonal className="h-3.5 w-3.5" />
                )}
              </CompactIconButton>
              <CompactIconButton
                label={t("Hide output")}
                onClick={() => {
                  if (!maximized)
                    restoredSize.current =
                      output.current?.getSize().asPercentage ?? 30;
                  setMaximized(false);
                  onClose();
                }}
              >
                <IconX className="h-3.5 w-3.5" />
              </CompactIconButton>
            </div>
            <div className="min-h-0 flex-1">
              {runsLoading ? <ModelStudioSkeleton tab="runs" label={t("Loading runs...")} /> : <ModelRunConsole runs={runs} onRunChanged={onRunChanged} />}
            </div>
          </section>
        ) : null}
      </Panel>
    </Group>
  );
}
