import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { IconPlus } from "@tabler/icons-react";
import { accessRequest, messageOf, type AccessContext } from "../api";
import { keyPath, type HolderKind, type Marking } from "./api";
import { MarkingJobProgress } from "./JobProgress";
import { PageControls } from "./PageControls";
import { PrincipalPicker, type PrincipalChoice } from "./PrincipalPicker";
import { dataTable } from "@/components/ui/data-list";
import { fieldClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { ErrorNote, Section } from "@/components/ui/section";

interface Clearance {
  id: string;
  name: string;
  holder_name: string | null;
  holder_kind: HolderKind | null;
  holder_id: string | null;
  enabled: boolean;
  managed: boolean;
  version: number;
  applied_version: number;
}
export function MarkingClearances({
  context,
  marking,
}: {
  context: AccessContext;
  marking: Marking;
}) {
  const [items, setItems] = useState<Clearance[]>([]);
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [person, setPerson] = useState<PrincipalChoice | null>(null);
  const [reason, setReason] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [job, setJob] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const base = `${keyPath(marking.id)}/clearances`;
  const finished = useCallback(() => setRefresh((value) => value + 1), []);
  useEffect(() => {
    let live = true;
    void accessRequest<{ items: Clearance[]; total: number }>(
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
  const change = async (holder: PrincipalChoice, enabled: boolean) => {
    setBusy(true);
    setError("");
    try {
      const result = await accessRequest<{ work_id?: string }>(
        context,
        base,
        "PUT",
        {
          holder_kind: holder.kind,
          holder_id: holder.id,
          enabled,
          justification: reason || null,
        },
      );
      setJob(result.work_id ?? null);
      setRefresh((v) => v + 1);
      setReason("");
      setPerson(null);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Section
      flush
      title={i18nT("Cleared people")}
      description={i18nT(
        "People, groups and roles who can see records carrying this marking.",
      )}
      actions={total > 0 ? <Pill>{total}</Pill> : undefined}
    >
      {items.length === 0 ? (
        <p className="px-4 py-6 text-center text-xs text-muted-foreground">
          {i18nT("No one has been cleared yet.")}
        </p>
      ) : (
        <div className="max-h-80 overflow-y-auto">
          <table className={dataTable.root}>
            <thead className={dataTable.head}>
              <tr>
                <th className={dataTable.th}>{i18nT("Name")}</th>
                <th className={dataTable.th}>{i18nT("Status")}</th>
                <th className={`${dataTable.th} w-24`}>
                  <span className="sr-only">{i18nT("Actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id} className={dataTable.row}>
                  <td className={`${dataTable.td} min-w-0 truncate`}>
                    {item.holder_name || item.name}
                  </td>
                  <td className={dataTable.td}>
                    <span className="flex flex-wrap gap-1">
                      {item.enabled ? (
                        item.applied_version === item.version ? (
                          <Pill tone="good">{i18nT("Applied")}</Pill>
                        ) : (
                          <Pill tone="warn">
                            {i18nT("Pending application")}
                          </Pill>
                        )
                      ) : (
                        <Pill>{i18nT("Revoked")}</Pill>
                      )}
                      {!item.managed && (
                        <Pill tone="accent">{i18nT("Managed by a rule")}</Pill>
                      )}
                    </span>
                  </td>
                  <td className={`${dataTable.td} text-right`}>
                    {item.managed &&
                      item.enabled &&
                      item.holder_id &&
                      item.holder_kind && (
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-6 px-2 text-xs text-muted-foreground hover:text-destructive"
                          disabled={busy}
                          onClick={() =>
                            void change(
                              {
                                id: item.holder_id!,
                                kind: item.holder_kind!,
                                name: item.holder_name || item.name,
                              },
                              false,
                            )
                          }
                        >
                          {i18nT("Revoke")}
                        </Button>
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
          keyId={marking.id}
          value={person}
          onChange={setPerson}
        />
        <div className="flex flex-wrap gap-2">
          <input
            className={`${fieldClass} min-w-48 flex-1`}
            aria-label={i18nT("Clearance justification")}
            placeholder={i18nT("Reason (optional)")}
            maxLength={4000}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          <Button
            size="sm"
            variant="outline"
            disabled={!person || busy}
            onClick={() => person && void change(person, true)}
          >
            <IconPlus size={13} />
            {i18nT("Grant clearance")}
          </Button>
        </div>
        {job && (
          <MarkingJobProgress
            context={context}
            keyId={marking.id}
            jobId={job}
            onFinished={finished}
          />
        )}
        <ErrorNote>{error}</ErrorNote>
      </div>
    </Section>
  );
}
