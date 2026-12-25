import { useCallback, useEffect, useState } from "react";
import { IconArrowBackUp, IconLoader2 } from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { defineSourceText, formatNumber, useI18n } from "@/lib/i18n";

import type { TabularOntologyMapping } from "./api";
import {
  getSourceWriteback,
  saveSourceWriteback,
  type SourceWritebackConflictPolicy,
  type SourceWritebackState,
} from "./sourceWriteback";
import {
  draftChanged,
  draftFromSettings,
  draftProblem,
  propertyDraft,
  settingsFromDraft,
  withProperty,
  type SourceWritebackDraft,
} from "./sourceWritebackDraft";
import { SourceWritebackOpenList } from "./SourceWritebackOpenList";
import { SourceWritebackPropertyEditor } from "./SourceWritebackPropertyEditor";

const SELECT_CLASS =
  "h-8 w-full rounded border border-border bg-background px-2";

/** "Source write-back" for one mapping: how Lodge edits of its values reach
 * the source rows they were read from, and the edits that did not. */
export function MappingSourceWritebackControl({
  mapping,
  disabled,
}: {
  mapping: TabularOntologyMapping;
  disabled: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="xs"
        onClick={() => setOpen(true)}
        disabled={disabled}
        data-testid="mapping-source-writeback-open"
      >
        <IconArrowBackUp className="h-3.5 w-3.5" />
        {i18nT("Source write-back")}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{i18nT("Source write-back")}</DialogTitle>
            <DialogDescription>
              {i18nT(
                "Edits of {name} values in Lodge are written back to the source rows they were read from.",
                { name: mapping.name },
              )}
            </DialogDescription>
          </DialogHeader>
          {open ? (
            <SourceWritebackPanel
              mappingId={mapping.id}
              datatableId={mapping.datatable_id}
            />
          ) : null}
        </DialogContent>
      </Dialog>
    </>
  );
}

export function SourceWritebackPanel({
  mappingId,
  datatableId,
  onlyProperty,
  onSaved,
}: {
  mappingId: string;
  /** The table the mapping reads; named as such among the sources. */
  datatableId: string;
  /** Show and edit just this property, as a fix for one field. */
  onlyProperty?: string;
  onSaved?: (next: SourceWritebackState) => void;
}) {
  const { t: i18nT, locale } = useI18n();
  const [state, setState] = useState<SourceWritebackState | null>(null);
  const [draft, setDraft] = useState<SourceWritebackDraft | null>(null);
  const [tableNames, setTableNames] = useState<Record<string, string>>({});
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const accept = useCallback((next: SourceWritebackState) => {
    setState(next);
    setDraft(draftFromSettings(next.settings));
    setTableNames((current) => ({ ...current, ...(next.table_names ?? {}) }));
  }, []);

  const refreshCount = useCallback(async () => {
    try {
      const next = await getSourceWriteback(mappingId);
      setState((current) =>
        current ? { ...current, open_count: next.open_count } : next,
      );
    } catch (cause) {
      toast.error(
        cause instanceof Error
          ? cause.message
          : defineSourceText("Could not refresh source write-back"),
      );
    }
  }, [mappingId]);

  useEffect(() => {
    let disposed = false;
    getSourceWriteback(mappingId)
      .then((value) => {
        if (!disposed) accept(value);
      })
      .catch((cause) => {
        if (!disposed) {
          setLoadError(
            cause instanceof Error
              ? cause.message
              : defineSourceText("Could not load source write-back"),
          );
        }
      });
    return () => {
      disposed = true;
    };
  }, [mappingId, accept]);

  if (loadError) return <p className="text-xs text-destructive">{loadError}</p>;
  if (!state || !draft) {
    return (
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
        {i18nT("Loading source write-back...")}
      </p>
    );
  }

  const problem = draftProblem(draft);
  const shown = onlyProperty
    ? state.properties.filter((item) => item.property === onlyProperty)
    : state.properties;
  const changed = draftChanged(draft, state.settings);
  const tableName = (id: string) =>
    tableNames[id] ??
    (id === datatableId
      ? i18nT("This mapping's table")
      : i18nT("Linked table"));

  const save = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      const next = await saveSourceWriteback(
        mappingId,
        settingsFromDraft(draft),
      );
      accept(next);
      toast.success(defineSourceText("Source write-back saved"));
      onSaved?.(next);
    } catch (cause) {
      setSaveError(
        cause instanceof Error
          ? cause.message
          : defineSourceText("Could not save source write-back"),
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-3 text-xs" data-testid="source-writeback-panel">
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="space-y-1">
          <span className="text-muted-foreground">
            {i18nT("When the source changed since Lodge read it")}
          </span>
          <select
            className={SELECT_CLASS}
            value={draft.conflict}
            disabled={saving}
            data-testid="source-writeback-conflict"
            onChange={(event) =>
              setDraft({
                ...draft,
                conflict: event.target.value as SourceWritebackConflictPolicy,
              })
            }
          >
            <option value="refuse">
              {i18nT("Refuse and show both values")}
            </option>
            <option value="lodge_wins">{i18nT("Lodge edit wins")}</option>
          </select>
        </label>
      </div>

      {shown.length === 0 ? (
        <p className="text-muted-foreground">
          {onlyProperty
            ? i18nT("This mapping no longer maps this field.")
            : i18nT("This mapping maps no properties.")}
        </p>
      ) : (
        <div className="space-y-2">
          {shown.map((item) => (
            <SourceWritebackPropertyEditor
              key={item.property}
              mappingId={mappingId}
              property={item.property}
              column={item.column}
              value={propertyDraft(draft, item.property)}
              onChange={(next) =>
                setDraft((current) =>
                  current
                    ? withProperty(current, item.property, next)
                    : current,
                )
              }
              tableName={tableName}
              onTableNamed={(id, name) =>
                setTableNames((current) => ({ ...current, [id]: name }))
              }
              disabled={saving}
            />
          ))}
        </div>
      )}

      {problem ? <p className="text-destructive">{problem}</p> : null}
      {saveError ? <p className="text-destructive">{saveError}</p> : null}
      <DialogFooter>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={!changed || saving}
          onClick={() => {
            setDraft(draftFromSettings(state.settings));
            setSaveError(null);
          }}
        >
          {i18nT("Discard changes")}
        </Button>
        <Button
          type="button"
          size="sm"
          disabled={!changed || problem !== null || saving}
          onClick={() => void save()}
          data-testid="source-writeback-save"
        >
          {saving ? <IconLoader2 className="h-3.5 w-3.5 animate-spin" /> : null}
          {i18nT("Save")}
        </Button>
      </DialogFooter>

      {onlyProperty ? null : (
        <div className="space-y-1 border-t border-border pt-2">
          <p className="font-medium">
            {i18nT("Not written to source ({count})", {
              count: formatNumber(state.open_count, locale),
            })}
          </p>
          <SourceWritebackOpenList
            mappingId={mappingId}
            onChanged={refreshCount}
          />
        </div>
      )}
    </div>
  );
}
