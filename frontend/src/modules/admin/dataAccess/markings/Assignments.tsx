import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  AssetPickerInput,
  type AssetPickerValue,
} from "@/components/shared/AssetPickerInput";
import { defineSourceText as i18nT, useI18n } from "@/lib/i18n";
import { ASSET_KIND_META } from "@/modules/workspace/assetKindMeta";
import { IconPlus } from "@tabler/icons-react";
import { accessRequest, messageOf, type AccessContext } from "../api";
import { keyPath, type Marking, type Operation } from "./api";
import { Operations } from "./Operations";
import { operationName } from "./api";
import { PageControls } from "./PageControls";
import { dataTable } from "@/components/ui/data-list";
import { Field, fieldClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { ErrorNote, Section } from "@/components/ui/section";

interface Assignment {
  id: string;
  target_kind: string;
  target_id: string;
  target_name?: string;
  property_name: string | null;
  operations: Operation[];
  original_operations?: Operation[];
  source_owned?: boolean;
  sealed: boolean;
  origin?: string;
  assigned_by?: string | null;
}
export function MarkingAssignments({
  context,
  marking,
}: {
  context: AccessContext;
  marking: Marking;
}) {
  const { t } = useI18n();
  const [items, setItems] = useState<Assignment[]>([]);
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [target, setTarget] = useState<AssetPickerValue | null>(null);
  const [knownKind, setKnownKind] = useState("entity");
  const [knownId, setKnownId] = useState("");
  const [property, setProperty] = useState("");
  const [selectedOperations, setOperations] = useState<Operation[]>(
    marking.default_operations,
  );
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const base = `${keyPath(marking.id)}/assignments`;
  useEffect(() => {
    let live = true;
    void accessRequest<{ items: Assignment[]; total: number }>(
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
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await accessRequest(context, base, "POST", {
        target_kind: target?.kind || knownKind,
        target_id: target?.id || knownId.trim(),
        property_name: property.trim() || null,
        operations: selectedOperations,
      });
      setRefresh((v) => v + 1);
      setTarget(null);
      setKnownId("");
      setProperty("");
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const remove = async (item: Assignment) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await accessRequest<{
        removed: boolean;
        sealed_floor_ids: string[];
      }>(context, `${base}/${item.id}`, "DELETE");
      setRefresh((v) => v + 1);
      setNotice(
        !result.removed && result.sealed_floor_ids.length
          ? i18nT(
              "Assignment retained. Two authorized people must review its removal.",
            )
          : result.sealed_floor_ids.length
            ? i18nT(
                "Assignment removed. Sealed requirements still need two-person review.",
              )
            : i18nT(
                "Assignment removed. Existing rules may still restrict access.",
              ),
      );
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const validTarget =
    target || /^[0-9a-f]{8}-[0-9a-f-]{27}$/i.test(knownId.trim());
  return (
    <Section
      flush
      title={i18nT("Where it is applied")}
      description={i18nT("Records and fields that carry this marking.")}
      actions={total > 0 ? <Pill>{total}</Pill> : undefined}
    >
      {(error || notice) && (
        <div className="px-4 pt-3">
          {error ? (
            <ErrorNote>{error}</ErrorNote>
          ) : (
            <p
              role="status"
              className="rounded-lg border bg-muted/40 px-3 py-2 text-xs text-muted-foreground"
            >
              {notice}
            </p>
          )}
        </div>
      )}
      {items.length === 0 ? (
        <p className="px-4 py-6 text-center text-xs text-muted-foreground">
          {i18nT("This marking is not applied to anything yet.")}
        </p>
      ) : (
        <div className="max-h-96 overflow-y-auto">
          <table className={dataTable.root}>
            <thead className={dataTable.head}>
              <tr>
                <th className={dataTable.th}>{i18nT("Record")}</th>
                <th className={`${dataTable.th} w-24`}>
                  <span className="sr-only">{i18nT("Actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id} className={`${dataTable.row} align-top`}>
                  <td className={dataTable.td}>
                    <span className="font-medium">
                      {item.target_name || i18nT("Restricted record")}
                      {item.property_name ? ` · ${item.property_name}` : ""}
                    </span>
                    <p className="text-xs text-muted-foreground">
                      {item.operations.length
                        ? item.operations.map(operationName).join(" · ")
                        : i18nT("No content restrictions")}
                    </p>
                    <span className="mt-1 flex flex-wrap gap-1 empty:hidden">
                      {item.sealed && (
                        <Pill tone="warn">{i18nT("Sealed")}</Pill>
                      )}
                      {item.source_owned && (
                        <Pill>{i18nT("Follows original source")}</Pill>
                      )}
                      {!item.source_owned &&
                        item.origin &&
                        item.origin !== "manual" && (
                          <Pill>
                            {item.origin === "column"
                              ? i18nT("Column classification")
                              : item.origin === "import"
                                ? i18nT("Imported classification")
                                : i18nT("Inherited from a source record")}
                          </Pill>
                        )}
                    </span>
                    <details className="mt-1 text-xs text-muted-foreground">
                      <summary className="cursor-pointer">
                        {i18nT("Reference")}
                      </summary>
                      <span className="break-all">
                        {item.target_kind} · {item.target_id}
                      </span>
                      {item.original_operations &&
                        (item.original_operations.length !==
                          item.operations.length ||
                          item.original_operations.some(
                            (operation) => !item.operations.includes(operation),
                          )) && (
                          <p>
                            {i18nT("Original restrictions")}:{" "}
                            {item.original_operations
                              .map(operationName)
                              .join(" · ") || i18nT("None")}
                          </p>
                        )}
                      {item.assigned_by === null && (
                        <p>{i18nT("No original person recorded")}</p>
                      )}
                    </details>
                  </td>
                  <td className={`${dataTable.td} text-right`}>
                    {marking.caller.may_remove && (
                      <Button
                        size="sm"
                        variant="ghost"
                        className="h-6 px-2 text-xs text-muted-foreground hover:text-destructive"
                        disabled={busy}
                        onClick={() => void remove(item)}
                      >
                        {i18nT("Remove")}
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
      {marking.caller.may_assign && (
        <div className="flex flex-col gap-3 border-t bg-surface-sunken px-4 py-3">
          <div className="flex min-w-0 flex-col gap-1.5">
            <span className="text-xs font-medium">
              {i18nT("Record to protect")}
            </span>
            <AssetPickerInput
              value={target}
              onChange={setTarget}
              projectIdFilter={context.projectId}
            />
            <details className="text-xs">
              <summary className="cursor-pointer text-muted-foreground">
                {i18nT("Use a known record reference")}
              </summary>
              <div className="mt-1.5 flex gap-2">
                <select
                  aria-label={i18nT("Record type")}
                  className={`${fieldClass} w-44`}
                  value={knownKind}
                  onChange={(e) => setKnownKind(e.target.value)}
                >
                  {Object.entries(ASSET_KIND_META).map(([kind, meta]) => (
                    <option key={kind} value={kind}>
                      {t(meta.displayName)}
                    </option>
                  ))}
                </select>
                <input
                  className={`${fieldClass} flex-1`}
                  aria-label={i18nT("Record reference")}
                  value={knownId}
                  onChange={(e) => {
                    setKnownId(e.target.value);
                    setTarget(null);
                  }}
                />
              </div>
            </details>
          </div>
          <Field
            label={i18nT("Protected field")}
            help={i18nT("Leave empty to protect the whole record.")}
          >
            <input
              className={fieldClass}
              aria-label={i18nT("Protected field")}
              placeholder={i18nT("Field name")}
              value={property}
              onChange={(e) => setProperty(e.target.value)}
              maxLength={500}
            />
          </Field>
          <Operations value={selectedOperations} onChange={setOperations} />
          <div>
            <Button
              size="sm"
              variant="outline"
              disabled={busy || !validTarget || !selectedOperations.length}
              onClick={() => void save()}
            >
              <IconPlus size={13} />
              {i18nT("Apply marking")}
            </Button>
          </div>
        </div>
      )}
    </Section>
  );
}
