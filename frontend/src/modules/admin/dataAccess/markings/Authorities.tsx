import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { defineSourceText as i18nT } from "@/lib/i18n";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type Authority,
} from "../api";
import { IconPlus } from "@tabler/icons-react";
import { keyPath } from "./api";
import { PageControls } from "./PageControls";
import { PrincipalPicker, type PrincipalChoice } from "./PrincipalPicker";
import { ToggleChip } from "@/components/ui/chip";
import { dataTable } from "@/components/ui/data-list";
import { Pill } from "@/components/ui/pill";
import { RowRemoveAction } from "@/components/ui/row-actions";
import { ErrorNote, Section } from "@/components/ui/section";

export function MarkingAuthorities({
  context,
  keyId,
}: {
  context: AccessContext;
  keyId: string;
}) {
  const [items, setItems] = useState<Authority[]>([]);
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [person, setPerson] = useState<PrincipalChoice | null>(null);
  const [grant, setGrant] = useState(false);
  const [assign, setAssign] = useState(false);
  const [remove, setRemove] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const base = `${keyPath(keyId)}/authorities`;
  useEffect(() => {
    let live = true;
    void accessRequest<{ items: Authority[]; total: number }>(
      context,
      `${base}?limit=25&offset=${offset}`,
    )
      .then((page) => {
        if (live) {
          setItems(page.items);
          setTotal(page.total);
          setError("");
        }
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      });
    return () => {
      live = false;
    };
  }, [context, base, offset, refresh]);
  const save = async () => {
    if (!person) return;
    setBusy(true);
    setError("");
    try {
      await accessRequest(context, base, "PUT", {
        holder_kind: person.kind,
        holder_id: person.id,
        may_grant: grant,
        may_assign: assign,
        may_remove: remove,
      });
      setRefresh((v) => v + 1);
      setPerson(null);
      setGrant(false);
      setAssign(false);
      setRemove(false);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const withdraw = async (id: string) => {
    setBusy(true);
    setError("");
    try {
      await accessRequest(context, `${base}/${id}`, "DELETE");
      setRefresh((v) => v + 1);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const powers = [
    [i18nT("Grant clearance"), grant, setGrant],
    [i18nT("Apply marking"), assign, setAssign],
    [i18nT("Remove marking"), remove, setRemove],
  ] as const;
  return (
    <Section
      flush
      title={i18nT("Who can grant clearance")}
      description={i18nT(
        "Operators appointed to manage this marking. Each one can be limited to the powers below.",
      )}
      actions={total > 0 ? <Pill>{total}</Pill> : undefined}
    >
      {items.length === 0 ? (
        <p className="px-4 py-6 text-center text-xs text-muted-foreground">
          {i18nT("No operators have been appointed yet.")}
        </p>
      ) : (
        <div className="max-h-80 overflow-y-auto">
          <table className={dataTable.root}>
            <thead className={dataTable.head}>
              <tr>
                <th className={dataTable.th}>{i18nT("Name")}</th>
                <th className={dataTable.th}>{i18nT("Can")}</th>
                <th className={`${dataTable.th} w-24`}>
                  <span className="sr-only">{i18nT("Actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id} className={dataTable.row}>
                  <td className={dataTable.td}>
                    {item.holder_name || i18nT("Unavailable operator")}
                  </td>
                  <td className={dataTable.td}>
                    <span className="flex flex-wrap gap-1">
                      {[
                        item.may_grant && i18nT("Grant clearance"),
                        item.may_assign && i18nT("Apply marking"),
                        item.may_remove && i18nT("Remove marking"),
                      ]
                        .filter(Boolean)
                        .map((power) => (
                          <Pill key={String(power)}>{power}</Pill>
                        ))}
                      {item.key_id === null && (
                        <Pill tone="accent">
                          {i18nT("Inherited appointment")}
                        </Pill>
                      )}
                    </span>
                  </td>
                  <td className={`${dataTable.td} text-right`}>
                    {item.key_id !== null && (
                      <span className="inline-flex items-center gap-0.5">
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-6 px-2 text-xs"
                          disabled={busy}
                          onClick={() => {
                            setPerson({
                              id: item.holder_id,
                              kind: item.holder_kind as PrincipalChoice["kind"],
                              name: item.holder_name,
                            });
                            setGrant(item.may_grant);
                            setAssign(item.may_assign);
                            setRemove(item.may_remove);
                          }}
                        >
                          {i18nT("Edit")}
                        </Button>
                        <RowRemoveAction
                          label={i18nT("Remove {name}", {
                            name: item.holder_name || i18nT("operator"),
                          })}
                          disabled={busy}
                          onClick={() => void withdraw(item.id)}
                        />
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <PageControls offset={offset} total={total} onChange={setOffset} />
      <div className="flex flex-col gap-2.5 border-t bg-surface-sunken px-4 py-3">
        <PrincipalPicker
          context={context}
          keyId={keyId}
          value={person}
          onChange={setPerson}
        />
        <div className="flex flex-wrap items-center gap-1.5">
          {powers.map(([label, on, change]) => (
            <ToggleChip key={label} pressed={on} onToggle={() => change(!on)}>
              {label}
            </ToggleChip>
          ))}
          <Button
            size="sm"
            variant="outline"
            className="ml-auto"
            disabled={busy || !person || !(grant || assign || remove)}
            onClick={() => void save()}
          >
            <IconPlus size={13} />
            {i18nT("Save appointment")}
          </Button>
        </div>
        <ErrorNote>{error}</ErrorNote>
      </div>
    </Section>
  );
}
