import { useState, type KeyboardEvent } from "react";
import { IconCalendarTime } from "@tabler/icons-react";
import { Popover as PopoverPrimitive } from "radix-ui";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { defineText, defineSourceText, useI18n } from "@/lib/i18n";
import type { GeoTemporalControllerState } from "./useGeoTemporalController";

const WINDOW_PRESETS = [
  // Sub-hour presets exist because observational data can span seconds. The
  // shortest is the floor the replay model accepts.
  { label: defineText("1 min"), seconds: 60 },
  { label: defineText("5 min"), seconds: 300 },
  { label: defineText("1 hour"), seconds: 3_600 },
  { label: defineText("24 hours"), seconds: 86_400 },
  { label: defineText("7 days"), seconds: 7 * 86_400 },
  { label: defineText("30 days"), seconds: 30 * 86_400 },
  { label: defineText("1 year"), seconds: 366 * 86_400 },
  { label: defineText("5 years"), seconds: 5 * 366 * 86_400 },
] as const;

function formatLocalDateTime(epochSeconds: number): string {
  const date = new Date(epochSeconds * 1_000);
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 16);
}

function parseLocalDateTime(value: string): number | null {
  const epochSeconds = Math.floor(new Date(value).getTime() / 1_000);
  return Number.isSafeInteger(epochSeconds) ? epochSeconds : null;
}

export function GeoTemporalWindowPicker({
  controller,
}: {
  controller: GeoTemporalControllerState;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [open, setOpen] = useState(false);
  const [start, setStart] = useState(() =>
    formatLocalDateTime(controller.selection.startEpochSeconds),
  );
  const [end, setEnd] = useState(() =>
    formatLocalDateTime(controller.selection.endEpochSeconds),
  );
  const [error, setError] = useState<string | null>(null);

  const handleOpenChange = (next: boolean) => {
    setOpen(next);
    if (!next) return;
    setStart(formatLocalDateTime(controller.selection.startEpochSeconds));
    setEnd(formatLocalDateTime(controller.selection.endEpochSeconds));
    setError(null);
  };

  // Applied from the button and from Enter in either field, never through a
  // form submit: inside an app embed the renderer frame is sandboxed with
  // scripts only, and a sandbox without ``allow-forms`` drops the submit,
  // so an Apply that relied on it did nothing there.
  const apply = () => {
    const startEpochSeconds = parseLocalDateTime(start);
    const endEpochSeconds = parseLocalDateTime(end);
    if (
      startEpochSeconds === null ||
      endEpochSeconds === null ||
      !controller.setCustomWindow(startEpochSeconds, endEpochSeconds)
    ) {
      setError(defineSourceText("Choose a window from 1 minute through 100 years."));
      return;
    }
    setOpen(false);
  };

  const applyOnEnter = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    apply();
  };

  return (
    <PopoverPrimitive.Root open={open} onOpenChange={handleOpenChange}>
      <Tooltip>
        <TooltipTrigger asChild>
          <PopoverPrimitive.Trigger asChild>
            <button
              type="button"
              aria-label={i18nT("Choose replay window")}
              className="grid size-7 shrink-0 place-items-center rounded border border-border text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <IconCalendarTime className="size-3.5" />
            </button>
          </PopoverPrimitive.Trigger>
        </TooltipTrigger>
        <TooltipContent side="top">
          {i18nT("Choose replay window")}
        </TooltipContent>
      </Tooltip>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          side="top"
          align="end"
          sideOffset={6}
          collisionPadding={8}
          className="z-50 w-[min(20rem,calc(100vw-1rem))] rounded-md border bg-popover p-3 text-popover-foreground shadow-md"
        >
          <div className="grid grid-cols-4 gap-1">
            {WINDOW_PRESETS.map((preset) => (
              <button
                key={preset.seconds}
                type="button"
                onClick={() => {
                  controller.selectRecentWindow(preset.seconds);
                  setOpen(false);
                }}
                className="h-7 rounded border border-border px-1 text-caption hover:bg-surface-hover"
              >
                {i18nT(preset.label)}
              </button>
            ))}
          </div>
          <div className="mt-3 space-y-2">
            <label className="block text-caption font-medium text-muted-foreground">
              {i18nRich("From")}
              <input
                type="datetime-local"
                value={start}
                onChange={(event) => setStart(event.target.value)}
                onKeyDown={applyOnEnter}
                className="mt-1 h-8 w-full rounded border border-border bg-background px-2 text-xs text-foreground"
              />
            </label>
            <label className="block text-caption font-medium text-muted-foreground">
              {i18nRich("To")}
              <input
                type="datetime-local"
                value={end}
                onChange={(event) => setEnd(event.target.value)}
                onKeyDown={applyOnEnter}
                className="mt-1 h-8 w-full rounded border border-border bg-background px-2 text-xs text-foreground"
              />
            </label>
            {error ? (
              <p role="alert" className="text-caption text-destructive">
                {error}
              </p>
            ) : null}
            <button
              type="button"
              onClick={apply}
              data-testid="geo-window-apply"
              className="h-7 w-full rounded bg-primary px-2 text-xs font-medium text-primary-foreground"
            >
              {i18nT("Apply window")}
            </button>
          </div>
          <PopoverPrimitive.Arrow className="fill-border" />
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  );
}

