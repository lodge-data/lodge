import { useCallback, useEffect, useMemo, useState } from "react";
import {
  IconCheck,
  IconChevronLeft,
  IconChevronRight,
  IconLoader2,
  IconX,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n";

import {
  acceptExtractionReview,
  fetchExtractionReview,
  rejectExtractionReview,
  reviewSelection,
  reviewStatusTone,
  type ExtractionReviewDetail as Detail,
  type ReviewEvidence,
  type ReviewRelationItem,
} from "./extractionReviewApi";
import {
  ErrorNote,
  Inspector,
  InspectorSection,
  SkeletonRows,
  StatusChip,
} from "./ui";

function humanize(value: string): string {
  return value.replace(/_/g, " ");
}

function EvidenceQuotes({ evidence }: { evidence: ReviewEvidence[] }) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  if (evidence.length === 0) return null;
  const shown = expanded ? evidence : evidence.slice(0, 1);
  return (
    <div className="mt-1 space-y-1">
      {shown.map((item, index) => (
        <blockquote
          key={`${index}-${item.quote}`}
          className="border-l-2 border-border pl-2 text-[11px] leading-4 text-muted-foreground"
        >
          <span className="whitespace-pre-wrap break-words">{item.quote}</span>{" "}
          <span className="whitespace-nowrap font-mono text-[10px]">
            {item.page_number !== null
              ? i18nT("p. {value0}", { value0: item.page_number })
              : item.located
                ? ""
                : i18nT("not found in document")}
          </span>
        </blockquote>
      ))}
      {evidence.length > 1 ? (
        <button
          type="button"
          className="text-[11px] text-muted-foreground underline-offset-2 hover:underline"
          onClick={() => setExpanded((value) => !value)}
        >
          {expanded
            ? i18nT("Show fewer quotes")
            : i18nT("+{value0} more quotes", { value0: evidence.length - 1 })}
        </button>
      ) : null}
    </div>
  );
}

function IncludeBox({
  checked,
  disabled,
  label,
  onChange,
}: {
  checked: boolean;
  disabled: boolean;
  label: string;
  onChange: (checked: boolean) => void;
}) {
  return (
    <input
      type="checkbox"
      className="mt-0.5 h-3.5 w-3.5 shrink-0 accent-foreground"
      checked={checked}
      disabled={disabled}
      aria-label={label}
      onChange={(event) => onChange(event.target.checked)}
    />
  );
}

function RelationRow({
  relation,
  included,
  cascaded,
  editable,
  onToggle,
}: {
  relation: ReviewRelationItem;
  included: boolean;
  cascaded: boolean;
  editable: boolean;
  onToggle: (included: boolean) => void;
}) {
  const { t: i18nT } = useI18n();
  const statement = `${relation.subject.name} ${humanize(relation.predicate)} ${relation.object.name}`;
  return (
    <li
      className={`flex gap-2 py-1.5 ${included && !cascaded ? "" : "opacity-50"}`}
    >
      <IncludeBox
        checked={included && !cascaded}
        disabled={!editable || cascaded}
        label={i18nT("Include {value0}", { value0: statement })}
        onChange={onToggle}
      />
      <div className="min-w-0 flex-1 text-xs">
        <div className="flex flex-wrap items-center gap-1">
          <span className="font-medium">{relation.subject.name}</span>
          <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
            {humanize(relation.predicate)}
          </span>
          <span className="font-medium">{relation.object.name}</span>
          {relation.polarity !== "asserted" ? (
            <StatusChip
              tone={relation.polarity === "negated" ? "danger" : "warning"}
            >
              {relation.polarity === "negated"
                ? i18nT("denied")
                : i18nT("uncertain")}
            </StatusChip>
          ) : null}
        </div>
        {relation.qualifiers.length > 0 ? (
          <div className="mt-0.5 text-[11px] text-muted-foreground">
            {relation.qualifiers
              .map((q) => `${humanize(q.name)}: ${q.value}`)
              .join(" · ")}
          </div>
        ) : null}
        {cascaded ? (
          <div className="mt-0.5 text-[11px] text-muted-foreground">
            {i18nT("Left out with an excluded item")}
          </div>
        ) : null}
        <EvidenceQuotes evidence={relation.evidence} />
      </div>
    </li>
  );
}

/**
 * One held document: every extracted entity (grouped by type) and relation
 * with its cited quote, a checkbox to leave each out, and the decision.
 * Ctrl/Cmd+Enter accepts.
 */
export function ExtractionReviewDetail({
  reviewId,
  position,
  onPrevious,
  onNext,
  onClose,
  onDecided,
}: {
  reviewId: string;
  position: { index: number; total: number } | null;
  onPrevious: (() => void) | null;
  onNext: (() => void) | null;
  onClose: () => void;
  onDecided: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [note, setNote] = useState("");
  const [acting, setActing] = useState<"accept" | "reject" | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setDetail(null);
    setError(null);
    setNote("");
    fetchExtractionReview(reviewId, controller.signal)
      .then((loaded) => {
        setDetail(loaded);
        setExcluded(new Set(loaded.excluded));
      })
      .catch((cause) => {
        if (controller.signal.aborted) return;
        setError(
          cause instanceof Error
            ? cause.message
            : i18nT("Failed to load the extraction"),
        );
      });
    return () => controller.abort();
  }, [i18nT, reviewId]);

  const pending = detail?.status === "pending";
  const {
    cascaded,
    included: includedItems,
    total: totalItems,
  } = useMemo(
    () =>
      reviewSelection(
        detail ?? { records_count: 0, relations_count: 0, relations: [] },
        excluded,
      ),
    [detail, excluded],
  );

  const toggle = useCallback((key: string, include: boolean) => {
    setExcluded((current) => {
      const next = new Set(current);
      if (include) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);

  const decide = useCallback(
    async (decision: "accept" | "reject") => {
      if (!detail || detail.status !== "pending" || acting) return;
      setActing(decision);
      const trimmed = note.trim() || null;
      try {
        if (decision === "accept") {
          await acceptExtractionReview(detail.id, {
            exclude: [...excluded],
            note: trimmed,
          });
          toast.success(
            i18nT("Accepted {value0}", { value0: detail.document_name }),
          );
        } else {
          await rejectExtractionReview(detail.id, trimmed);
          toast.success(
            i18nT("Rejected {value0}", { value0: detail.document_name }),
          );
        }
        onDecided();
      } catch (cause) {
        toast.error(
          cause instanceof Error ? cause.message : i18nT("Decision failed"),
        );
      } finally {
        setActing(null);
      }
    },
    [acting, detail, excluded, i18nT, note, onDecided],
  );

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
        event.preventDefault();
        void decide("accept");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [decide]);

  const navigation = (
    <>
      {position ? (
        <span className="text-[11px] tabular-nums text-muted-foreground">
          {i18nT("{value0} of {value1}", {
            value0: position.index + 1,
            value1: position.total,
          })}
        </span>
      ) : null}
      <Button
        variant="ghost"
        size="sm"
        className="h-7 px-2"
        disabled={!onPrevious}
        aria-label={i18nT("Previous document")}
        onClick={() => onPrevious?.()}
      >
        <IconChevronLeft className="h-3.5 w-3.5" />
      </Button>
      <Button
        variant="ghost"
        size="sm"
        className="h-7 px-2"
        disabled={!onNext}
        aria-label={i18nT("Next document")}
        onClick={() => onNext?.()}
      >
        <IconChevronRight className="h-3.5 w-3.5" />
      </Button>
    </>
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <Inspector
        title={detail?.document_name ?? i18nT("Loading")}
        subtitle={
          detail
            ? i18nT(
                "Items: {value0} · Links: {value1} · pulled {value2}",
                {
                  value0: detail.records_count,
                  value1: detail.relations_count,
                  value2: formatDateTime(detail.extracted_at),
                },
              )
            : undefined
        }
        actions={navigation}
        onClose={onClose}
      >
        {error ? <ErrorNote message={error} /> : null}
        {!detail && !error ? <SkeletonRows count={8} /> : null}
        {detail ? (
          <>
            {!pending ? (
              <div className="mb-4 flex flex-wrap items-center gap-2 text-xs">
                <StatusChip tone={reviewStatusTone(detail.status)}>
                  {humanize(detail.status)}
                </StatusChip>
                {detail.decided_at ? (
                  <span className="text-muted-foreground">
                    {formatDateTime(detail.decided_at)}
                  </span>
                ) : null}
                {detail.outcome ? (
                  <span className="text-muted-foreground">
                    {i18nT(
                      "Items created: {value0} · Items merged: {value1} · Links: {value2}",
                      {
                        value0: detail.outcome.entities_created,
                        value1: detail.outcome.entities_merged,
                        value2: detail.outcome.relationships_created,
                      },
                    )}
                  </span>
                ) : null}
                {detail.decision_note ? (
                  <span className="w-full whitespace-pre-wrap text-muted-foreground">
                    {detail.decision_note}
                  </span>
                ) : null}
              </div>
            ) : null}
            {detail.entity_groups.map((group) => (
              <InspectorSection
                key={group.entity_type}
                label={`${humanize(group.entity_type)} · ${group.items.length}`}
              >
                <ul className="divide-y divide-border/60">
                  {group.items.map((item) => {
                    const included = !excluded.has(item.key);
                    return (
                      <li
                        key={item.key}
                        className={`flex gap-2 py-1.5 ${included ? "" : "opacity-50"}`}
                      >
                        <IncludeBox
                          checked={included}
                          disabled={!pending}
                          label={i18nT("Include {value0}", {
                            value0: item.name,
                          })}
                          onChange={(value) => toggle(item.key, value)}
                        />
                        <div className="min-w-0 flex-1 text-xs">
                          <div className="font-medium">{item.name}</div>
                          {item.properties.length > 0 ? (
                            <div className="mt-0.5 flex flex-wrap gap-x-3 text-[11px]">
                              {item.properties.map((property) => (
                                <span key={property.name}>
                                  <span className="text-muted-foreground">
                                    {humanize(property.name)}:
                                  </span>{" "}
                                  {property.value}
                                </span>
                              ))}
                            </div>
                          ) : null}
                          {item.aliases.length > 0 || item.roles.length > 0 ? (
                            <div className="mt-0.5 text-[11px] text-muted-foreground">
                              {[...item.aliases, ...item.roles].join(" · ")}
                            </div>
                          ) : null}
                          <EvidenceQuotes evidence={item.evidence} />
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </InspectorSection>
            ))}
            {detail.relations.length > 0 ? (
              <InspectorSection
                label={i18nT("Relations · {value0}", {
                  value0: detail.relations.length,
                })}
              >
                <ul className="divide-y divide-border/60">
                  {detail.relations.map((relation) => (
                    <RelationRow
                      key={relation.key}
                      relation={relation}
                      included={!excluded.has(relation.key)}
                      cascaded={cascaded.has(relation.key)}
                      editable={pending}
                      onToggle={(value) => toggle(relation.key, value)}
                    />
                  ))}
                </ul>
              </InspectorSection>
            ) : null}
            {detail.unparsed_count > 0 ? (
              <p className="text-[11px] text-muted-foreground">
                {i18nT(
                  "Items not understood: {value0}. When accepted, they go to New kinds found in your files.",
                  { value0: detail.unparsed_count },
                )}
              </p>
            ) : null}
          </>
        ) : null}
      </Inspector>
      {pending ? (
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-t border-border px-4 py-2">
          <Input
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder={i18nT("Note (optional)")}
            aria-label={i18nT("Decision note")}
            maxLength={4000}
            className="h-7 min-w-40 flex-1 text-xs"
          />
          <Button
            variant="outline"
            size="sm"
            className="h-7 gap-1 px-2 text-xs"
            disabled={acting !== null}
            onClick={() => void decide("reject")}
          >
            {acting === "reject" ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconX className="h-3.5 w-3.5" />
            )}
            {i18nT("Reject")}
          </Button>
          <Button
            size="sm"
            className="h-7 gap-1 px-2 text-xs"
            disabled={acting !== null || includedItems <= 0}
            onClick={() => void decide("accept")}
          >
            {acting === "accept" ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconCheck className="h-3.5 w-3.5" />
            )}
            {excluded.size > 0 || cascaded.size > 0
              ? i18nT("Accept {value0} of {value1}", {
                  value0: includedItems,
                  value1: totalItems,
                })
              : i18nT("Accept")}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
