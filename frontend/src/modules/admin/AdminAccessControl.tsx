import { FieldSuggestions } from "./dataAccess/fieldSuggestions";
import { Field, inputClass } from "@/components/ui/field";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonDetail } from "@/components/ui/skeleton-patterns";
import { TabStrip } from "@/components/ui/tab-strip";
import { defineSourceText as i18nT, useI18n } from "@/lib/i18n";
import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { apiFetch } from "@/api/client";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useAdminTenants } from "@/hooks/useAdminTenants";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { accessControlRequest } from "./accessControlApi";
import type { Project } from "./useAdminProjects";
import {
  accessRequest,
  messageOf,
  type Named,
  type Options,
} from "./dataAccess/api";
import { AccessDimensions } from "./dataAccess/Dimensions";
import { AccessRules } from "./dataAccess/Rules";
import { HiddenRecordsCard } from "./dataAccess/HiddenRecordsCard";
import { AccessPeople } from "./dataAccess/People";
import { AccessCheck } from "./dataAccess/Check";
import { AccessBenchmarks } from "./dataAccess/Benchmarks";
import { AccessRoles } from "./dataAccess/Roles";
import { WhoSeesWhat } from "./dataAccess/changeSets/WhoSeesWhat";
import { LiveAccess } from "./dataAccess/changeSets/LiveAccess";
import { MarkingConfiguration } from "./dataAccess/markings/Configuration";
import { ViewAsPanel } from "@/modules/viewAs/ViewAsPanel";
import { PersonaChecks } from "@/modules/viewAs/PersonaChecks";
import { TabWithCount } from "@/modules/viewAs/TabWithCount";
import { useUnapprovedCounts } from "@/modules/viewAs/useUnapprovedCounts";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorNote } from "@/components/ui/section";
import { AccessControlSubModeBar } from "./AccessControlSubModeBar";
import {
  getAccessControlBlurb,
  getGovernanceModes,
  getPrimaryTabs,
  getRulesModes,
  getVerifyModes,
  resolveLinkedAccessView,
  type GovernanceMode,
  type PrimaryTab,
  type RulesMode,
  type VerifyMode,
} from "./accessControlTabs";

const emptyOptions: Options = {
  users: [],
  groups: [],
  roles: [],
  guests: [],
  service_accounts: [],
  identity_namespaces: [],
  asset_kinds: [],
  capabilities: [],
};

export function AdminAccessControl() {
  const { can } = useAdminCan();
  const { t } = useI18n();
  const systemAdmin = useIsSystemAdmin();
  const { tenants } = useAdminTenants(systemAdmin);
  const [tenant, setTenant] = useState("");
  const [projects, setProjects] = useState<Named[]>([]);
  const [projectId, setProjectId] = useState("");
  const [options, setOptions] = useState<Options>(emptyOptions);
  const [pendingChanges, setPendingChanges] = useState(0);

  // A link (such as a persona check alert) may name the project and tab to open.
  const [searchParams] = useSearchParams();
  const linkedProject = searchParams.get("project");
  const linkedTab = searchParams.get("tab");
  const initialView = resolveLinkedAccessView(linkedTab);
  const [tab, setTab] = useState<PrimaryTab>(initialView.tab);
  const [verifyMode, setVerifyMode] = useState<VerifyMode>(
    initialView.verifyMode ?? "live",
  );
  const [rulesMode, setRulesMode] = useState<RulesMode>(
    initialView.rulesMode ?? "rules",
  );
  const [governanceMode, setGovernanceMode] = useState<GovernanceMode>(
    initialView.governanceMode ?? "roles",
  );
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const tenantId = systemAdmin ? tenant || null : null;
  const context = useMemo(
    () => ({ projectId, tenantId }),
    [projectId, tenantId],
  );
  const read = can("access.rules.read");
  const write = can("access.rules.write");
  const check = can("access.check");
  const roles = can("tenant.user.read");
  const markingRead = can("marking.vocabulary.read");
  const markingWrite = can("marking.vocabulary.write");
  const markingAppoint = can("marking.authority.manage");
  const markings = markingRead || markingWrite || markingAppoint;

  const perms = useMemo(
    () => ({ read, check, roles, markings }),
    [read, check, roles, markings],
  );

  const tabs = useMemo(
    () => (systemAdmin && !tenant ? [] : getPrimaryTabs(perms, t)),
    [perms, t, systemAdmin, tenant],
  );
  const verifyModes = useMemo(() => getVerifyModes(perms, t), [perms, t]);
  const rulesModes = useMemo(() => getRulesModes(perms, t), [perms, t]);
  const governanceModes = useMemo(
    () => getGovernanceModes(perms, t),
    [perms, t],
  );

  const effectiveTab =
    tabs.length > 0 && !tabs.some(([key]) => key === tab) ? tabs[0][0] : tab;
  const effectiveVerifyMode =
    verifyModes.length > 0 && !verifyModes.some(([key]) => key === verifyMode)
      ? verifyModes[0][0]
      : verifyMode;
  const effectiveRulesMode =
    rulesModes.length > 0 && !rulesModes.some(([key]) => key === rulesMode)
      ? rulesModes[0][0]
      : rulesMode;
  const effectiveGovernanceMode =
    governanceModes.length > 0 &&
    !governanceModes.some(([key]) => key === governanceMode)
      ? governanceModes[0][0]
      : governanceMode;

  useEffect(() => {
    // Keep a linked tab until the tenant is chosen and the tabs exist.
    if (effectiveTab !== tab) setTab(effectiveTab);
  }, [effectiveTab, tab]);

  useEffect(() => {
    if (effectiveVerifyMode !== verifyMode) setVerifyMode(effectiveVerifyMode);
  }, [effectiveVerifyMode, verifyMode]);

  useEffect(() => {
    if (effectiveRulesMode !== rulesMode) setRulesMode(effectiveRulesMode);
  }, [effectiveRulesMode, rulesMode]);

  useEffect(() => {
    if (effectiveGovernanceMode !== governanceMode)
      setGovernanceMode(effectiveGovernanceMode);
  }, [effectiveGovernanceMode, governanceMode]);

  useEffect(() => {
    let live = true;
    setProjects([]);
    setProjectId("");
    setOptions(emptyOptions);
    setPendingChanges(0);
    setError("");
    if ((systemAdmin && !tenant) || (!read && !check)) return;
    setLoading(true);
    void apiFetch<{ projects: Named[] }>(
      "/admin/access/projects",
      accessControlRequest(tenantId),
    )
      .then((data) => {
        if (live) {
          setProjects(data.projects);
          setProjectId(data.projects[0]?.id ?? "");
        }
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [tenantId, tenant, systemAdmin, read, check]);

  // A system administrator has no tenant of their own, so a link naming a
  // project opens that project's tenant.
  useEffect(() => {
    if (!systemAdmin || !linkedProject) return;
    let live = true;
    void apiFetch<Pick<Project, "id" | "tenant_id">[]>(
      "/admin/projects?view=summary",
    )
      .then((rows) => {
        const owner = rows.find((row) => row.id === linkedProject)?.tenant_id;
        if (live && owner) setTenant(owner);
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      });
    return () => {
      live = false;
    };
  }, [systemAdmin, linkedProject]);

  // Follow a link opened while this page is already showing.
  useEffect(() => {
    if (!linkedTab) return;
    const next = resolveLinkedAccessView(linkedTab);
    setTab(next.tab);
    if (next.verifyMode) setVerifyMode(next.verifyMode);
    if (next.rulesMode) setRulesMode(next.rulesMode);
    if (next.governanceMode) setGovernanceMode(next.governanceMode);
  }, [linkedTab]);

  useEffect(() => {
    if (linkedProject && projects.some((item) => item.id === linkedProject))
      setProjectId(linkedProject);
  }, [linkedProject, projects]);

  const projectScoped = effectiveTab !== "governance";

  useEffect(() => {
    let live = true;
    setPendingChanges(0);
    if (!projectId || (!read && !check) || !projectScoped) return;
    setLoading(true);
    setOptions(emptyOptions);
    void accessRequest<Options>(context, "/options")
      .then((data) => {
        if (live) {
          setOptions(data);
          setError("");
        }
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [context, projectId, read, check, projectScoped]);

  const unapproved = useUnapprovedCounts(tenantId, !(systemAdmin && !tenant));
  const waitingHere = unapproved.byProject.get(projectId) ?? 0;
  const blurb = getAccessControlBlurb(effectiveTab, {
    verifyMode: effectiveVerifyMode,
    rulesMode: effectiveRulesMode,
    governanceMode: effectiveGovernanceMode,
  });
  const activeSubMode =
    effectiveTab === "verify"
      ? effectiveVerifyMode
      : effectiveTab === "rules"
        ? effectiveRulesMode
        : effectiveTab === "governance"
          ? effectiveGovernanceMode
          : "";

  return (
    <FieldSuggestions.Provider
      value={
        options.field_options ?? {
          properties: [],
          record_types: [],
          relationships: [],
        }
      }
    >
      <div className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-background">
        <header className="shrink-0 border-b px-6 pt-5">
          <PageHeader
            level={1}
            title={i18nT("Access control")}
            description={
              blurb
                ? t(blurb)
                : i18nT("Decide who can see which records, files and results.")
            }
            actions={
              <div className="flex flex-wrap items-end gap-3">
                {systemAdmin && (
                  <Field label={i18nT("Tenant")}>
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
                  </Field>
                )}
                {projectScoped && projects.length > 0 && (
                  <Field label={i18nT("Project")}>
                    <select
                      className={`${inputClass} w-52`}
                      value={projectId}
                      onChange={(e) => setProjectId(e.target.value)}
                    >
                      {projects.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.name}
                        </option>
                      ))}
                    </select>
                  </Field>
                )}
                {!projectScoped && tabs.length > 0 && (
                  <span className="pb-1.5 text-label text-muted-foreground">
                    {i18nT("Applies to every project in this tenant")}
                  </span>
                )}
              </div>
            }
          />
          <TabStrip
            label={i18nT("Access control sections")}
            className="-mb-px mt-4"
            tabs={tabs.map(([id, label]) => ({
              id,
              label:
                id === "changes" ? (
                  <TabWithCount label={label} count={pendingChanges} />
                ) : id === "verify" ? (
                  <TabWithCount label={label} count={waitingHere} />
                ) : (
                  label
                ),
            }))}
            value={effectiveTab}
            onChange={setTab}
          />
        </header>
        {error && (
          <div className="px-6 pt-4">
            <ErrorNote>{error}</ErrorNote>
          </div>
        )}
        {systemAdmin && !tenant ? (
          <div className="p-6">
            <EmptyState
              title={i18nT("Choose a tenant")}
              description={i18nT(
                "Access rules belong to a tenant. Pick one above to see its dimensions, rules and people.",
              )}
            />
          </div>
        ) : effectiveTab === "governance" ? (
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
            <AccessControlSubModeBar
              label={i18nT("Tenant governance sections")}
              items={governanceModes.map(([id, label]) => ({ id, label }))}
              value={effectiveGovernanceMode}
              onChange={setGovernanceMode}
            />
            {effectiveGovernanceMode === "markings" && markings ? (
              <MarkingConfiguration
                key={tenantId}
                tenantId={tenantId}
                read={markingRead}
                write={markingWrite}
                appoint={markingAppoint}
              />
            ) : roles ? (
              <AccessRoles key={tenantId} tenantId={tenantId} />
            ) : null}
          </div>
        ) : loading ? (
          <SkeletonDetail label={i18nT("Loading access control")} />
        ) : !projectId ? (
          <div className="p-6">
            <EmptyState
              title={i18nT("No projects yet")}
              description={i18nT(
                "Dimensions, rules and people are set per project. Create a project first.",
              )}
            />
          </div>
        ) : (
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
            {effectiveTab === "verify" && (
              <AccessControlSubModeBar
                label={i18nT("Verification views")}
                items={verifyModes.map(([id, label]) => ({
                  id,
                  label:
                    id === "persona-checks" ? (
                      <TabWithCount label={label} count={waitingHere} />
                    ) : (
                      label
                    ),
                }))}
                value={effectiveVerifyMode}
                onChange={setVerifyMode}
              />
            )}
            {effectiveTab === "rules" && (
              <AccessControlSubModeBar
                label={i18nT("Rule configuration views")}
                items={rulesModes.map(([id, label]) => ({ id, label }))}
                value={effectiveRulesMode}
                onChange={setRulesMode}
              />
            )}
            <div
              key={`${projectId}:${tenantId}:${effectiveTab}:${activeSubMode}`}
              className="flex min-h-0 flex-1 flex-col overflow-hidden"
            >
              {effectiveTab === "rules" && effectiveRulesMode === "rules" && (
                <div className="shrink-0 px-6 pt-4 empty:hidden">
                  <HiddenRecordsCard
                    projectId={projectId}
                    context={context}
                    mode="link"
                  />
                </div>
              )}
              {effectiveTab === "changes" && (read || check) && (
                <WhoSeesWhat
                  context={context}
                  canDecide={write}
                  canCheck={check}
                  showLiveAccess={false}
                  onPendingCountChange={setPendingChanges}
                >
                  <HiddenRecordsCard projectId={projectId} context={context} />
                </WhoSeesWhat>
              )}
              {effectiveTab === "verify" &&
                effectiveVerifyMode === "live" &&
                check && (
                  <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-6">
                    <LiveAccess context={context} />
                  </div>
                )}
              {effectiveTab === "verify" &&
                effectiveVerifyMode === "check" &&
                check && <AccessCheck context={context} options={options} />}
              {effectiveTab === "verify" &&
                effectiveVerifyMode === "view-as" &&
                read && (
                  <ViewAsPanel
                    context={context}
                    options={options}
                    editable={write}
                    check={check}
                  />
                )}
              {effectiveTab === "verify" &&
                effectiveVerifyMode === "persona-checks" &&
                check && <PersonaChecks context={context} editable={write} />}
              {effectiveTab === "rules" &&
                effectiveRulesMode === "rules" &&
                read && (
                  <AccessRules
                    context={context}
                    editable={write}
                    check={check}
                    options={options}
                  />
                )}
              {effectiveTab === "rules" &&
                effectiveRulesMode === "dimensions" &&
                read && (
                  <AccessDimensions
                    context={context}
                    editable={write}
                    appoint={can("access.authority.manage")}
                    options={options}
                  />
                )}
              {effectiveTab === "rules" &&
                effectiveRulesMode === "benchmarks" &&
                read && (
                  <AccessBenchmarks
                    context={context}
                    editable={write}
                    approve={can("access.benchmarks.approve")}
                    options={options}
                  />
                )}
              {effectiveTab === "people" && read && (
                <AccessPeople
                  context={context}
                  editable={write}
                  check={check}
                  options={options}
                />
              )}
            </div>
          </div>
        )}
      </div>
    </FieldSuggestions.Provider>
  );
}
