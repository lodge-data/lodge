import { useId, useRef, useState, type ChangeEvent } from "react";
import { IconPhotoUp, IconTrash } from "@tabler/icons-react";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Button } from "@/components/ui/button";
import { inputClass } from "@/components/ui/field";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { LOGO_TYPES, MAX_LOGO_BYTES } from "./appLogo";
import type { ThemeMode } from "./appTheme";
import type { PublishedAppLook as Look } from "./usePublishedAppLook";

/**
 * How the published app looks: the publisher's current colors (pinned to the
 * mode they see now, tenant branding included) or Lodge's colors with each
 * viewer choosing light or dark, the mode a viewer-chosen app opens in, and the
 * brand logo on its sign-in page. The choices apply on the next publish.
 */
export function PublishedAppLook({
  look,
  colorScheme,
}: {
  look: Look;
  colorScheme: "light" | "dark";
}) {
  const { t: i18nT } = useI18n();
  const defaultId = useId();
  return (
    <div className="space-y-3">
      <div className="divide-y divide-border/60 rounded-xl border border-border/60 bg-background">
        <label className="flex cursor-pointer items-center justify-between gap-4 px-3.5 py-3">
          <span className="min-w-0 space-y-0.5">
            <span className="block text-label font-medium text-foreground">
              {i18nT("Keep your current colors")}
            </span>
            <span className="block text-xs text-muted-foreground">
              {!look.pinned
                ? i18nT("Viewers see Lodge's colors and choose light or dark.")
                : colorScheme === "dark"
                  ? i18nT("Viewers see the app in dark mode with your colors.")
                  : i18nT("Viewers see the app in light mode with your colors.")}
            </span>
          </span>
          <input
            type="checkbox"
            className="h-4 w-4 shrink-0 cursor-pointer accent-primary"
            checked={look.pinned}
            onChange={(event) => look.setPinned(event.target.checked)}
          />
        </label>

        {!look.pinned ? (
          <div className="flex flex-wrap items-center justify-between gap-3 bg-surface-sunken/40 px-3.5 py-2.5">
            <div className="min-w-0 space-y-0.5">
              <label
                htmlFor={defaultId}
                className="block text-label font-medium text-foreground"
              >
                {i18nT("Opens in")}
              </label>
              <span className="block text-xs text-muted-foreground">
                {i18nT("Initial theme before the viewer switches.")}
              </span>
            </div>
            <select
              id={defaultId}
              className={cn(inputClass, "w-auto max-w-[220px] shrink-0 text-xs")}
              value={look.defaultAppearance}
              onChange={(event) =>
                look.setDefaultAppearance(event.target.value as ThemeMode)
              }
            >
              <option value="system">
                {i18nT("Each viewer's device setting")}
              </option>
              <option value="light">{i18nT("Light mode")}</option>
              <option value="dark">{i18nT("Dark mode")}</option>
            </select>
          </div>
        ) : null}

        <AppImageChoice
          value={look.logo}
          onChange={look.setLogo}
          title={i18nT("Sign-in logo")}
          description={i18nT(
            "Shown above the app's name when people sign in. SVG, PNG, JPEG or WebP, up to 64 KB.",
          )}
          chooseTooltip={defineSourceText("Choose logo")}
          chooseAriaLabel={i18nT("Choose logo")}
          removeTooltip={defineSourceText("Remove logo")}
          removeAriaLabel={i18nT("Remove logo")}
          alt={i18nT("Sign-in logo")}
          sizeError={i18nT("The logo must be at most 64 KB.")}
          readError={i18nT("The logo could not be read.")}
          previewClassName="h-8 max-w-[110px] rounded-md border border-border/70 bg-surface-sunken object-contain px-1.5 py-0.5"
          testId="app-logo-file"
        />

        <AppImageChoice
          value={look.favicon}
          onChange={look.setFavicon}
          title={i18nT("Browser favicon")}
          description={i18nT(
            "Shown in the browser tab for this published app. SVG, PNG, JPEG or WebP, up to 64 KB.",
          )}
          chooseTooltip={defineSourceText("Choose favicon")}
          chooseAriaLabel={i18nT("Choose favicon")}
          removeTooltip={defineSourceText("Remove favicon")}
          removeAriaLabel={i18nT("Remove favicon")}
          alt={i18nT("Browser favicon")}
          sizeError={i18nT("The favicon must be at most 64 KB.")}
          readError={i18nT("The favicon could not be read.")}
          previewClassName="h-7 w-7 rounded-md border border-border/70 bg-surface-sunken object-contain p-1"
          testId="app-favicon-file"
        />
      </div>

      {look.changed ? (
        <p className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-800 dark:text-amber-300">
          {i18nT("Republish to apply the new look.")}
        </p>
      ) : null}
    </div>
  );
}

/** Inline image picker shared by the sign-in logo and browser favicon settings. */
function AppImageChoice({
  value,
  onChange,
  title,
  description,
  chooseTooltip,
  chooseAriaLabel,
  removeTooltip,
  removeAriaLabel,
  alt,
  sizeError,
  readError,
  previewClassName,
  testId,
}: {
  value: string | null;
  onChange: (next: string | null) => void;
  title: string;
  description: string;
  chooseTooltip: string;
  chooseAriaLabel: string;
  removeTooltip: string;
  removeAriaLabel: string;
  alt: string;
  sizeError: string;
  readError: string;
  previewClassName: string;
  testId: string;
}) {
  const { t: i18nT } = useI18n();
  const fileRef = useRef<HTMLInputElement>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const choose = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!(LOGO_TYPES as readonly string[]).includes(file.type)) {
      setProblem(i18nT("Choose an SVG, PNG, JPEG or WebP image."));
      return;
    }
    if (file.size > MAX_LOGO_BYTES) {
      setProblem(sizeError);
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      setProblem(null);
      onChange(typeof reader.result === "string" ? reader.result : null);
    };
    reader.onerror = () => setProblem(readError);
    reader.readAsDataURL(file);
  };

  return (
    <div className="space-y-2 px-3.5 py-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1 space-y-0.5">
          <div className="text-label font-medium text-foreground">{title}</div>
          <p className="text-xs text-muted-foreground">{description}</p>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {value ? (
            <img src={value} alt={alt} className={previewClassName} />
          ) : null}
          <ShellTooltip label={chooseTooltip}>
            <Button
              type="button"
              variant="outline"
              size="xs"
              aria-label={chooseAriaLabel}
              onClick={() => fileRef.current?.click()}
            >
              <IconPhotoUp />
              {value ? i18nT("Replace") : i18nT("Upload")}
            </Button>
          </ShellTooltip>
          {value ? (
            <ShellTooltip label={removeTooltip}>
              <Button
                type="button"
                variant="ghost"
                size="icon-xs"
                aria-label={removeAriaLabel}
                onClick={() => {
                  setProblem(null);
                  onChange(null);
                }}
              >
                <IconTrash />
              </Button>
            </ShellTooltip>
          ) : null}
          <input
            ref={fileRef}
            type="file"
            accept={LOGO_TYPES.join(",")}
            className="hidden"
            onChange={choose}
            data-testid={testId}
          />
        </div>
      </div>
      {problem ? (
        <p className="text-xs text-destructive" role="alert">
          {problem}
        </p>
      ) : null}
    </div>
  );
}
