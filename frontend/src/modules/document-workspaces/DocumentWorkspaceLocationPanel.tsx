import { IconX } from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useLocatorTarget } from "@/modules/lineage/useLocatorTarget";
import { usePickMode } from "@/modules/lineage/usePickMode";
import { DocumentWorkspaceLogo } from "@/modules/workspace/runtimeLogos";
import { getDocumentWorkspace } from "./api";
import { splitDocumentWorkspaceParagraphs } from "./documentWorkspaceLocations";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface DocumentWorkspaceLocationPanelProps {
  workspaceId: string;
}

export function DocumentWorkspaceLocationPanel({
  workspaceId,
}: DocumentWorkspaceLocationPanelProps) {
  const { t: i18nT } = useI18n();
  const pickMode = usePickMode("document_workspace", workspaceId);
  const target = useLocatorTarget("document_workspace");
  const targetKey = target ? JSON.stringify(target) : null;
  const [dismissedTargetKey, setDismissedTargetKey] = useState<string | null>(
    null,
  );
  const shouldRender = Boolean(
    pickMode || (target && targetKey !== dismissedTargetKey),
  );
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!shouldRender) return;
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      setText(null);
      setError(null);
    });
    getDocumentWorkspace(workspaceId)
      .then((workspace) => {
        if (cancelled) return;
        setText(workspace.materialized_text ?? "");
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(
          err instanceof Error ? err.message : defineSourceText("Failed to load workspace text"),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [shouldRender, workspaceId]);

  const paragraphs = useMemo(
    () => (text === null ? null : splitDocumentWorkspaceParagraphs(text)),
    [text],
  );

  useEffect(() => {
    if (!target || !paragraphs) return;
    const paragraphId = target.paragraph_id;
    if (typeof paragraphId !== "number" || !Number.isFinite(paragraphId)) {
      return;
    }
    const container = containerRef.current;
    if (!container) return;
    const el = container.querySelector<HTMLElement>(
      `[data-workspace-paragraph-id="${paragraphId}"]`,
    );
    if (!el) return;
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    el.classList.add("lineage-flash");
    const handle = window.setTimeout(() => {
      el.classList.remove("lineage-flash");
    }, 1800);
    return () => {
      window.clearTimeout(handle);
      el.classList.remove("lineage-flash");
    };
  }, [target, paragraphs]);

  if (!shouldRender) return null;

  const targetParagraph =
    target && typeof target.paragraph_id === "number"
      ? target.paragraph_id
      : null;

  return (
    <aside
      className="flex w-80 shrink-0 flex-col border-l border-border bg-background"
      data-testid="document-workspace-location-panel"
    >
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <DocumentWorkspaceLogo className="h-4 w-5 shrink-0" />
          <div className="min-w-0">
            <div className="truncate text-sm font-medium">
              {pickMode ? i18nT("Pick cited text") : i18nT("Cited text")}
            </div>
            <div className="truncate text-xs text-muted-foreground">
              {i18nT("Document workspace")}
            </div>
          </div>
        </div>
        {pickMode ? (
          <Button
            size="icon"
            variant="ghost"
            onClick={pickMode.cancel}
            data-testid="document-workspace-pick-cancel"
            aria-label={i18nT("Cancel location pick")}
          >
            <IconX className="size-4" />
          </Button>
        ) : targetKey ? (
          <Button
            size="icon"
            variant="ghost"
            onClick={() => setDismissedTargetKey(targetKey)}
            data-testid="document-workspace-location-dismiss"
            aria-label={i18nT("Dismiss cited location")}
          >
            <IconX className="size-4" />
          </Button>
        ) : null}
      </div>
      <div
        ref={containerRef}
        className="min-h-0 flex-1 space-y-2 overflow-auto p-3"
      >
        {error ? (
          <p
            className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive"
            role="alert"
          >
            {error}
          </p>
        ) : null}
        {!error && paragraphs === null ? (
          <p className="px-1 py-2 text-sm text-muted-foreground">
            {i18nT("Loading workspace text...")}
          </p>
        ) : null}
        {!error && paragraphs && paragraphs.length === 0 ? (
          <p className="rounded border border-border bg-muted/30 px-3 py-2 text-sm text-muted-foreground">
            {i18nT("No indexed document text is available yet.")}
          </p>
        ) : null}
        {paragraphs?.map((paragraph) => {
          const active = targetParagraph === paragraph.index;
          const interactive = Boolean(pickMode);
          return (
            <div
              key={paragraph.index}
              data-testid="document-workspace-paragraph"
              data-workspace-paragraph-id={paragraph.index}
              role={interactive ? "button" : undefined}
              tabIndex={interactive ? 0 : undefined}
              className={cn(
                "rounded border border-border bg-muted/20 px-3 py-2 text-sm leading-relaxed",
                active && "selection-glass",
                interactive &&
                  "cursor-pointer transition-colors hover:selection-tint",
              )}
              onClick={
                interactive
                  ? () =>
                      void pickMode?.completePick({
                        paragraph_id: paragraph.index,
                      })
                  : undefined
              }
              onKeyDown={
                interactive
                  ? (event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        void pickMode?.completePick({
                          paragraph_id: paragraph.index,
                        });
                      }
                    }
                  : undefined
              }
            >
              <div className="mb-1 text-xs font-medium text-muted-foreground">
                {i18nT("Paragraph {value0}", { value0: paragraph.index })}
              </div>
              <div className="whitespace-pre-wrap">{paragraph.content}</div>
            </div>
          );
        })}
      </div>
    </aside>
  );
}
