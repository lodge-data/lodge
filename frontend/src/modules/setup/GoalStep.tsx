import { IconCornerDownRight } from "@tabler/icons-react";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { saveSetupGoal, type ProjectSetupState } from "./api";
import { FIELD_CLASS } from "./fieldStyles";
import { GOAL_EXAMPLES } from "./setupModel";

const GOAL_MAX = 20_000;

export function GoalStep({
  projectId,
  setup,
  onSaved,
}: {
  projectId: string;
  setup: ProjectSetupState;
  onSaved: (next: ProjectSetupState) => void;
}) {
  const { t: i18nT } = useI18n();
  const prefilled = setup.goal === null && setup.signup_goal !== null;
  const [goal, setGoal] = useState(setup.goal ?? setup.signup_goal ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const trimmed = goal.trim();
  // Saved and unchanged: nothing to save, so the step says so instead of
  // showing a dead button.
  const saved = setup.goal !== null && trimmed === setup.goal;

  async function save() {
    if (busy) return;
    if (!trimmed) {
      setError(i18nT("Write what you want to get done first."));
      textareaRef.current?.focus();
      return;
    }
    setBusy(true);
    setError(null);
    try {
      onSaved(await saveSetupGoal(projectId, trimmed));
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : i18nT("Could not save your goal"),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-w-0 flex-col gap-3">
      <textarea
        ref={textareaRef}
        rows={3}
        value={goal}
        maxLength={GOAL_MAX}
        disabled={busy}
        onChange={(event) => {
          setGoal(event.target.value);
          setError(null);
        }}
        aria-label={i18nT("What do you want to get done?")}
        placeholder={i18nT("What do you want to get done?")}
        className={cn(FIELD_CLASS, "resize-none bg-background leading-relaxed")}
      />
      <div className="flex min-w-0 flex-col gap-1">
        <p className="text-label text-muted-foreground">
          {i18nT("Or start from an example")}
        </p>
        <ul className="m-0 flex list-none flex-col p-0">
          {GOAL_EXAMPLES.map((example, index) => (
            <li key={index} className="min-w-0">
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setGoal(i18nT(example));
                  setError(null);
                }}
                className="group flex w-full min-w-0 items-center gap-2 rounded-md px-2 py-1.5 text-left text-label text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none"
              >
                <IconCornerDownRight
                  aria-hidden
                  size={13}
                  className="shrink-0 text-muted-foreground/70 group-hover:text-foreground"
                />
                <span className="min-w-0 break-words">{i18nT(example)}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
      {error ? (
        <div role="alert" className="break-words text-label text-destructive">
          {error}
        </div>
      ) : null}
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
        <p className="min-w-0 flex-1 break-words text-label text-muted-foreground">
          {prefilled
            ? i18nT("From your signup. Change it if it is no longer right.")
            : i18nT("Your AI starts from this goal. You can change it any time.")}
        </p>
        {saved ? (
          <span role="status" className="flex items-center gap-2">
            <Pill tone="good">{i18nT("Saved")}</Pill>
            <Button size="sm" className="rounded-md" asChild>
              <Link to={`/projects/${projectId}/welcome`}>{i18nT("Start building")}</Link>
            </Button>
          </span>
        ) : (
          <Button
            size="sm"
            disabled={busy}
            onClick={() => void save()}
            className="rounded-md"
          >
            {busy ? i18nT("Saving") : i18nT("Save goal")}
          </Button>
        )}
      </div>
    </div>
  );
}
