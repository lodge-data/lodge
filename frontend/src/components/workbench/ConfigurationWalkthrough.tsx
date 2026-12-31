import type { ReactNode } from "react";
import {
  IconArrowLeft,
  IconArrowRight,
  IconCheck,
  IconInfoCircle,
  IconLoader2,
} from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

export function ConfigurationWalkthrough({
  open,
  onOpenChange,
  title,
  steps,
  step,
  children,
  error,
  busy = false,
  canContinue = true,
  onBack,
  onContinue,
  onSubmit,
  submitLabel = "Save",
  submitIcon,
  submitTestId,
  showFooter = true,
  className,
  bodyClassName,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  steps: readonly string[];
  step: number;
  children: ReactNode;
  error?: string | null;
  busy?: boolean;
  canContinue?: boolean;
  onBack: () => void;
  onContinue: () => void;
  onSubmit: () => void;
  submitLabel?: ReactNode;
  submitIcon?: ReactNode;
  submitTestId?: string;
  showFooter?: boolean;
  className?: string;
  bodyClassName?: string;
}) {
  const finalStep = steps.length - 1;
  const currentStep = Math.min(finalStep, Math.max(0, step));

  return (
    <Dialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      {/* Setup holds typed answers, so only Close or Escape ends it, never a
          stray click or one on a message outside the box. */}
      <DialogContent
        onInteractOutside={(event) => event.preventDefault()}
        className={cn(
          "flex h-[calc(100vh-2rem)] max-h-[42rem] flex-col gap-0 overflow-hidden p-0 sm:max-w-2xl",
          className,
        )}
      >
        <DialogHeader className="shrink-0 border-b border-border px-5 py-3.5 pr-12">
          <DialogTitle className="truncate">{title}</DialogTitle>
          <DialogDescription asChild>
            <ol
              aria-label="Steps"
              className="mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs"
            >
              {steps.map((label, index) => {
                const done = index < currentStep;
                const active = index === currentStep;
                return (
                  <li key={`${label}-${index}`} className="flex items-center gap-1.5">
                    <span
                      className={cn(
                        "inline-flex size-4 shrink-0 items-center justify-center rounded-full border text-caption font-semibold",
                        active && "border-foreground bg-foreground text-background",
                        done && "border-emerald-600/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400",
                        !active && !done && "border-border bg-surface-raised text-muted-foreground",
                      )}
                    >
                      {done ? <IconCheck className="size-3" /> : index + 1}
                    </span>
                    <span
                      className={cn(
                        active && "font-medium text-foreground",
                        done && "text-emerald-700 dark:text-emerald-400",
                        !active && !done && "text-muted-foreground",
                      )}
                    >
                      {label}
                    </span>
                    {index < steps.length - 1 && (
                      <span aria-hidden className="text-muted-foreground/50">
                        /
                      </span>
                    )}
                  </li>
                );
              })}
            </ol>
          </DialogDescription>
        </DialogHeader>
        <div
          className={cn(
            "min-h-0 flex-1 overflow-x-hidden overflow-y-auto px-5 py-5",
            bodyClassName,
          )}
        >
          {children}
        </div>
        {/* Outside the scrolling body, so a failed save is seen however far
            down the step the person is. */}
        {error ? (
          <div
            role="alert"
            className="mx-5 mb-3 shrink-0 border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive [overflow-wrap:anywhere]"
          >
            {error}
          </div>
        ) : null}
        {showFooter ? (
          <DialogFooter className="shrink-0 flex-row items-center justify-between border-t border-border px-5 py-3">
            {currentStep > 0 ? (
              <Button variant="outline" disabled={busy} onClick={onBack}>
                <IconArrowLeft className="h-4 w-4" />
                Back
              </Button>
            ) : (
              <span />
            )}
            {currentStep < finalStep ? (
              <Button disabled={busy || !canContinue} onClick={onContinue}>
                Continue
                <IconArrowRight className="h-4 w-4" />
              </Button>
            ) : (
              <Button
                disabled={busy || !canContinue}
                onClick={onSubmit}
                data-testid={submitTestId}
              >
                {busy ? (
                  <IconLoader2 className="h-4 w-4 animate-spin" />
                ) : (
                  submitIcon
                )}
                {submitLabel}
              </Button>
            )}
          </DialogFooter>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

export function ConfigurationFieldLabel({
  label,
  help,
}: {
  label: ReactNode;
  help: ReactNode;
}) {
  return (
    <span className="flex items-center gap-1">
      {label}
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            className="rounded text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            aria-label={`About ${String(label)}`}
          >
            <IconInfoCircle className="h-3.5 w-3.5" />
          </button>
        </TooltipTrigger>
        <TooltipContent side="top" className="max-w-72">
          {help}
        </TooltipContent>
      </Tooltip>
    </span>
  );
}
