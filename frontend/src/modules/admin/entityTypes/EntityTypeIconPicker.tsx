import {
  IconBox,
  IconCheck,
  IconSearch,
  type TablerIcon,
} from "@tabler/icons-react";
import { Popover as PopoverPrimitive } from "radix-ui";
import { createElement, useEffect, useMemo, useState } from "react";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { EntityTypeIcon } from "./EntityTypeIcon";
import {
  iconKeyFromExportName,
  iconLabelFromKey,
} from "./entityTypeIconRegistry";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface CatalogIcon {
  key: string;
  label: string;
  Icon: TablerIcon;
}

const RESULT_LIMIT = 120;
let catalogPromise: Promise<CatalogIcon[]> | null = null;

function loadIconCatalog(): Promise<CatalogIcon[]> {
  if (!catalogPromise) {
    catalogPromise = import("@tabler/icons-react").then((module) =>
      Object.entries(module.icons)
        .filter(([name]) => name.startsWith("Icon"))
        .map(([name, Icon]) => {
          const key = iconKeyFromExportName(name);
          return {
            key,
            label: iconLabelFromKey(key),
            Icon: Icon as TablerIcon,
          };
        })
        .sort((left, right) => left.label.localeCompare(right.label)),
    );
  }
  return catalogPromise;
}

export function EntityTypeIconPicker({
  value,
  onChange,
  label = defineSourceText("Icon"),
}: {
  value: string;
  onChange: (value: string) => void;
  /** Field label. Pass null when the caller already labels the field, so the
   *  word is not printed twice. */
  label?: string | null;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [catalog, setCatalog] = useState<CatalogIcon[]>([]);

  useEffect(() => {
    if (!open || catalog.length > 0) return;
    void loadIconCatalog().then(setCatalog);
  }, [catalog.length, open]);

  const results = useMemo(() => {
    const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    return catalog
      .filter((option) => terms.every((term) => option.key.includes(term)))
      .slice(0, RESULT_LIMIT);
  }, [catalog, query]);

  const choose = (icon: string) => {
    onChange(icon);
    setOpen(false);
    setQuery("");
  };

  return (
    <label>
      {label ? (
        <div className="mb-1 text-caption font-medium text-muted-foreground">
          {label}
        </div>
      ) : null}
      <PopoverPrimitive.Root open={open} onOpenChange={setOpen}>
        <PopoverPrimitive.Trigger asChild>
          <button
            type="button"
            className="flex h-8 w-full min-w-0 items-center gap-2 rounded border border-border bg-background px-2 text-left text-sm outline-none hover:bg-surface-hover focus-visible:ring-1 focus-visible:ring-ring"
            aria-label={i18nT("Choose entity type icon")}
          >
            <EntityTypeIcon icon={value} className="h-4 w-4" />
            <span className={cn("truncate", !value && "text-muted-foreground")}>
              {value ? iconLabelFromKey(value) : i18nT("Default icon")}
            </span>
          </button>
        </PopoverPrimitive.Trigger>
        <PopoverPrimitive.Portal>
          <PopoverPrimitive.Content
            align="start"
            sideOffset={4}
            collisionPadding={8}
            className="z-50 flex h-[min(28rem,70vh)] w-[min(30rem,calc(100vw-2rem))] flex-col rounded-md border bg-popover p-2 text-popover-foreground shadow-md"
          >
            <div className="relative shrink-0">
              <IconSearch className="pointer-events-none absolute left-2 top-2 h-4 w-4 text-muted-foreground" />
              <Input
                autoFocus
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={i18nT("Search thousands of icons...")}
                aria-label={i18nT("Search icons")}
                className="h-8 pl-8"
              />
            </div>
            <div className="mt-2 min-h-0 flex-1 overflow-y-auto">
              {catalog.length === 0 ? (
                <p className="px-2 py-4 text-center text-xs text-muted-foreground">
                  {i18nT("Loading icons...")}
                </p>
              ) : results.length === 0 ? (
                <p className="px-2 py-4 text-center text-xs text-muted-foreground">
                  {i18nT("No matching icons.")}
                </p>
              ) : (
                <div className="grid grid-cols-5 gap-1 sm:grid-cols-6">
                  <IconChoice
                    iconKey=""
                    label={defineSourceText("Default")}
                    Icon={IconBox}
                    selected={!value}
                    onChoose={choose}
                  />
                  {results.map((option) => (
                    <IconChoice
                      key={option.key}
                      iconKey={option.key}
                      label={option.label}
                      Icon={option.Icon}
                      selected={value === option.key}
                      onChoose={choose}
                    />
                  ))}
                </div>
              )}
            </div>
            <p className="shrink-0 px-1 pt-2 text-caption text-muted-foreground">
              {i18nRich(
                "Showing up to {value0} matches. Type more to narrow the catalog.",
                { value0: RESULT_LIMIT },
              )}
            </p>
          </PopoverPrimitive.Content>
        </PopoverPrimitive.Portal>
      </PopoverPrimitive.Root>
    </label>
  );
}

function IconChoice({
  iconKey,
  label,
  Icon,
  selected,
  onChoose,
}: {
  iconKey: string;
  label: string;
  Icon: TablerIcon;
  selected: boolean;
  onChoose: (icon: string) => void;
}) {
  return (
    <button
      type="button"
      onClick={() => onChoose(iconKey)}
      aria-label={label}
      aria-pressed={selected}
      className={cn(
        "relative flex min-w-0 flex-col items-center gap-1 rounded border border-transparent px-1 py-2 text-[9px] text-muted-foreground hover:border-border hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
        selected && "selection-glass text-foreground",
      )}
    >
      {createElement(Icon, { className: "h-5 w-5", "aria-hidden": true })}
      <span className="w-full truncate text-center">{label}</span>
      {selected ? (
        <IconCheck className="absolute right-1 top-1 h-3 w-3 text-primary" />
      ) : null}
    </button>
  );
}
