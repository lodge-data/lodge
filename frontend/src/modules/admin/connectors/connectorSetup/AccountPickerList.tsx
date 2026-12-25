import { IconAlertTriangle, IconPlus, IconUser } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Disclosure } from "@/components/ui/disclosure";
import { defineSourceText } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { groupByProviderAccount } from "@/modules/connections/directory/loginIdentity";
import type { ConnectedAccount } from "./types";

/**
 * Deduplicated account picker for the guided connection wizard.
 * Shows each provider account once (by real email/workspace instead of
 * repeated "Google Drive" rows), marks the recommended account, and puts
 * "Use a different account" last.
 */
export function AccountPickerList({
  accounts,
  providerName,
  selectedId,
  usageCounts,
  onSelect,
}: {
  accounts: ConnectedAccount[];
  providerName: string;
  selectedId: string;
  /** Optional number of connections using each account id in this project. */
  usageCounts?: ReadonlyMap<string, number>;
  onSelect: (accountId: string) => void;
}) {
  const groups = groupByProviderAccount(accounts);
  if (groups.length === 0) return null;

  // Pick one representative login per provider account: prefer the currently
  // selected one, then the viewer's own active login, then the first active one.
  const choices = groups.map((group) => {
    const primary =
      group.accounts.find((a) => a.id === selectedId) ??
      group.accounts.find((a) => a.is_owner && a.status === "active") ??
      group.accounts.find((a) => a.status === "active") ??
      group.accounts[0];
    const totalConnections = group.accounts.reduce(
      (sum, acc) => sum + (usageCounts?.get(acc.id) ?? 0),
      0,
    );
    return { login: group.login, account: primary, totalConnections, count: group.accounts.length };
  });

  const isHealthy = (a: ConnectedAccount) =>
    a.status === "active" && !a.previous_provider_login;
  const recommendedId =
    choices.find((c) => isHealthy(c.account) && c.totalConnections > 0)?.account.id ??
    choices.find((c) => isHealthy(c.account))?.account.id ??
    choices.find((c) => c.account.status === "active" && c.totalConnections > 0)?.account.id ??
    choices.find((c) => c.account.status === "active")?.account.id ??
    null;

  const namedChoices = choices.filter((c) => c.login !== null);
  const unnamedChoices = choices.filter((c) => c.login === null);
  const primaryChoices = namedChoices.length > 0 ? namedChoices : unnamedChoices;
  const foldedChoices = namedChoices.length > 0 ? unnamedChoices : [];

  const renderChoice = ({
    login,
    account,
    totalConnections,
  }: (typeof choices)[number]) => {
    const isSelected = selectedId === account.id;
    const isRecommended = account.id === recommendedId;
    const label = login ?? account.display_name;
    const ownerText = account.is_owner
      ? defineSourceText("Lodge owner: you")
      : account.owner_name
        ? defineSourceText("Lodge owner: {value0}", { value0: account.owner_name })
        : null;
    const usageText =
      totalConnections === 1
        ? defineSourceText("Used by 1 connection")
        : totalConnections > 1
          ? defineSourceText("Used by {value0} connections", {
              value0: String(totalConnections),
            })
          : null;
    const secondary = [ownerText, usageText].filter(Boolean).join(" · ");

    return (
      <button
        key={account.id}
        type="button"
        role="radio"
        aria-checked={isSelected}
        onClick={() => onSelect(account.id)}
        className={cn(
          "flex w-full min-w-0 cursor-pointer items-center gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          isSelected
            ? "selection-glass text-foreground"
            : "border-border bg-background hover:border-selection-border hover:bg-surface-hover",
        )}
      >
        <span
          aria-hidden
          className={cn(
            "grid size-4 shrink-0 place-items-center rounded-full border",
            isSelected
              ? "border-foreground bg-foreground"
              : "border-muted-foreground/50 bg-background",
          )}
        >
          {isSelected && <span className="size-1.5 rounded-full bg-background" />}
        </span>
        <span className="grid size-8 shrink-0 place-items-center rounded-lg border bg-surface-raised">
          <IconUser className="size-4 text-muted-foreground" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex min-w-0 flex-wrap items-center gap-2">
            <span className="min-w-0 text-body font-medium [overflow-wrap:anywhere]">
              {label}
            </span>
            {isRecommended && (
              <span className="shrink-0 rounded-full bg-surface-raised px-2 py-0.5 text-caption font-medium text-foreground">
                {defineSourceText("Recommended")}
              </span>
            )}
          </span>
          {secondary && (
            <span className="block text-label text-muted-foreground [overflow-wrap:anywhere]">
              {secondary}
            </span>
          )}
        </span>
      </button>
    );
  };

  return (
    <div className="space-y-2" role="radiogroup" aria-label={defineSourceText("Account")}>
      <p className="text-sm font-medium">
        {defineSourceText("Which {value0} account should this use?", { value0: providerName })}
      </p>
      <div className="space-y-2">
        {primaryChoices.map(renderChoice)}
        {foldedChoices.length > 0 && (
          <Disclosure
            summary={
              foldedChoices.length === 1
                ? defineSourceText("1 older login without a recorded email")
                : defineSourceText("{value0} older logins without a recorded email", {
                    value0: foldedChoices.length,
                  })
            }
          >
            <div className="space-y-2 pt-1.5">{foldedChoices.map(renderChoice)}</div>
          </Disclosure>
        )}

        <button
          type="button"
          role="radio"
          aria-checked={selectedId === ""}
          onClick={() => onSelect("")}
          className={cn(
            "flex w-full min-w-0 cursor-pointer items-center gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            selectedId === ""
              ? "selection-glass text-foreground"
              : "border-border bg-background hover:border-selection-border hover:bg-surface-hover",
          )}
        >
          <span
            aria-hidden
            className={cn(
              "grid size-4 shrink-0 place-items-center rounded-full border",
              selectedId === ""
                ? "border-foreground bg-foreground"
                : "border-muted-foreground/50 bg-background",
            )}
          >
            {selectedId === "" && <span className="size-1.5 rounded-full bg-background" />}
          </span>
          <span className="grid size-8 shrink-0 place-items-center rounded-lg border bg-surface-raised">
            <IconPlus className="size-4 text-muted-foreground" />
          </span>
          <span className="min-w-0 flex-1">
            <span className="block text-body font-medium">
              {defineSourceText("Sign in with a different {value0} account", {
                value0: providerName,
              })}
            </span>
            <span className="block text-label text-muted-foreground">
              {defineSourceText("Connect another {value0} account under your Lodge account.", {
                value0: providerName,
              })}
            </span>
          </span>
        </button>
      </div>
    </div>
  );
}

/**
 * Shown right after connecting a new login when existing connections on the
 * same provider cannot read their files: offers one click to switch all of
 * them to the new login instead of making the user re-pick files.
 */
export function RebindBrokenOffer({
  connections,
  providerLogin,
  busy,
  error,
  onUseForBroken,
  onPickNewInstead,
}: {
  connections: { id: string; display_name: string }[];
  providerLogin?: string | null;
  busy: boolean;
  error: string | null;
  onUseForBroken: () => void;
  onPickNewInstead: () => void;
}) {
  const count = connections.length;
  return (
    <div className="space-y-4">
      <div className="flex items-start gap-2.5 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3.5 text-sm">
        <IconAlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-600 dark:text-amber-400" />
        <div className="min-w-0 space-y-1">
          <p className="font-medium">
            {count === 1
              ? defineSourceText("1 existing connection here can't read its files.")
              : defineSourceText("{value0} existing connections here can't read their files.", {
                  value0: String(count),
                })}
          </p>
          <p className="text-xs text-muted-foreground">
            {providerLogin
              ? defineSourceText(
                  "Switch them to {value0} to keep every sheet and schedule they already have.",
                  { value0: providerLogin },
                )
              : defineSourceText(
                  "Switch them to this login to keep every sheet and schedule they already have.",
                )}
          </p>
        </div>
      </div>

      <ul className="max-h-48 divide-y overflow-y-auto rounded-lg border text-sm">
        {connections.map((item) => (
          <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
            <span className="min-w-0 flex-1 font-medium [overflow-wrap:anywhere]">
              {item.display_name}
            </span>
            <span className="shrink-0 text-xs text-muted-foreground">
              {defineSourceText("Keeps current selection")}
            </span>
          </li>
        ))}
      </ul>

      {error && (
        <p role="alert" className="text-sm text-destructive [overflow-wrap:anywhere]">
          {error}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <Button
          className="h-auto max-w-full whitespace-normal py-2 text-left"
          disabled={busy}
          onClick={onUseForBroken}
        >
          {count === 1
            ? defineSourceText("Use this login for the 1 connection that can't read its files")
            : defineSourceText(
                "Use this login for the {value0} connections that can't read their files",
                { value0: String(count) },
              )}
        </Button>
        <button
          type="button"
          className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
          disabled={busy}
          onClick={onPickNewInstead}
        >
          {defineSourceText("Bring in new data instead")}
        </button>
      </div>
    </div>
  );
}
