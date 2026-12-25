import { IconArrowsDiff, IconGitCherryPick } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { parseRebaseSelection, parseRevertSelection } from "./revertSelection";
import type { RebaseResolution } from "./revertSelection";

export function BranchRecoveryChanges({
  disabled,
  commitId,
  selected,
  onRecover,
  rebase = false,
}: {
  disabled: boolean;
  commitId: string;
  selected?: { id: string; display_name: string };
  rebase?: boolean;
  onRecover: (
    message: string,
    selection: {
      change_ids: string[];
      expected_commit_id: string;
      resolutions?: Record<string, RebaseResolution>;
    },
  ) => Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const [ids, setIds] = useState("");
  const [message, setMessage] = useState("");
  const [reviewing, setReviewing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  useEffect(() => {
    if (disabled) {
      setOpen(false);
      setReviewing(false);
    }
  }, [disabled]);
  const rebaseSelection = rebase ? parseRebaseSelection(ids) : null;
  const selection = rebase
    ? rebaseSelection?.change_ids
    : parseRevertSelection(ids);
  const valid = Boolean(selection && message.trim() && message.length <= 512);
  return (
    <>
      <Button
        size="sm"
        variant="ghost"
        className="h-7"
        disabled={disabled}
        onClick={() => {
          setIds(selected?.id ?? "");
          setMessage("");
          setReviewing(false);
          setOpen(true);
        }}
      >
        {rebase ? (
          <IconArrowsDiff size={16} />
        ) : (
          <IconGitCherryPick size={16} />
        )}
        {rebase ? i18nT("Resolve changes") : i18nT("Exclude changes")}
      </Button>
      <Dialog open={open && !disabled} onOpenChange={setOpen}>
        <DialogContent>
          <DialogTitle>
            {rebase
              ? i18nT("Resolve selected changes against Main")
              : i18nT("Exclude changes from the next merge")}
          </DialogTitle>
          <DialogDescription>
            {rebase
              ? i18nT(
                  "Combines compatible edits in the branch. Unresolved differences remain unchanged. Review, stage and commit the result before merging; Main and existing commits are preserved.",
                )
              : i18nT(
                  "Creates a new commit. The original commit and source data are preserved; Main is not changed.",
                )}
          </DialogDescription>
          {rebase ? (
            <p className="text-xs">
              {i18nT(
                "Enter one change ID per line. For a reviewed conflict, append branch or main and the reviewed Main fingerprint. Add field:/properties/key=main or field:/properties/key=branch to choose individual fields. Encode spaces as %20. Without an explicit choice, conflicting data is not overwritten.",
              )}
            </p>
          ) : null}
          {selected && ids === selected.id ? (
            <p className="break-words text-sm">{selected.display_name}</p>
          ) : null}
          <label className="grid gap-1 text-xs">
            {i18nT("Change IDs (advanced)")}
            <textarea
              className="h-32 w-full resize-y overflow-auto rounded border bg-background p-2 font-mono"
              aria-label={i18nT("Change IDs (advanced)")}
              value={ids}
              readOnly={reviewing}
              onChange={(event) => setIds(event.target.value)}
            />
          </label>
          {!selection && ids.trim() ? (
            <p role="alert" className="text-xs text-destructive">
              {rebase
                ? i18nT(
                    "Enter 1 to 20,000 unique change IDs, one per line, with an optional side and reviewed Main fingerprint.",
                  )
                : i18nT(
                    "Enter 1 to 20,000 unique change IDs, separated by spaces or commas.",
                  )}
            </p>
          ) : null}
          <Input
            aria-label={
              rebase
                ? i18nT("Reason for resolution")
                : i18nT("Reason for exclusion")
            }
            placeholder={
              rebase
                ? i18nT("Reason for resolution")
                : i18nT("Reason for exclusion")
            }
            maxLength={512}
            value={message}
            readOnly={reviewing}
            onChange={(event) => setMessage(event.target.value)}
          />
          {reviewing ? (
            <p role="status" className="text-sm">
              {rebase
                ? i18nT("Resolve exactly {value0} selected changes?", {
                    value0: String(selection?.length ?? 0),
                  })
                : i18nT("Exclude exactly {value0} selected changes?", {
                    value0: String(selection?.length ?? 0),
                  })}
            </p>
          ) : null}
          <div className="flex justify-end gap-2">
            <Button
              variant="ghost"
              disabled={submitting}
              onClick={() => (reviewing ? setReviewing(false) : setOpen(false))}
            >
              {reviewing ? i18nT("Back") : i18nT("Cancel")}
            </Button>
            <Button
              disabled={!valid || submitting || disabled}
              onClick={async () => {
                if (!selection || !valid || submitting || disabled) return;
                if (!reviewing) {
                  setReviewing(true);
                  return;
                }
                setSubmitting(true);
                try {
                  await onRecover(message.trim(), {
                    change_ids: selection,
                    expected_commit_id: commitId,
                    ...(rebaseSelection
                      ? { resolutions: rebaseSelection.resolutions }
                      : {}),
                  });
                  setOpen(false);
                } finally {
                  setSubmitting(false);
                }
              }}
            >
              {reviewing
                ? rebase
                  ? i18nT("Confirm resolution")
                  : i18nT("Confirm exclusion")
                : i18nT("Review selection")}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
