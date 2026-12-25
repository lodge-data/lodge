import { useState } from "react";
import { IconChevronLeft, IconChevronRight } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { useI18n } from "@/lib/i18n";
import { useTableRowsPreview } from "@/modules/data-table-branches/useTableRowsPreview";
import type { ModelRun } from "./api";
import { EvaluationValue } from "./EvaluationValue";
import { EvaluationMediaPreview } from "./EvaluationMediaPreview";
import {
  evaluationValue,
  comparisonOutcome,
  evaluationPreview,
  type EvaluationResult,
  type EvaluationSeek,
} from "./evaluationTypes";

const PAGE_SIZE = 50;

export function ModelEvaluationExamples({
  projectId,
  run,
}: {
  projectId: string;
  run: ModelRun;
}) {
  const { t } = useI18n();
  const result = run.result_summary?.evaluation;
  if (!result)
    return (
      <p className="p-3 text-xs text-muted-foreground">
        {run.status === "succeeded"
          ? t(
              "This evaluation recorded metrics only. Run an evaluation that saves predictions and recorded answers to inspect examples.",
            )
          : run.terminal_error_message ||
            t("Examples are available after a successful evaluation.")}
      </p>
    );
  return <Examples key={run.id} projectId={projectId} result={result} />;
}

function Examples({
  projectId,
  result,
}: {
  projectId: string;
  result: EvaluationResult;
}) {
  const [offset, setOffset] = useState(0);
  const [comparisonIndex, setComparisonIndex] = useState(0);
  return (
    <ExamplePage
      key={offset}
      projectId={projectId}
      result={result}
      offset={offset}
      onPage={setOffset}
      comparisonIndex={comparisonIndex}
      onComparison={setComparisonIndex}
    />
  );
}

function ExamplePage({
  projectId,
  result,
  offset,
  onPage,
  comparisonIndex,
  onComparison,
}: {
  projectId: string;
  result: EvaluationResult;
  offset: number;
  onPage: (offset: number) => void;
  comparisonIndex: number;
  onComparison: (index: number) => void;
}) {
  const { t } = useI18n();
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [seek, setSeek] = useState<EvaluationSeek | undefined>();
  const state = useTableRowsPreview({
    projectId,
    tableId: result.table_id,
    asOfTransaction: result.transaction_id,
    offset,
    limit: PAGE_SIZE,
  });
  const comparison = result.comparisons[comparisonIndex];
  const rows =
    state.status === "ready"
      ? state.page.rows.map((row) =>
          Object.fromEntries(
            Object.entries(row).map(([column, value]) => [
              column,
              result.structured_columns?.includes(column)
                ? evaluationValue(value)
                : value,
            ]),
          ),
        )
      : [];
  const selected = rows[selectedIndex];
  const page = (next: number) => {
    onPage(next);
    setSelectedIndex(0);
    setSeek(undefined);
  };
  const outcomeLabel = {
    match: t("Exact match"),
    different: t("Different"),
    missing: t("Missing value"),
  };
  return (
    <section
      className="@container flex min-h-64 min-w-0 flex-1 flex-col"
      aria-label={t("Evaluation examples")}
    >
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-2 text-xs">
        <select
          aria-label={t("Comparison")}
          value={comparisonIndex}
          onChange={(event) => {
            onComparison(Number(event.target.value));
            setSeek(undefined);
          }}
          className="min-w-0 flex-1 bg-transparent"
        >
          {result.comparisons.map((item, index) => (
            <option key={item.label} value={index}>
              {item.label}
            </option>
          ))}
        </select>
        <span className="shrink-0 tabular-nums">
          {result.row_count
            ? `${offset + 1}–${Math.min(offset + PAGE_SIZE, result.row_count)} / ${result.row_count}`
            : t("No examples")}
        </span>
        <LightweightTooltip label={t("Previous examples")}>
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={t("Previous examples")}
            disabled={offset === 0}
            onClick={() => page(Math.max(0, offset - PAGE_SIZE))}
          >
            <IconChevronLeft className="size-3.5" />
          </Button>
        </LightweightTooltip>
        <LightweightTooltip label={t("Next examples")}>
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={t("Next examples")}
            disabled={offset + PAGE_SIZE >= result.row_count}
            onClick={() => page(offset + PAGE_SIZE)}
          >
            <IconChevronRight className="size-3.5" />
          </Button>
        </LightweightTooltip>
      </div>
      <div className="grid min-h-0 flex-1 grid-cols-1 overflow-auto @min-[52rem]:grid-cols-[minmax(0,1fr)_minmax(18rem,24rem)]">
        <div className="min-h-0 min-w-0 overflow-auto">
          {state.status === "loading" ? (
            <p className="p-3 text-xs">{t("Loading examples…")}</p>
          ) : null}
          {state.status === "denied" ? (
            <p role="alert" className="p-3 text-xs">
              {t("You do not have access to these evaluation examples.")}
            </p>
          ) : null}
          {state.status === "error" ? (
            <p role="alert" className="p-3 text-xs text-destructive">
              {state.message}
            </p>
          ) : null}
          {state.status === "ready" ? (
            <table className="w-full table-fixed text-left text-xs">
              <thead className="sticky top-0 bg-background text-muted-foreground">
                <tr>
                  <th className="w-1/4 p-2">{t("Example")}</th>
                  <th className="p-2">{t("Prediction")}</th>
                  <th className="p-2">{t("Recorded answer")}</th>
                  <th className="w-24 p-2">{t("Result")}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row, index) => (
                  <tr
                    key={index}
                    className={
                      selectedIndex === index
                        ? "border-t bg-muted/50"
                        : "border-t"
                    }
                  >
                    <td className="p-2">
                      <button
                        className="w-full truncate text-left underline-offset-2 hover:underline focus-visible:outline"
                        onClick={() => {
                          setSelectedIndex(index);
                          setSeek(undefined);
                        }}
                      >
                        {result.case_id_column
                          ? evaluationPreview(row[result.case_id_column])
                          : String(offset + index + 1)}
                      </button>
                    </td>
                    <td className="truncate p-2">
                      {comparison.kind === "image"
                        ? t("Image")
                        : evaluationPreview(row[comparison.prediction])}
                    </td>
                    <td className="truncate p-2">
                      {comparison.kind === "image"
                        ? t("Image")
                        : evaluationPreview(row[comparison.actual])}
                    </td>
                    <td className="p-2">
                      {
                        outcomeLabel[
                          comparisonOutcome(
                            row[comparison.prediction],
                            row[comparison.actual],
                          )
                        ]
                      }
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
        </div>
        {selected ? (
          <aside
            className="min-h-0 min-w-0 overflow-auto border-t p-3 text-xs @min-[52rem]:border-l @min-[52rem]:border-t-0"
            aria-label={t("Selected example")}
          >
            {result.media ? (
              <EvaluationMediaPreview
                key={`${offset}:${selectedIndex}`}
                projectId={projectId}
                media={result.media}
                row={selected}
                seek={seek}
              />
            ) : null}
            <dl className="space-y-3">
              {result.case_id_column ? (
                <div>
                  <dt className="mb-1 font-medium">{t("Example")}</dt>
                  <dd className="max-h-24 overflow-auto">
                    <EvaluationValue value={selected[result.case_id_column]} />
                  </dd>
                </div>
              ) : null}
              <div>
                <dt className="mb-1 font-medium">{t("Prediction")}</dt>
                <dd className="max-h-52 overflow-auto">
                  <ComparisonValue
                    projectId={projectId}
                    image={comparison.kind === "image"}
                    value={selected[comparison.prediction]}
                    time={comparison.kind === "time"}
                    onSeek={
                      result.media?.kind === "video"
                        ? (seconds) => setSeek({ seconds })
                        : undefined
                    }
                  />
                </dd>
              </div>
              <div>
                <dt className="mb-1 font-medium">{t("Recorded answer")}</dt>
                <dd className="max-h-52 overflow-auto">
                  <ComparisonValue
                    projectId={projectId}
                    image={comparison.kind === "image"}
                    value={selected[comparison.actual]}
                    time={comparison.kind === "time"}
                    onSeek={
                      result.media?.kind === "video"
                        ? (seconds) => setSeek({ seconds })
                        : undefined
                    }
                  />
                </dd>
              </div>
              {typeof selected[comparison.prediction] === "number" &&
              typeof selected[comparison.actual] === "number" ? (
                <div>
                  <dt className="font-medium">
                    {t("Prediction minus answer")}
                  </dt>
                  <dd>
                    {String(
                      (selected[comparison.prediction] as number) -
                        (selected[comparison.actual] as number),
                    )}
                  </dd>
                </div>
              ) : null}
              {result.context_columns.map((column) => (
                <div key={column}>
                  <dt className="mb-1 font-medium">{column}</dt>
                  <dd className="max-h-52 overflow-auto">
                    <EvaluationValue value={selected[column]} />
                  </dd>
                </div>
              ))}
            </dl>
          </aside>
        ) : null}
      </div>
    </section>
  );
}

function ComparisonValue({
  projectId,
  image,
  ...props
}: Parameters<typeof EvaluationValue>[0] & {
  projectId: string;
  image: boolean;
}) {
  return image ? (
    <EvaluationMediaPreview
      projectId={projectId}
      media={{ kind: "image", asset_column: "image" }}
      row={{ image: props.value }}
    />
  ) : (
    <EvaluationValue {...props} />
  );
}
