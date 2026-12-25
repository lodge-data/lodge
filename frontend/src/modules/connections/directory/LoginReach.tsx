import type { ReactNode } from "react";

import type { ConnectorTypeSpec } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import {
  FolderPathItem,
  ReachItem,
} from "@/modules/admin/connectors/connectorSetup/ReachItem";
import { SelectionDetails, SelectionSummary } from "@/modules/admin/connectors/connectorSetup/SelectionSummary";
import {
  RESOURCE_PICKERS,
  chosenIds,
  chosenItems,
  pickerFields,
} from "@/modules/admin/connectors/connectorSetup/resourcePickers";
import { titleFor } from "@/modules/admin/connectors/schemaForm/schemaUtils";
import {
  useLoginPaths,
  type ItemPath,
} from "@/modules/admin/connectors/connectorSetup/useLoginPaths";
import {
  categoryName,
  ingestRules,
  modeWords,
  type IngestRules,
} from "./ingestRules";
import { SettingValue } from "./SettingValue";
import { isSet } from "./settingWords";

/** Shown in their own words below, never as raw settings. */
const DESCRIBED_ELSEWHERE = ["resource_labels", "ingest", "ingest_overrides"];

function Box({ children }: { children: ReactNode }) {
  return (
    <div className="space-y-3 rounded-lg border bg-surface-raised p-3 text-sm">
      {children}
    </div>
  );
}

function itemCount(n: number): string {
  return n === 1
    ? defineSourceText("1 item")
    : defineSourceText("{value0} items", { value0: n });
}

export function WhatComesIn({
  rules,
  provider,
  labels,
  paths,
  loading,
}: {
  rules: IngestRules;
  provider: string;
  labels: Record<string, string>;
  paths: Record<string, ItemPath>;
  loading: boolean;
}) {
  const exceptions = rules.sources.length + rules.folders.length;
  const on = rules.base.filter((item) => item.mode !== "off");
  const off = rules.base.filter((item) => item.mode === "off");
  return (
    <Box>
      <p className="font-medium">
        {rules.allOff
          ? exceptions > 0
            ? defineSourceText(
                "Brings in only {value0} below. Everything else in {value1} is skipped.",
                { value0: itemCount(exceptions), value1: provider },
              )
            : defineSourceText(
                "Brings in nothing: every kind of file is turned off.",
              )
          : defineSourceText("What comes in from {value0}", {
              value0: provider,
            })}
      </p>
      {!rules.allOff && (
        <ul className="space-y-1">
          {on.map((item) => (
            <li key={item.category}>{modeWords(item.category, item.mode)}</li>
          ))}
          {off.length > 0 && (
            <li className="text-muted-foreground">
              {defineSourceText("Skipped: {value0}", {
                value0: off
                  .map((item) => categoryName(item.category))
                  .join(", "),
              })}
            </li>
          )}
        </ul>
      )}
      {exceptions > 0 && (
        <div className="space-y-1.5">
          {!rules.allOff && (
            <p className="text-muted-foreground">
              {defineSourceText("Handled differently:")}
            </p>
          )}
          <ul className="space-y-2">
            {rules.sources.map((item) => (
              <li key={`source:${item.id}`} className="space-y-0.5">
                <ReachItem
                  label={labels[item.id]}
                  path={paths[item.id]}
                  loading={loading}
                  kind="file"
                />
                <p className="pl-6 text-xs text-muted-foreground">
                  {item.changes
                    .map((change) => modeWords(change.category, change.mode))
                    .join(". ")}
                </p>
              </li>
            ))}
            {rules.folders.map((item) => (
              <li key={`folder:${item.path}`} className="space-y-0.5">
                <FolderPathItem path={item.path} />
                <p className="pl-6 text-xs text-muted-foreground">
                  {item.changes
                    .map((change) => modeWords(change.category, change.mode))
                    .join(". ")}
                </p>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Box>
  );
}

/**
 * Exactly what a login is limited to: where in the provider it reaches,
 * which kinds of files come in, and any other limit its owner set. Every item
 * appears where it lives ("My Drive › Clients › Roster"), never as an id.
 */
export function LoginReach({
  provider,
  spec,
  resourceConfig,
  accountId,
  projectId,
}: {
  provider: string;
  spec: ConnectorTypeSpec | undefined;
  resourceConfig: Record<string, unknown>;
  accountId: string;
  projectId: string;
}) {
  const labels =
    (resourceConfig.resource_labels as Record<string, string> | undefined) ??
    {};
  const connectorType = spec?.connector_type;
  const picker = connectorType ? RESOURCE_PICKERS[connectorType] : undefined;
  const { paths, loading, error } = useLoginPaths(
    accountId,
    projectId,
    connectorType,
  );
  const rules = ingestRules(resourceConfig);

  const covered = [
    ...(connectorType ? pickerFields(connectorType) : []),
    ...DESCRIBED_ELSEWHERE,
  ];
  const fields = spec?.config_schema?.properties ?? {};
  const otherLimits = Object.entries(resourceConfig).filter(
    ([key, value]) => !covered.includes(key) && isSet(value),
  );

  const items = picker ? chosenItems(picker, resourceConfig) : [];
  const files = picker?.fileField
    ? chosenIds(resourceConfig, picker.fileField)
    : [];
  const groupField = picker?.groups?.field ?? picker?.legacyGroupField;
  const group = groupField
    ? chosenIds(resourceConfig, groupField)[0]
    : undefined;
  const chosen = items.length > 0 || files.length > 0;
  const placeLimited = chosen || Boolean(group);

  return (
    <div className="space-y-3">
      {picker && placeLimited && (
        <div className="space-y-2">
          {group && !chosen && (
            <Box>
              <p className="font-medium">
                {defineSourceText(
                  "Limited to one shared drive. Nothing else in {value0} is read.",
                  {
                    value0: provider,
                  },
                )}
              </p>
              <ReachItem
                label={labels[group]}
                path={paths[group]}
                loading={loading}
                kind="folder"
                url={picker.link?.(group, resourceConfig, "folder")}
              />
            </Box>
          )}
          {chosen && (
            <SelectionSummary
              mode="reach"
              everything={false}
              picker={picker}
              providerName={provider}
              items={items}
              files={files}
              labels={labels}
              details={
                <SelectionDetails
                  items={items}
                  files={files}
                  labels={labels}
                  paths={paths}
                  loading={loading}
                  error={error}
                  picker={picker}
                  config={resourceConfig}
                />
              }
            />
          )}
        </div>
      )}
      {!placeLimited && !rules.allOff && (
        <Box>
          <p className="font-medium">
            {defineSourceText(
              "Lodge can reach everything this {value0} login can see.",
              {
                value0: provider,
              },
            )}
          </p>
        </Box>
      )}
      {rules.configured && (
        <WhatComesIn
          rules={rules}
          provider={provider}
          labels={labels}
          paths={paths}
          loading={loading}
        />
      )}
      {otherLimits.length > 0 && (
        <dl className="divide-y rounded-lg border bg-surface-raised text-sm">
          {otherLimits.map(([key, value]) => (
            <div key={key} className="flex flex-wrap gap-x-4 gap-y-1 p-3">
              <dt className="w-48 shrink-0 text-muted-foreground">
                {titleFor(key, fields[key])}
              </dt>
              <dd className="min-w-0 flex-1 break-words">
                <SettingValue value={value} labels={labels} field={fields[key]} />
              </dd>
            </div>
          ))}
        </dl>
      )}
      {error && !chosen && (
        <p role="alert" className="text-sm text-destructive">
          {defineSourceText(
            "Couldn't look up where these items live: {value0}",
            { value0: error },
          )}
        </p>
      )}
    </div>
  );
}
