import { useState } from "react";
import {
  IconCheck,
  IconEdit,
  IconFlask2,
  IconLoader2,
  IconPlus,
  IconTrash,
  IconX,
} from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type {
  ManagedPipelineDefinition,
  ManagedPipelineRunRead,
  ManagedPipelineTestAssertion,
  ManagedPipelineTestScenario,
} from "@/modules/pipelines/api";
import {
  TestSelect,
  displayValue,
  editableValue,
  formatExpectation,
  humanize,
  isScalar,
  newAssertion,
  numericOrText,
  renamePayloadKey,
  replaceAssertion,
} from "./workflowAutomationTestForm";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function WorkflowAutomationTestsPanel({
  definition,
  runs,
  runningScenarioId,
  saving,
  onRun,
  onSave,
}: {
  definition: ManagedPipelineDefinition;
  runs: ManagedPipelineRunRead[];
  runningScenarioId: string | null;
  saving: boolean;
  onRun: (scenario: ManagedPipelineTestScenario) => void;
  onSave: (scenarios: ManagedPipelineTestScenario[]) => Promise<void>;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState<ManagedPipelineTestScenario | null>(null);

  function beginEdit(scenario: ManagedPipelineTestScenario) {
    setEditingId(scenario.id);
    setDraft(structuredClone(scenario));
  }

  function beginCreate() {
    const id = `test_${crypto.randomUUID().replaceAll("-", "").slice(0, 12)}`;
    setEditingId(id);
    setDraft({
      id,
      name: defineSourceText("New test case"),
      trigger_payload: {},
      assertions: [],
    });
  }

  async function saveDraft() {
    if (!draft) return;
    const existing = definition.test_scenarios.some(
      (item) => item.id === draft.id,
    );
    const scenarios = existing
      ? definition.test_scenarios.map((item) =>
          item.id === draft.id ? draft : item,
        )
      : [...definition.test_scenarios, draft];
    await onSave(scenarios);
    setEditingId(null);
    setDraft(null);
  }

  async function removeScenario(id: string) {
    await onSave(definition.test_scenarios.filter((item) => item.id !== id));
    setEditingId(null);
    setDraft(null);
  }

  return (
    <div className="mx-auto flex w-full max-w-4xl flex-col border border-border bg-background">
      <div className="flex h-9 items-center gap-2 border-b border-border px-3">
        <IconFlask2 className="h-4 w-4 text-muted-foreground" />
        <span className="text-sm font-semibold">{i18nT("Test cases")}</span>
        <span className="text-xs text-muted-foreground">
          {i18nRich("{value0} saved", {
            value0: definition.test_scenarios.length,
          })}
        </span>
        <Button
          className="ml-auto"
          size="sm"
          variant="ghost"
          onClick={beginCreate}
        >
          <IconPlus className="h-4 w-4" />
          {i18nRich("Add test")}
        </Button>
      </div>
      {definition.test_scenarios.length === 0 && draft === null ? (
        <div className="p-6 text-sm text-muted-foreground">
          {i18nT(
            "No business-outcome tests are defined. These are optional regression coverage, not required to activate: add a realistic event and the outcomes it should prove if you want a saved check.",
          )}
        </div>
      ) : null}
      {definition.test_scenarios.map((scenario) => {
        // Latest run for this scenario on ANY version: a result from an older
        // version still renders (marked stale) instead of silently vanishing
        // when the definition version bumps under the open page.
        const run = runs.find(
          (candidate) =>
            (
              candidate.input_fingerprints.test_scenario as
                | { id?: string }
                | undefined
            )?.id === scenario.id,
        );
        const report = run?.aggregate_counts.test_report as
          | TestReport
          | undefined;
        const stale =
          run !== undefined &&
          run.definition_version !== definition.active_version;
        if (editingId === scenario.id && draft) {
          return (
            <TestCaseEditor
              key={scenario.id}
              definition={definition}
              draft={draft}
              saving={saving}
              onChange={setDraft}
              onCancel={() => {
                setEditingId(null);
                setDraft(null);
              }}
              onDelete={() => void removeScenario(scenario.id)}
              onSave={() => void saveDraft()}
            />
          );
        }
        return (
          <section
            key={scenario.id}
            className="border-b border-border last:border-b-0"
          >
            <div className="flex min-h-11 items-center gap-3 px-3">
              <div className="min-w-0 flex-1">
                <div className="truncate text-sm font-medium">
                  {scenario.name}
                </div>
                <div className="text-xs text-muted-foreground">
                  {i18nT(
                    "{value0} event fields · {value1} {value2} expected outcomes",
                    {
                      value0: Object.keys(scenario.trigger_payload).length,
                      value1: " ",
                      value2: scenario.assertions.length,
                    },
                  )}
                </div>
              </div>
              {run ? (
                <span
                  className={
                    stale
                      ? "text-xs text-muted-foreground"
                      : report?.passed
                        ? "text-xs text-emerald-600"
                        : "text-xs text-destructive"
                  }
                >
                  {(report
                    ? report.passed
                      ? i18nT("Passed")
                      : i18nT("Failed")
                    : run.status) +
                    (stale ? i18nT("· older version, re-run to count") : "")}
                </span>
              ) : null}
              <Button
                size="icon"
                variant="ghost"
                aria-label={i18nT("Edit {value0}", { value0: scenario.name })}
                onClick={() => beginEdit(scenario)}
              >
                <IconEdit className="h-4 w-4" />
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => onRun(scenario)}
                disabled={runningScenarioId !== null}
              >
                {runningScenarioId === scenario.id ? (
                  <IconLoader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <IconFlask2 className="h-4 w-4" />
                )}{" "}
                {i18nRich("Run test")}
              </Button>
            </div>
            <div className="border-t border-border bg-muted/10">
              <EventFields payload={scenario.trigger_payload} />
              {scenario.assertions.map((assertion) => {
                const result = report?.results.find(
                  (item) => item.id === assertion.id,
                );
                return (
                  <div
                    key={assertion.id}
                    className="flex min-h-8 items-center gap-2 border-t border-border/60 px-3"
                  >
                    {result ? (
                      result.passed ? (
                        <IconCheck className="h-4 w-4 text-emerald-600" />
                      ) : (
                        <IconX className="h-4 w-4 text-destructive" />
                      )
                    ) : (
                      <span className="h-4 w-4" />
                    )}
                    <span className="min-w-0 flex-1 truncate text-xs">
                      {assertion.label}
                    </span>
                    <span className="text-xs text-muted-foreground">
                      {result
                        ? i18nT("{value0} / expected {value1}", {
                            value0: String(result.actual),
                            value1: String(result.expected),
                          })
                        : i18nT("Expected {value0}", {
                            value0: formatExpectation(assertion),
                          })}
                    </span>
                  </div>
                );
              })}
              {report && !report.passed && report.node_failures?.length ? (
                <div className="border-t border-border/60 px-3 py-2">
                  <div className="text-xs font-medium text-destructive">
                    {i18nT("Why it failed")}
                  </div>
                  {report.node_failures.map((failure) => (
                    <div
                      key={failure.node_key}
                      className="mt-1 text-xs text-muted-foreground"
                    >
                      <span className="text-foreground">
                        {definition.nodes.find(
                          (node) => node.node_key === failure.node_key,
                        )?.display_name ?? failure.node_key}
                      </span>{" "}
                      {failure.status}
                      {failure.message
                        ? i18nT(": {value0}", { value0: failure.message })
                        : ""}
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          </section>
        );
      })}
      {draft &&
      !definition.test_scenarios.some((item) => item.id === draft.id) ? (
        <TestCaseEditor
          definition={definition}
          draft={draft}
          saving={saving}
          onChange={setDraft}
          onCancel={() => {
            setEditingId(null);
            setDraft(null);
          }}
          onDelete={null}
          onSave={() => void saveDraft()}
        />
      ) : null}
    </div>
  );
}

function EventFields({ payload }: { payload: Record<string, unknown> }) {
  const { t: i18nT } = useI18n();
  const entries = Object.entries(payload);
  if (entries.length === 0)
    return (
      <div className="px-3 py-2 text-xs text-muted-foreground">
        {i18nT("No event fields configured.")}
      </div>
    );
  return (
    <div className="grid grid-cols-[minmax(8rem,0.35fr)_minmax(0,1fr)] gap-x-3 gap-y-1 px-3 py-2 text-xs">
      {entries.map(([key, value]) => (
        <div key={key} className="contents">
          <span className="text-muted-foreground">{humanize(key)}</span>
          <span className="truncate">{displayValue(value)}</span>
        </div>
      ))}
    </div>
  );
}

function TestCaseEditor({
  definition,
  draft,
  saving,
  onChange,
  onCancel,
  onDelete,
  onSave,
}: {
  definition: ManagedPipelineDefinition;
  draft: ManagedPipelineTestScenario;
  saving: boolean;
  onChange: (next: ManagedPipelineTestScenario) => void;
  onCancel: () => void;
  onDelete: (() => void) | null;
  onSave: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const payloadEntries = Object.entries(draft.trigger_payload);
  const valid = draft.name.trim() !== "" && draft.assertions.length > 0;
  return (
    <section className="border-b border-border bg-muted/10 p-3">
      <div className="grid gap-3">
        <label className="grid gap-1 text-xs text-muted-foreground">
          {i18nRich("Test name")}
          <Input
            value={draft.name}
            onChange={(event) =>
              onChange({ ...draft, name: event.target.value })
            }
          />
        </label>
        <div>
          <div className="mb-1 flex items-center text-xs font-medium">
            {i18nT("Incoming event")}
            <Button
              size="sm"
              variant="ghost"
              className="ml-auto"
              onClick={() =>
                onChange({
                  ...draft,
                  trigger_payload: { ...draft.trigger_payload, new_field: "" },
                })
              }
            >
              <IconPlus className="h-3.5 w-3.5" />
              {i18nRich("Add field")}
            </Button>
          </div>
          <div className="grid gap-1">
            {payloadEntries.map(([key, value], index) => (
              <div
                key={`${key}-${index}`}
                className="grid grid-cols-[minmax(8rem,0.4fr)_minmax(0,1fr)_2rem] gap-1"
              >
                <Input
                  value={key}
                  aria-label={i18nT("Event field name")}
                  onChange={(event) =>
                    onChange({
                      ...draft,
                      trigger_payload: renamePayloadKey(
                        draft.trigger_payload,
                        key,
                        event.target.value,
                      ),
                    })
                  }
                />
                <Input
                  value={editableValue(value)}
                  disabled={!isScalar(value)}
                  aria-label={i18nT("{value0} value", {
                    value0: humanize(key),
                  })}
                  onChange={(event) =>
                    onChange({
                      ...draft,
                      trigger_payload: {
                        ...draft.trigger_payload,
                        [key]: event.target.value,
                      },
                    })
                  }
                />
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label={i18nT("Remove {value0}", {
                    value0: humanize(key),
                  })}
                  onClick={() => {
                    const next = { ...draft.trigger_payload };
                    delete next[key];
                    onChange({ ...draft, trigger_payload: next });
                  }}
                >
                  <IconTrash className="h-4 w-4" />
                </Button>
              </div>
            ))}
          </div>
        </div>
        <div>
          <div className="mb-1 flex items-center text-xs font-medium">
            {i18nT("Expected outcomes")}
            <Button
              size="sm"
              variant="ghost"
              className="ml-auto"
              onClick={() =>
                onChange({
                  ...draft,
                  assertions: [...draft.assertions, newAssertion(definition)],
                })
              }
            >
              <IconPlus className="h-3.5 w-3.5" />
              {i18nRich("Add outcome")}
            </Button>
          </div>
          <div className="grid gap-2">
            {draft.assertions.map((assertion, index) => (
              <div
                key={assertion.id}
                className="grid grid-cols-[minmax(12rem,2fr)_minmax(10rem,1fr)_minmax(8rem,0.8fr)_minmax(7rem,0.7fr)_minmax(6rem,0.55fr)_2rem] gap-1"
              >
                <Input
                  value={assertion.label}
                  aria-label={i18nT("Outcome description")}
                  onChange={(event) =>
                    onChange({
                      ...draft,
                      assertions: replaceAssertion(draft.assertions, index, {
                        ...assertion,
                        label: event.target.value,
                      }),
                    })
                  }
                />
                <TestSelect
                  value={assertion.node_key}
                  label={defineSourceText("Workflow step")}
                  onChange={(event) =>
                    onChange({
                      ...draft,
                      assertions: replaceAssertion(draft.assertions, index, {
                        ...assertion,
                        node_key: event.target.value,
                      }),
                    })
                  }
                  options={definition.nodes.map((node) => ({
                    value: node.node_key,
                    label: node.display_name,
                  }))}
                />
                <TestSelect
                  value={assertion.metric}
                  label={defineSourceText("Measured result")}
                  onChange={(event) =>
                    onChange({
                      ...draft,
                      assertions: replaceAssertion(draft.assertions, index, {
                        ...assertion,
                        metric: event.target
                          .value as ManagedPipelineTestAssertion["metric"],
                      }),
                    })
                  }
                  options={[
                    { value: "status", label: i18nT("Status") },
                    { value: "row_count", label: i18nT("Objects found") },
                    {
                      value: "operation_runs",
                      label: i18nT("Actions created"),
                    },
                    { value: "output_count", label: i18nT("Outputs") },
                  ]}
                />
                <TestSelect
                  value={assertion.operator}
                  label={defineSourceText("Comparison")}
                  onChange={(event) =>
                    onChange({
                      ...draft,
                      assertions: replaceAssertion(draft.assertions, index, {
                        ...assertion,
                        operator: event.target
                          .value as ManagedPipelineTestAssertion["operator"],
                      }),
                    })
                  }
                  options={[
                    { value: "equals", label: i18nT("Equals") },
                    { value: "at_least", label: i18nT("At least") },
                    { value: "at_most", label: i18nT("At most") },
                  ]}
                />
                <Input
                  value={String(assertion.expected)}
                  aria-label={i18nT("Expected value")}
                  onChange={(event) =>
                    onChange({
                      ...draft,
                      assertions: replaceAssertion(draft.assertions, index, {
                        ...assertion,
                        expected: numericOrText(event.target.value),
                      }),
                    })
                  }
                />
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label={i18nT("Remove expected outcome")}
                  onClick={() =>
                    onChange({
                      ...draft,
                      assertions: draft.assertions.filter(
                        (_, itemIndex) => itemIndex !== index,
                      ),
                    })
                  }
                >
                  <IconTrash className="h-4 w-4" />
                </Button>
              </div>
            ))}
          </div>
        </div>
        <div className="flex items-center gap-2 border-t border-border pt-3">
          {onDelete ? (
            <Button
              size="sm"
              variant="destructive"
              onClick={onDelete}
              disabled={saving}
            >
              {i18nT("Delete test")}
            </Button>
          ) : null}
          <Button
            size="sm"
            variant="ghost"
            className="ml-auto"
            onClick={onCancel}
            disabled={saving}
          >
            {i18nT("Cancel")}
          </Button>
          <Button size="sm" onClick={onSave} disabled={!valid || saving}>
            {saving ? <IconLoader2 className="h-4 w-4 animate-spin" /> : null}{" "}
            {i18nT("{value0} Save test", { value0: " " })}
          </Button>
        </div>
      </div>
    </section>
  );
}

interface TestReport {
  passed: boolean;
  results: Array<{
    id: string;
    actual: unknown;
    expected: unknown;
    passed: boolean;
  }>;
  node_failures?: Array<{
    node_key: string;
    status: string;
    message: string | null;
  }>;
}
