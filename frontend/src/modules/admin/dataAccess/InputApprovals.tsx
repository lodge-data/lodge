import { defineSourceText as i18nT } from "@/lib/i18n";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type Options,
  type SavedRule,
} from "./api";
import { SourcePicker, type ListedSource } from "./SourcePicker";
import { ResolutionReviews } from "./ResolutionReviews";
import { TableInputReview } from "./TableInputReview";
import { EmptyLine, StatusPill } from "./jobDisplay";
import { formatWhen } from "./jobStatus";
import { dataTable } from "@/components/ui/data-list";
import { Field, fieldClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { progressSentence } from "./changeSets/sentences";
import { SHEET_CONFIRMED_EVENT } from "./hiddenRecords";
import { ErrorNote, Section } from "@/components/ui/section";

interface Approval {
  id: string;
  rule_version: number;
  source_kind: string;
  source_name: string | null;
  /** The branch a mapping approval is scoped to; null for Main. */
  source_branch_name: string | null;
  actor_name: string;
  completed_at: string | null;
  revoked_at: string | null;
  created_at: string;
  job_id: string | null;
  job_status: string | null;
  processed: number | null;
  total: number | null;
  started_at: string | null;
  /** True when the sheet changed after this confirmation, so it no longer counts. */
  sheet_changed: boolean;
}
interface Revision {
  id: string;
  emitted_at: string;
}
const active = (item: Approval) =>
  ["queued", "running", "cancelling"].includes(item.job_status ?? "");
const pending = (item: Approval) => !item.completed_at && !item.revoked_at;
const sourceName = (item: Approval) =>
  item.source_name ||
  ({
    existing: i18nT("Records as they were"),
    edit: i18nT("Edits by people who manage access"),
    migration: i18nT("Access from before this rule"),
  }[item.source_kind] ??
    i18nT("A sheet"));
const sourceEffect = (item: Approval) =>
  ({
    existing: i18nT("Trusts the records as they were when confirmed."),
    edit: i18nT("Trusts edits made by people who manage access."),
    migration: i18nT("Keeps who could see what before this rule existed."),
  })[item.source_kind] ??
  i18nT(
    "Trusts this sheet and its next updates. Anyone who can edit the sheet can change who sees what.",
  );
export function InputApprovals({
  context,
  rule,
  editable,
  options,
}: {
  context: AccessContext;
  rule: SavedRule;
  editable: boolean;
  options: Options;
}) {
  if (rule.definition.target === "table_rows")
    return (
      <TableInputReview context={context} rule={rule} editable={editable} />
    );
  return (
    <RecordInputApprovals
      context={context}
      rule={rule}
      editable={editable}
      options={options}
    />
  );
}

function RecordInputApprovals({
  context,
  rule,
  editable,
  options,
}: {
  context: AccessContext;
  rule: SavedRule;
  editable: boolean;
  options: Options;
}) {
  const [items, setItems] = useState<Approval[]>([]);
  const [mapping, setMapping] = useState<ListedSource | null>(null);
  const [revisions, setRevisions] = useState<Revision[]>([]);
  const [revision, setRevision] = useState("");
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // When the list was read, so the time left is measured from fresh progress.
  const [readAt, setReadAt] = useState(() => Date.now());
  useEffect(() => {
    const reload = () => setRefresh((value) => value + 1);
    window.addEventListener(SHEET_CONFIRMED_EVENT, reload);
    return () => window.removeEventListener(SHEET_CONFIRMED_EVENT, reload);
  }, []);
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const data = await accessRequest<{ approvals: Approval[] }>(
          context,
          `/rules/${rule.id}/inputs`,
        );
        if (!live) return;
        setItems(data.approvals);
        setReadAt(Date.now());
        // Quick while a confirmation runs, slow otherwise: a sheet can change
        // at any time, which voids its confirmation.
        timer = setTimeout(
          () => void poll(),
          data.approvals.some(active) ? 1500 : 30_000,
        );
      } catch (e) {
        if (live) setError(messageOf(e));
      }
    };
    void poll();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [context, rule.id, rule.version, refresh]);
  useEffect(() => {
    let live = true;
    setRevisions([]);
    setRevision("");
    if (!mapping) return;
    void accessRequest<{ revisions: Revision[]; total: number }>(
      context,
      `/sources/${mapping.id}/revisions?offset=${offset}`,
    )
      .then((data) => {
        if (live) {
          setRevisions(data.revisions);
          setRevision(data.revisions[0]?.id ?? "");
          setTotal(data.total);
        }
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      });
    return () => {
      live = false;
    };
  }, [context, mapping, offset]);
  const act = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await action();
      setRefresh((value) => value + 1);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const approve = (source_kind: "existing" | "mapping") =>
    act(async () => {
      await accessRequest(context, `/rules/${rule.id}/inputs`, "POST", {
        expected_version: rule.version,
        source_kind,
        ...(source_kind === "mapping"
          ? { mapping_id: mapping?.id, materialization_id: revision }
          : {}),
      });
    });
  return (
    <div className="grid gap-4">
      <Section
        title={i18nT("What this rule trusts")}
        description={i18nT(
          "This rule decides who sees what from record content. It only uses content someone who manages access has confirmed. You confirm a sheet once. Lodge asks again only if this rule reads something else or the sheet is set up to write something else.",
        )}
        actions={
          <Pill tone={items.some(pending) ? "warn" : "neutral"}>
            {i18nT("{count} waiting", { count: items.filter(pending).length })}
          </Pill>
        }
        flush
      >
        {error && (
          <div className="p-3">
            <ErrorNote>{error}</ErrorNote>
          </div>
        )}
        {!items.length ? (
          <EmptyLine>
            {i18nT(
              "Nothing confirmed yet. Records this rule decides stay hidden until someone confirms them.",
            )}
          </EmptyLine>
        ) : (
          <div className="max-h-80 overflow-y-auto">
            <table className={dataTable.root}>
              <thead className={dataTable.head}>
                <tr>
                  <th className={dataTable.th}>{i18nT("Trusted content")}</th>
                  <th className={dataTable.th}>{i18nT("Status")}</th>
                  <th className={dataTable.th}>{i18nT("Confirmed by")}</th>
                  <th className={dataTable.th}>
                    <span className="sr-only">{i18nT("Actions")}</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id} className={dataTable.row}>
                    <td className={dataTable.td}>
                      <p className="font-medium">{sourceName(item)}</p>
                      <p className="text-caption text-muted-foreground">
                        {item.rule_version !== rule.version
                          ? i18nT(
                              "For an earlier version of this rule. It no longer counts.",
                            )
                          : item.sheet_changed
                            ? i18nT(
                                "The sheet changed after this was confirmed, so it no longer counts. It is listed under sheets waiting for confirmation.",
                              )
                            : sourceEffect(item)}
                      </p>
                      {item.source_branch_name && (
                        <p className="text-caption text-muted-foreground">
                          {i18nT(
                            "Only for branch {value0}. Merging it needs a new confirmation on Main.",
                            { value0: item.source_branch_name },
                          )}
                        </p>
                      )}
                    </td>
                    <td className={dataTable.td}>
                      {item.revoked_at ? (
                        <Pill tone="danger">{i18nT("Withdrawn")}</Pill>
                      ) : item.sheet_changed ? (
                        <Pill tone="warn">{i18nT("Sheet changed")}</Pill>
                      ) : item.completed_at ? (
                        <Pill tone="good">{i18nT("Confirmed")}</Pill>
                      ) : (
                        <span className="flex items-center gap-1.5">
                          <StatusPill status={item.job_status ?? "queued"} />
                          {active(item) && (
                            <span className="text-xs text-muted-foreground tabular-nums">
                              {progressSentence(
                                {
                                  status: item.job_status ?? "queued",
                                  processed: item.processed ?? 0,
                                  total: item.total,
                                  started_at: item.started_at,
                                },
                                readAt,
                              )}
                            </span>
                          )}
                        </span>
                      )}
                    </td>
                    <td className={dataTable.td}>
                      <p>{item.actor_name}</p>
                      <p className="text-caption text-muted-foreground">
                        {formatWhen(item.created_at)}
                      </p>
                    </td>
                    <td className={`${dataTable.td} text-right`}>
                      {editable &&
                        !item.revoked_at &&
                        (active(item) && item.job_id ? (
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            disabled={busy}
                            onClick={() =>
                              void act(async () => {
                                await accessRequest(
                                  context,
                                  `/jobs/${item.job_id}/cancel`,
                                  "POST",
                                );
                              })
                            }
                          >
                            {i18nT("Cancel")}
                          </Button>
                        ) : ["failed", "cancelled"].includes(
                            item.job_status ?? "",
                          ) && item.job_id ? (
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={busy}
                            onClick={() =>
                              void act(async () => {
                                await accessRequest(
                                  context,
                                  `/jobs/${item.job_id}/retry`,
                                  "POST",
                                );
                              })
                            }
                          >
                            {i18nT("Retry")}
                          </Button>
                        ) : (
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            disabled={busy}
                            onClick={() =>
                              void act(async () => {
                                await accessRequest(
                                  context,
                                  `/rules/${rule.id}/inputs/${item.id}/revoke`,
                                  "POST",
                                );
                              })
                            }
                          >
                            {i18nT("Withdraw")}
                          </Button>
                        ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {editable && (
          <div className="grid gap-3 border-t bg-muted/30 px-4 py-3">
            <div className="flex flex-wrap items-center gap-3">
              <Button
                type="button"
                size="sm"
                disabled={busy || !rule.enabled || items.some(active)}
                onClick={() => void approve("existing")}
              >
                {i18nT("Confirm records as they are now")}
              </Button>
              <span className="text-xs text-muted-foreground">
                {i18nT("Use this after you check the records look right.")}
              </span>
            </div>
            <details className="group/mapping">
              <summary className="cursor-pointer text-xs font-medium text-primary select-none">
                {i18nT("Confirm a sheet")}
              </summary>
              <div className="mt-2 grid gap-3 rounded-lg border bg-background p-3">
                <SourcePicker
                  context={context}
                  options={options}
                  kinds={["tabular_ontology_mapping"]}
                  includeBranches
                  onPick={(source) => {
                    setMapping(source);
                    setOffset(0);
                  }}
                />
                {mapping && (
                  <>
                    <p className="text-meta font-medium">
                      {mapping.name}
                      {mapping.branch_name && (
                        <span className="ml-1.5 font-normal text-muted-foreground">
                          {i18nT("on branch {value0}", {
                            value0: mapping.branch_name,
                          })}
                        </span>
                      )}
                    </p>
                    <Field label={i18nT("Sheet update to confirm")}>
                      <select
                        aria-label={i18nT("Sheet update to confirm")}
                        className={fieldClass}
                        value={revision}
                        onChange={(event) => setRevision(event.target.value)}
                      >
                        {revisions.length === 0 && (
                          <option value="">
                            {i18nT("This sheet has not synced yet")}
                          </option>
                        )}
                        {revisions.map((item) => (
                          <option key={item.id} value={item.id}>
                            {formatWhen(item.emitted_at)}
                          </option>
                        ))}
                      </select>
                    </Field>
                    {total > 50 && (
                      <div className="flex items-center gap-2 text-xs text-muted-foreground">
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          disabled={offset === 0}
                          onClick={() =>
                            setOffset((value) => Math.max(0, value - 50))
                          }
                        >
                          {i18nT("Newer")}
                        </Button>
                        <span className="tabular-nums">
                          {offset + 1}–{Math.min(total, offset + 50)}{" "}
                          {i18nT("of")} {total}
                        </span>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          disabled={offset + 50 >= total}
                          onClick={() => setOffset((value) => value + 50)}
                        >
                          {i18nT("Older")}
                        </Button>
                      </div>
                    )}
                    <p className="text-xs text-muted-foreground">
                      {i18nT(
                        "Anyone who can edit this sheet will be able to change who sees what. Confirm it only if you trust all of them.",
                      )}
                    </p>
                    <div>
                      <Button
                        type="button"
                        size="sm"
                        disabled={
                          busy ||
                          !revision ||
                          !rule.enabled ||
                          items.some(active)
                        }
                        onClick={() => void approve("mapping")}
                      >
                        {i18nT("Confirm this sheet")}
                      </Button>
                    </div>
                  </>
                )}
              </div>
            </details>
          </div>
        )}
      </Section>
      <ResolutionReviews context={context} rule={rule} editable={editable} />
    </div>
  );
}
