/**
 * What a verified custom domain opens, per path: the organization's Apps page,
 * or one app published for the organization.
 */

import { IconLoader2 } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { Field, inputClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { RowRemoveAction } from "@/components/ui/row-actions";
import { dataTable } from "@/components/ui/data-list";
import { ErrorNote } from "@/components/ui/section";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { useI18n } from "@/lib/i18n";
import type { CustomDomain } from "./AdminCustomDomains";

/** The select's value for the Apps page; app choices are app workspace ids. */
const APPS_PAGE = "apps-page";

/** The admin target tenant every call on this page is scoped to. */
function tenantHeaders(tenantId: string): Record<string, string> {
  return { "X-Tenant-Id": tenantId };
}


export interface LandingApp {
  app_workspace_id: string;
  name: string;
  project_id: string;
  project_name: string;
}

export interface DomainLanding {
  id: string;
  path: string;
  /** `app` opens `app_workspace_id`; `apps_page` opens the Apps page. */
  opens: "app" | "apps_page";
  app_workspace_id: string | null;
  app_name: string | null;
  live: boolean;
}

export function DomainLandings({
  item,
  tenantId,
  canWrite,
  apps,
}: {
  item: CustomDomain;
  tenantId: string;
  canWrite: boolean;
  apps: LandingApp[] | null;
}) {
  const { t: i18nT } = useI18n();
  const [landings, setLandings] = useState<DomainLanding[] | null>(null);
  const [path, setPath] = useState("/");
  const [target, setTarget] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const base = `/admin/tenant/domains/${item.id}/landings`;

  const load = useCallback(async () => {
    try {
      const rows = await apiFetch<DomainLanding[]>(base, {
        headers: tenantHeaders(tenantId),
      });
      setLandings(rows ?? []);
      setError(null);
    } catch (failure: unknown) {
      setError(
        extractErrorMessage(failure, i18nT("Failed to load what this domain opens")),
      );
    }
  }, [base, i18nT, tenantId]);

  useEffect(() => {
    void load();
  }, [load]);

  async function save() {
    if (!target) return;
    setSaving(true);
    setError(null);
    try {
      const rows = await apiFetch<DomainLanding[]>(base, {
        method: "PUT",
        headers: tenantHeaders(tenantId),
        body: JSON.stringify(
          target === APPS_PAGE
            ? { path, opens: "apps_page" }
            : { path, opens: "app", app_workspace_id: target },
        ),
      });
      setLandings(rows ?? []);
      setPath("/");
      setTarget("");
    } catch (failure: unknown) {
      setError(extractErrorMessage(failure, i18nT("Failed to save")));
    } finally {
      setSaving(false);
    }
  }

  async function remove(landing: DomainLanding) {
    try {
      await apiFetch(`${base}/${landing.id}`, {
        method: "DELETE",
        headers: tenantHeaders(tenantId),
      });
      await load();
    } catch (failure: unknown) {
      toast.error(extractErrorMessage(failure, i18nT("Failed to remove")));
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <p className="text-label font-medium">
        {i18nT("What this domain opens")}
      </p>
      <p className="text-caption text-muted-foreground">
        {i18nT(
          "Choose the Apps page, which lists each visitor's own apps and signs guests in, or an app published for people in your organization. Each person sees only what their access allows.",
        )}
      </p>
      <ErrorNote>{error}</ErrorNote>
      {landings === null ? (
        <SkeletonRows label={i18nT("Loading what this domain opens")} />
      ) : landings.length > 0 ? (
        <table className={dataTable.root}>
          <thead className={dataTable.head}>
            <tr>
              <th className={dataTable.th}>{i18nT("Path")}</th>
              <th className={dataTable.th}>{i18nT("Opens")}</th>
              <th className={dataTable.th} />
            </tr>
          </thead>
          <tbody>
            {landings.map((landing) => (
              <tr key={landing.id} className={dataTable.row}>
                <td className={`${dataTable.td} font-mono`}>
                  {item.domain}
                  {landing.path === "/" ? "" : landing.path}
                </td>
                <td className={dataTable.td}>
                  <span className="mr-2">
                    {landing.opens === "apps_page"
                      ? i18nT("Apps page")
                      : (landing.app_name ?? i18nT("Removed app"))}
                  </span>
                  {landing.live ? null : (
                    <Pill tone="warn">
                      {i18nT("Not published for the organization")}
                    </Pill>
                  )}
                </td>
                <td className={`${dataTable.td} text-right`}>
                  {canWrite && (
                    <RowRemoveAction
                      label={i18nT("Stop opening {value0}", {
                        value0: landing.path,
                      })}
                      onClick={() => remove(landing)}
                    />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {canWrite && apps !== null && (
          <div className="flex flex-wrap items-end gap-2">
            <Field label={i18nT("Path")} className="w-40">
              <input
                className={inputClass}
                value={path}
                onChange={(e) => setPath(e.target.value)}
                placeholder="/"
              />
            </Field>
            <Field label={i18nT("Opens")} className="min-w-56 flex-1">
              <select
                className={inputClass}
                value={target}
                onChange={(e) => setTarget(e.target.value)}
              >
                <option value="">{i18nT("Choose what it opens")}</option>
                <option value={APPS_PAGE}>{i18nT("Apps page")}</option>
                {apps.map((app) => (
                  <option
                    key={app.app_workspace_id}
                    value={app.app_workspace_id}
                  >
                    {app.project_name} / {app.name}
                  </option>
                ))}
              </select>
            </Field>
            <Button size="sm" onClick={save} disabled={saving || !target}>
              {saving && <IconLoader2 size={14} className="animate-spin" />}
              {i18nT("Save")}
            </Button>
          </div>
      )}
    </div>
  );
}
