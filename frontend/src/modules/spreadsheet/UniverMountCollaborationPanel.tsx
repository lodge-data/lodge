import { IconHistory, IconMessageCircle, IconSend } from "@tabler/icons-react";
import {
  formatCommentTimestamp,
  formatEditAttributionSummary,
  formatEditHistoryTimestamp,
} from "./spreadsheetCollaborationFormat";
import {
  formatSpreadsheetSelection,
  type SpreadsheetPresenceSelection,
} from "./presenceOverlay";
import type {
  SpreadsheetCellComment,
  SpreadsheetCellEditRecord,
} from "./yjsWorkbook";
import { useI18n } from "@/lib/i18n";

export interface UniverMountCollaborationPanelProps {
  readOnly: boolean;
  selectedCellSelection: SpreadsheetPresenceSelection | null;
  selectedEditHistory: SpreadsheetCellEditRecord[];
  selectedComments: SpreadsheetCellComment[];
  editHistoryOpen: boolean;
  setEditHistoryOpen: (updater: (open: boolean) => boolean) => void;
  commentPanelOpen: boolean;
  setCommentPanelOpen: (updater: (open: boolean) => boolean) => void;
  commentDraft: string;
  setCommentDraft: (draft: string) => void;
  submitComment: () => void;
}

/**
 * The floating cell edit-history / comments panel that appears when a
 * cell is selected. Extracted verbatim from ``UniverMount``'s render.
 */
export function UniverMountCollaborationPanel({
  readOnly,
  selectedCellSelection,
  selectedEditHistory,
  selectedComments,
  editHistoryOpen,
  setEditHistoryOpen,
  commentPanelOpen,
  setCommentPanelOpen,
  commentDraft,
  setCommentDraft,
  submitComment,
}: UniverMountCollaborationPanelProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const showCellCollaborationPanel =
    !readOnly &&
    (Boolean(selectedCellSelection) ||
      selectedEditHistory.length > 0 ||
      selectedComments.length > 0);
  const commentDraftIsBlank = commentDraft.trim().length === 0;

  if (!showCellCollaborationPanel) return null;

  return (
    <div
      className="absolute bottom-3 left-3 z-[9] flex max-w-[min(34rem,calc(100%-1.5rem))] items-center gap-2 rounded border bg-background/95 px-2.5 py-1.5 text-xs shadow-sm"
      data-testid="spreadsheet-cell-collaboration"
    >
      <span
        className="truncate text-muted-foreground"
        data-testid={
          selectedEditHistory.length > 0
            ? "spreadsheet-edit-attribution"
            : undefined
        }
      >
        {selectedEditHistory.length > 0
          ? formatEditAttributionSummary(selectedEditHistory[0]!)
          : selectedCellSelection
            ? formatSpreadsheetSelection(selectedCellSelection)
            : i18nT("Cell")}
      </span>
      {selectedEditHistory.length > 0 ? (
        <button
          type="button"
          className="inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 font-medium hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          aria-expanded={editHistoryOpen}
          data-testid="spreadsheet-edit-history-toggle"
          onClick={() => setEditHistoryOpen((open) => !open)}
        >
          <IconHistory className="h-3 w-3" />
          {i18nRich("History")}
        </button>
      ) : null}
      <button
        type="button"
        className="inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 font-medium hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        aria-expanded={commentPanelOpen}
        data-testid="spreadsheet-comments-toggle"
        onClick={() => setCommentPanelOpen((open) => !open)}
      >
        <IconMessageCircle className="h-3 w-3" />
        {i18nT("Comments")}
        {selectedComments.length > 0 ? (
          <span className="text-muted-foreground">
            {selectedComments.length}
          </span>
        ) : null}
      </button>
      {editHistoryOpen ? (
        <div
          className="absolute bottom-full left-0 mb-2 max-h-64 w-80 overflow-auto rounded border bg-popover p-2 text-popover-foreground shadow-md"
          data-testid="spreadsheet-edit-history-list"
        >
          <div className="space-y-1">
            {selectedEditHistory.map((record) => (
              <div
                key={record.id}
                className="flex items-start justify-between gap-3 rounded px-1 py-1"
              >
                <span className="min-w-0 truncate font-medium">
                  {record.userName}
                </span>
                <span className="shrink-0 text-muted-foreground">
                  {formatEditHistoryTimestamp(record.editedAt)}
                </span>
              </div>
            ))}
          </div>
        </div>
      ) : null}
      {commentPanelOpen ? (
        <div
          className="absolute bottom-full left-0 mb-2 flex max-h-96 w-96 max-w-[calc(100vw-1.5rem)] flex-col gap-2 rounded border bg-popover p-2 text-popover-foreground shadow-md"
          data-testid="spreadsheet-comments-panel"
        >
          {selectedComments.length > 0 ? (
            <div className="max-h-56 space-y-2 overflow-auto pr-1">
              {selectedComments.map((comment) => (
                <div
                  key={comment.id}
                  className="rounded border bg-background/80 px-2 py-1.5"
                  data-testid="spreadsheet-comment"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="min-w-0 truncate font-medium">
                      {comment.userName}
                    </span>
                    <span className="shrink-0 text-muted-foreground">
                      {formatCommentTimestamp(comment.createdAt)}
                    </span>
                  </div>
                  <div className="mt-1 whitespace-pre-wrap break-words leading-5">
                    {comment.body}
                  </div>
                </div>
              ))}
            </div>
          ) : null}
          <div className="flex items-end gap-2">
            <textarea
              className="min-h-16 flex-1 resize-none rounded border bg-background px-2 py-1.5 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring"
              data-testid="spreadsheet-comment-input"
              maxLength={2000}
              placeholder={i18nT("Add a comment")}
              value={commentDraft}
              onChange={(event) => setCommentDraft(event.target.value)}
              onKeyDown={(event) => {
                if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
                  event.preventDefault();
                  submitComment();
                }
              }}
            />
            <button
              type="button"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded border hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
              aria-label={i18nT("Send comment")}
              data-testid="spreadsheet-comment-submit"
              disabled={commentDraftIsBlank}
              onClick={submitComment}
            >
              <IconSend className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default UniverMountCollaborationPanel;
