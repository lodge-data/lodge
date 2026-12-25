import { IconKey, IconWorld } from "@tabler/icons-react";

import { defineSourceText } from "@/lib/i18n";
import { cn } from "@/lib/utils";

/**
 * Whose sign-in a connection runs on, on its own line so it is never missed:
 * a shared or organization-wide connection still uses one person's login.
 *
 * ``login`` is the provider account the saved credentials belong to (the
 * Google account, the Slack workspace), which can differ from the Lodge
 * person who connected it. When Lodge knows it, it leads and the person is
 * named underneath as who connected it.
 */
export function SignedInAs({
  name,
  login = null,
  provider,
  isYou = false,
  kind = "login",
  size = "md",
}: {
  /** Person whose Lodge account owns this connection (or saved the key). */
  name?: string | null;
  /** The provider account the credentials belong to, when Lodge has learned it. */
  login?: string | null;
  /** Provider name (e.g. "Google Drive", "Asana") to distinguish provider vs Lodge account. */
  provider?: string;
  isYou?: boolean;
  /** A reusable login, a key saved on one source, or public data. */
  kind?: "login" | "key" | "public";
  size?: "md" | "lg";
}) {
  const text = size === "lg" ? "text-sm" : "text-xs";
  if (kind === "public")
    return (
      <span className={cn("flex items-center gap-2 text-muted-foreground", text)}>
        <IconWorld className="size-4 shrink-0" />
        {defineSourceText("No sign-in · public data")}
      </span>
    );
  if (kind === "key" && !name && !login)
    return (
      <span className={cn("flex items-center gap-2 text-muted-foreground", text)}>
        <IconKey className="size-4 shrink-0" />
        {defineSourceText("Key saved before Lodge recorded who saved it")}
      </span>
    );
  const who = isYou ? defineSourceText("you") : (name ?? defineSourceText("a teammate"));
  const initial = (login ?? (isYou ? "Y" : (name ?? "?"))).slice(0, 1).toUpperCase();
  const accountLabel = provider
    ? defineSourceText("{value0} account", { value0: provider })
    : defineSourceText("Provider account");
  return (
    <span className={cn("flex min-w-0 items-center gap-2", text)}>
      <span
        aria-hidden
        className={cn(
          "grid shrink-0 place-items-center rounded-full bg-foreground font-semibold text-background",
          size === "lg" ? "size-7 text-label" : "size-5 text-caption",
        )}
      >
        {initial}
      </span>
      {login ? (
        <span className="flex min-w-0 flex-col">
          <span className="min-w-0 [overflow-wrap:anywhere]">
            {accountLabel}: <strong className="font-semibold">{login}</strong>
          </span>
          {(name || isYou) && (
            <span className="min-w-0 text-muted-foreground [overflow-wrap:anywhere]">
              {kind === "key"
                ? defineSourceText("Saved in Lodge by {value0}", { value0: who })
                : defineSourceText("Lodge owner: {value0}", { value0: who })}
            </span>
          )}
        </span>
      ) : (
        <span className="min-w-0 [overflow-wrap:anywhere]">
          {kind === "key"
            ? defineSourceText("Saved in Lodge by")
            : defineSourceText("Lodge owner:")}{" "}
          <strong className="font-semibold">{who}</strong>
        </span>
      )}
    </span>
  );
}
