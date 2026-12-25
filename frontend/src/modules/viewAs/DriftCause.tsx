import { useState, type ComponentType, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  IconArchive,
  IconBan,
  IconCircleCheck,
  IconCircleX,
  IconCopy,
  IconExternalLink,
  IconFilter,
  IconFilePlus,
  IconForms,
  IconHistory,
  IconKey,
  IconKeyOff,
  IconLink,
  IconLinkOff,
  IconLock,
  IconLockCog,
  IconLockOpen,
  IconPencil,
  IconPoint,
  IconSearch,
  IconShieldLock,
  IconUser,
  IconUserShield,
  IconUsersGroup,
  IconWorld,
} from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { ListPaneItem } from "@/components/ui/list-pane";
import { Pill } from "@/components/ui/pill";
import { formatDateTime } from "@/lib/format";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { reasonSentence } from "@/modules/admin/dataAccess/changeSets/sentences";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { assetOpenPath } from "@/modules/workspace/useOpenAsset";
import type {
  CauseKind,
  CheckResult,
  DriftCause,
  HeldRecords,
  HoldLine,
  OpenOption,
  PersonaHolds,
} from "./checksApi";
import {
  changeCount,
  driftTone,
  sharedCause,
  type CauseBlock,
  type CauseLine,
} from "./driftCauses";
import type { Listed } from "./driftGroups";
import { CheckRecordName } from "./CheckRecordName";
import { useCheckIdentity, useCheckRecords } from "./checkRecord";
import { PersonaChip, ToneDisc } from "./personaCheckParts";
import { splitPersona } from "./personaCheckText";
import { rulesPath } from "./unapprovedChanges";

type Icon = ComponentType<{
  size?: number;
  className?: string;
  "aria-hidden"?: boolean;
}>;

const KIND_ICON: Record<CauseKind, Icon> = {
  link_removed: IconLinkOff,
  link_added: IconLink,
  record_removed: IconArchive,
  record_added: IconFilePlus,
  requirement_changed: IconLockCog,
  grant_removed: IconKeyOff,
  grant_added: IconKey,
  value_changed: IconForms,
  rule_edited: IconPencil,
  input_confirmed: IconCircleCheck,
  persona_edited: IconUser,
};

/**
 * The icon for ``kind``. A tab left open across a release can receive a kind
 * added after it loaded, which must read plainly rather than crash the page.
 */
function kindIcon(kind: CauseKind): Icon {
  return KIND_ICON[kind] ?? IconPoint;
}

/** Where the change came from: the synced table at its row, or the access rule. */
function SourceLink({ cause }: { cause: DriftCause }) {
  const { projectId } = useCheckRecords();
  if (!projectId) return null;
  const linkClass =
    "inline-flex items-center gap-1 font-medium text-blue-700 hover:underline dark:text-blue-300";
  if (cause.source) {
    const { table_id, table_name, row_key } = cause.source;
    const to = getAssetKindMeta("datatable").detailPath(
      projectId,
      table_id,
      row_key ? { row_key } : undefined,
    );
    return (
      <Link to={to} className={linkClass}>
        {row_key
          ? i18nT("Open {table}, row {row}", {
              table: table_name,
              row: row_key,
            })
          : i18nT("Open {table}", { table: table_name })}
        <IconExternalLink size={13} aria-hidden />
      </Link>
    );
  }
  if (cause.rule) {
    const to = rulesPath(projectId);
    return (
      <Link to={to} className={linkClass}>
        {cause.rule.name
          ? i18nT("Open the rule {rule}", { rule: cause.rule.name })
          : i18nT("Open access rules")}
        <IconExternalLink size={13} aria-hidden />
      </Link>
    );
  }
  return null;
}

/** What one cause did to several records, each in its own way: "Removed 2 links". */
function summary(kind: CauseKind, count: number): string {
  switch (kind) {
    case "link_removed":
      return i18nT("Removed {count} links", { count });
    case "link_added":
      return i18nT("Added {count} links", { count });
    case "record_removed":
      return i18nT("Removed {count} records", { count });
    case "record_added":
      return i18nT("Added {count} records", { count });
    case "grant_removed":
      return i18nT("Removed {count} grants", { count });
    case "grant_added":
      return i18nT("Gave {count} grants", { count });
    case "requirement_changed":
      return i18nT("Changed what opens {count} records", { count });
    case "value_changed":
      return i18nT("Updated {count} values", { count });
    case "input_confirmed":
      return i18nT("Confirmed a sheet, which released {count} records", {
        count,
      });
    case "persona_edited":
      return i18nT("Edited this persona");
    case "rule_edited":
      return i18nT("Edited access rules");
    default:
      return i18nT("Made {count} changes", { count });
  }
}

/** The cause without its row, for a line that stands for several rows. */
function withoutRow(cause: DriftCause): DriftCause {
  return cause.source
    ? { ...cause, source: { ...cause.source, row_key: null } }
    : cause;
}

function Personas({ names }: { names: string[] }) {
  return (
    <span className="inline-flex flex-wrap gap-1">
      {names.map((name) => (
        <PersonaChip key={name} label={name} />
      ))}
    </span>
  );
}

/** One cause, as an icon, the change in one line, and when, by what, and where. */
function CauseLineView({
  line,
  block,
  named,
}: {
  line: CauseLine;
  block: CauseBlock;
  /** Name the personas: the block's personas differ in cause. */
  named: boolean;
}) {
  const { cause } = line;
  const shared = cause ? sharedCause(line) : null;
  const shell = (Icon: Icon, title: string, detail: ReactNode) => (
    <div className="flex items-start gap-3">
      <ToneDisc tone={driftTone(block.opens)}>
        <Icon size={18} aria-hidden />
      </ToneDisc>
      <div className="flex min-w-0 flex-col gap-1 text-sm [overflow-wrap:anywhere]">
        {named ? <Personas names={line.personas} /> : null}
        <p className="font-medium">{title}</p>
        <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-label text-muted-foreground">
          {detail}
        </p>
      </div>
    </div>
  );
  if (cause === undefined)
    return shell(
      IconHistory,
      i18nT("This check ran before Lodge recorded causes."),
      i18nT("Run the checks again to see what moved each record."),
    );
  if (cause === null)
    return shell(
      IconSearch,
      block.recordedFrom
        ? i18nT(
            "Lodge could not find what caused this. It began keeping these changes on {when}, and this most likely moved before then.",
            { when: formatDateTime(block.recordedFrom) },
          )
        : i18nT("Lodge could not find what caused this."),
      i18nT(
        "Something did change. Lodge looked at rule and persona edits, grants, confirmed sheets, new and removed records, and the links and values the rules read. Check that the access is right before you accept it.",
      ),
    );
  return shell(
    kindIcon(cause.kind),
    shared ? shared.text : summary(cause.kind, changeCount(line)),
    <>
      <span>
        {[formatDateTime(cause.at), cause.by].filter(Boolean).join(" · ")}
      </span>
      <SourceLink cause={shared ?? withoutRow(cause)} />
    </>,
  );
}

function Column({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <h4 className="text-label font-medium uppercase tracking-wide text-muted-foreground">
        {title}
      </h4>
      {children}
    </div>
  );
}

/** "Tamsin Marsh, Bastian Crewe, +2 more", or "nothing". */
function heldNames({ names, more }: HeldRecords): string {
  if (names.length === 0) return i18nT("nothing");
  const listed = names.join(", ");
  return more > 0
    ? i18nT("{names}, +{count} more", { names: listed, count: more })
    : listed;
}

/** A way to open the record; a check stored before options had kinds has only text. */
function openOption(raw: OpenOption | string): {
  kind: OpenOption["kind"] | null;
  text: string;
} {
  return typeof raw === "string" ? { kind: null, text: raw } : raw;
}

/** The items without those that would read the same as an earlier one. */
function distinct<T>(items: T[], reads: (item: T) => unknown): T[] {
  return [
    ...new Map(
      items.map((item) => [JSON.stringify(reads(item)), item] as const),
    ).values(),
  ];
}

/** Each kind of way to open a record, at a glance. */
const OPTION_ICON: Record<OpenOption["kind"], Icon> = {
  relation: IconLink,
  role: IconUserShield,
  group: IconUsersGroup,
  person: IconUser,
  match: IconFilter,
  all: IconWorld,
  none: IconBan,
  open: IconLockOpen,
  clearance: IconShieldLock,
};

const LINE_ICON: Record<HoldLine["kind"], Icon> = {
  opens: IconCircleCheck,
  miss: IconCircleX,
  duplicate: IconCopy,
};

const LINE_TONE: Record<HoldLine["kind"], string> = {
  opens: "text-emerald-600 dark:text-emerald-400",
  miss: "text-muted-foreground",
  duplicate: "text-amber-600 dark:text-amber-400",
};

/** What one persona has toward the record: what they hold, then how it falls short. */
function PersonaHoldsView({
  persona,
  holds,
}: {
  persona: string;
  holds: PersonaHolds;
}) {
  const { projectId } = useCheckRecords();
  // A record can ask for several things in one dimension, each answered alike.
  const held = distinct(holds.held, (group) => [
    group.verb,
    group.names,
    group.more,
  ]);
  const lines = distinct(holds.lines, (line) => [
    line.kind,
    line.text,
    line.record_id,
  ]);
  return (
    <Column title={persona}>
      {held.map((group, index) => (
        <p key={index} className="text-sm">
          <span className="font-medium">
            {i18nT("{verb}:", {
              verb:
                group.verb.charAt(0).toLocaleUpperCase() + group.verb.slice(1),
            })}
          </span>{" "}
          {heldNames(group)}
        </p>
      ))}
      {lines.length > 0 ? (
        <ul className="flex flex-col gap-1 text-sm">
          {lines.map((line, index) => {
            const LineIcon = LINE_ICON[line.kind] ?? IconPoint;
            return (
              <li key={index} className="flex items-start gap-1.5">
                <LineIcon
                  size={16}
                  aria-hidden
                  className={cn("mt-0.5 shrink-0", LINE_TONE[line.kind])}
                />
                <span>
                  {line.text}
                  {line.record_id && projectId ? (
                    <>
                      {" "}
                      <Link
                        to={assetOpenPath("entity", projectId, line.record_id)}
                        className="inline-flex items-center gap-1 font-medium text-blue-700 hover:underline dark:text-blue-300"
                      >
                        {i18nT("Open that record")}
                        <IconExternalLink size={13} aria-hidden />
                      </Link>
                    </>
                  ) : null}
                </span>
              </li>
            );
          })}
        </ul>
      ) : null}
    </Column>
  );
}

/** One record: what opens it, what each persona holds, and a way to open it. */
function RecordPanel({
  id,
  opens,
  items,
  result,
  singular,
  lines,
}: {
  id: string;
  opens: boolean;
  items: Listed[];
  result: CheckResult;
  singular: string;
  /** The block's cause lines, to say this record's own change where they differ per record. */
  lines: CauseLine[];
}) {
  const own = lines.flatMap((line) => {
    const cause = line.byRecord[id];
    return cause && !sharedCause(line) ? [cause] : [];
  });
  const identity = useCheckIdentity(id, result, singular);
  const explained = items.find((item) => item.explanations?.[id]);
  const requires = distinct(
    explained?.explanations?.[id].requires ?? [],
    (group) => group.any_of.map((raw) => openOption(raw).text),
  );
  return (
    <div className="flex min-w-0 flex-col gap-3 p-3">
      {/* The name keeps a readable width; the button wraps under it when narrow. */}
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-36 flex-1">
          <CheckRecordName id={id} result={result} singular={singular} />
        </div>
        {identity?.href ? (
          <Button size="xs" variant="outline" className="shrink-0" asChild>
            <Link to={identity.href}>
              <IconExternalLink size={14} aria-hidden />
              {i18nT("Open record")}
            </Link>
          </Button>
        ) : null}
      </div>
      {own.map((cause) => {
        const Kind = kindIcon(cause.kind);
        return (
          <p
            key={cause.group}
            className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-sm"
          >
            <Kind size={16} aria-hidden className="text-muted-foreground" />
            <span className="font-medium">{cause.text}</span>
            <SourceLink cause={cause} />
          </p>
        );
      })}
      {explained ? (
        <div className="grid gap-4 @md:grid-cols-2">
          <Column title={i18nT("To open it")}>
            <ul className="flex flex-col gap-1 text-sm">
              {requires.flatMap((group, index) =>
                group.any_of.map((raw) => {
                  const option = openOption(raw);
                  const OptionIcon =
                    (option.kind && OPTION_ICON[option.kind]) || IconPoint;
                  return (
                    <li
                      key={`${index}:${option.text}`}
                      title={group.dimension ?? undefined}
                      className="flex items-start gap-1.5"
                    >
                      <OptionIcon
                        size={16}
                        aria-hidden
                        className="mt-0.5 shrink-0 text-muted-foreground"
                      />
                      <span>{option.text}</span>
                    </li>
                  );
                }),
              )}
            </ul>
          </Column>
          <div className="flex min-w-0 flex-col gap-3">
            {items.map((item) => {
              const holds = item.explanations?.[id]?.holds;
              return holds ? (
                <PersonaHoldsView
                  key={item.persona_id}
                  persona={splitPersona(item.persona).name}
                  holds={holds}
                />
              ) : null;
            })}
          </div>
        </div>
      ) : (
        <ul className="flex flex-col gap-1 text-sm">
          {items.flatMap((item) => {
            const reason = item.reasons?.[id];
            return reason
              ? [
                  <li key={item.persona_id}>
                    {i18nT("{persona}: {reason}", {
                      persona: splitPersona(item.persona).name,
                      reason: reasonSentence(opens, reason),
                    })}
                  </li>,
                ]
              : [];
          })}
        </ul>
      )}
    </div>
  );
}

/** How a record reads where the admin picks it, without naming what they cannot open. */
function choiceTitle(identity: ReturnType<typeof useCheckIdentity>): string {
  if (!identity) return i18nT("A record you cannot see");
  if (identity.readable === false) return i18nT("A record you cannot open");
  return identity.title;
}

function RecordOption({
  id,
  result,
  singular,
  selected,
  onSelect,
}: {
  id: string;
  result: CheckResult;
  singular: string;
  selected: boolean;
  onSelect: () => void;
}) {
  const identity = useCheckIdentity(id, result, singular);
  return (
    <li>
      <ListPaneItem
        selected={selected}
        onSelect={onSelect}
        title={choiceTitle(identity)}
      />
    </li>
  );
}

/** One record in the narrow layout's record picker. */
function RecordChoice({
  id,
  result,
  singular,
}: {
  id: string;
  result: CheckResult;
  singular: string;
}) {
  const identity = useCheckIdentity(id, result, singular);
  return <option value={id}>{choiceTitle(identity)}</option>;
}

/**
 * Records of one change moved by the same cause: the cause line, then the
 * records beside the selected one's "To open it" and "<Persona> has". The
 * panel keeps one height whichever record is selected, so nothing jumps, and
 * scrolls when many personas moved, so one change never fills the page.
 */
export function CauseBlockView({
  block,
  items,
  result,
  singular,
  plural,
  counted,
}: {
  block: CauseBlock;
  items: Listed[];
  result: CheckResult;
  singular: string;
  plural: string;
  /** Show how many records this cause moved: the change has more than one cause. */
  counted: boolean;
}) {
  const [selected, setSelected] = useState(block.records[0]);
  const current = block.records.includes(selected)
    ? selected
    : block.records[0];
  const Direction = block.opens ? IconLockOpen : IconLock;
  const count = block.records.length;
  const kind = count === 1 ? singular : plural;
  const panel = (
    <RecordPanel
      id={current}
      opens={block.opens}
      items={items}
      result={result}
      singular={singular}
      lines={block.lines}
    />
  );
  return (
    <section className="@container flex flex-col gap-3 rounded-lg border bg-surface-sunken p-3">
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-3">
          {block.lines.map((line) => (
            <CauseLineView
              key={line.key}
              line={line}
              block={block}
              named={block.lines.length > 1}
            />
          ))}
        </div>
        {counted ? (
          <Pill tone={driftTone(block.opens)} className="gap-1">
            <Direction size={14} aria-hidden />
            {block.opens
              ? i18nT("{count} {kind} gained", { count, kind })
              : i18nT("{count} {kind} lost", { count, kind })}
          </Pill>
        ) : null}
      </div>
      {count === 1 ? (
        <div className="max-h-[22rem] overflow-y-auto rounded-md border bg-background @min-[40rem]:max-h-64">
          {panel}
        </div>
      ) : (
        <div className="flex h-[22rem] flex-col overflow-hidden rounded-md border bg-background @min-[40rem]:grid @min-[40rem]:h-64 @min-[40rem]:grid-cols-[15rem_minmax(0,1fr)]">
          {/* Narrow: pick the record above its detail; wide: a list beside it. */}
          <label className="shrink-0 border-b p-2 @min-[40rem]:hidden">
            <span className="sr-only">{i18nT("Record")}</span>
            <select
              value={current}
              onChange={(event) => setSelected(event.target.value)}
              className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
            >
              {block.records.map((id) => (
                <RecordChoice
                  key={id}
                  id={id}
                  result={result}
                  singular={singular}
                />
              ))}
            </select>
          </label>
          <ul
            aria-label={i18nT("Records")}
            className="hidden flex-col gap-0.5 overflow-y-auto border-r p-1.5 @min-[40rem]:flex"
          >
            {block.records.map((id) => (
              <RecordOption
                key={id}
                id={id}
                result={result}
                singular={singular}
                selected={id === current}
                onSelect={() => setSelected(id)}
              />
            ))}
          </ul>
          <div className="min-h-0 flex-1 overflow-y-auto">{panel}</div>
        </div>
      )}
    </section>
  );
}
