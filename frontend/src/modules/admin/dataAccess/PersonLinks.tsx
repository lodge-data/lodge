import { defineSourceText as i18nT } from "@/lib/i18n";
import { Button } from "@/components/ui/button";
import { AccessCheck } from "./Check";
import type { AccessContext, Options } from "./api";
import { dataTable } from "@/components/ui/data-list";
import { Pill } from "@/components/ui/pill";
import { RowRemoveAction } from "@/components/ui/row-actions";
import { Section } from "@/components/ui/section";

interface LinkedRecord {
  entity_id: string;
  name: string | null;
  type: string | null;
}

export interface PersonLink extends LinkedRecord {
  /** Absent on a record picked in this session, which is always live. */
  state?: "live" | "merged" | "archived" | "branch";
  /** The live record to link instead of a stale one, when there is one. */
  replacement?: LinkedRecord | null;
}

function staleLabel(state: PersonLink["state"]) {
  if (state === "merged") return i18nT("Merged");
  if (state === "archived") return i18nT("Archived");
  if (state === "branch") return i18nT("Branch only");
  return null;
}

function recordName(record: LinkedRecord) {
  return record.name || i18nT("Restricted record");
}

/** Swap a stale link for its replacement, keeping one row per record. */
function repointLink(
  links: PersonLink[],
  stale: PersonLink,
  replacement: LinkedRecord,
): PersonLink[] {
  const kept = links.filter(
    (item) =>
      item.entity_id !== stale.entity_id &&
      item.entity_id !== replacement.entity_id,
  );
  return [...kept, replacement];
}

/** Records linked to this person, with the record picker as a bottom strip. */
export function PersonLinks({
  context,
  options,
  principalId,
  principalKind,
  links,
  editable,
  check,
  busy,
  linking,
  onToggleLinking,
  onLinks,
  onSave,
}: {
  context: AccessContext;
  options: Options;
  principalId: string;
  principalKind: string;
  links: PersonLink[];
  editable: boolean;
  check: boolean;
  busy: boolean;
  linking: boolean;
  onToggleLinking: () => void;
  onLinks: (next: (current: PersonLink[]) => PersonLink[]) => void;
  onSave: () => void;
}) {
  return (
    <Section
      flush
      title={i18nT("Linked records")}
      description={i18nT(
        "Records that represent this person. Rules can give access through them.",
      )}
      actions={
        <>
          <Pill>{links.length}</Pill>
          {editable && check && (
            <Button size="sm" variant="outline" onClick={onToggleLinking}>
              {i18nT("Link record")}
            </Button>
          )}
          {editable && (
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={onSave}
            >
              {i18nT("Save links")}
            </Button>
          )}
        </>
      }
    >
      {links.length === 0 ? (
        <p className="px-4 py-6 text-center text-xs text-muted-foreground">
          {i18nT("No linked records.")}
        </p>
      ) : (
        <div className="max-h-64 overflow-y-auto">
          <table className={dataTable.root}>
            <thead className={dataTable.head}>
              <tr>
                <th className={dataTable.th}>{i18nT("Record")}</th>
                <th className={dataTable.th}>{i18nT("Type")}</th>
                <th className={`${dataTable.th} w-10`}>
                  <span className="sr-only">{i18nT("Actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {links.map((link) => {
                const stale = staleLabel(link.state);
                const name = recordName(link);
                const replacement = link.replacement;
                return (
                  <tr key={link.entity_id} className={dataTable.row}>
                    <td className={dataTable.td}>
                      <div className="flex min-w-0 flex-wrap items-center gap-2">
                        <span className="min-w-0 break-words">{name}</span>
                        {stale && <Pill tone="warn">{stale}</Pill>}
                        {stale &&
                          replacement &&
                          (editable ? (
                            <Button
                              size="xs"
                              variant="ghost"
                              onClick={() =>
                                onLinks((current) =>
                                  repointLink(current, link, replacement),
                                )
                              }
                            >
                              {i18nT("Use {name}", {
                                name: recordName(replacement),
                              })}
                            </Button>
                          ) : (
                            <span className="text-xs text-muted-foreground">
                              {i18nT("Now {name}", {
                                name: recordName(replacement),
                              })}
                            </span>
                          ))}
                      </div>
                    </td>
                    <td className={`${dataTable.td} text-muted-foreground`}>
                      {link.type}
                    </td>
                    <td className={`${dataTable.td} text-right`}>
                      {editable && (
                        <RowRemoveAction
                          label={i18nT("Remove {name}", { name })}
                          onClick={() =>
                            onLinks((current) =>
                              current.filter(
                                (item) => item.entity_id !== link.entity_id,
                              ),
                            )
                          }
                        />
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {linking && (
        <div className="border-t bg-surface-sunken px-4 py-3">
          <AccessCheck
            context={context}
            options={options}
            principalId={principalId}
            principalKind={principalKind}
            linkTarget
            onPick={(record) => {
              onLinks((current) =>
                current.some((item) => item.entity_id === record.id)
                  ? current
                  : [
                      ...current,
                      {
                        entity_id: record.id,
                        name: record.name,
                        type: record.type ?? null,
                      },
                    ],
              );
              onToggleLinking();
            }}
          />
        </div>
      )}
    </Section>
  );
}
