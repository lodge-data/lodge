import { IconChevronRight, IconPencil } from "@tabler/icons-react";
import { type FormEvent, type MouseEvent, useEffect, useId, useState } from "react";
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
import { Input } from "@/components/ui/input";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { formatNumber } from "@/lib/format";
import { defineSourceText, getActiveLocale, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { showErrorToast, showSuccessToast } from "@/lib/toastBus";
import {
  ENTITY_RELATIONSHIP_PAGE_SIZE,
  entityRelationshipsPath,
} from "@/modules/network-analysis/entityDetailPaths";
import { relationshipStatusLabel, relationshipTypeLabel } from "@/modules/network-analysis/relationshipReadModel";
import { isManualLink } from "@/modules/asset-info/linkRecordModel";
import { groupRelationshipRows, mergeRelationshipRows } from "./entityRelationshipsListModel";
import { RelationshipRemoveButton } from "./RelationshipRemoveButton";
import type { EntityDetail } from "@/modules/network-analysis/types";

interface RelationshipPage {
  relationships: EntityDetail["relationships"];
  relationships_window?: { has_more?: boolean };
}

export function EntityRelationshipsList({
  projectId,
  entityId,
  currentEntityName,
  relationships,
  total,
  consumed,
  hasMore,
  onSaved,
}: {
  projectId: string | undefined;
  entityId: string;
  currentEntityName: string;
  /** The detail read's first page. */
  relationships: EntityDetail["relationships"];
  /** Every relationship this entity has, which is what the tab counts. */
  total: number;
  /** Rows the detail read asked for. The next page starts there, not at the
   *  number on screen: the server pages over canonical rows and returns fewer
   *  when one cannot be hydrated, so counting what was rendered would ask for
   *  positions already spent. */
  consumed: number;
  /** Whether the detail read said there were more. */
  hasMore: boolean;
  onSaved: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [rows, setRows] = useState(relationships);
  const [offset, setOffset] = useState(consumed);
  const [more, setMore] = useState(hasMore);
  const [loadingMore, setLoadingMore] = useState(false);
  // A save refetches the entity and hands back a first page; the rows loaded
  // since are no longer current, so the list starts from that page again.
  useEffect(() => {
    setRows(relationships);
    setOffset(consumed);
    setMore(hasMore);
  }, [consumed, hasMore, relationships]);

  async function loadMore() {
    setLoadingMore(true);
    try {
      const page = await apiFetch<RelationshipPage>(
        entityRelationshipsPath(entityId, projectId, {
          limit: ENTITY_RELATIONSHIP_PAGE_SIZE,
          offset,
        }),
      );
      setRows((current) => mergeRelationshipRows(current, page.relationships ?? []));
      setOffset((current) => current + ENTITY_RELATIONSHIP_PAGE_SIZE);
      setMore(page.relationships_window?.has_more ?? false);
    } catch (error) {
      showErrorToast(
        error instanceof Error
          ? error.message
          : "Could not load the rest of the relationships",
      );
    } finally {
      setLoadingMore(false);
    }
  }

  return (
    <div className="@container min-w-0">
      <div className="min-w-0 border-y border-border">
        {Array.from(groupRelationshipRows(rows, projectId), ([key, records]) => (
          <RelationshipRow
            key={key}
            records={records}
            projectId={projectId}
            currentEntityName={currentEntityName}
            onSaved={onSaved}
          />
        ))}
      </div>
      {more ? (
        <div className="flex items-center justify-between gap-2 pt-1">
          <span aria-live="polite" className="text-xs text-muted-foreground">
            {i18nT("{value0} of {value1} records", {
              value0: formatNumber(rows.length),
              value1: formatNumber(total),
            })}
          </span>
          <Button
            variant="ghost"
            size="xs"
            disabled={loadingMore}
            onClick={() => void loadMore()}
          >
            {loadingMore ? i18nT("Loading…") : i18nT("Load more")}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

function RelationshipRow({
  projectId,
  currentEntityName,
  records,
  onSaved,
}: {
  projectId: string | undefined;
  currentEntityName: string;
  records: EntityDetail["relationships"];
  onSaved: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const detailId = useId();
  const relationship = records[0];
  const outgoing = relationship.direction === "outgoing";
  const incoming = relationship.direction === "incoming";
  const relationshipLabel = relationshipTypeLabel(
    relationship.relationship_type,
  );
  const directionLabel = outgoing
    ? i18nT("Outgoing")
    : incoming
      ? i18nT("Incoming")
      : i18nT("Direction unavailable");
  const otherProjectId = relationship.entity_project_id ?? projectId;
  const href = otherProjectId
    ? `/projects/${otherProjectId}/entities/${relationship.entity_id}`
    : null;
  const linkedOtherEndpoint = href ? (
    <Link
      to={href}
      className="min-w-0 break-words rounded-sm text-sm leading-5 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      {relationship.entity_name}
    </Link>
  ) : (
    <span className="min-w-0 break-words text-sm leading-5">
      {relationship.entity_name}
    </span>
  );

  function actions(record: EntityDetail["relationships"][number]) {
    return projectId && record.id ? (
      <div className="flex h-5 items-center opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100">
        <RelationshipIntervalEditor
          projectId={projectId}
          relationshipId={record.id}
          relationship={record}
          onSaved={onSaved}
        />
        {isManualLink(record) ? (
          <RelationshipRemoveButton
            projectId={projectId}
            relationshipId={record.id}
            linkLabel={relationshipLabel}
            otherName={record.entity_name}
            onRemoved={onSaved}
          />
        ) : null}
      </div>
    ) : null;
  }

  function onRowClick(event: MouseEvent<HTMLDivElement>) {
    if ((event.target as HTMLElement).closest("button, a, [role='dialog']")) return;
    setExpanded((open) => !open);
  }

  return (
    <div className="min-w-0 border-b border-border/60 last:border-b-0">
      <div
        className={cn(
          "group grid min-h-8 cursor-pointer grid-cols-[minmax(6rem,30%)_minmax(0,1fr)] items-start gap-x-3 px-2 py-1.5 hover:bg-surface-hover @2xl:grid-cols-[minmax(8rem,14rem)_minmax(0,1fr)]",
          expanded && "bg-muted/30",
        )}
        onClick={onRowClick}
      >
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={expanded ? detailId : undefined}
          onClick={() => setExpanded((open) => !open)}
          className="flex min-w-0 items-start gap-1 rounded-sm text-left text-xs leading-5 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <IconChevronRight
            className={cn(
              "mt-1 size-3 shrink-0 opacity-50 transition-transform",
              expanded && "rotate-90",
            )}
            aria-hidden
          />
          <span className="min-w-0 break-words">{relationshipLabel}</span>
        </button>
        <div className="flex min-w-0 flex-wrap items-start gap-x-3 gap-y-1">
          <div className="min-w-0 flex-1 basis-40 break-words text-sm leading-5">
            {linkedOtherEndpoint}
          </div>
          <div className="ml-auto flex min-w-0 max-w-full flex-wrap items-center justify-end gap-x-2 gap-y-1 text-caption leading-5 text-muted-foreground">
            <span>{directionLabel}</span>
            {relationship.valid_from != null || relationship.valid_to != null ? (
              <span className="min-w-0 break-words">
                {relationshipIntervalLabel(relationship)}
              </span>
            ) : null}
            {records.length > 1
              ? i18nT("{count} records", { count: records.length })
              : actions(relationship)}

          </div>
        </div>
      </div>
      {expanded ? (
        <dl
          id={detailId}
          className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 border-t border-border/50 bg-muted/10 px-5 py-2 text-xs leading-5"
        >
          <dt className="text-muted-foreground">
            {outgoing || incoming ? i18nT("From") : i18nT("Current entity")}
          </dt>
          <dd className="min-w-0 break-words">
            {incoming ? relationship.entity_name : currentEntityName}
          </dd>
          <dt className="text-muted-foreground">
            {outgoing || incoming ? i18nT("To") : i18nT("Related entity")}
          </dt>
          <dd className="min-w-0 break-words">
            {incoming ? currentEntityName : relationship.entity_name}
          </dd>
          <dt className="text-muted-foreground">{i18nT("Validity")}</dt>
          <dd className="min-w-0 break-words">
            {relationshipIntervalLabel(relationship)}
          </dd>
          {records.map((record, index) => (
            <div key={record.id ?? index} className="contents">
              <dt className="text-muted-foreground">{i18nT("Record {number}", { number: index + 1 })}</dt>
              <dd className="group flex flex-wrap items-center gap-2 break-words">
                <div className="min-w-0">
                  {relationshipStatusLabel(record)}
                  {record.evidence?.map((item) => item.evidence_summary && (
                    <p key={item.id}>{item.evidence_summary}</p>
                  ))}
                  {record.id && <p className="text-muted-foreground">{record.id}</p>}
                </div>
                {records.length > 1 && actions(record)}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  );
}

function RelationshipIntervalEditor({
  projectId,
  relationshipId,
  relationship,
  onSaved,
}: {
  projectId: string;
  relationshipId: string;
  relationship: EntityDetail["relationships"][number];
  onSaved: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const [validFrom, setValidFrom] = useState(() =>
    localDateTime(relationship.valid_from),
  );
  const [validTo, setValidTo] = useState(() =>
    localDateTime(relationship.valid_to),
  );
  const [saving, setSaving] = useState(false);

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    try {
      await apiFetch(
        `/ontology/relationships/${relationshipId}/valid-interval`,
        {
          method: "PATCH",
          body: JSON.stringify({
            project_id: projectId,
            valid_from: validFrom ? new Date(validFrom).toISOString() : null,
            valid_to: validTo ? new Date(validTo).toISOString() : null,
          }),
        },
      );
      await onSaved();
      showSuccessToast("Relationship validity saved with provenance");
      setOpen(false);
    } catch (error) {
      showErrorToast(
        error instanceof Error
          ? error.message
          : "Could not save relationship validity",
      );
    } finally {
      setSaving(false);
    }
  }

  const trigger = (
    <Button
      type="button"
      variant="ghost"
      size="icon-sm"
      aria-label={i18nT("Edit relationship validity")}
      onClick={() => {
        setValidFrom(localDateTime(relationship.valid_from));
        setValidTo(localDateTime(relationship.valid_to));
        setOpen(true);
      }}
    >
      <IconPencil className="size-3.5" aria-hidden />
    </Button>
  );

  return (
    <>
      <LightweightTooltip
        label={defineSourceText("Edit relationship validity")}
      >
        {trigger}
      </LightweightTooltip>
      <Dialog open={open} onOpenChange={setOpen}>
        {open ? (
          <DialogContent className="sm:max-w-lg">
            <form onSubmit={save}>
              <DialogHeader>
                <DialogTitle>{i18nT("Edit relationship validity")}</DialogTitle>
                <DialogDescription>
                  {i18nT(
                    "The prior interval remains in the audit and provenance history. Leave both fields empty for an undated relationship.",
                  )}
                </DialogDescription>
              </DialogHeader>
              <div className="mt-4 grid gap-3 sm:grid-cols-2">
                <label className="grid gap-1 text-xs font-medium">
                  {i18nT("Valid from")}
                  <Input
                    type="datetime-local"
                    value={validFrom}
                    onChange={(event) => setValidFrom(event.target.value)}
                  />
                </label>
                <label className="grid gap-1 text-xs font-medium">
                  {i18nT("Valid to")}
                  <Input
                    type="datetime-local"
                    value={validTo}
                    onChange={(event) => setValidTo(event.target.value)}
                  />
                </label>
              </div>
              <DialogFooter className="mt-6">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={saving}
                  onClick={() => setOpen(false)}
                >
                  {i18nT("Cancel")}
                </Button>
                <Button type="submit" size="sm" disabled={saving}>
                  {saving ? i18nT("Saving...") : i18nT("Save")}
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        ) : null}
      </Dialog>
    </>
  );
}

function relationshipIntervalLabel(
  relationship: EntityDetail["relationships"][number],
): string {
  const from = displayDate(relationship.valid_from);
  const to = displayDate(relationship.valid_to);
  if (!from && !to) return defineSourceText("No validity dates");
  if (from && to) {
    return defineSourceText("Valid {value0} – {value1}", {
      value0: from,
      value1: to,
    });
  }
  if (from) return defineSourceText("Valid from {value0}", { value0: from });
  return defineSourceText("Valid until {value0}", { value0: to ?? "" });
}

function displayDate(value: string | number | null | undefined): string | null {
  if (value == null) return null;
  const date =
    typeof value === "number" ? new Date(value * 1000) : new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString(getActiveLocale());
}

function localDateTime(value: string | number | null | undefined): string {
  if (value == null) return "";
  const date =
    typeof value === "number" ? new Date(value * 1000) : new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
    .toISOString()
    .slice(0, 16);
}
