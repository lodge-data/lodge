import { useEffect, useState } from "react";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { Button } from "@/components/ui/button";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type SavedRule,
} from "./api";
import {
  CollapsibleSection,
  EmptyLine,
  PagerRow,
  StatusPill,
} from "./jobDisplay";
import { formatWhen } from "./jobStatus";
import { Field, fieldClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";

interface Review {
  id: string;
  source_name: string;
  requested_by_name: string;
  preview_status: string;
  apply_status: string | null;
  preview_work_id: string;
  apply_work_id: string | null;
  evidence_digest: string | null;
  input_count: number;
  processed: number;
  phase: string | null;
  approved_at: string | null;
  applied_at: string | null;
  revoked_at: string | null;
}
interface Source {
  id: string;
  name: string;
  status: string;
}
const active = (status: string | null) =>
  ["queued", "running", "cancelling"].includes(status ?? "");

export function ResolutionReviews({
  context,
  rule,
  editable,
}: {
  context: AccessContext;
  rule: SavedRule;
  editable: boolean;
}) {
  const [sources, setSources] = useState<Source[]>([]);
  const [open, setOpen] = useState(false);
  const [sourceKind, setSourceKind] = useState<"revision" | "claims">("claims");
  const [source, setSource] = useState("");
  const [sourceOffset, setSourceOffset] = useState(0);
  const [sourceTotal, setSourceTotal] = useState(0);
  const [reviews, setReviews] = useState<Review[]>([]);
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const base = `/rules/${rule.id}/resolution-inputs`;
  useEffect(() => {
    if (!open) return;
    let live = true;
    void accessRequest<{ sources: Source[]; total: number }>(
      context,
      `/resolution-sources?offset=${sourceOffset}&source_kind=${sourceKind}`,
    )
      .then((data) => {
        if (live) {
          setSources(data.sources);
          setSource(data.sources[0]?.id ?? "");
          setSourceTotal(data.total);
        }
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      });
    return () => {
      live = false;
    };
  }, [context, sourceOffset, sourceKind, open]);
  useEffect(() => {
    if (!open) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const data = await accessRequest<{ reviews: Review[]; total: number }>(
          context,
          `${base}?offset=${offset}`,
        );
        if (!live) return;
        setReviews(data.reviews);
        setTotal(data.total);
        if (
          data.reviews.some((review) =>
            active(review.apply_status ?? review.preview_status),
          )
        )
          timer = setTimeout(() => void poll(), 1500);
      } catch (e) {
        if (live) setError(messageOf(e));
      }
    };
    void poll();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [context, base, offset, refresh, open]);
  const act = async (path: string, body?: object) => {
    setBusy(true);
    setError("");
    try {
      await accessRequest(context, path, "POST", body);
      setRefresh((value) => value + 1);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <CollapsibleSection
      onToggle={setOpen}
      title={i18nT("Review automated changes")}
      description={i18nT(
        "Preview what identifier or resolution results would change before they affect access.",
      )}
      actions={open ? <Pill>{total}</Pill> : undefined}
    >
      {error && (
        <div className="p-3">
          <ErrorNote>{error}</ErrorNote>
        </div>
      )}
      {editable && (
        <div className="flex min-w-0 flex-wrap items-end gap-2 border-b bg-muted/30 px-4 py-3">
          <Field label={i18nT("Changes to review")} className="w-44">
            <select
              className={fieldClass}
              aria-label={i18nT("Changes to review")}
              value={sourceKind}
              onChange={(event) => {
                setSourceKind(event.target.value as "revision" | "claims");
                setSourceOffset(0);
                setSource("");
              }}
            >
              <option value="claims">{i18nT("Identifiers")}</option>
              <option value="revision">{i18nT("Resolution results")}</option>
            </select>
          </Field>
          <Field label={i18nT("Resolution run")} className="min-w-48 flex-1">
            <select
              className={fieldClass}
              aria-label={i18nT("Resolution to review")}
              value={source}
              onChange={(event) => setSource(event.target.value)}
            >
              {!sources.length && (
                <option value="">{i18nT("No completed runs available")}</option>
              )}
              {sources.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </Field>
          {sourceTotal > 25 && (
            <>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={!sourceOffset}
                onClick={() =>
                  setSourceOffset((value) => Math.max(0, value - 25))
                }
              >
                {i18nT("Newer")}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={sourceOffset + 25 >= sourceTotal}
                onClick={() => setSourceOffset((value) => value + 25)}
              >
                {i18nT("Older")}
              </Button>
            </>
          )}
          <Button
            type="button"
            size="sm"
            disabled={busy || !source || !rule.enabled}
            onClick={() =>
              void act(base, {
                expected_version: rule.version,
                ...(sourceKind === "claims"
                  ? { run_id: source }
                  : { revision_id: source }),
              })
            }
          >
            {i18nT("Preview changes")}
          </Button>
        </div>
      )}
      <div className="max-h-96 overflow-y-auto">
        {!reviews.length && (
          <EmptyLine>
            {i18nT("No automated changes are waiting for review.")}
          </EmptyLine>
        )}
        <ul className="divide-y">
          {reviews.map((review) => {
            const status = review.apply_status ?? review.preview_status;
            const job = review.apply_work_id ?? review.preview_work_id;
            return (
              <li
                key={review.id}
                className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5 px-4 py-3"
              >
                <div className="min-w-0 flex-1">
                  <p className="truncate text-meta font-medium">
                    {review.source_name}
                  </p>
                  <p className="flex flex-wrap gap-x-3 text-caption text-muted-foreground">
                    <span>
                      {i18nT("Requested by {name}", {
                        name: review.requested_by_name,
                      })}
                    </span>
                    {review.approved_at && (
                      <span>
                        {i18nT("Approved {when}", {
                          when: formatWhen(review.approved_at),
                        })}
                      </span>
                    )}
                    {review.applied_at && (
                      <span>
                        {i18nT("Applied {when}", {
                          when: formatWhen(review.applied_at),
                        })}
                      </span>
                    )}
                    {review.revoked_at && (
                      <span>
                        {i18nT("Revoked {when}", {
                          when: formatWhen(review.revoked_at),
                        })}
                      </span>
                    )}
                  </p>
                </div>
                {review.revoked_at ? (
                  <Pill tone="danger">{i18nT("Revoked")}</Pill>
                ) : review.applied_at ? (
                  <Pill tone="good">{i18nT("Applied")}</Pill>
                ) : active(status) ? (
                  <span className="flex items-center gap-1.5">
                    <StatusPill status={status} />
                    <span className="text-xs text-muted-foreground tabular-nums">
                      {`${review.phase ?? i18nT("Checking")} · ${review.processed}`}
                    </span>
                  </span>
                ) : status === "succeeded" ? (
                  <span className="flex items-center gap-1.5">
                    <Pill tone="warn">{i18nT("Needs approval")}</Pill>
                    <span className="text-xs text-muted-foreground">
                      {`${review.input_count} ${i18nT("inputs checked")}`}
                    </span>
                  </span>
                ) : (
                  <StatusPill status={status} />
                )}
                {editable && !review.revoked_at && !review.applied_at && (
                  <span className="flex items-center gap-1.5">
                    {active(status) ? (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        disabled={busy || status === "cancelling"}
                        onClick={() => void act(`/jobs/${job}/cancel`)}
                      >
                        {i18nT("Cancel")}
                      </Button>
                    ) : ["failed", "cancelled"].includes(status) ? (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={busy}
                        onClick={() => void act(`/jobs/${job}/retry`)}
                      >
                        {i18nT("Retry")}
                      </Button>
                    ) : (
                      !review.approved_at &&
                      review.evidence_digest && (
                        <Button
                          type="button"
                          size="sm"
                          disabled={busy}
                          onClick={() =>
                            void act(`${base}/${review.id}/approve`, {
                              evidence_digest: review.evidence_digest,
                            })
                          }
                        >
                          {i18nT("Approve and apply")}
                        </Button>
                      )
                    )}
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      disabled={busy}
                      onClick={() => void act(`${base}/${review.id}/revoke`)}
                    >
                      {i18nT("Revoke")}
                    </Button>
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      </div>
      <PagerRow
        offset={offset}
        total={total}
        size={25}
        onChange={setOffset}
        previousLabel={i18nT("Newer")}
        nextLabel={i18nT("Older")}
      />
    </CollapsibleSection>
  );
}
