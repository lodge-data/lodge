import { useState } from "react";
import { createTransformTest, type TransformTestRead } from "../api";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function AddTestDialog({
  transformId,
  onCreated,
  onClose,
}: {
  transformId: string;
  onCreated: (test: TransformTestRead) => void;
  onClose: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [fixtureJson, setFixtureJson] = useState("{}");
  const [expectedJson, setExpectedJson] = useState("[]");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);

    let fixture_inputs: Record<string, Record<string, unknown>[]>;
    let expected_output: Record<string, unknown>[];
    try {
      fixture_inputs = JSON.parse(fixtureJson);
      expected_output = JSON.parse(expectedJson);
    } catch {
      setError(defineSourceText("fixture_inputs and expected_output must be valid JSON."));
      return;
    }

    setSaving(true);
    try {
      const test = await createTransformTest(transformId, {
        name: name.trim(),
        description: description.trim() || undefined,
        fixture_inputs,
        expected_output,
      });
      onCreated(test);
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to create test"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div
      className="flex flex-col gap-4 rounded border bg-card p-4"
      role="form"
      aria-label={i18nT("Add test")}
    >
      <h3 className="font-medium">{i18nT("New test")}</h3>
      {error && (
        <div className="rounded border border-destructive/40 bg-destructive/10 p-2 text-xs text-destructive">
          {error}
        </div>
      )}
      <form onSubmit={handleSubmit} className="flex flex-col gap-3">
        <div className="flex flex-col gap-1">
          <label className="text-xs font-medium" htmlFor="test-name">
            {i18nT("Name")}
          </label>
          <input
            id="test-name"
            className="rounded border bg-background px-2 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-ring"
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
            placeholder={i18nT("e.g. dedup removes second duplicate")}
          />
        </div>
        <div className="flex flex-col gap-1">
          <label className="text-xs font-medium" htmlFor="test-desc">
            {i18nT("Description (optional)")}
          </label>
          <input
            id="test-desc"
            className="rounded border bg-background px-2 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-ring"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder={i18nT("What this test checks")}
          />
        </div>
        <div className="flex flex-col gap-1">
          {i18nRich(
            "<tag1> fixture_inputs <tag0> (JSON: {value0} )</tag0> </tag1>",
            {
              value0: "{ slot_name: [{...row}] }",
              tag0: (chunks) => (
                <span className="text-muted-foreground font-normal">
                  {chunks}
                </span>
              ),
              tag1: (chunks) => (
                <label className="text-xs font-medium" htmlFor="test-fixture">
                  {chunks}
                </label>
              ),
            },
          )}
          <textarea
            id="test-fixture"
            className="h-28 rounded border bg-background px-2 py-1.5 font-mono text-xs focus:outline-none focus:ring-1 focus:ring-ring"
            value={fixtureJson}
            onChange={(e) => setFixtureJson(e.target.value)}
            spellCheck={false}
          />
        </div>
        <div className="flex flex-col gap-1">
          {i18nRich(
            "<tag1> expected_output <tag0> (JSON: [ {value0} ])</tag0> </tag1>",
            {
              value0: "{...row}",
              tag0: (chunks) => (
                <span className="text-muted-foreground font-normal">
                  {chunks}
                </span>
              ),
              tag1: (chunks) => (
                <label className="text-xs font-medium" htmlFor="test-expected">
                  {chunks}
                </label>
              ),
            },
          )}
          <textarea
            id="test-expected"
            className="h-20 rounded border bg-background px-2 py-1.5 font-mono text-xs focus:outline-none focus:ring-1 focus:ring-ring"
            value={expectedJson}
            onChange={(e) => setExpectedJson(e.target.value)}
            spellCheck={false}
          />
        </div>
        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded border px-3 py-1.5 text-sm hover:bg-surface-hover"
          >
            {i18nT("Cancel")}
          </button>
          <button
            type="submit"
            disabled={saving || !name.trim()}
            className="rounded bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
          >
            {saving ? i18nT("Saving...") : i18nT("Add test")}
          </button>
        </div>
      </form>
    </div>
  );
}
