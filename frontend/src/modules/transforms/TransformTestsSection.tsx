import { IconPlus } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import {
  fetchTransformTests,
  type TransformTestRead,
  type TransformTestSummary,
} from "./api";
import { AddTestDialog } from "./transformTests/AddTestDialog";
import { TestRow } from "./transformTests/TestRow";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function TransformTestsSection({
  transformId,
}: {
  transformId: string;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [tests, setTests] = useState<TransformTestSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showAdd, setShowAdd] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    queueMicrotask(() => {
      setTests(null);
      setError(null);
    });
    fetchTransformTests(transformId, controller.signal)
      .then(setTests)
      .catch((err) => {
        if (err?.name === "AbortError") return;
        setError(err?.message ?? defineSourceText("Failed to load tests"));
      });
    return () => controller.abort();
  }, [transformId]);

  function handleCreated(test: TransformTestRead) {
    setTests((prev) =>
      prev
        ? [
            ...prev,
            {
              id: test.id,
              transform_id: test.transform_id,
              name: test.name,
              description: test.description,
              last_outcome: test.last_outcome,
              last_run_at: test.last_run_at,
              fixture_input_count: Object.keys(test.fixture_inputs).length,
              expected_row_count: test.expected_output.length,
            },
          ]
        : prev,
    );
  }

  function handleDelete(id: string) {
    setTests((prev) => prev?.filter((t) => t.id !== id) ?? prev);
  }

  function handleRanTest(result: TransformTestRead) {
    setTests(
      (prev) =>
        prev?.map((t) =>
          t.id === result.id
            ? {
                ...t,
                last_outcome: result.last_outcome,
                last_run_at: result.last_run_at,
              }
            : t,
        ) ?? prev,
    );
  }

  const passCount = tests?.filter((t) => t.last_outcome === "pass").length ?? 0;
  const failCount =
    tests?.filter(
      (t) => t.last_outcome === "fail" || t.last_outcome === "error",
    ).length ?? 0;

  return (
    <div className="flex flex-col gap-4 overflow-auto p-1">
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <h2 className="text-sm font-semibold">{i18nT("Tests")}</h2>
          {tests !== null && tests.length > 0 && (
            <div className="flex gap-1.5 text-caption">
              {i18nRich("<tag0> {value0} pass</tag0>", {
                value0: passCount,
                tag0: (chunks) => (
                  <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-medium text-emerald-700 dark:text-emerald-400">
                    {chunks}
                  </span>
                ),
              })}
              {failCount > 0 && (
                <span className="rounded bg-destructive/15 px-1.5 py-0.5 font-medium text-destructive">
                  {i18nRich("{value0} fail", { value0: failCount })}
                </span>
              )}
            </div>
          )}
        </div>
        <button
          onClick={() => setShowAdd((v) => !v)}
          className="flex items-center gap-1 rounded border px-2.5 py-1.5 text-xs font-medium hover:bg-surface-hover"
          aria-expanded={showAdd}
        >
          <IconPlus size={12} aria-hidden />
          {i18nRich("Add test")}
        </button>
      </div>

      {error && (
        <div className="rounded border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
          {error}
        </div>
      )}

      {showAdd && (
        <AddTestDialog
          transformId={transformId}
          onCreated={handleCreated}
          onClose={() => setShowAdd(false)}
        />
      )}

      {tests === null && !error && (
        <div className="text-sm text-muted-foreground">
          {i18nT("Loading tests...")}
        </div>
      )}

      {tests !== null && tests.length === 0 && !showAdd && (
        <div className="rounded border border-dashed p-8 text-center text-sm text-muted-foreground">
          {i18nRich("No tests yet.")}
          <button
            className="underline hover:text-foreground"
            onClick={() => setShowAdd(true)}
          >
            {i18nT("Add a fixture test")}
          </button>
          {i18nRich("to pin this transform's behaviour.")}
        </div>
      )}

      {tests !== null && tests.length > 0 && (
        <ul className="flex flex-col gap-2" data-testid="transform-tests-list">
          {tests.map((t) => (
            <TestRow
              key={t.id}
              test={t}
              transformId={transformId}
              onDelete={handleDelete}
              onRanTest={handleRanTest}
            />
          ))}
        </ul>
      )}
    </div>
  );
}
