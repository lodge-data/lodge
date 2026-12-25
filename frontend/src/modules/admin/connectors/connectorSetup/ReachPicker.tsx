import type { SchemaFormValue } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import { ReachItem } from "./ReachItem";
import { SelectionSummary } from "./SelectionSummary";
import { RESOURCE_PICKERS, chosenIds, type ResourcePicker } from "./resourcePickers";
import { namedLabels } from "./namedLabels";
import { useLoginPaths } from "./useLoginPaths";

/**
 * Choose part of what a login already reaches. Used whenever someone other
 * than its owner sets up a source, from a pipeline or this page, and to change
 * what an existing source syncs: the login's reach is the menu, by name.
 */
export function ReachPicker({
  provider,
  providerName,
  reach,
  owner,
  value,
  onChange,
  accountId,
  projectId,
}: {
  provider: string;
  providerName: string;
  /** The login's resource_config: everything its owner made reachable. */
  reach: SchemaFormValue;
  /** Whose login it is, when not yours. */
  owner?: string | null;
  value: SchemaFormValue;
  onChange: (value: SchemaFormValue) => void;
  /** The login, so each item can be shown where it lives. */
  accountId: string;
  projectId: string;
}) {
  const picker = RESOURCE_PICKERS[provider] as ResourcePicker;
  const { paths, loading } = useLoginPaths(accountId, projectId, provider);
  const labels = namedLabels(
    {
      ...((reach.resource_labels as Record<string, string> | undefined) ?? {}),
      ...((value.resource_labels as Record<string, string> | undefined) ?? {}),
    },
    paths,
  );
  const fields = [picker.itemField, ...(picker.fileField ? [picker.fileField] : [])];
  const offered = fields.flatMap((field) =>
    chosenIds(reach, field).map((id) => ({ id, field, isFile: field === picker.fileField })),
  );
  const items = chosenIds(value, picker.itemField);
  const files = picker.fileField ? chosenIds(value, picker.fileField) : [];

  if (offered.length === 0)
    return (
      <div className="space-y-2">
        <SelectionSummary
          everything
          picker={picker}
          providerName={providerName}
          items={[]}
          files={[]}
          labels={labels}
        />
        {owner && (
          <p className="text-xs text-muted-foreground">
            {defineSourceText(
              "Only {value0} can browse their {value1}. To sync just part of it, ask them to pick it, or connect your own login.",
              { value0: owner, value1: providerName },
            )}
          </p>
        )}
      </div>
    );

  const set = (field: string, ids: string[]) =>
    onChange({ ...value, [field]: picker.multiple ? ids : (ids[0] ?? ""), resource_labels: labels });

  return (
    <div className="space-y-3">
      <div>
        <p className="text-sm font-semibold">
          {defineSourceText("What should this sync?")}
        </p>
        <p className="text-xs text-muted-foreground">
          {defineSourceText(
            "This login reaches the {value0} below. Untick any you don't need here.",
            { value0: picker.noun[1] },
          )}
        </p>
      </div>
      <ul className="max-h-52 divide-y overflow-y-auto rounded-lg border">
        {offered.map(({ id, field, isFile }) => {
          const chosen = chosenIds(value, field);
          return (
            <li key={`${field}:${id}`}>
              <label className="flex cursor-pointer items-center gap-3 px-3 py-2 text-sm hover:bg-surface-hover">
                <input
                  type={picker.multiple ? "checkbox" : "radio"}
                  className="size-4"
                  checked={chosen.includes(id)}
                  onChange={(event) =>
                    set(
                      field,
                      event.target.checked
                        ? [...new Set([...chosen, id])]
                        : chosen.filter((item) => item !== id),
                    )
                  }
                />
                <span className="min-w-0 flex-1">
                  <ReachItem
                    label={labels[id]}
                    path={paths[id]}
                    loading={loading}
                    kind={isFile ? "file" : picker.folders ? "folder" : "item"}
                  />
                </span>
              </label>
            </li>
          );
        })}
      </ul>
      <SelectionSummary
        everything={false}
        picker={picker}
        providerName={providerName}
        items={items}
        files={files}
        labels={labels}
      />
    </div>
  );
}
