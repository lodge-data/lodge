import { useEffect, useState } from "react";
import { IconLoader2 } from "@tabler/icons-react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { LocalizedText } from "@/lib/i18n";
import type { ConfirmOptions } from "@/providers/ConfirmProvider";
import { useI18n } from "@/lib/i18n";

interface ConfirmDialogBodyProps {
  options: ConfirmOptions;
  onResult: (value: boolean) => void;
}

export function ConfirmDialogBody({
  options,
  onResult,
}: ConfirmDialogBodyProps) {
  return (
    <AlertDialog open onOpenChange={(open) => !open && onResult(false)}>
      <ConfirmDialogContent options={options} onResult={onResult} />
    </AlertDialog>
  );
}

function ConfirmDialogContent({ options, onResult }: ConfirmDialogBodyProps) {
  const { t: i18nT } = useI18n();
  const [typed, setTyped] = useState("");
  const [description, setDescription] = useState(
    options.preparation?.initialDescription ?? options.description,
  );
  const [preparing, setPreparing] = useState(Boolean(options.preparation));
  const [prepareFailed, setPrepareFailed] = useState(false);
  const requireText = options.requireText?.trim() ?? "";
  const gateActive = requireText.length > 0;
  const typeMatched = !gateActive || typed.trim() === requireText;

  useEffect(() => {
    const preparation = options.preparation;
    if (!preparation) return;
    const controller = new AbortController();
    const update = (next: LocalizedText) => {
      if (!controller.signal.aborted) setDescription(next);
    };
    // Deferring one microtask lets React StrictMode run its synthetic cleanup
    // before any request starts, so development does not duplicate the work.
    queueMicrotask(() => {
      if (controller.signal.aborted) return;
      void preparation.run(update, controller.signal).then(
        (next) => {
          if (controller.signal.aborted) return;
          setDescription(next);
          setPreparing(false);
        },
        () => {
          if (controller.signal.aborted) return;
          setDescription(preparation.errorDescription);
          setPrepareFailed(true);
          setPreparing(false);
        },
      );
    });
    return () => controller.abort();
  }, [options]);

  return (
    <AlertDialogContent
      {...(description || gateActive ? {} : { "aria-describedby": undefined })}
    >
      <AlertDialogHeader>
        <AlertDialogTitle>{i18nT(options.title)}</AlertDialogTitle>
        {description ? (
          <AlertDialogDescription
            className="whitespace-pre-line"
            aria-live="polite"
          >
            {preparing ? (
              <IconLoader2
                className="mr-1.5 inline h-3.5 w-3.5 animate-spin"
                aria-hidden="true"
              />
            ) : null}
            {i18nT(description)}
          </AlertDialogDescription>
        ) : null}
      </AlertDialogHeader>
      {gateActive ? (
        <div className="space-y-2">
          <label
            htmlFor="confirm-require-text"
            className="block text-xs text-muted-foreground"
          >
            {i18nT("Type {value0} to confirm.", { value0: requireText })}
          </label>
          <Input
            id="confirm-require-text"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            onKeyDown={(event) => {
              if (event.key !== "Enter" || event.nativeEvent.isComposing)
                return;
              event.preventDefault();
              if (typeMatched && !preparing && !prepareFailed) onResult(true);
            }}
            autoFocus
            autoComplete="off"
            spellCheck={false}
            data-testid="confirm-require-text-input"
          />
        </div>
      ) : null}
      <AlertDialogFooter>
        <AlertDialogCancel asChild>
          <Button variant="outline" onClick={() => onResult(false)}>
            {i18nT(options.cancelLabel ?? "Cancel")}
          </Button>
        </AlertDialogCancel>
        <AlertDialogAction asChild>
          <Button
            variant={options.variant ?? "destructive"}
            onClick={() => onResult(true)}
            disabled={preparing || prepareFailed || !typeMatched}
            data-testid="confirm-action-button"
          >
            {preparing
              ? i18nT("Checking…")
              : i18nT(options.confirmLabel ?? "Delete")}
          </Button>
        </AlertDialogAction>
      </AlertDialogFooter>
    </AlertDialogContent>
  );
}
