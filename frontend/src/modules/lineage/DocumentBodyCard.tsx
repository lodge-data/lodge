import { IconX } from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { handoffWheelAtBoundary } from "@/lib/scrollChain";
import { cn } from "@/lib/utils";
import {
  listProjectDocumentChunks,
  type ProjectDocumentChunk,
} from "@/modules/documents/api";
import type { Citation } from "@/modules/lineage/api";
import { CitationFootnoteMarker } from "@/modules/lineage/CitationFootnoteMarker";
import {
  assignSourceNumbers,
  groupCitationsByParagraph,
  useAssetCitations,
} from "@/modules/lineage/useAssetCitations";
import { useLocatorTarget } from "@/modules/lineage/useLocatorTarget";
import { usePickMode } from "@/modules/lineage/usePickMode";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface DocumentBodyCardProps {
  projectId: string;
  documentId: string;
}

/**
 * Read-only document body view with inline citation footnotes
 * (lineage redesign).
 *
 * Renders the document's chunks paragraph-by-paragraph, then
 * anchors a ``[N]`` footnote marker inline after each paragraph
 * whose ``chunk_index`` matches a citation's
 * ``target_locator.paragraph_id``. Markers wrap in
 * ``CitationHoverPreview`` so hover/focus reveals the source name,
 * kind badge, locator summary, and click-through link.
 *
 * Footnote numbers are assigned by distinct source identity in
 * first-encounter reading order (academic-paper grammar
 * where two in-text references to the same upstream paper both
 * read ``[N]``). Encounter order is paragraphs in ascending
 * ``chunk_index``, each paragraph's citations in ``edge_id``
 * lexicographic order so the assignment is stable across
 * re-renders without depending on backend response order within
 * a paragraph.
 *
 * The chunk fetch uses the source-document API shared by evidence views.
 */
export function DocumentBodyCard({
  projectId,
  documentId,
}: DocumentBodyCardProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [chunks, setChunks] = useState<ProjectDocumentChunk[] | null>(null);
  const [chunksError, setChunksError] = useState<string | null>(null);
  const { citations } = useAssetCitations("document", documentId);
  // Deep-link target: when the URL carries ``#paragraph=N``
  // (e.g. from a citation click-through), scroll the paragraph into
  // view and apply a transient flash so the user lands at the cited
  // position rather than the top of the document. Reads the parsed
  // locator from ``useLocatorTarget("document")`` and watches the
  // chunks-loaded boolean so the scroll runs after the paragraph
  // element actually mounts. The ref-snapshot pattern avoids a stale
  // closure on the flash-clear timeout.
  const target = useLocatorTarget("document");
  const targetKey = target ? JSON.stringify(target) : null;
  const [dismissedTargetKey, setDismissedTargetKey] = useState<string | null>(
    null,
  );
  const activeTarget = targetKey !== dismissedTargetKey ? target : null;
  const containerRef = useRef<HTMLDivElement | null>(null);
  // Pick-mode consumer. When the URL carries pick params (set by the
  // cite-button's "Add location" affordance), this returns an action
  // context; the body renders a "Click a paragraph to cite" banner
  // and routes paragraph clicks through completePick with
  // ``{paragraph_id: chunk_index}``.
  const pickMode = usePickMode("document", documentId);
  useEffect(() => {
    if (!activeTarget || !chunks) return;
    const paragraphId = activeTarget.paragraph_id;
    if (typeof paragraphId !== "number" || !Number.isFinite(paragraphId)) {
      return;
    }
    const container = containerRef.current;
    if (!container) return;
    // Scope the query so a stray ``data-paragraph-id`` elsewhere on
    // the page can't be hijacked into the flash target.
    const el = container.querySelector<HTMLElement>(
      `[data-paragraph-id="${paragraphId}"]`,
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
  }, [activeTarget, chunks]);

  useEffect(() => {
    let cancelled = false;
    // Defer the reset out of the effect body to satisfy
    // ``react-hooks/set-state-in-effect`` — same posture as the
    // ``useAssetCitations`` hook uses.
    queueMicrotask(() => {
      if (cancelled) return;
      setChunks(null);
      setChunksError(null);
    });
    listProjectDocumentChunks(documentId)
      .then((res) => {
        if (cancelled) return;
        // Sort by chunk_index so reading order is consistent even
        // if the backend returns chunks in a different order.
        setChunks([...res].sort((a, b) => a.chunk_index - b.chunk_index));
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setChunksError(
          e instanceof Error ? e.message : defineSourceText("Failed to load document text"),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [documentId]);

  // Assign 1-based footnote numbers by distinct source identity
  // (academic-paper grammar where two in-text references
  // to the same upstream paper both read ``[N]``). Walk paragraphs
  // in render order so source N is the Nth DISTINCT upstream asset
  // a reader encounters scanning top-to-bottom. Per-paragraph
  // sub-order: ``edge_id`` ascending — the backend doesn't
  // guarantee within-paragraph order, but edge_id is monotonic
  // over time so this lines up with chronological emission too.
  const { footnoteNumbers, sortedByParagraph } = useMemo(() => {
    const sorted = new Map<number, Citation[]>();
    if (!citations || !chunks) {
      return {
        footnoteNumbers: new Map<string, number>(),
        sortedByParagraph: sorted,
      };
    }
    const grouped = groupCitationsByParagraph(citations);
    const orderedForNumbering: Citation[] = [];
    for (const chunk of chunks) {
      const inParagraph = grouped.get(chunk.chunk_index);
      if (!inParagraph) continue;
      const ordered = [...inParagraph].sort((a, b) =>
        a.edge_id.localeCompare(b.edge_id),
      );
      sorted.set(chunk.chunk_index, ordered);
      orderedForNumbering.push(...ordered);
    }
    return {
      footnoteNumbers: assignSourceNumbers(orderedForNumbering),
      sortedByParagraph: sorted,
    };
  }, [chunks, citations]);

  if (chunksError) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>{i18nT("Text")}</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="text-destructive" data-testid="document-body-error">
            {chunksError}
          </div>
        </CardContent>
      </Card>
    );
  }
  if (!chunks) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>{i18nT("Text")}</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="text-muted-foreground">{i18nT("Loading text…")}</div>
        </CardContent>
      </Card>
    );
  }
  if (chunks.length === 0) {
    return null;
  }

  const activeParagraphId =
    activeTarget && typeof activeTarget.paragraph_id === "number"
      ? activeTarget.paragraph_id
      : null;

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between gap-3">
          <CardTitle>{i18nT("Text")}</CardTitle>
          {activeParagraphId !== null && targetKey ? (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setDismissedTargetKey(targetKey)}
              data-testid="document-body-location-dismiss"
              aria-label={i18nT("Dismiss cited location")}
            >
              <IconX className="size-4" />
              {i18nRich("Dismiss location")}
            </Button>
          ) : null}
        </div>
      </CardHeader>
      <CardContent>
        {pickMode && (
          <div
            className="mb-3 flex items-center justify-between rounded-md border selection-glass px-3 py-2 text-sm"
            data-testid="pick-mode-banner"
            role="status"
          >
            {i18nRich(
              "<tag1> Pick mode — click a paragraph to cite it as <tag0> {value0} </tag0>. </tag1>",
              {
                value0: pickMode.edgeType,
                tag0: (chunks) => (
                  <code className="rounded bg-background px-1 py-0.5 text-xs">
                    {chunks}
                  </code>
                ),
                tag1: (chunks) => <span>{chunks}</span>,
              },
            )}
            <Button
              size="sm"
              variant="ghost"
              onClick={pickMode.cancel}
              data-testid="pick-mode-cancel"
            >
              <IconX className="size-4" />
              {i18nT("Cancel")}
            </Button>
          </div>
        )}
        <div
          ref={containerRef}
          className="prose prose-sm max-h-[32rem] max-w-none overflow-auto pr-2 whitespace-pre-wrap text-foreground prose-p:text-foreground dark:prose-invert"
          data-testid="document-body"
          onWheel={handoffWheelAtBoundary}
        >
          {chunks.map((chunk) => {
            const paragraphCitations =
              sortedByParagraph.get(chunk.chunk_index) ?? [];
            const interactive = !!pickMode;
            return (
              <p
                key={chunk.id}
                data-testid="document-paragraph"
                data-paragraph-id={chunk.chunk_index}
                className={cn(
                  "mb-3 leading-relaxed",
                  activeParagraphId === chunk.chunk_index &&
                    "rounded bg-selection-fill outline outline-1 outline-selection-border-strong",
                  interactive &&
                    "cursor-pointer rounded transition-colors hover:bg-selection-fill hover:outline hover:outline-1 hover:outline-selection-border",
                )}
                role={interactive ? "button" : undefined}
                tabIndex={interactive ? 0 : undefined}
                onClick={
                  interactive
                    ? () =>
                        void pickMode.completePick({
                          paragraph_id: chunk.chunk_index,
                        })
                    : undefined
                }
                onKeyDown={
                  interactive
                    ? (e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          void pickMode.completePick({
                            paragraph_id: chunk.chunk_index,
                          });
                        }
                      }
                    : undefined
                }
              >
                {chunk.content}
                {paragraphCitations.map((c) => {
                  const number = footnoteNumbers.get(c.edge_id);
                  if (number === undefined) return null;
                  return (
                    <CitationFootnoteMarker
                      key={c.edge_id}
                      citation={c}
                      number={number}
                      projectId={projectId}
                      attachedAsset={{ kind: "document", id: documentId }}
                    />
                  );
                })}
              </p>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}
