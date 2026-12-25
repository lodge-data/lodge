import type { ManagedPipelineNodeRead } from "../api";
import type { ConnectorDatatableBindingField } from "../connectorBindingFields";
import { nodeTypeLabel } from "../managedPipelineUi";
import { useI18n } from "@/lib/i18n";

export function ConnectorBindingEditor({
  upstreams,
  fields,
  selections,
  disabled,
  onChange,
}: {
  upstreams: ManagedPipelineNodeRead[];
  fields: ConnectorDatatableBindingField[];
  selections: Record<string, string>;
  disabled: boolean;
  onChange: (nodeKey: string, configField: string) => void;
}) {
  const { t: i18nT } = useI18n();
  if (upstreams.length === 0) return null;

  const usedFields = new Map<string, string>();
  for (const upstream of upstreams) {
    const selected = selections[upstream.node_key] ?? "";
    if (selected) usedFields.set(selected, upstream.node_key);
  }

  return (
    <div className="space-y-2 rounded-md border border-border bg-background p-3">
      <div>
        <div className="text-label font-medium">
          {i18nT("Use upstream output as")}
        </div>
        <p className="mt-1 text-xs text-muted-foreground">
          {i18nT(
            "Pick the connector input field that should receive each upstream output at run time, or leave it as wait-only when this connector should just run after the upstream finishes.",
          )}
        </p>
      </div>
      {fields.length === 0 ? (
        <p className="rounded border border-dashed border-border px-3 py-2 text-xs text-muted-foreground">
          {i18nT(
            "This connector does not expose a DataTable input field. Selected upstreams are wait-only dependencies.",
          )}
        </p>
      ) : (
        <div className="space-y-2">
          {upstreams.map((upstream) => {
            const selectedField = selections[upstream.node_key] ?? "";
            return (
              <div
                key={upstream.node_key}
                className="grid gap-2 rounded border border-border bg-muted/20 px-3 py-2"
              >
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium">
                    {upstream.display_name || upstream.node_key}
                  </div>
                  <div className="truncate text-xs text-muted-foreground">
                    {nodeTypeLabel(upstream.node_type)} · {upstream.node_key}
                  </div>
                </div>
                <select
                  value={selectedField}
                  onChange={(event) =>
                    onChange(upstream.node_key, event.target.value)
                  }
                  disabled={disabled}
                  className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                >
                  <option value="">{i18nT("Wait only")}</option>
                  {fields.map((field) => {
                    const usedBy = usedFields.get(field.key);
                    const usedElsewhere =
                      usedBy !== undefined && usedBy !== upstream.node_key;
                    return (
                      <option
                        key={field.key}
                        value={field.key}
                        disabled={usedElsewhere}
                      >
                        {field.label} ({field.key})
                        {field.recommended ? i18nT("- default") : ""}
                      </option>
                    );
                  })}
                </select>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
