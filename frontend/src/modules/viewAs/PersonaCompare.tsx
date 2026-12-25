import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { dataTable } from "@/components/ui/data-list";
import { ErrorNote } from "@/components/ui/section";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { messageOf, type AccessContext } from "@/modules/admin/dataAccess/api";
import { running, useAccessJob } from "@/modules/admin/dataAccess/jobState";
import { startCompare, type CompareResult, type Persona } from "./api";
import { PersonaFieldCompare } from "./PersonaFieldCompare";

/** Side by side: how many records of each kind each chosen persona can open, and which protected fields it reads on them. */
export function PersonaCompare({
  context,
  personas,
}: {
  context: AccessContext;
  personas: Persona[];
}) {
  const [jobId, setJobId] = useState<string | null>(null);
  const [startError, setStartError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const ids = personas.map((persona) => persona.id).join(",");

  useEffect(() => {
    setJobId(null);
    setStartError("");
    if (!ids) return;
    let live = true;
    startCompare(context, ids.split(","))
      .then((job) => {
        if (live) setJobId(job.id);
      })
      .catch((e) => {
        if (live) setStartError(messageOf(e));
      });
    return () => {
      live = false;
    };
  }, [context, ids, attempt]);

  const { job, error: pollError } = useAccessJob(
    context,
    jobId,
    0,
    "/personas/compare",
  );
  const finished = job !== null && !running(job);
  const result =
    finished && job.status === "succeeded"
      ? (job.result as unknown as CompareResult | undefined)
      : undefined;
  const error =
    startError ||
    pollError ||
    (finished && !result
      ? (job.error ?? i18nT("The comparison did not finish."))
      : "");

  if (!ids) return null;
  if (error)
    return (
      <div className="flex flex-col gap-2">
        <ErrorNote>{error}</ErrorNote>
        <Button
          size="xs"
          variant="ghost"
          className="self-start"
          onClick={() => setAttempt((value) => value + 1)}
        >
          {i18nT("Try again")}
        </Button>
      </div>
    );
  if (!result)
    return (
      <p className="text-xs text-muted-foreground" role="status">
        {i18nT("Counting what each persona can open")}
      </p>
    );
  if (result.groups.length === 0)
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "No rule restricts any records yet, so every persona opens everything the project holds.",
        )}
      </p>
    );
  return (
    <div className="overflow-x-auto">
      <table
        className={dataTable.root}
        aria-label={i18nT("What each persona can open")}
      >
        <thead className={dataTable.head}>
          <tr>
            <th className={dataTable.th}>{i18nT("Persona")}</th>
            {result.groups.map((group) => (
              <th key={group.key} className={dataTable.th}>
                {group.plural}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {result.personas.map((persona) => (
            <tr
              key={persona.id}
              className={dataTable.row}
              data-testid="persona-count"
            >
              <td className={dataTable.td}>
                <span className="font-medium">{persona.name}</span>
                {!persona.opens_project ? (
                  <span className="block text-xs text-muted-foreground">
                    {i18nT("Cannot open this project")}
                  </span>
                ) : null}
              </td>
              {result.groups.map((group) => {
                const counts = persona.groups[group.key];
                return (
                  <td
                    key={group.key}
                    className={`${dataTable.td} tabular-nums`}
                  >
                    {i18nT("{count} of {total}", {
                      count: counts?.count ?? 0,
                      total: counts?.total ?? group.total,
                    })}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      {result.records_on_hold > 0 ? (
        <p className="mt-2 text-xs text-muted-foreground">
          {i18nT(
            "{count, plural, one {# record is} other {# records are}} on hold and open to no one until reviewed.",
            { count: result.records_on_hold },
          )}
        </p>
      ) : null}
      <PersonaFieldCompare result={result} />
    </div>
  );
}
