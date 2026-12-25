import type { ReactNode } from "react";
import { IconFile, IconFolder, IconTag, IconX } from "@tabler/icons-react";
import { defineSourceText } from "@/lib/i18n";
import { ReachItem } from "./ReachItem";
import { count, type ResourcePicker } from "./resourcePickers";
import type { ItemPath } from "./useLoginPaths";

/** Always-visible statement of exactly what will sync. */
export function SelectionSummary({
  everything,
  picker,
  providerName,
  items,
  files,
  labels,
  onRemove,
  mode = "sync",
  details,
}: {
  everything: boolean;
  picker: ResourcePicker;
  providerName: string;
  items: string[];
  files: string[];
  labels: Record<string, string>;
  onRemove?: (id: string, isFile: boolean) => void;
  /** "sync" describes a source; "reach" describes the limit on a login. */
  mode?: "sync" | "reach";
  details?: ReactNode;
}) {
  const parts = [
    items.length ? count(items.length, picker.noun) : null,
    files.length && picker.fileNoun
      ? count(files.length, picker.fileNoun)
      : null,
  ].filter(Boolean);
  return (
    <div className="rounded-lg border bg-surface-raised p-3 text-body">
      <p className="font-medium">
        {everything
          ? mode === "reach"
            ? defineSourceText(
                "Lodge can reach everything this {value0} login can see.",
                {
                  value0: providerName,
                },
              )
            : defineSourceText(
                "Syncing everything this {value0} login can see.",
                {
                  value0: providerName,
                },
              )
          : parts.length
            ? mode === "reach"
              ? defineSourceText(
                  "Limited to {value0}. Nothing else in {value1} is read.",
                  {
                    value0: parts.join(defineSourceText(" and ")),
                    value1: providerName,
                  },
                )
              : defineSourceText(
                  "Syncing {value0}. Nothing else in {value1} is read.",
                  {
                    value0: parts.join(defineSourceText(" and ")),
                    value1: providerName,
                  },
                )
            : defineSourceText("Nothing chosen yet.")}
      </p>
      {details}
      {!everything &&
        details === undefined &&
        (items.length > 0 || files.length > 0) && (
          <ul className="mt-2 flex max-h-28 flex-wrap gap-1.5 overflow-y-auto">
            {[
              ...items.map((id) => [id, false] as const),
              ...files.map((id) => [id, true] as const),
            ].map(([id, isFile]) => (
              <li
                key={id}
                className="inline-flex max-w-full items-center gap-1 rounded-full border bg-background py-0.5 pl-2 pr-1 text-xs"
              >
                {isFile ? (
                  <IconFile className="size-3" />
                ) : picker.folders ? (
                  <IconFolder className="size-3" />
                ) : (
                  <IconTag className="size-3" />
                )}
                <span className="truncate">
                  {labels[id] ?? defineSourceText("Name unavailable")}
                </span>
                {onRemove && (
                  <button
                    aria-label={defineSourceText("Stop syncing {value0}", {
                      value0: labels[id] ?? defineSourceText("this item"),
                    })}
                    className="rounded-full p-0.5 hover:bg-surface-hover"
                    onClick={() => onRemove(id, isFile)}
                  >
                    <IconX className="size-3" />
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
    </div>
  );
}

/** Names we can show for a saved scope, plus one status for the lookup. */
export function SelectionDetails({
  items,
  files,
  labels,
  paths,
  loading,
  error,
  picker,
  config,
}: {
  items: string[];
  files: string[];
  labels: Record<string, string>;
  paths: Record<string, ItemPath>;
  loading: boolean;
  error: string | null;
  picker: ResourcePicker;
  /** The settings that name an item's site or workspace, for its link. */
  config: Record<string, unknown>;
}) {
  const selected = [
    ...items.map((id) => ({
      id,
      kind: picker.folders ? ("folder" as const) : ("item" as const),
    })),
    ...files.map((id) => ({ id, kind: "file" as const })),
  ];
  const named = selected.filter(({ id }) => paths[id]?.name || labels[id]);
  const unnamed = selected.length - named.length;
  const unavailable = selected.filter(
    ({ id }) => paths[id]?.found === false,
  ).length;
  return (
    <>
      {named.length > 0 && (
        <ul className="mt-2 max-h-44 space-y-1.5 overflow-y-auto">
          {named.map(({ id, kind }) => (
            <li key={id}>
              <ReachItem
                label={labels[id]}
                path={paths[id]?.found ? paths[id] : undefined}
                kind={kind}
                url={picker.link?.(id, config, kind)}
              />
            </li>
          ))}
        </ul>
      )}
      {error ? (
        <p role="alert" className="mt-2 text-destructive">
          {defineSourceText(
            "Couldn’t verify the selected items. Ask the connection owner to check the login.",
          )}
        </p>
      ) : loading && unnamed > 0 ? (
        <p role="status" className="mt-2 text-muted-foreground">
          {defineSourceText("Looking up…")}
        </p>
      ) : unavailable > 0 || unnamed > 0 ? (
        <p className="mt-2 text-muted-foreground">
          {unavailable > 0
            ? defineSourceText("{value0} unavailable to this login.", {
                value0: count(
                  unavailable,
                  files.length ? ["item", "items"] : picker.noun,
                ),
              })
            : defineSourceText("Name unavailable")}
        </p>
      ) : null}
    </>
  );
}
