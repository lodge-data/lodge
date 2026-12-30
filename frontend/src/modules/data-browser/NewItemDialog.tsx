import { useMemo, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, fieldClass } from "@/components/ui/field";
import { Skeleton } from "@/components/ui/skeleton";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { showSuccessToast } from "@/lib/toastBus";
import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";
import { humanizeProperty } from "@/modules/entity-timeseries/entityTimelineUtils";
import { entityPagePath } from "@/modules/network-analysis/entityDetailPaths";
import { typeSchemaFor } from "@/pages/entity-info/propertySchema";
import { NewItemField } from "./NewItemField";
import {
  EMPTY_FIELD,
  createErrorMessage,
  existingItemId,
  fieldProblem,
  itemProperties,
  type FieldDrafts,
} from "./newItemModel";

type EffectiveKind = NonNullable<Parameters<typeof typeSchemaFor>[0]>[number] & {
  display_name?: string | null;
};

/** Adds one item by hand: pick its kind, name it and fill in its details. */
export function NewItemDialog({
  projectId,
  initialKind,
  onKinds,
  onClose,
  onCreated,
}: {
  projectId: string;
  initialKind: string;
  onKinds?: () => void;
  onClose: () => void;
  onCreated: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [chosen, setChosen] = useState(initialKind);
  const [name, setName] = useState("");
  const [drafts, setDrafts] = useState<FieldDrafts>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [existing, setExisting] = useState<string | null>(null);
  const another = useRef(false);
  const nameInput = useRef<HTMLInputElement>(null);
  const ontology = useAssetFetch<{
    entity_types: EffectiveKind[];
  }>(`/projects/${projectId}/ontology/effective`);
  // The model, not the list's filters: those name only kinds that have items.
  const kinds = useMemo(
    () =>
      ontology.status === "ready"
        ? ontology.data.entity_types
            .map((row) => ({
              name: row.name,
              label: row.display_name || humanizeProperty(row.name),
            }))
            .sort((a, b) => a.label.localeCompare(b.label))
        : [],
    [ontology],
  );
  const kind = chosen || (kinds.length === 1 ? kinds[0].name : "");
  const schema = useMemo(
    () =>
      ontology.status === "ready"
        ? typeSchemaFor(ontology.data.entity_types, kind)
        : null,
    [ontology, kind],
  );
  const properties = schema ? [...schema.properties.values()] : [];
  const invalid = properties.some((property) =>
    fieldProblem(property, drafts[property.name]?.value ?? ""),
  );

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!schema || invalid || saving) return;
    setSaving(true);
    setError("");
    setExisting(null);
    try {
      await apiFetch("/ontology/entities", {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId,
          entity_type: kind,
          canonical_name: name.trim(),
          properties: itemProperties(schema, drafts),
        }),
      });
      showSuccessToast(
        defineSourceText("{name} was added", { name: name.trim() }),
      );
      onCreated();
      if (!another.current) {
        onClose();
        return;
      }
      setName("");
      setDrafts({});
      nameInput.current?.focus();
    } catch (cause) {
      setError(createErrorMessage(cause));
      setExisting(existingItemId(cause));
    } finally {
      setSaving(false);
    }
  }

  const ready = Boolean(schema && name.trim()) && !invalid && !saving;
  return (
    <Dialog open onOpenChange={(open) => !open && !saving && onClose()}>
      <DialogContent className="max-w-xl">
        <form onSubmit={(event) => void save(event)} className="grid gap-5">
          <DialogHeader>
            <DialogTitle>{i18nT("New item")}</DialogTitle>
            <DialogDescription>
              {i18nT("To link it to other items, open it after saving and choose Link to record.")}
            </DialogDescription>
          </DialogHeader>
          <div className="grid max-h-[60vh] gap-4 overflow-y-auto p-1 sm:grid-cols-2">
            <Field label={i18nT("Kind")}>
              <select
                required
                className={fieldClass}
                value={kind}
                disabled={saving}
                onChange={(event) => {
                  setChosen(event.target.value);
                  setDrafts({});
                  setError("");
                  setExisting(null);
                }}
              >
                <option value="">{i18nT("Choose a kind")}</option>
                {kinds.map((item) => (
                  <option key={item.name} value={item.name}>
                    {item.label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={i18nT("Name")}>
              <input
                ref={nameInput}
                required
                autoFocus
                maxLength={512}
                className={fieldClass}
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            </Field>
            {ontology.status === "loading" ? (
              <div
                role="status"
                aria-label={i18nT("Loading details")}
                className="space-y-2 sm:col-span-2"
              >
                <Skeleton className="h-8" />
                <Skeleton className="h-8" />
              </div>
            ) : null}
            {ontology.status === "ready" && !kinds.length ? (
              <p className="text-sm text-muted-foreground sm:col-span-2">
                {i18nT("Every item has a kind, like Customer or Order. This project has none yet.")}
              </p>
            ) : null}
            {ontology.status === "error" || (kinds.length && kind && !schema) ? (
              <p role="alert" className="text-sm text-destructive sm:col-span-2">
                {i18nT("The details of this kind could not be loaded. Close this and try again.")}
              </p>
            ) : null}
            {properties.map((property) => (
              <NewItemField
                key={`${kind}:${property.name}`}
                property={property}
                draft={drafts[property.name] ?? EMPTY_FIELD}
                dated={schema!.temporal.has(property.name)}
                onChange={(draft) =>
                  setDrafts((current) => ({
                    ...current,
                    [property.name]: draft,
                  }))
                }
              />
            ))}
          </div>
          {error ? (
            <p role="alert" className="text-sm text-destructive">
              {error}{" "}
              {existing ? (
                <Link
                  to={entityPagePath(projectId, existing)}
                  className="underline underline-offset-2"
                >
                  {i18nT("Open it")}
                </Link>
              ) : null}
            </p>
          ) : null}
          <DialogFooter>
            {ontology.status === "ready" && !kinds.length && onKinds ? (
              <Button type="button" onClick={onKinds}>
                {i18nT("Create a kind")}
              </Button>
            ) : (
              <>
                    <Button
                      type="submit"
                      variant="ghost"
                      disabled={!ready}
                      onClick={() => {
                        another.current = true;
                      }}
                    >
                      {i18nT("Save and add another")}
                    </Button>
                    <Button
                      type="submit"
                      disabled={!ready}
                      onClick={() => {
                        another.current = false;
                      }}
                    >
                      {saving ? i18nT("Saving...") : i18nT("Save")}
                    </Button>
              </>
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
