import { IconCopy, IconPlus, IconTrash } from "@tabler/icons-react";
import { useMemo, type ReactNode } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import {
  normalizeProperties,
  type OntologyProperty,
} from "@/modules/admin/adminOntologyUtils";
import { useI18n } from "@/lib/i18n";
import { PROPERTY_TYPES } from "@/modules/ontology-studio/propertyDefinitions";


const EMPTY_PROPERTY: OntologyProperty = {
  name: "",
  type: "string",
  required: false,
  description: "",
  enum_values: null,
};

export function AdminPageHeader({
  icon,
  title,
  description,
  actions,
}: {
  icon?: ReactNode;
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="flex items-start justify-between gap-3">
      <div className="min-w-0">
        <div className="flex min-h-8 items-center gap-2">
          {icon ? (
            <span className="text-muted-foreground [&_svg]:h-5 [&_svg]:w-5">
              {icon}
            </span>
          ) : null}
          <h1 className="truncate text-xl font-semibold leading-7">{title}</h1>
        </div>
        {description ? (
          <p className="mt-1 max-w-3xl text-sm leading-5 text-muted-foreground">
            {description}
          </p>
        ) : null}
      </div>
      {actions ? (
        <div className="flex shrink-0 items-center gap-2">{actions}</div>
      ) : null}
    </div>
  );
}

export function AdminMetricTile({
  label,
  value,
}: {
  label: string;
  value: ReactNode;
  tone?: "good" | "bad" | "warn" | "neutral";
}) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="truncate text-caption font-medium uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className="mt-0.5 truncate font-mono text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
    </div>
  );
}

export function PropertyListEditor({
  value,
  onChange,
}: {
  value: OntologyProperty[];
  onChange: (next: OntologyProperty[]) => void;
}) {
  const { t: i18nT } = useI18n();
  const addProperty = () => onChange([...value, { ...EMPTY_PROPERTY }]);
  const updateProperty = (index: number, patch: Partial<OntologyProperty>) => {
    onChange(
      value.map((property, idx) =>
        idx === index ? { ...property, ...patch } : property,
      ),
    );
  };
  const removeProperty = (index: number) => {
    onChange(value.filter((_, idx) => idx !== index));
  };

  return (
    <div className="space-y-2">
      {value.length === 0 ? (
        <div className="rounded border border-dashed border-border px-3 py-4 text-center text-xs text-muted-foreground">
          {i18nT("No properties defined.")}
        </div>
      ) : (
        value.map((property, index) => (
          <div
            key={index}
            className="grid grid-cols-1 gap-2 rounded border border-border bg-background p-2 sm:grid-cols-[1fr_8rem_6rem_auto]"
          >
            <label className="space-y-1">
              <span className="text-caption font-medium uppercase tracking-wide text-muted-foreground">
                {i18nT("Name")}
              </span>
              <input
                className="w-full rounded border border-border bg-background px-2 py-1 text-xs"
                placeholder={i18nT("e.g. email")}
                value={property.name}
                onChange={(event) =>
                  updateProperty(index, { name: event.target.value })
                }
              />
            </label>
            <label className="space-y-1">
              <span className="text-caption font-medium uppercase tracking-wide text-muted-foreground">
                {i18nT("Type")}
              </span>
              <select
                className="w-full rounded border border-border bg-background px-2 py-1 text-xs"
                value={property.type}
                onChange={(event) =>
                  updateProperty(index, {
                    type: event.target.value,
                    enum_values:
                      event.target.value === "enum"
                        ? (property.enum_values ?? [])
                        : null,
                  })
                }
              >
                {PROPERTY_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-end gap-1.5 pb-1 text-xs">
              <input
                type="checkbox"
                checked={property.required === true}
                onChange={(event) =>
                  updateProperty(index, { required: event.target.checked })
                }
              />
              {i18nT("Required")}
            </label>
            <div className="flex items-end">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-8 text-destructive hover:text-destructive"
                onClick={() => removeProperty(index)}
                aria-label={i18nT("Remove {value0}", {
                  value0: property.name || i18nT("property"),
                })}
              >
                <IconTrash size={14} />
              </Button>
            </div>
            <label className="space-y-1 sm:col-span-4">
              <span className="text-caption font-medium uppercase tracking-wide text-muted-foreground">
                {i18nT("Description")}
              </span>
              <input
                className="w-full rounded border border-border bg-background px-2 py-1 text-xs"
                value={property.description ?? ""}
                onChange={(event) =>
                  updateProperty(index, { description: event.target.value })
                }
              />
            </label>
            {property.type === "enum" ? (
              <label className="space-y-1 sm:col-span-4">
                <span className="text-caption font-medium uppercase tracking-wide text-muted-foreground">
                  {i18nT("Enum values")}
                </span>
                <input
                  className="w-full rounded border border-border bg-background px-2 py-1 text-xs"
                  placeholder={i18nT("comma-separated values")}
                  value={(property.enum_values ?? []).join(", ")}
                  onChange={(event) =>
                    updateProperty(index, {
                      enum_values: event.target.value
                        .split(",")
                        .map((part) => part.trim()),
                    })
                  }
                />
              </label>
            ) : null}
          </div>
        ))
      )}
      <Button type="button" variant="outline" size="sm" onClick={addProperty}>
        <IconPlus size={14} />
        {i18nT("Add property")}
      </Button>
    </div>
  );
}

export function PropertySummary({ properties }: { properties: unknown[] }) {
  const { t: i18nT } = useI18n();
  const normalized = normalizeProperties(
    properties as Record<string, unknown>[],
  );
  if (normalized.length === 0) {
    return (
      <span className="text-muted-foreground">{i18nT("No properties")}</span>
    );
  }
  return (
    <div className="flex flex-wrap gap-1">
      {normalized.slice(0, 4).map((property) => (
        <span
          key={property.name}
          className="rounded border border-border bg-muted px-1.5 py-0.5 text-caption"
        >
          {property.name}: {property.type}
          {property.required ? " *" : ""}
        </span>
      ))}
      {normalized.length > 4 ? (
        <span className="rounded border border-border bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">
          +{normalized.length - 4}
        </span>
      ) : null}
    </div>
  );
}

export function CopyableCode({
  value,
  label,
  className = "",
}: {
  value: string;
  /** What is being copied, for the button's name; defaults to the value. */
  label?: string;
  className?: string;
}) {
  const { t: i18nT } = useI18n();
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      toast.success(i18nT("Copied"));
    } catch {
      toast.error(i18nT("Copy failed"));
    }
  }
  return (
    <span className={`inline-flex min-w-0 items-center gap-1 ${className}`}>
      <code className="min-w-0 break-all rounded border border-border bg-muted px-1.5 py-0.5 font-mono text-caption">
        {value}
      </code>
      <CompactIconButton
        label={i18nT("Copy {value0}", { value0: label ?? value })}
        onClick={() => void copy()}
      >
        <IconCopy size={12} />
      </CompactIconButton>
    </span>
  );
}

export function StructuredJsonViewer({ value }: { value: unknown }) {
  const json = useMemo(() => JSON.stringify(value ?? {}, null, 2), [value]);
  return (
    <pre className="max-h-72 overflow-auto rounded border border-border bg-muted p-2 text-caption leading-relaxed text-muted-foreground">
      {json}
    </pre>
  );
}

export function StatusBadge({ deprecatedAt }: { deprecatedAt: string | null }) {
  const { t: i18nT } = useI18n();
  if (deprecatedAt) {
    return (
      <span className="rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
        {i18nT("deprecated")}
      </span>
    );
  }
  return (
    <span className="rounded bg-green-100 px-1.5 py-0.5 text-xs text-green-700 dark:bg-green-900/30 dark:text-green-400">
      {i18nT("active")}
    </span>
  );
}
