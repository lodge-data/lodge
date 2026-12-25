import { IconKey, IconMoon, IconSun } from "@tabler/icons-react";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { Appearance } from "./publicAppAppearance";
import { BuiltWithLodgeBadge } from "./PublicAppBadge";

const CHIP =
  "rounded-full border border-border/60 bg-background/85 text-muted-foreground shadow-sm backdrop-blur-sm transition-colors hover:border-border hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring";

/**
 * The corner of every public app link: the viewer's light/dark switch (absent
 * when the publisher pinned one mode), a signed-in guest's password and
 * sign-in settings, and the "Built with Lodge" badge unless the publisher hid it.
 */
export function PublicAppCorner({
  appearance,
  onToggleAppearance,
  onManageSignIn = null,
}: {
  appearance: Appearance;
  onToggleAppearance: (() => void) | null;
  /** Open a signed-in guest's password settings; `null` for anyone else. */
  onManageSignIn?: (() => void) | null;
}) {
  return (
    <div className="absolute right-3 bottom-3 z-10 flex items-center gap-1.5">
      {onManageSignIn ? <ManageSignInButton onOpen={onManageSignIn} /> : null}
      {onToggleAppearance ? (
        <AppearanceToggle appearance={appearance} onToggle={onToggleAppearance} />
      ) : null}
      <BuiltWithLodgeBadge className={CHIP} />
    </div>
  );
}

function AppearanceToggle({
  appearance,
  onToggle,
}: {
  appearance: Appearance;
  onToggle: () => void;
}) {
  const { t: i18nT } = useI18n();
  const label =
    appearance === "dark"
      ? i18nT("Switch to light mode")
      : i18nT("Switch to dark mode");
  const Icon = appearance === "dark" ? IconSun : IconMoon;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          onClick={onToggle}
          className={cn("inline-flex size-6 items-center justify-center", CHIP)}
        >
          <Icon className="size-3.5" aria-hidden />
        </button>
      </TooltipTrigger>
      <TooltipContent side="top" sideOffset={6}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

function ManageSignInButton({ onOpen }: { onOpen: () => void }) {
  const { t: i18nT } = useI18n();
  const label = i18nT("Password and sign-in");
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          onClick={onOpen}
          className={cn("inline-flex size-6 items-center justify-center", CHIP)}
        >
          <IconKey className="size-3.5" aria-hidden />
        </button>
      </TooltipTrigger>
      <TooltipContent side="top" sideOffset={6}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

export function PublicAppSkeleton() {
  return (
    <div
      className="flex h-full w-full flex-col gap-3 bg-background p-6"
      aria-busy="true"
    >
      <Skeleton className="h-8 w-56" />
      <Skeleton className="h-4 w-80" />
      <Skeleton className="min-h-0 w-full flex-1" />
    </div>
  );
}
