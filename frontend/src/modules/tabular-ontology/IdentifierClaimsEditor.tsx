import { useEffect, useState } from "react";
import { IconCirclePlus, IconTrash } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { IconAction } from "@/components/ui/icon-action";
import { useI18n } from "@/lib/i18n";
import { listIdentityNamespaces, type IdentityNamespaceOption } from "./api";
import {
  DEFAULT_IDENTIFIER_ROLE,
  IDENTIFIER_CONFLICT_SCOPE_SOURCE_ASSET,
  IDENTIFIER_ROLES,
  blankIdentifierClaim,
  identifierClaimIssues,
  normalizeNamespaceName,
  type IdentifierClaimDraft,
} from "./mappingDraftIdentity";

type IdentifierRole = (typeof IDENTIFIER_ROLES)[number];

function roleLabels(
  i18nT: (text: string) => string,
): Record<IdentifierRole, string> {
  return {
    entity_unique: i18nT("Unique ID, one entity per value"),
    composite_component: i18nT("Part of a combined key"),
    grouping_key: i18nT("Groups related entities"),
    weak_signal: i18nT("Hint only, needs review"),
    forbidden_for_auto_merge: i18nT("Never merge on this alone"),
  };
}

type NamespaceState =
  | { status: "loading" }
  | { status: "ready"; options: IdentityNamespaceOption[] }
  | { status: "failed" };

const FIELD = "h-8 min-w-0 rounded border border-border bg-background px-2";

export function IdentifierClaimsEditor({
  claims,
  columns,
  resolutionDisabled,
  disabled,
  onChange,
}: {
  claims: IdentifierClaimDraft[];
  /** Identity columns plus mapped property columns. */
  columns: string[];
  /** True when the mapping turns identity resolution off entirely. */
  resolutionDisabled: boolean;
  disabled: boolean;
  onChange: (next: IdentifierClaimDraft[]) => void;
}) {
  const { t: i18nT } = useI18n();
  const [namespaces, setNamespaces] = useState<NamespaceState>({
    status: "loading",
  });
  useEffect(() => {
    // No abort signal, so concurrent mounts share one in-flight request.
    let cancelled = false;
    listIdentityNamespaces()
      .then((options) => {
        if (!cancelled) setNamespaces({ status: "ready", options });
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        console.warn("Identifier types could not be loaded", error);
        setNamespaces({ status: "failed" });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const labels: Record<string, string> = roleLabels(i18nT);
  const issuesByRow = new Map<number, string[]>();
  for (const issue of identifierClaimIssues(claims, columns)) {
    issuesByRow.set(issue.index, [
      ...(issuesByRow.get(issue.index) ?? []),
      issue.message,
    ]);
  }
  function update(index: number, patch: Partial<IdentifierClaimDraft>) {
    onChange(
      claims.map((claim, i) => (i === index ? { ...claim, ...patch } : claim)),
    );
  }

  return (
    <div
      className="space-y-2 rounded border border-border bg-background px-2 py-2 text-xs"
      data-testid="identifier-claims-editor"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="space-y-0.5">
          <span className="font-medium">{i18nT("Known IDs")}</span>
          <span className="block text-muted-foreground">
            {i18nT(
              "Mark columns that hold a registered ID, such as a league team ID. Lodge uses them to match the same entity across tables and projects.",
            )}
          </span>
        </span>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 shrink-0 text-xs"
          onClick={() =>
            onChange([...claims, blankIdentifierClaim(columns[0])])
          }
          disabled={disabled || columns.length === 0}
        >
          <IconCirclePlus className="h-3 w-3" />
          {i18nT("Add ID")}
        </Button>
      </div>
      {resolutionDisabled && claims.length > 0 && (
        <div className="rounded border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-amber-800 dark:text-amber-200">
          {i18nT(
            "Matching is turned off for this mapping, so these IDs are saved but not used.",
          )}
        </div>
      )}
      {namespaces.status === "failed" && (
        <div className="text-muted-foreground">
          {i18nT(
            "Could not load the list of ID types. Type the ID type name exactly as it is registered.",
          )}
        </div>
      )}
      {claims.map((claim, index) => {
        const role = claim.role ?? DEFAULT_IDENTIFIER_ROLE;
        const rowIssues = issuesByRow.get(index) ?? [];
        return (
          <div
            key={index}
            className="space-y-1 rounded border border-border p-2"
            data-testid="identifier-claim-row"
          >
            <div className="grid gap-2 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1fr)_auto]">
              <NamespaceField
                value={claim.namespace}
                state={namespaces}
                disabled={disabled}
                onChange={(namespace) => update(index, { namespace })}
              />
              <select
                value={claim.column}
                onChange={(event) =>
                  update(index, { column: event.target.value })
                }
                disabled={disabled}
                className={`${FIELD} font-mono`}
                aria-label={i18nT("ID column")}
              >
                <option value="">{i18nT("Choose a column")}</option>
                {optionsWith(columns, claim.column).map((column) => (
                  <option key={column} value={column}>
                    {column}
                  </option>
                ))}
              </select>
              <select
                value={role}
                onChange={(event) =>
                  update(index, { role: event.target.value })
                }
                disabled={disabled}
                className={FIELD}
                aria-label={i18nT("How Lodge uses this ID")}
              >
                {optionsWith([...IDENTIFIER_ROLES], role).map((option) => (
                  <option key={option} value={option}>
                    {labels[option] ?? option}
                  </option>
                ))}
              </select>
              <IconAction
                label={i18nT("Remove ID")}
                tone="danger"
                size="row"
                onClick={() => onChange(claims.filter((_, i) => i !== index))}
                disabled={disabled}
              >
                <IconTrash className="h-3.5 w-3.5" />
              </IconAction>
            </div>
            <ClaimOptions
              claim={claim}
              disabled={disabled}
              onChange={(patch) => update(index, patch)}
            />
            {rowIssues.map((message) => (
              <div key={message} role="alert" className="text-destructive">
                {message}
              </div>
            ))}
          </div>
        );
      })}
    </div>
  );
}

function NamespaceField({
  value,
  state,
  disabled,
  onChange,
}: {
  value: string;
  state: NamespaceState;
  disabled: boolean;
  onChange: (next: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const label = i18nT("ID type");
  if (state.status === "failed") {
    return (
      <input
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onBlur={() => onChange(normalizeNamespaceName(value))}
        disabled={disabled}
        className={`${FIELD} font-mono`}
        placeholder={i18nT("team_id")}
        aria-label={label}
      />
    );
  }
  const options = state.status === "ready" ? state.options : [];
  const labels = new Map(
    options.map((option) => [option.name, option.display_name]),
  );
  return (
    <select
      value={value}
      onChange={(event) => onChange(event.target.value)}
      disabled={disabled || state.status === "loading"}
      className={FIELD}
      aria-label={label}
    >
      <option value="">
        {state.status === "loading"
          ? i18nT("Loading ID types...")
          : options.length === 0
            ? i18nT("No ID types are registered")
            : i18nT("Choose an ID type")}
      </option>
      {optionsWith([...labels.keys()], value).map((name) => (
        <option key={name} value={name}>
          {labels.get(name) || name}
        </option>
      ))}
    </select>
  );
}

function ClaimOptions({
  claim,
  disabled,
  onChange,
}: {
  claim: IdentifierClaimDraft;
  disabled: boolean;
  onChange: (patch: Partial<IdentifierClaimDraft>) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <details className="text-muted-foreground">
      <summary className="cursor-pointer select-none">
        {i18nT("More options")}
      </summary>
      <div className="mt-1 flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-1">
          <span>{i18nT("Confidence")}</span>
          <input
            type="number"
            min={0}
            max={1}
            step={0.05}
            value={claim.confidence ?? ""}
            placeholder="1"
            onChange={(event) =>
              onChange({
                confidence:
                  event.target.value === "" ? null : Number(event.target.value),
              })
            }
            disabled={disabled}
            className={`${FIELD} h-7 w-20`}
          />
        </label>
        <label className="flex items-center gap-1">
          <input
            type="checkbox"
            checked={
              claim.conflict_scope === IDENTIFIER_CONFLICT_SCOPE_SOURCE_ASSET
            }
            onChange={(event) =>
              onChange({
                conflict_scope: event.target.checked
                  ? IDENTIFIER_CONFLICT_SCOPE_SOURCE_ASSET
                  : null,
              })
            }
            disabled={disabled}
          />
          {i18nT("Only treat clashes within this table as conflicts")}
        </label>
        <label className="flex items-center gap-1">
          <input
            type="checkbox"
            checked={claim.use_as_composite_component !== false}
            onChange={(event) =>
              onChange({ use_as_composite_component: event.target.checked })
            }
            disabled={disabled}
          />
          {i18nT("Use in the combined key")}
        </label>
      </div>
    </details>
  );
}

/** Keep a stored value selectable even when it is not one of the offered options. */
function optionsWith(options: string[], value: string): string[] {
  return value && !options.includes(value) ? [...options, value] : options;
}
