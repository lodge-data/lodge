import {
  IconCheck,
  IconDeviceDesktop,
  IconMoon,
  IconSun,
} from "@tabler/icons-react";
import { useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { LocaleSelect } from "@/components/i18n/LocaleSelect";
import { coreMessages, useI18n } from "@/lib/i18n";
import {
  TONES,
  type Theme,
  type Tone,
  useTheme,
} from "@/providers/ThemeProvider";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

interface PreferencesDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

interface ThemeOption {
  value: Theme;
  label: LocalizedText;
  description: LocalizedText;
  icon: typeof IconSun;
}

const THEME_OPTIONS: ThemeOption[] = [
  {
    value: "light",
    label: defineText("Light"),
    description: defineText("Always light, regardless of system"),
    icon: IconSun,
  },
  {
    value: "dark",
    label: defineText("Dark"),
    description: defineText("Always dark, regardless of system"),
    icon: IconMoon,
  },
  {
    value: "system",
    label: defineText("System"),
    description: defineText("Match your operating system setting"),
    icon: IconDeviceDesktop,
  },
];

interface ToneOption {
  value: Tone;
  label: LocalizedText;
  description: LocalizedText;
  /** A 3-color preview strip: [body, surface, accent]. Renders as
   *  three flush squares so the user can compare palettes at a glance.
   *  These hex values approximate the tone's --background, --secondary,
   *  and --primary (light-mode) — kept manual so the picker doesn't
   *  have to render a hidden DOM node per tone to sample CSS variables.
   *  Drift risk: if the palette in index.css changes, update here too. */
  swatch: [string, string, string];
}

/** Metadata keyed by tone. `Record<Tone, ...>` makes TypeScript require
 *  every Tone member — add a tone to TONES without adding metadata here
 *  and the build breaks instead of silently rendering an invisible tile. */
const TONE_META: Record<Tone, Omit<ToneOption, "value">> = {
  neutral: {
    label: defineText("Neutral"),
    description: defineText(
      "Classic shadcn cool gray. Quiet and tone-agnostic.",
    ),
    swatch: ["#F8FAFC", "#FFFFFF", "#1E1B26"],
  },
  warm: {
    label: defineText("Warm"),
    description: defineText(
      "Classic shadcn shifted to a warm hue. Surface tokens only.",
    ),
    swatch: ["#FAF7F0", "#FCFAF5", "#1E1B26"],
  },
};

// Ordered list for rendering — order follows TONES (the source of truth).
const TONE_OPTIONS: ToneOption[] = TONES.map((value) => ({
  value,
  ...TONE_META[value],
}));

export function PreferencesDialog({
  open,
  onOpenChange,
}: PreferencesDialogProps) {
  const { t: i18nT } = useI18n();
  const { theme, setTheme, tone, setTone } = useTheme();
  const { localePreference, setLocale, t } = useI18n();
  const [savingLocale, setSavingLocale] = useState(false);
  const [localeError, setLocaleError] = useState<string | null>(null);

  async function handleLocaleChange(value: string) {
    setSavingLocale(true);
    setLocaleError(null);
    try {
      await setLocale(value || null);
    } catch {
      setLocaleError(t(coreMessages.languageSaveError));
    } finally {
      setSavingLocale(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[560px] max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{i18nT("Appearance")}</DialogTitle>
          <DialogDescription>
            {i18nT("Adjust how Lodge looks. Changes save automatically.")}
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-6">
          {/* Theme: light / dark / system. */}
          <section className="grid gap-2">
            <div className="flex items-baseline justify-between">
              <h3 className="text-xs font-semibold text-muted-foreground">
                {i18nT("Theme")}
              </h3>
            </div>
            <div className="grid grid-cols-3 gap-2">
              {THEME_OPTIONS.map((opt) => {
                const Icon = opt.icon;
                const selected = theme === opt.value;
                const className = selected
                  ? "selection-glass font-medium text-foreground"
                  : "border-border text-foreground hover:border-selection-border hover:bg-surface-hover";
                const button = (
                  <button
                    type="button"
                    onClick={() => setTheme(opt.value)}
                    aria-pressed={selected}
                    className={cn(
                      "flex w-full flex-col items-center gap-2 rounded-md border-2 bg-card p-3 text-sm font-medium transition",
                      className,
                    )}
                  >
                    <Icon className="h-5 w-5" />
                    <span>{i18nT(opt.label)}</span>
                    {selected && (
                      <IconCheck
                        className="h-3.5 w-3.5"
                        aria-label={i18nT("Selected")}
                      />
                    )}
                  </button>
                );
                return (
                  <Tooltip key={opt.value} delayDuration={300}>
                    <TooltipTrigger asChild>
                      <span className="block">{button}</span>
                    </TooltipTrigger>
                    <TooltipContent>{i18nT(opt.description)}</TooltipContent>
                  </Tooltip>
                );
              })}
            </div>
          </section>

          {/* Tone: the two supported built-in palettes. Tenant branding
              independently overrides their CSS variables when configured. */}
          <section className="grid gap-2">
            <h3 className="text-xs font-semibold text-muted-foreground">
              {i18nT("Color Palette")}
            </h3>
            <div className="grid grid-cols-2 gap-2">
              {TONE_OPTIONS.map((opt) => {
                const selected = tone === opt.value;
                return (
                  <Tooltip key={opt.value} delayDuration={300}>
                    <TooltipTrigger asChild>
                      <button
                        type="button"
                        onClick={() => setTone(opt.value)}
                        aria-pressed={selected}
                        className={cn(
                          "flex w-full flex-col items-stretch gap-2 rounded-md border bg-card p-2 text-left transition",
                          selected
                            ? "selection-glass"
                            : "border-border hover:border-selection-border",
                        )}
                      >
                        {/* Color preview strip — taller in gallery mode */}
                        <div
                          aria-hidden="true"
                          className="flex h-12 w-full overflow-hidden rounded-sm border border-foreground/30"
                        >
                          {opt.swatch.map((color) => (
                            <div
                              key={color}
                              className="flex-1"
                              style={{ background: color }}
                            />
                          ))}
                        </div>
                        <div className="flex items-center justify-between gap-1 px-0.5">
                          <span className="truncate text-sm font-medium text-foreground">
                            {i18nT(opt.label)}
                          </span>
                          {selected && (
                            <IconCheck className="h-3.5 w-3.5 shrink-0 text-primary" />
                          )}
                        </div>
                      </button>
                    </TooltipTrigger>
                    <TooltipContent side="bottom" className="max-w-[280px]">
                      {i18nT(opt.description)}
                    </TooltipContent>
                  </Tooltip>
                );
              })}
            </div>
          </section>

          <section className="grid gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              {t(coreMessages.language)}
            </h3>
            <LocaleSelect
              className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
              disabled={savingLocale}
              includeOrganizationDefault
              value={localePreference ?? ""}
              onChange={(value) => void handleLocaleChange(value)}
            />
            {localeError ? (
              <p className="text-xs text-destructive">{localeError}</p>
            ) : null}
          </section>
        </div>
      </DialogContent>
    </Dialog>
  );
}
