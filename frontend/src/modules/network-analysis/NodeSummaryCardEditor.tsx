/**
 * Edit-in-place body for the node summary card.
 *
 * There is deliberately no form for this anywhere else in the product: the
 * card is configured BY editing the card. Entering edit mode seeds the draft
 * from whatever the card currently shows, each row grows a remove/reorder
 * control, and the property picker offers what the entity actually carries.
 * Saving writes the entity TYPE's template, so every node of the type gets
 * the same card everywhere (workspaces and app embeds alike).
 */

import { useMemo, useState } from "react";
import {
  IconChevronUp,
  IconEye,
  IconEyeOff,
  IconPlus,
  IconX,
} from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { humanize } from "./entityDetailFacts";
import type { NodeSummaryCardLink } from "./nodeSummaryCard";

export interface NodeSummaryCardDraft {
  title_property: string | null;
  fields: string[];
  image: boolean;
  stats: boolean;
  /** Full link entries so an app's config-authored ``action`` links survive
   *  an in-place edit untouched; the editor only creates ``href`` links. */
  links: NodeSummaryCardLink[];
}

interface NodeSummaryCardEditorProps {
  draft: NodeSummaryCardDraft;
  onChange: (draft: NodeSummaryCardDraft) => void;
  /** Every property key the entity carries, for the add-picker. */
  availableProperties: readonly string[];
  /** Formatted value preview for a property row, so edit mode still reads
   *  like the card it is configuring. */
  valueFor: (key: string) => string;
  /** True when the picture is turned on but THIS entity has none (its
   *  avatar request failed). The toggle configures the whole type either
   *  way; this only explains why nothing shows on the entity being edited. */
  imageUnavailable: boolean;
}

function RowButton({
  label,
  onClick,
  children,
}: {
  label: string;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon-xs"
      onClick={onClick}
      aria-label={label}
      title={label}
      className="size-5 shrink-0 text-muted-foreground hover:text-foreground"
    >
      {children}
    </Button>
  );
}

export function NodeSummaryCardEditor({
  draft,
  onChange,
  availableProperties,
  valueFor,
  imageUnavailable,
}: NodeSummaryCardEditorProps) {
  const { t: i18nT } = useI18n();
  const [adding, setAdding] = useState(false);
  const [linkLabel, setLinkLabel] = useState("");
  const [linkHref, setLinkHref] = useState("");

  const remaining = useMemo(
    () =>
      availableProperties.filter(
        (key) => !draft.fields.includes(key) && key !== draft.title_property,
      ),
    [availableProperties, draft.fields, draft.title_property],
  );

  const moveUp = (index: number) => {
    if (index === 0) return;
    const fields = [...draft.fields];
    [fields[index - 1], fields[index]] = [fields[index], fields[index - 1]];
    onChange({ ...draft, fields });
  };

  return (
    <div className="px-3 py-2">
      {/* Stats row keeps its place but gains an on/off eye. */}
      <div className="flex items-center justify-between gap-2 text-caption">
        <span
          className={
            draft.stats ? "text-muted-foreground" : "text-muted-foreground/50 line-through"
          }
        >
          {i18nT("Connections, mentions, sources")}
        </span>
        <RowButton
          label={draft.stats ? i18nT("Hide counts row") : i18nT("Show counts row")}
          onClick={() => onChange({ ...draft, stats: !draft.stats })}
        >
          {draft.stats ? (
            <IconEye className="size-3.5" />
          ) : (
            <IconEyeOff className="size-3.5" />
          )}
        </RowButton>
      </div>

      <div className="mt-2 space-y-1">
        {draft.fields.map((key, index) => (
          <div
            key={key}
            className="group flex items-baseline justify-between gap-2 text-caption"
          >
            <span className="shrink-0 capitalize text-muted-foreground">
              {humanize(key)}
            </span>
            <span className="min-w-0 flex-1 truncate text-right text-foreground">
              {valueFor(key)}
            </span>
            <span className="flex shrink-0 items-center">
              {index > 0 ? (
                <RowButton
                  label={i18nT("Move {value0} up", { value0: humanize(key) })}
                  onClick={() => moveUp(index)}
                >
                  <IconChevronUp className="size-3.5" />
                </RowButton>
              ) : null}
              <RowButton
                label={i18nT("Remove {value0}", { value0: humanize(key) })}
                onClick={() =>
                  onChange({
                    ...draft,
                    fields: draft.fields.filter((field) => field !== key),
                  })
                }
              >
                <IconX className="size-3.5" />
              </RowButton>
            </span>
          </div>
        ))}
      </div>

      {adding && remaining.length > 0 ? (
        <div
          className="mt-1 max-h-40 overflow-y-auto overscroll-contain rounded border border-border"
          data-testid="node-summary-card-add-list"
        >
          {remaining.map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => {
                onChange({ ...draft, fields: [...draft.fields, key] });
                setAdding(false);
              }}
              className="flex w-full items-baseline justify-between gap-2 px-2 py-1 text-left text-caption hover:bg-surface-hover"
            >
              <span className="capitalize text-foreground">{humanize(key)}</span>
              <span className="min-w-0 truncate text-right text-muted-foreground">
                {valueFor(key)}
              </span>
            </button>
          ))}
        </div>
      ) : null}
      {remaining.length > 0 ? (
        <button
          type="button"
          onClick={() => setAdding((value) => !value)}
          className="mt-1 flex items-center gap-1 text-caption text-muted-foreground hover:text-foreground"
        >
          <IconPlus className="size-3" />
          {i18nT("Add property")}
        </button>
      ) : null}

      <div className="mt-2 flex items-center justify-between gap-2 text-caption">
        <span
          className={
            draft.image ? "text-muted-foreground" : "text-muted-foreground/50"
          }
        >
          {i18nT("Show entity picture")}
          {imageUnavailable ? (
            <span className="text-muted-foreground/50">
              {" "}
              · {i18nT("none on this one")}
            </span>
          ) : null}
        </span>
        <RowButton
          label={draft.image ? i18nT("Hide image") : i18nT("Show image")}
          onClick={() => onChange({ ...draft, image: !draft.image })}
        >
          {draft.image ? (
            <IconEye className="size-3.5" />
          ) : (
            <IconEyeOff className="size-3.5" />
          )}
        </RowButton>
      </div>

      <div className="mt-2 space-y-1">
        {draft.links.map((link) => (
          <div
            key={`${link.label}|${link.href ?? link.action}`}
            className="flex items-center justify-between gap-2 text-caption"
          >
            <span className="min-w-0 truncate text-foreground">{link.label}</span>
            <span className="min-w-0 flex-1 truncate text-right text-muted-foreground">
              {link.href ?? link.action}
            </span>
            <RowButton
              label={i18nT("Remove link {value0}", { value0: link.label })}
              onClick={() =>
                onChange({
                  ...draft,
                  links: draft.links.filter((item) => item !== link),
                })
              }
            >
              <IconX className="size-3.5" />
            </RowButton>
          </div>
        ))}
        <div className="flex items-center gap-1">
          <Input
            value={linkLabel}
            onChange={(event) => setLinkLabel(event.target.value)}
            placeholder={i18nT("Label")}
            aria-label={i18nT("Link label")}
            className="h-6 min-w-0 flex-1 px-1.5 text-caption"
          />
          <Input
            value={linkHref}
            onChange={(event) => setLinkHref(event.target.value)}
            placeholder={i18nT("URL")}
            aria-label={i18nT("Link URL template")}
            className="h-6 min-w-0 flex-1 px-1.5 text-caption"
          />
          <RowButton
            label={i18nT("Add link")}
            onClick={() => {
              const label = linkLabel.trim();
              const href = linkHref.trim();
              if (!label || !href) return;
              onChange({ ...draft, links: [...draft.links, { label, href }] });
              setLinkLabel("");
              setLinkHref("");
            }}
          >
            <IconPlus className="size-3.5" />
          </RowButton>
        </div>
      </div>
    </div>
  );
}
