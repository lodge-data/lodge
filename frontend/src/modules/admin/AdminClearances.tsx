import { inputClass } from "@/components/ui/field";
import { useEffect, useMemo, useState } from "react";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { useAdminTenants } from "@/hooks/useAdminTenants";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { messageOf } from "./dataAccess/api";
import { AccessWork } from "./dataAccess/Jobs";
import { SealedReview } from "./dataAccess/SealedReview";
import { MarkingAssignments } from "./dataAccess/markings/Assignments";
import { MarkingClearances } from "./dataAccess/markings/Clearances";
import { MyMarkingApprovals } from "./dataAccess/markings/MyApprovals";
import { PageControls } from "./dataAccess/markings/PageControls";
import {
  keyPath,
  markingContext,
  markingRequest,
  type Marking,
} from "./dataAccess/markings/api";
import { EmptyState } from "@/components/ui/empty-state";
import { ListPane, ListPaneItem } from "@/components/ui/list-pane";
import { Detail, PageHeader, Pane } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";

export function AdminClearances() {
  const systemAdmin = useIsSystemAdmin();
  const { tenants } = useAdminTenants(systemAdmin);
  const [tenant, setTenant] = useState("");
  const [items, setItems] = useState<Marking[]>([]);
  const [selected, setSelected] = useState("");
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState("");
  const tenantId = systemAdmin ? tenant || null : null;
  useEffect(() => {
    setOffset(0);
    setSelected("");
    setItems([]);
  }, [tenantId]);
  useEffect(() => {
    if (systemAdmin && !tenant) return;
    let live = true;
    void markingRequest<{ markings: Marking[]; total: number }>(
      tenantId,
      `/operated?limit=25&offset=${offset}`,
    )
      .then((page) => {
        if (live) {
          setItems(page.markings);
          setTotal(page.total);
          setSelected((id) =>
            page.markings.some((item) => item.id === id)
              ? id
              : page.markings[0]?.id || "",
          );
          setError("");
        }
      })
      .catch((e) => {
        if (live) {
          setItems([]);
          setError(messageOf(e));
        }
      });
    return () => {
      live = false;
    };
  }, [tenantId, tenant, systemAdmin, offset]);
  const marking = items.find((item) => item.id === selected);
  const context = useMemo(
    () =>
      marking ? markingContext(marking, tenantId) : { projectId: "", tenantId },
    [marking, tenantId],
  );
  const label = (item: Marking) =>
    item.dimension_name ? `${item.dimension_name}: ${item.name}` : item.name;
  return (
    <div className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-background">
      <header className="flex shrink-0 flex-wrap items-start justify-between gap-4 border-b px-6 py-5">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold leading-7 tracking-tight">
            {i18nT("Markings you manage")}
          </h1>
          <p className="mt-1 max-w-2xl text-meta leading-5 text-muted-foreground">
            {i18nT(
              "Clear people for the sensitivity labels you were appointed to, and put those labels on records.",
            )}
          </p>
        </div>
        {systemAdmin && (
          <label className="flex flex-col gap-1">
            <span className="text-caption font-medium text-muted-foreground">
              {i18nT("Tenant")}
            </span>
            <select
              className={`${inputClass} w-48`}
              value={tenant}
              onChange={(e) => setTenant(e.target.value)}
            >
              <option value="">{i18nT("Select a tenant")}</option>
              {tenants.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </label>
        )}
      </header>
      {systemAdmin && !tenant ? (
        <div className="p-6">
          <EmptyState
            title={i18nT("Choose a tenant")}
            description={i18nT(
              "Pick a tenant above to see the markings you manage there.",
            )}
          />
        </div>
      ) : (
        <Pane>
          <ListPane
            label={i18nT("Markings")}
            footer={
              total > items.length || offset > 0 ? (
                <PageControls
                  offset={offset}
                  total={total}
                  onChange={setOffset}
                />
              ) : undefined
            }
          >
            {items.map((item) => (
              <ListPaneItem
                key={item.id}
                selected={item.id === selected}
                onSelect={() => setSelected(item.id)}
                title={label(item)}
                meta={item.project_name}
              />
            ))}
          </ListPane>
          <Detail>
            <ErrorNote>{error}</ErrorNote>
            <MyMarkingApprovals tenantId={tenantId} />
            {marking ? (
              <div key={marking.id} className="flex min-w-0 flex-col gap-5">
                <PageHeader
                  title={label(marking)}
                  meta={<Pill>{marking.project_name}</Pill>}
                  description={
                    marking.description ||
                    i18nT(
                      "Records with this marking are hidden from anyone who is not cleared for it.",
                    )
                  }
                />
                {marking.caller.may_grant && (
                  <MarkingClearances context={context} marking={marking} />
                )}
                {(marking.caller.may_assign || marking.caller.may_remove) && (
                  <MarkingAssignments context={context} marking={marking} />
                )}
                {marking.caller.may_remove && (
                  <SealedReview
                    context={context}
                    editable
                    keys={[marking]}
                    base={`${keyPath(marking.id)}/sealed-requirements`}
                    jobBase={`${keyPath(marking.id)}/jobs`}
                  />
                )}
                <AccessWork
                  context={context}
                  editable
                  base={`${keyPath(marking.id)}/jobs`}
                />
              </div>
            ) : (
              <EmptyState
                title={i18nT("No markings to manage")}
                description={i18nT(
                  "You have not been appointed to any sensitivity labels. An administrator appoints people on the Markings tab of Access control.",
                )}
              />
            )}
          </Detail>
        </Pane>
      )}
    </div>
  );
}
