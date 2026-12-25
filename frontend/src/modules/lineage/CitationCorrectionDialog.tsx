import { IconAlertTriangle, IconLoader2 } from "@tabler/icons-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { Citation } from "@/modules/lineage/api";
import { postCitationCorrection } from "@/modules/lineage/api";
import { showErrorToast, showSuccessToast } from "@/lib/toastBus";
import { useI18n } from "@/lib/i18n";

interface CitationCorrectionDialogProps {
  citation: Citation;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const NOTE_MAX = 4000;

/**
 * Modal for filing a "this citation is wrong" attestation
 * (lineage redesign).
 *
 * Opens from the citation context menu's "Flag as wrong" item.
 * Captures an optional free-text reason and POSTs to
 * ``/citations/{edge_id}/corrections``. The endpoint snapshots
 * the current edge state into ``asset_edge_corrections`` —
 * append-only audit log; the edge itself stays unchanged. Admin
 * tooling reads the resulting rows to triage disagreements.
 *
 * Submit is allowed with an empty note: the row's existence is
 * the load-bearing signal; the note is optional context.
 */
export function CitationCorrectionDialog({
  citation,
  open,
  onOpenChange,
}: CitationCorrectionDialogProps) {
  const { t: i18nT } = useI18n();
  const [note, setNote] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async () => {
    setSubmitting(true);
    try {
      await postCitationCorrection(citation.edge_id, {
        note: note.trim() || null,
      });
      showSuccessToast("Flagged for review");
      setNote("");
      onOpenChange(false);
    } catch (e: unknown) {
      showErrorToast(
        e instanceof Error ? e.message : "Failed to file correction",
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <IconAlertTriangle
              size={16}
              className="text-destructive"
              aria-hidden
            />
            {i18nT("Flag citation as wrong")}
          </DialogTitle>
          <DialogDescription>
            {i18nT(
              "Records your disagreement so an admin can review. The citation stays visible while it's pending review.",
            )}
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-2">
          <label
            htmlFor="citation-correction-note"
            className="text-xs font-medium text-muted-foreground"
          >
            {i18nT("Reason (optional)")}
          </label>
          <textarea
            id="citation-correction-note"
            data-testid="citation-correction-note"
            className="min-h-24 w-full rounded border border-border bg-background px-2 py-1.5 text-sm focus:outline-none focus-visible:ring-2"
            placeholder={i18nT("Why is this citation wrong?")}
            maxLength={NOTE_MAX}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            disabled={submitting}
          />
          <div className="text-right text-caption text-muted-foreground">
            {note.length} / {NOTE_MAX}
          </div>
        </div>
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            onClick={() => onOpenChange(false)}
            disabled={submitting}
          >
            {i18nT("Cancel")}
          </Button>
          <Button
            type="button"
            onClick={() => void handleSubmit()}
            disabled={submitting}
            data-testid="citation-correction-submit"
          >
            {submitting ? (
              <>
                <IconLoader2 size={14} className="animate-spin" />{" "}
                {i18nT("Filing…")}
              </>
            ) : (
              i18nT("Submit")
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
