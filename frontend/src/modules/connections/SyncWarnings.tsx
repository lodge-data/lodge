import type { ConnectorSyncSummary } from "@/api/types";
import { Button } from "@/components/ui/button";
import { defineSourceText } from "@/lib/i18n";
import {
  groupedSyncWarnings,
  type LoginChange,
  type SkippedGroup,
} from "./syncWarningList";

/**
 * What the last sync could not do although it succeeded, such as a login that
 * needs reconnecting before it can read more. Items it skipped are counted in
 * one sentence per cause, with their names one click away, so twelve
 * unreadable sheets read as one problem rather than twelve. Renders nothing
 * after a clean sync.
 */
export function SyncWarnings({
  summary,
  loginChange = null,
  ownerName = null,
  onSignInAs,
  onSwitchAccount,
  onPickReplacements,
}: {
  summary: ConnectorSyncSummary | null | undefined;
  /** A switch of account on the login, which explains items it lost. */
  loginChange?: LoginChange | null;
  /** Lodge owner of the login when the viewer is not its owner. */
  ownerName?: string | null;
  /** Sign the login in again as this account. */
  onSignInAs?: (login: string) => void;
  /** Switch this connection to another account when the viewer cannot reconnect it. */
  onSwitchAccount?: () => void;
  /** Choose other items to read in place of the skipped ones. */
  onPickReplacements?: () => void;
}) {
  const { groups, others } = groupedSyncWarnings(summary, loginChange);
  if (groups.length === 0 && others.length === 0) return null;
  return (
    <div
      aria-label={defineSourceText("Notes from the last sync")}
      role="group"
      className="space-y-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-800 [overflow-wrap:anywhere] dark:text-amber-200"
    >
      {groups.map((group) => (
        <SkippedNote
          key={`${group.lostToSwitch}-${group.login}-${group.kind}`}
          group={group}
          change={loginChange}
          ownerName={ownerName}
          onSignInAs={onSignInAs}
          onSwitchAccount={onSwitchAccount}
          onPickReplacements={onPickReplacements}
        />
      ))}
      {others.length > 0 && (
        <ul className="space-y-1">
          {others.map((warning, index) => (
            <li key={`${warning.code}-${index}`} data-warning-code={warning.code}>
              {warning.message}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function SkippedNote({
  group,
  change,
  ownerName,
  onSignInAs,
  onSwitchAccount,
  onPickReplacements,
}: {
  group: SkippedGroup;
  change: LoginChange | null;
  ownerName?: string | null;
  onSignInAs?: (login: string) => void;
  onSwitchAccount?: () => void;
  onPickReplacements?: () => void;
}) {
  const count = group.names.length;
  const noun = count === 1 ? group.kind : `${group.kind}s`;
  const switched = group.lostToSwitch && change !== null;
  return (
    <div data-warning-code="configured_item_unreadable" className="space-y-1.5">
      <p>
        {switched
          ? count === 1
            ? defineSourceText(
                "1 {value0} isn't shared with {value1}, the account this login now uses. It was last read as {value2}.",
                { value0: noun, value1: change.now, value2: change.before },
              )
            : defineSourceText(
                "{value0} {value1} aren't shared with {value2}, the account this login now uses. They were last read as {value3}.",
                { value0: count, value1: noun, value2: change.now, value3: change.before },
              )
          : `${
              count === 1
                ? defineSourceText("The last sync skipped 1 {value0}.", { value0: noun })
                : defineSourceText("The last sync skipped {value0} {value1}.", {
                    value0: count,
                    value1: noun,
                  })
            } ${group.reasons.join(" ")}`}
      </p>
      <details>
        <summary className="cursor-pointer select-none">
          {count === 1
            ? defineSourceText("Show its name")
            : defineSourceText("Show the {value0} names", { value0: count })}
        </summary>
        <ul className="mt-1 max-h-48 list-disc space-y-0.5 overflow-y-auto pl-5">
          {group.names.map((name, index) => (
            <li key={`${name}-${index}`}>{name}</li>
          ))}
        </ul>
      </details>
      {switched && !onSignInAs && (
        <p className="text-xs">
          {defineSourceText(
            "Only {value0} (the Lodge owner of this login) can sign it back in as {value1}. You can switch this connection to your own login instead.",
            {
              value0: ownerName ?? defineSourceText("its owner"),
              value1: change.before,
            },
          )}
        </p>
      )}
      {(switched ? onSignInAs || onSwitchAccount : onPickReplacements) && (
        <div className="flex flex-wrap gap-2">
          {switched && onSignInAs && (
            <Button
              size="sm"
              className="h-auto max-w-full whitespace-normal py-1.5 text-left [overflow-wrap:anywhere]"
              onClick={() => onSignInAs(change.before)}
            >
              {defineSourceText("Sign in as {value0}", { value0: change.before })}
            </Button>
          )}
          {switched && !onSignInAs && onSwitchAccount && (
            <Button size="sm" onClick={onSwitchAccount}>
              {defineSourceText("Switch account")}
            </Button>
          )}
          {onPickReplacements && (
            <Button
              size="sm"
              variant={switched ? "outline" : "default"}
              onClick={onPickReplacements}
            >
              {defineSourceText("Pick replacements")}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
