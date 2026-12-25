import { python } from "@codemirror/lang-python";
import { EditorView } from "@codemirror/view";
import CodeMirror from "@uiw/react-codemirror";
import { useCallback, useEffect, useMemo, useState } from "react";
import { IconLoader2, IconPencil, IconPlus } from "@tabler/icons-react";

import { apiFetch, ApiRequestError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useRegisterFooterSave } from "./inspectorFooterSaveContext";
import type { FunctionRead } from "@/modules/pipelines/managedPipelineTypes";

import { useSessionDraft } from "./useSessionDraft";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { useTheme } from "@/providers/ThemeProvider";

/**
 * Picker + operator authoring for governed functions. Operators
 * author functions here directly - the agent is one author, not the only
 * one. A function runs as soon as it exists; the project branch it was
 * authored in is what keeps it off Main.
 *
 * A project member who can read the action but cannot manage functions
 * (no ``tenant.ontology.manage``) cannot list or author functions here.
 * When ``operationTypeId`` names the action already pointing at one, the
 * picker falls back to the member-readable single-function read and shows
 * its name and source read-only instead of a raw id.
 */

type OperationFunctionRead = Pick<
  FunctionRead,
  "id" | "name" | "description" | "source_code" | "input_schema" | "output_schema"
>;

async function fetchFunctions(projectId: string): Promise<FunctionRead[] | null> {
  try {
    return await apiFetch<FunctionRead[]>(
      `/ontology/functions?project_id=${encodeURIComponent(projectId)}`,
    );
  } catch (err) {
    // A 403/404 means this caller cannot manage functions in this project;
    // null (as opposed to an empty list) tells the picker to fall back to
    // the read-only single-function view instead of claiming there is
    // nothing to pick from.
    if (err instanceof ApiRequestError) return null;
    return [];
  }
}

async function fetchReadOnlyFunction(
  operationTypeId: string,
): Promise<OperationFunctionRead | null> {
  try {
    return await apiFetch<OperationFunctionRead>(
      `/ontology/operation-types/${encodeURIComponent(operationTypeId)}/function`,
    );
  } catch {
    return null;
  }
}

const SOURCE_TEMPLATE = `def run(context):
    """Read context.inputs, apply settings, return outputs.

    context.inputs: upstream rows/assets wired on the canvas.
    context.settings: values from this step's settings.
    Return a list of output rows.
    """
    rows = list(context.inputs)
    return rows
`;

export function FunctionPicker({
  projectId,
  operationTypeId,
  value,
  onChange,
}: {
  projectId: string;
  /** The action this picker belongs to, when it already exists. Lets a
   * caller who cannot list functions still read the one already chosen. */
  operationTypeId?: string;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  const [functions, setFunctions] = useState<FunctionRead[] | null>(null);
  const [listForbidden, setListForbidden] = useState(false);
  const [readOnlyFunction, setReadOnlyFunction] = useState<OperationFunctionRead | null>(null);
  const [editing, setEditing] = useState<"new" | "edit" | null>(null);
  const selectedId = typeof value === "string" ? value : "";
  const selected = (functions ?? []).find((op) => op.id === selectedId) ?? null;

  const reload = useCallback(() => {
    void fetchFunctions(projectId).then((result) => {
      setFunctions(result ?? []);
      setListForbidden(result === null);
    });
  }, [projectId]);
  useEffect(reload, [reload]);

  useEffect(() => {
    if (!listForbidden || !operationTypeId || !selectedId) {
      setReadOnlyFunction(null);
      return;
    }
    let active = true;
    void fetchReadOnlyFunction(operationTypeId).then((result) => {
      if (active) setReadOnlyFunction(result);
    });
    return () => {
      active = false;
    };
  }, [listForbidden, operationTypeId, selectedId]);

  if (listForbidden) {
    return (
      <ReadOnlyFunctionView
        selectedId={selectedId}
        functionAsset={readOnlyFunction}
      />
    );
  }

  return (
    <div className="space-y-1.5">
      <select
        value={selectedId}
        onChange={(event) => onChange(event.target.value || undefined)}
        className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm outline-none dark:bg-input/30"
      >
        <option value="">{i18nT("Pick a function…")}</option>
        {(functions ?? []).map((functionAsset) => (
          <option key={functionAsset.id} value={functionAsset.id}>
            {functionAsset.name}
          </option>
        ))}
      </select>
      {selected?.description ? (
        <div className="text-caption text-muted-foreground">
          {selected.description}
        </div>
      ) : null}
      <div className="flex gap-1.5">
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-7 gap-1 px-2 text-xs"
          onClick={() => setEditing("new")}
        >
          <IconPlus className="h-3.5 w-3.5" /> {i18nT("New function")}
        </Button>
        {selected ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-7 gap-1 px-2 text-xs"
            onClick={() => setEditing("edit")}
          >
            <IconPencil className="h-3.5 w-3.5" /> {i18nT("Edit source")}
          </Button>
        ) : null}
      </div>
      {editing ? (
        <FunctionEditor
          projectId={projectId}
          functionAsset={editing === "edit" ? selected : null}
          onClose={() => setEditing(null)}
          onSaved={(savedFunction) => {
            setEditing(null);
            reload();
            onChange(savedFunction.id);
          }}
        />
      ) : null}
    </div>
  );
}

function ReadOnlyFunctionView({
  selectedId,
  functionAsset,
}: {
  selectedId: string;
  functionAsset: OperationFunctionRead | null;
}) {
  const { t: i18nT } = useI18n();
  const { resolved: colorScheme } = useTheme();
  const editorExtensions = useMemo(() => [python(), EditorView.lineWrapping], []);

  if (!selectedId) {
    return (
      <div className="text-caption text-muted-foreground">
        {i18nT("No function chosen yet.")}
      </div>
    );
  }
  if (!functionAsset) {
    return (
      <div className="text-caption text-muted-foreground">
        {i18nT("Loading the function this action runs…")}
      </div>
    );
  }
  return (
    <div className="space-y-1.5 rounded-md border border-border/70 bg-muted/20 p-2.5">
      <div className="text-xs font-medium">{functionAsset.name}</div>
      {functionAsset.description ? (
        <div className="text-caption text-muted-foreground">{functionAsset.description}</div>
      ) : null}
      <CodeMirror
        value={functionAsset.source_code}
        height="320px"
        basicSetup
        readOnly
        theme={colorScheme}
        extensions={editorExtensions}
        data-testid="function-picker-readonly-source"
        className="overflow-hidden rounded-md border border-input text-sm [&_.cm-editor]:h-full [&_.cm-focused]:outline-none [&_.cm-scroller]:font-mono"
      />
      <div className="text-caption text-muted-foreground">
        {i18nT("Read-only: you can see what this action runs but not change it.")}
      </div>
    </div>
  );
}

function FunctionEditor({
  projectId,
  functionAsset,
  onClose,
  onSaved,
}: {
  projectId: string;
  functionAsset: FunctionRead | null;
  onClose: () => void;
  onSaved: (savedFunction: FunctionRead) => void;
}) {
  const { t: i18nT } = useI18n();
  const { resolved: colorScheme } = useTheme();
  const [name, setName] = useState(functionAsset?.name ?? "");
  const [description, setDescription] = useState(
    functionAsset?.description ?? "",
  );
  const [source, setSource] = useState(
    functionAsset?.source_code ?? SOURCE_TEMPLATE,
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const clearSourceDraft = useSessionDraft(
    `function-source:${functionAsset?.id ?? `new:${projectId}`}`,
    source,
    setSource,
  );
  const editorExtensions = useMemo(
    () => [python(), EditorView.lineWrapping],
    [],
  );

  async function save() {
    setSaving(true);
    setError(null);
    try {
      const saved = functionAsset
        ? await apiFetch<FunctionRead>(
            `/ontology/functions/${functionAsset.id}/source`,
            {
              method: "PATCH",
              body: JSON.stringify({ source_code: source }),
            },
          )
        : await apiFetch<FunctionRead>("/ontology/functions", {
            method: "POST",
            body: JSON.stringify({
              project_id: projectId,
              name,
              description: description || null,
              source_code: source,
            }),
          });
      clearSourceDraft();
      onSaved(saved);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Save failed"));
    } finally {
      setSaving(false);
    }
  }

  const footered = useRegisterFooterSave({
    id: "function-editor",
    label: functionAsset ? i18nT("Save draft") : i18nT("Create draft"),
    dirty: Boolean(source.trim() && (functionAsset || name.trim())),
    saving,
    save,
  });

  return (
    <div className="space-y-2 rounded-md border border-border/70 bg-muted/20 p-2.5">
      {functionAsset ? (
        <div className="text-xs font-medium">{functionAsset.name}</div>
      ) : (
        <>
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder={i18nT("Function name")}
            className="h-8 text-xs"
          />
          <Input
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            placeholder={i18nT("What it does (optional)")}
            className="h-8 text-xs"
          />
        </>
      )}
      <div>
        <div className="mb-1 text-caption font-medium text-muted-foreground">
          {i18nT("Python source")}
        </div>
        <CodeMirror
          value={source}
          height="320px"
          basicSetup
          theme={colorScheme}
          extensions={editorExtensions}
          onChange={setSource}
          data-testid="function-picker-source-editor"
          className="overflow-hidden rounded-md border border-input text-sm [&_.cm-editor]:h-full [&_.cm-focused]:outline-none [&_.cm-scroller]:font-mono"
        />
      </div>
      {error ? (
        <div className="text-caption text-destructive">{error}</div>
      ) : null}
      <div className="flex items-center gap-1.5">
        {footered ? null : (
          <Button
            type="button"
            size="sm"
            className="h-7 px-2 text-xs"
            disabled={
              saving || (!functionAsset && !name.trim()) || !source.trim()
            }
            onClick={() => void save()}
          >
            {saving ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : null}
            {functionAsset ? i18nT("Save draft") : i18nT("Create draft")}
          </Button>
        )}
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-2 text-xs"
          onClick={onClose}
        >
          {i18nT("Cancel")}
        </Button>
      </div>
      <div className="text-caption text-muted-foreground">
        {i18nT("Saved source runs on the next run of this step.")}
      </div>
    </div>
  );
}
