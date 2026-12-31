import { OAuthAppWalkthrough } from "./connectorSetup/OAuthAppWalkthrough";
import { ConnectorPlanPreview } from "./connectorSetup/ConnectorPlanPreview";
import { ConnectionReview } from "./connectorSetup/ConnectionReview";
import { defineSourceText } from "@/lib/i18n";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { SignInWaiting } from "@/modules/connections/directory/SignInWaiting";
import { ConnectionManager } from "./connectorSetup/ConnectionManager";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { ConnectorLibraryView } from "./connectorSetup/ConnectorLibraryView";
import { ConnectionAccessStep } from "./connectorSetup/ConnectionAccessStep";
import { AccountPickerList, RebindBrokenOffer } from "./connectorSetup/AccountPickerList";
import { defaultConnectionAccess } from "./connectorSetup/defaultAccess";
import { SourceSelectionStep } from "./connectorSetup/SourceSelectionStep";
import { ChooseTablesStep, DatabaseSignInStep } from "./connectorSetup/DatabaseSteps";
import { signInErrors } from "./connectorSetup/databaseTables";
import { canBrowseAccount } from "./connectorSetup/resourcePickers";
import { SetupGuide } from "./connectorSetup/SetupGuide";
import { FinishSetupDialog } from "./connectorSetup/ConnectionFinishSetup";
import { CredentialsStep, OptionalKeyDetails } from "./connectorSetup/SavedKeyChoice";
import {
  useConnectorSetup,
  type AddConnectorDialogProps,
} from "./connectorSetup/useConnectorSetup";
export type { AddConnectorCreatePayload } from "./connectorSetup/useConnectorSetup";

export function AddConnectorDialog(props: AddConnectorDialogProps) {
  const [keyOverride, setKeyOverride] = useState(Boolean(props.useApiKey));
  const {
    projects,
    initialConnectorType,
    initialConfig = {},
    lockProjectId = false,
    mode = "pipeline_node",
    onClose,
  } = props;
  const setup = useConnectorSetup({ ...props, useApiKey: keyOverride });
  const {
    step, setStep, finishingConnectorId, completeFinishing, ineligibleReason,
    access, setAccess, accountId, setAccountId, accountOptions, matchingBroken,
    rebindPending, rebinding, rebindBroken, dismissRebind, canShareTenant,
    accessProjects, policy, supportedActions, connectionCheck, setRetry,
    oauthApp, canConfigureProvider, showErrors, setShowErrors, types,
    typesError, selectedSpec, setSelectedType, search, setSearch, projectId,
    setProjectId, displayName, setDisplayName, setConfig, syncEverything,
    setSyncEverything, setCredentials, savedKey, submitError, submitting, databaseTables,
    datatableOptions, datatablesLoading, effectiveConfig, effectiveCredentials,
    configErrors, credentialsErrors, filteredTypes, stages, projectOwned,
    stage, titles, account, advance, handleSubmit, handleSignIn, cancelSignIn,
  } = setup;
  const [providerSetupKey, setProviderSetupKey] = useState<string | null>(null);
  const providerKey = `${projectId}:${selectedSpec?.connector_type}`;
  const [manageAccounts, setManageAccounts] = useState(false);
  if (
    providerSetupKey === providerKey &&
    oauthApp &&
    canConfigureProvider &&
    selectedSpec
  )
    return (
      <OAuthAppWalkthrough
        key={providerKey}
        app={oauthApp}
        connectorType={selectedSpec.connector_type}
        projectId={projectId}
        onClose={() => setProviderSetupKey(null)}
        onSaved={() => {
          setProviderSetupKey(null);
          setRetry((n) => n + 1);
        }}
      />
    );
  if (manageAccounts)
    return (
      <ConnectionManager
        projectId={projectId}
        projects={projects}
        onConnect={() => {
          setManageAccounts(false);
          setAccountId("");
          setStep(0);
          setSelectedType(initialConnectorType ?? null);
          setRetry((n) => n + 1);
        }}
        onClose={() => {
          setManageAccounts(false);
          setRetry((n) => n + 1);
        }}
      />
    );
  if (selectedSpec && finishingConnectorId)
    return (
      <FinishSetupDialog
        connectorId={finishingConnectorId}
        name={selectedSpec.display_name}
        intro={defineSourceText("Your connection is saved. One more step lets it work fully.")}
        onClose={() => void completeFinishing()}
      />
    );
  if (selectedSpec)
    return (
      <ConfigurationWalkthrough
        open
        onOpenChange={(open) => {
          if (!open) onClose();
        }}
        title={defineSourceText("Connect {value0}", {
          value0: selectedSpec.display_name,
        })}
        steps={stages.map((item) => titles[item])}
        step={step}
        busy={submitting}
        error={submitError}
        onBack={() => {
          setStep((current) => Math.max(0, current - 1));
          setShowErrors(false);
        }}
        onContinue={advance}
        onSubmit={() => void handleSubmit()}
        showFooter={!(stage === "source" && rebindPending)}
        canContinue={
          Boolean(projectId) &&
          !ineligibleReason &&
          (stage === "account"
            ? Boolean(accountId)
            : Boolean(accountId) || connectionCheck === "ready")
        }
        submitLabel={
          selectedSpec.supports_oauth && !accountId
            ? defineSourceText("Sign in with {value0}", {
                value0: selectedSpec.display_name,
              })
            : defineSourceText("Connect")
        }
      >
        {(stage === "account" || stage === "source" || stage === "database") && (
          <div className="flex min-w-0 flex-col gap-4">
            {stage === "source" && rebindPending && matchingBroken.length > 0 ? (
              <RebindBrokenOffer
                connections={matchingBroken}
                providerLogin={account?.provider_login}
                busy={rebinding}
                error={submitError}
                onUseForBroken={() => void rebindBroken()}
                onPickNewInstead={dismissRebind}
              />
            ) : (
              <>
            {!lockProjectId && (
              <label className="block space-y-1 text-sm">
                <span>{defineSourceText("Import into project")}</span>
                <select
                  className="w-full rounded border bg-background p-2"
                  value={projectId}
                  onChange={(event) => {
                    const nextProject = event.target.value;
                    setProjectId(nextProject);
                    setAccountId("");
                    setAccess(
                      defaultConnectionAccess({
                        projectId: nextProject,
                        supportedActions,
                        policy,
                      }),
                    );
                  }}
                >
                  {projects.map((project) => (
                    <option key={project.id} value={project.id}>
                      {project.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {stage === "account" &&
              accountOptions.some(
                (item) => item.connector_type === selectedSpec.connector_type,
              ) && (
                <AccountPickerList
                  accounts={accountOptions.filter(
                    (item) => item.connector_type === selectedSpec.connector_type,
                  )}
                  providerName={selectedSpec.display_name}
                  selectedId={accountId}
                  usageCounts={props.accountUsageCounts}
                  onSelect={(nextId) => {
                    const selected = accountOptions.find((item) => item.id === nextId);
                    setAccountId(nextId);
                    setConfig(selected?.resource_config ?? initialConfig);
                  }}
                />
              )}
            {connectionCheck === "loading" && (
              <p role="status" className="text-sm">
                {defineSourceText("Checking available connections…")}
              </p>
            )}
            {connectionCheck === "error" && (
              <div role="alert" className="text-sm">
                {defineSourceText("Could not check connections.")}{" "}
                <button
                  className="underline"
                  onClick={() => setRetry((value) => value + 1)}
                >
                  {defineSourceText("Try again")}
                </button>
              </div>
            )}
            {connectionCheck === "unavailable" && !accountId && (
              <div role="alert" className="space-y-2 text-sm">
                <p>
                  {canConfigureProvider && oauthApp
                    ? defineSourceText(
                        "Set up {provider} to enable account sign-in for your organization.",
                        { provider: selectedSpec.display_name },
                      )
                    : defineSourceText(
                        "Ask your organization administrator to enable {provider} sign-in.",
                        { provider: selectedSpec.display_name },
                      )}
                </p>
                {canConfigureProvider && oauthApp && (
                  <Button
                    size="sm"
                    onClick={() => setProviderSetupKey(providerKey)}
                  >
                    {defineSourceText("Set up {provider}", {
                      provider: selectedSpec.display_name,
                    })}
                  </Button>
                )}
              </div>
            )}
            {ineligibleReason && (
              <p role="alert" className="rounded border border-amber-500/50 p-3 text-sm">
                {ineligibleReason}
              </p>
            )}
            {/* The guide leads the first step, so sign-in connectors explain
                what signing in grants before the user signs in. */}
            {stage === stages[0] &&
              selectedSpec.setup_guide &&
              // A sign-in connector's guide describes its key; it shows on the key path.
              !(selectedSpec.supports_oauth && selectedSpec.api_key_alternative) && (
              <SetupGuide guide={selectedSpec.setup_guide} />
            )}
            {stage === "source" && (
              <SourceSelectionStep
                spec={selectedSpec}
                accountId={accountId}
                projectId={projectId}
                canBrowse={canBrowseAccount(account, selectedSpec.connector_type)}
                reach={account?.resource_config}
                reachOwner={account?.is_owner ? null : account?.owner_name}
                value={effectiveConfig}
                onChange={setConfig}
                everything={syncEverything}
                onEverythingChange={setSyncEverything}
                errors={showErrors ? configErrors : {}}
                datatableOptions={datatableOptions}
                datatablesLoading={datatablesLoading}
              />
            )}
            {stage === "database" && (
              <DatabaseSignInStep
                spec={selectedSpec}
                choice={savedKey}
                config={effectiveConfig}
                onConfigChange={setConfig}
                credentials={effectiveCredentials}
                onCredentialsChange={setCredentials}
                errors={showErrors ? signInErrors(configErrors, credentialsErrors) : {}}
              />
            )}
            {props.requireBackground && !accountId && (
              <p className="text-sm">
                {defineSourceText(
                  "This pipeline needs unattended access. Choose project access and allow unattended use below.",
                )}
              </p>
            )}
            {stage === "account" && !accountId && (
              <>
                <ConnectionAccessStep
                  value={access}
                  onChange={setAccess}
                  projects={accessProjects}
                  projectId={projectId}
                  canShareTenant={canShareTenant}
                  spec={selectedSpec}
                  policy={policy}
                  supportedActions={props.requiredActions ?? supportedActions}
                  collapsible
                />
                {submitting ? (
                  <SignInWaiting
                    provider={selectedSpec.display_name}
                    onStop={cancelSignIn}
                  />
                ) : (
                  <div className="flex flex-wrap items-center gap-3">
                    <Button
                      disabled={connectionCheck !== "ready"}
                      onClick={() => void handleSignIn()}
                    >
                      {defineSourceText("Connect with {provider}", {
                        provider: selectedSpec.display_name,
                      })}
                    </Button>
                    {selectedSpec.api_key_alternative && (
                      <button
                        type="button"
                        className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
                        onClick={() => setKeyOverride(true)}
                      >
                        {defineSourceText("Use an API key instead")}
                      </button>
                    )}
                  </div>
                )}
              </>
            )}
            {!selectedSpec.supports_oauth &&
              !accountId &&
              !selectedSpec.credentials_schema.required?.length &&
              Object.keys(selectedSpec.credentials_schema.properties ?? {})
                .length > 0 && (
                <OptionalKeyDetails
                  spec={selectedSpec}
                  choice={savedKey}
                  value={effectiveCredentials}
                  onChange={setCredentials}
                />
              )}
            {(!initialConnectorType || (stage === "account" && projectId)) && (
              <div className="flex flex-wrap items-center gap-4">
                {!initialConnectorType && (
                  <button
                    type="button"
                    className="text-left text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
                    onClick={() => {
                      setKeyOverride(false);
                      setSelectedType(null);
                      setStep(0);
                    }}
                  >
                    {defineSourceText("Choose another connector")}
                  </button>
                )}
                {stage === "account" && projectId && (
                  <button
                    type="button"
                    className="text-left text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
                    onClick={() => setManageAccounts(true)}
                  >
                    {defineSourceText("Manage connected accounts")}
                  </button>
                )}
                {stage === "account" &&
                  canConfigureProvider &&
                  oauthApp?.configuration_scope === "tenant" &&
                  oauthApp.status === "ready_tenant_client" && (
                    <button
                      type="button"
                      className="text-left text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
                      onClick={() => setProviderSetupKey(providerKey)}
                    >
                      {defineSourceText("Change the saved {provider} app", {
                        provider: selectedSpec.display_name,
                      })}
                    </button>
                  )}
              </div>
            )}
              </>
            )}
          </div>
        )}
        {stage === "tables" && databaseTables && (
          <ChooseTablesStep
            list={databaseTables}
            config={effectiveConfig}
            onChange={setConfig}
          />
        )}
        {stage === "credentials" && (
          <CredentialsStep
            spec={selectedSpec}
            choice={savedKey}
            value={effectiveCredentials}
            onChange={setCredentials}
            errors={showErrors ? credentialsErrors : {}}
          />
        )}
        {stage === "access" && (
          <ConnectionAccessStep
            value={access}
            onChange={setAccess}
            projects={accessProjects}
            projectId={projectId}
            canShareTenant={canShareTenant}
            policy={policy}
            supportedActions={props.requiredActions ?? supportedActions}
            spec={selectedSpec}
            collapsible
          />
        )}
        {stage === "review" && (
          <div className="space-y-4">
            <label className="block space-y-1 text-sm">
              <span>{defineSourceText("Connection name")}</span>
              <input
                className="w-full rounded border bg-background p-2"
                value={displayName}
                onChange={(event) => setDisplayName(event.target.value)}
              />
            </label>
            <ConnectionReview
              spec={selectedSpec}
              config={effectiveConfig}
              access={
                account?.status === "active"
                  ? account
                  : (savedKey.reusedAccount ?? access)
              }
              projects={projects}
              projectId={projectId}
              projectConnection={
                projectOwned && !accountId
                  ? {
                      actions: [
                        "read",
                        ...(props.requiredActions ?? supportedActions).filter(
                          (action) => action !== "read",
                        ),
                      ],
                    }
                  : undefined
              }
            />
            {savedKey.reusedSource && (
              <p className="text-sm">
                {defineSourceText("Uses the key saved on {name}.", {
                  name: savedKey.reusedSource.display_name,
                })}
              </p>
            )}
            {selectedSpec.connector_type === "firecrawl" && (
              <ConnectorPlanPreview
                spec={selectedSpec}
                projectId={projectId}
                config={effectiveConfig}
                datatableOptions={datatableOptions}
              />
            )}
            <p className="text-xs text-muted-foreground">
              {defineSourceText(
                "Imported data follows the destination project’s permissions. You can disconnect the account to stop future access.",
              )}
            </p>
            {selectedSpec.supports_oauth && !accountId && (
              <p className="text-xs text-muted-foreground">
                {defineSourceText(
                  "Continue to {provider} to sign in and approve access.",
                  { provider: selectedSpec.display_name },
                )}
              </p>
            )}
          </div>
        )}
      </ConfigurationWalkthrough>
    );
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex h-[calc(100vh-2rem)] max-h-[42rem] flex-col gap-0 overflow-hidden p-0 sm:max-w-2xl">
        <div className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto px-5 py-5">
          <ConnectorLibraryView
            types={types}
            typesError={typesError}
            filteredTypes={filteredTypes}
            search={search}
            onSearchChange={setSearch}
            onPick={setSelectedType}
            mode={mode}
          />
        </div>
        {projectId && (
          <div className="shrink-0 border-t border-border px-5 py-3">
            <button
              type="button"
              className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
              onClick={() => setManageAccounts(true)}
            >
              {defineSourceText("Manage connected accounts")}
            </button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
