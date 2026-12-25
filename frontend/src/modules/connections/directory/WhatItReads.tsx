import { ShowMore } from "@/components/ui/show-more";
import type { ConnectorTypeSpec } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import { titleFor } from "@/modules/admin/connectors/schemaForm/schemaUtils";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import { ReachItem } from "@/modules/admin/connectors/connectorSetup/ReachItem";
import { RESOURCE_PICKERS } from "@/modules/admin/connectors/connectorSetup/resourcePickers";
import { useLoginPaths } from "@/modules/admin/connectors/connectorSetup/useLoginPaths";
import type { LoginChange } from "../syncWarningList";
import type { ProjectConnection } from "../useProjectConnections";
import { differentAccounts } from "./loginIdentity";
import { SettingValue } from "./SettingValue";
import { readScope, sharedPlace, type ReadScope } from "./syncInventory";

/** Items shown before "Show N more". */
const ITEM_LIMIT = 8;

/**
 * The "What it reads" cell of a connection: everything its login sees, the
 * settings that choose what it reads, or the chosen items by name.
 */
export function WhatItReads({
  source,
  account,
  spec,
  provider,
  projectId,
}: {
  source: ProjectConnection;
  account: ConnectedAccount | undefined;
  spec: ConnectorTypeSpec | undefined;
  provider: string;
  projectId: string;
}) {
  const scope = readScope(source, account, spec);
  if (scope.everything)
    return (
      <p>
        {scope.pickable || source.account_id
          ? defineSourceText("Everything this {value0} login can see", { value0: provider })
          : defineSourceText("Everything it is set up to read")}
      </p>
    );
  if (scope.settings.length > 0)
    return <ScopeSettings source={source} settings={scope.settings} />;
  const now = account?.provider_login ?? source.provider_login;
  const before = account ? account.previous_provider_login : source.previous_provider_login;
  return (
    <ChosenNames
      source={source}
      projectId={projectId}
      scope={scope}
      loginChange={now && before && differentAccounts(now, before) ? { now, before } : null}
    />
  );
}

/** The settings that choose what a source with no picker reads, by title. */
function ScopeSettings({
  source,
  settings,
}: {
  source: ProjectConnection;
  settings: ReadScope["settings"];
}) {
  const labels = (source.config_json?.resource_labels as Record<string, string> | undefined) ?? {};
  return (
    <dl className="max-h-28 space-y-0.5 overflow-y-auto">
      {settings.map(({ key, value, field }) => (
        <div key={key} className="break-words">
          <dt className="inline text-muted-foreground">{titleFor(key, field)}: </dt>
          <dd className="inline">
            <SettingValue value={value} labels={labels} field={field} />
          </dd>
        </div>
      ))}
    </dl>
  );
}

/**
 * The items a source reads, by name. Names saved with the source or read by
 * its last sync show at once; only when one is missing are this source's
 * items looked up, so the list never waits on the provider otherwise. A
 * place every item shares ("acme.example") is said once above the list,
 * and items no lookup could name are counted rather than listed.
 */
function ChosenNames({
  source,
  projectId,
  scope,
  loginChange,
}: {
  source: ProjectConnection;
  projectId: string;
  scope: ReadScope;
  loginChange: LoginChange | null;
}) {
  const picker = RESOURCE_PICKERS[source.connector_type];
  const unnamed = scope.items.some((item) => item.name === null);
  const lookup = useLoginPaths(
    unnamed || picker?.linkFromLookup ? source.account_id : null,
    projectId,
    source.connector_type,
    source.id,
  );
  const resolved = scope.items.map((item) => ({
    ...item,
    path: item.name === null ? lookup.paths[item.id] : undefined,
  }));
  // Items the login can no longer open are counted once, below the list.
  const unseen = resolved.filter((item) => item.path && !item.path.found);
  const shown = resolved.filter(
    (item) =>
      !(item.path && !item.path.found) && (item.name !== null || item.path || lookup.loading),
  );
  const nameless = resolved.length - shown.length - unseen.length;
  const shared = sharedPlace(shown.map((item) => item.path));
  const noun = () =>
    picker?.noun ?? [
      defineSourceText("item"),
      defineSourceText("items"),
    ];
  return (
    <div className="space-y-1">
      {shared.length > 0 && (
        <p className="break-words text-xs text-muted-foreground">
          {defineSourceText("In {value0}", { value0: shared.join(" › ") })}
        </p>
      )}
      <ShowMore
        items={shown}
        limit={ITEM_LIMIT}
        render={(visible) => (
          <ul className="space-y-0.5">
            {visible.map((item) => (
              <li key={item.id} className="break-words">
                <ReachItem
                  label={item.name ?? undefined}
                  path={
                    item.path && { ...item.path, path: item.path.path?.slice(shared.length) }
                  }
                  loading={lookup.loading}
                  kind={item.kind}
                  url={lookup.paths[item.id]?.url ?? item.url}
                />
              </li>
            ))}
          </ul>
        )}
      />
      <UnseenItems
        names={unseen.map((item) => item.name ?? defineSourceText("Name unavailable"))}
        noun={noun()}
        loginChange={loginChange}
      />
      {nameless > 0 && (
        <p className="text-muted-foreground">
          {nameless === 1
            ? defineSourceText("1 {value0} Lodge couldn't name", { value0: noun()[0] })
            : defineSourceText("{value0} {value1} Lodge couldn't name", {
                value0: nameless,
                value1: noun()[1],
              })}
        </p>
      )}
      {lookup.error && (
        <p role="alert" className="text-xs text-destructive">
          {defineSourceText(
            "Couldn’t verify the selected items. Ask the connection owner to check the login.",
          )}
        </p>
      )}
    </div>
  );
}

/**
 * The chosen items the login can no longer open, counted in one line with
 * their names a click away. When the login was switched to another account,
 * the line says so: they were shared with the account it read as before.
 */
function UnseenItems({
  names,
  noun,
  loginChange,
}: {
  names: string[];
  /** [one, many] */
  noun: readonly string[];
  loginChange: LoginChange | null;
}) {
  if (names.length === 0) return null;
  const count = names.length;
  const what = count === 1 ? noun[0] : noun[1];
  return (
    <details className="text-muted-foreground">
      <summary className="cursor-pointer select-none text-amber-700 dark:text-amber-300">
        {loginChange
          ? count === 1
            ? defineSourceText(
                "1 {value0} isn't shared with {value1}, the account this login now uses. It was last read as {value2}.",
                { value0: what, value1: loginChange.now, value2: loginChange.before },
              )
            : defineSourceText(
                "{value0} {value1} aren't shared with {value2}, the account this login now uses. They were last read as {value3}.",
                { value0: count, value1: what, value2: loginChange.now, value3: loginChange.before },
              )
          : count === 1
            ? defineSourceText("1 {value0} this login can no longer see", { value0: what })
            : defineSourceText("{value0} {value1} this login can no longer see", {
                value0: count,
                value1: what,
              })}
      </summary>
      <ul className="mt-1 list-disc space-y-0.5 pl-5">
        {names.map((name, index) => (
          <li key={`${name}-${index}`} className="[overflow-wrap:anywhere]">
            {name}
          </li>
        ))}
      </ul>
    </details>
  );
}
