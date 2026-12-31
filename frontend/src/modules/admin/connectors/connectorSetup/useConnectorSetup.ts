import { useEffect, useMemo, useRef, useState } from "react";
import { type ConnectionAccess } from "./types";
import { defaultConnectionAccess } from "./defaultAccess";
import { submitConnectorSetup } from "./submitConnectorSetup";
import { useOAuthAccountSignIn } from "./useOAuthAccountSignIn";
import { useConnectionOptions } from "./useConnectionOptions";
import { useConnectorEligibility } from "./useConnectorEligibility";
import { useFinishingConnection } from "./useFinishingConnection";
import { apiFetch } from "@/api/client";
import type {
  ConnectorTypeSpec,
  SchemaFormValue,
} from "@/api/types";

import { stripDisplayName } from "../schemaUtils";
import { validateSchema } from "../schemaValidation";
import {
  fetchProjectDataTables,
  type ProjectDataTableSummary,
} from "@/modules/transforms/api";
import { useConnectorFormDefaults } from "./useConnectorFormDefaults";
import {
  accessWithinProject,
  filterConnectorTypes,
  connectorSetupStages,
  toSchemaDataTableOption,
} from "./helpers";
import { defineSourceText } from "@/lib/i18n";
import { hasChosenItems } from "./resourcePickers";
import { useFirecrawlQuerySuggestion } from "./useFirecrawlQuerySuggestion";
import { useSavedKeyChoice } from "./useSavedKeyChoice";
import {
  DATABASE_FIELDS,
  settleSelection,
  signInErrors,
  useDatabaseTables,
} from "./databaseTables";

export type {
  AddConnectorDialogProps,
  AddConnectorCreatePayload,
} from "./types";
import type { AddConnectorDialogProps } from "./types";

const EMPTY_INITIAL_CONFIG: SchemaFormValue = {};
const READ_ACTIONS = ["read"];

export function useConnectorSetup({
  projects,
  initialProjectId,
  initialConnectorType = null,
  initialAccountId,
  useApiKey = false,
  loginHint,
  brokenConnections = [],
  onRebound,
  initialConfig = EMPTY_INITIAL_CONFIG,
  mode = "pipeline_node",
  requiredActions = READ_ACTIONS,
  requireBackground = false,
  oauthNext,
  createConnector,
  onClose,
  onCreated,
}: AddConnectorDialogProps) {
  const [step, setStep] = useState(0);
  const { startFinishing, finishingConnectorId, completeFinishing } =
    useFinishingConnection(onCreated, onClose);
  const [access, setAccessRaw] = useState<ConnectionAccess>(() =>
    defaultConnectionAccess({ projectId: initialProjectId ?? projects[0]?.id ?? "", supportedActions: requiredActions, requiredActions }),
  );
  const customAccess = useRef(false);
  const setAccess = (next: ConnectionAccess) => {
    customAccess.current = true;
    setAccessRaw(next);
  };
  const [accountId, setAccountIdRaw] = useState("");
  const userPickedAccount = useRef(false);
  const setAccountId = (next: string) => {
    userPickedAccount.current = true;
    setAccountIdRaw(next);
  };
  const [rebindPending, setRebindPending] = useState(false);
  const [showErrors, setShowErrors] = useState(false);
  const [types, setTypes] = useState<ConnectorTypeSpec[] | null>(null);
  const [typesError, setTypesError] = useState<string | null>(null);
  const [selectedType, setSelectedType] = useState<string | null>(
    initialConnectorType,
  );
  const [search, setSearch] = useState<string>("");
  const [projectId, setProjectId] = useState<string>(
    initialProjectId ?? projects[0]?.id ?? "",
  );
  const [displayName, setDisplayName] = useState<string>("");
  const [config, setConfig] = useState<SchemaFormValue>(initialConfig);
  // The picker's "Sync everything" choice; an empty selection alone is not one.
  const [syncEverything, setSyncEverything] = useState(false);
  const [credentials, setCredentials] = useState<SchemaFormValue>({});
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [datatables, setDatatables] = useState<ProjectDataTableSummary[]>([]);
  const [datatablesLoading, setDatatablesLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    apiFetch<ConnectorTypeSpec[]>("/connectors/types")
      .then((data) => {
        if (cancelled) return;
        setTypes(data);
      })
      .catch((err) => {
        if (cancelled) return;
        setTypesError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load connector types"),
        );
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!initialConnectorType) return;
    setSelectedType(initialConnectorType);
  }, [initialConnectorType]);

  useEffect(() => {
    if (initialProjectId) {
      setProjectId(initialProjectId);
      return;
    }
    setProjectId((current) =>
      projects.some((project) => project.id === current)
        ? current
        : (projects[0]?.id ?? ""),
    );
  }, [initialProjectId, projects]);

  useEffect(() => {
    if (
      !projectId ||
      !["firecrawl", "rss_atom", "web_pages"].includes(selectedType ?? "")
    ) {
      setDatatables([]);
      return;
    }
    const controller = new AbortController();
    setDatatablesLoading(true);
    fetchProjectDataTables(projectId, controller.signal)
      .then((rows) => setDatatables(rows))
      .catch((err) => {
        if ((err as { name?: string }).name !== "AbortError") {
          setDatatables([]);
        }
      })
      .finally(() => setDatatablesLoading(false));
    return () => controller.abort();
  }, [projectId, selectedType]);

  const selectedSpec = useMemo(() => {
    const found =
      selectedType && types
        ? (types.find((t) => t.connector_type === selectedType) ?? null)
        : null;
    // Key mode walks the same steps as a key-only connector.
    return found && useApiKey && found.api_key_alternative
      ? { ...found, supports_oauth: false }
      : found;
  }, [types, selectedType, useApiKey]);
  const {
    accountOptions,
    setAccountOptions,
    policy,
    canShareTenant,
    supportedActions,
    connectionCheck,
    setRetry,
    oauthApp,
    canConfigureProvider,
  } = useConnectionOptions(
    projectId,
    selectedSpec,
    requiredActions,
    requireBackground,
  );
  const savedKey = useSavedKeyChoice(
    projectId,
    selectedSpec,
    accountOptions,
    connectionCheck === "ready",
  );
  const keyStaysInProject = Boolean(savedKey.reuseId && !savedKey.reusedAccount);
  const newKeyAccess = keyStaysInProject ? accessWithinProject(access, projectId) : access;
  const selectedConnectorType = selectedSpec?.connector_type ?? null;
  const selectedDisplayName = selectedSpec?.display_name ?? "";
  const { effectiveConfig, effectiveCredentials } = useConnectorFormDefaults(
    selectedSpec,
    config,
    credentials,
  );
  // Opened on an account connected a moment ago: start on choosing what to
  // bring in from it. Runs after the per-type reset below has cleared state.
  const openedAccount = useRef<string | null>(null);
  useEffect(() => {
    if (!initialAccountId || openedAccount.current === initialAccountId) return;
    const account = accountOptions.find((item) => item.id === initialAccountId);
    if (!account) return;
    openedAccount.current = initialAccountId;
    setAccountIdRaw(account.id);
    userPickedAccount.current = true;
    setConfig(account.resource_config ?? initialConfig);
    setSyncEverything(false);
    setStep(1);
  }, [accountOptions, initialAccountId, initialConfig]);

  // Apply connector-driven defaults whenever type/project/policy/actions load,
  // unless the user explicitly clicked "Change" and edited access.
  useEffect(() => {
    if (customAccess.current) return;
    setAccessRaw(
      defaultConnectionAccess({
        projectId,
        supportedActions,
        policy,
        requiredActions,
      }),
    );
  }, [projectId, supportedActions, policy, requiredActions]);

  // Pre-select the recommended active account on OAuth connectors unless the
  // user came to connect a different account (loginHint) or already picked one.
  useEffect(() => {
    if (
      !selectedSpec?.supports_oauth ||
      initialAccountId ||
      loginHint ||
      userPickedAccount.current
    )
      return;
    const matching = accountOptions.filter(
      (item) =>
        item.connector_type === selectedSpec.connector_type &&
        item.status === "active",
    );
    const active =
      matching.find((item) => !item.previous_provider_login) ?? matching[0];
    if (active) setAccountIdRaw(active.id);
  }, [accountOptions, initialAccountId, loginHint, selectedSpec]);

  const datatableOptions = useMemo(
    () => datatables.map(toSchemaDataTableOption),
    [datatables],
  );

  useEffect(() => {
    setConfig(initialConfig);
    setSyncEverything(false);
    setCredentials({});
    setStep(0);
    setShowErrors(false);
    setAccountIdRaw("");
    userPickedAccount.current = false;
    customAccess.current = false;
    setRebindPending(false);
    setAccessRaw(
      defaultConnectionAccess({
        projectId,
        supportedActions: requiredActions,
        requiredActions,
      }),
    );
    setSubmitError(null);
    if (selectedConnectorType) setDisplayName(selectedDisplayName);
  }, [
    initialConfig,
    requiredActions,
    selectedConnectorType,
    selectedDisplayName,
    projectId,
    mode,
  ]);

  useFirecrawlQuerySuggestion(
    selectedConnectorType,
    effectiveConfig,
    datatableOptions,
    setConfig,
  );

  const matchingBroken = useMemo(
    () =>
      selectedSpec
        ? brokenConnections.filter(
            (item) =>
              !item.connector_type ||
              item.connector_type === selectedSpec.connector_type,
          )
        : [],
    [brokenConnections, selectedSpec],
  );

  const {
    signingIn,
    rebinding,
    signInError,
    handleSignIn,
    cancelSignIn,
    rebindBroken: doRebindBroken,
  } = useOAuthAccountSignIn({
    projectId,
    selectedSpec,
    effectiveConfig,
    access,
    oauthNext,
    loginHint,
    brokenConnections: matchingBroken,
    setAccountOptions,
    onSignedIn: (connected, hasBroken) => {
      setAccountIdRaw(connected.id);
      // The sign-in can record part of what it reaches, such as a Slack workspace.
      setConfig((current) => ({ ...current, ...connected.resource_config }));
      userPickedAccount.current = true;
      setRebindPending(hasBroken);
      setStep(1);
    },
    onRebound,
    onClose,
  });

  const handleSubmit = async () => {
    if (!selectedSpec) return;
    setSubmitError(null);
    setSubmitting(true);
    try {
      const result = await submitConnectorSetup({
        selectedSpec,
        projectId,
        displayName,
        effectiveConfig,
        effectiveCredentials,
        accountId,
        accountOptions,
        reuseId: savedKey.reuseId,
        reusedAccount: savedKey.reusedAccount,
        newKeyAccess,
        requiredActions,
        requireBackground,
        datatableOptions,
        createConnector,
      });
      if (!result.ok) {
        setSubmitError(result.error);
        return;
      }
      if (selectedSpec.has_connection_setup) {
        startFinishing(result.created);
        return;
      }
      await onCreated(result.created);
      onClose();
    } finally {
      setSubmitting(false);
    }
  };

  const configErrors = useMemo(
    () =>
      selectedSpec
        ? validateSchema(
            stripDisplayName(selectedSpec.config_schema),
            effectiveConfig,
          )
        : {},
    [selectedSpec, effectiveConfig],
  );
  const credentialsErrors = useMemo(
    () =>
      selectedSpec
        ? selectedSpec.supports_oauth || accountId || savedKey.reuseId
          ? {}
          : validateSchema(
              selectedSpec.credentials_schema,
              effectiveCredentials,
            )
        : {},
    [selectedSpec, effectiveCredentials, accountId, savedKey.reuseId],
  );

  const ineligibleReason = useConnectorEligibility(selectedSpec, projectId);
  const { stages, titles, projectOwned } = connectorSetupStages(
    selectedSpec,
    accountId,
    effectiveCredentials,
    { reuseId: savedKey.reuseId, reusesAccount: Boolean(savedKey.reusedAccount) },
  );
  const stage = stages[Math.min(step, stages.length - 1)];
  const account = accountOptions.find((item) => item.id === accountId);
  const databaseTables = useDatabaseTables();
  const signInToDatabase = async () => {
    // A saved sign-in brings its own address; only the tables are chosen anew.
    const saved = savedKey.reusedSource?.config_json;
    const target = saved
      ? {
          ...effectiveConfig,
          ...Object.fromEntries(DATABASE_FIELDS.map((key) => [key, saved[key] ?? effectiveConfig[key]])),
        }
      : effectiveConfig;
    if (!saved && Object.keys(signInErrors(configErrors, credentialsErrors)).length) return;
    setSubmitError(null);
    const result = await databaseTables.load(
      projectId,
      target,
      String(effectiveCredentials.password ?? ""),
      savedKey.reuseId,
    );
    if ("error" in result) {
      setSubmitError(result.error);
      return;
    }
    setConfig(settleSelection(target, result.list));
    setShowErrors(false);
    setStep((current) => current + 1);
  };
  const advance = () => {
    setShowErrors(true);
    if (stage === "database") return void signInToDatabase();
    if (stage === "tables" && configErrors.tables) {
      setSubmitError(defineSourceText("Choose at least one table."));
      return;
    }
    if (stage === "account" && !accountId) return;
    if (stage === "source" && Object.keys(configErrors).length) return;
    if (
      stage === "source" &&
      account?.is_owner &&
      ["google_drive", "onedrive"].includes(
        selectedSpec?.connector_type ?? "",
      ) &&
      !syncEverything &&
      !hasChosenItems(selectedSpec?.connector_type ?? "", effectiveConfig)
    ) {
      setSubmitError(
        defineSourceText("Choose a folder or select everything in this drive."),
      );
      return;
    }
    setSubmitError(null);
    if (stage === "credentials" && Object.keys(credentialsErrors).length)
      return;
    setShowErrors(false);
    setStep((current) => current + 1);
  };
  const rebindBroken = () => doRebindBroken(accountId);

  return {
    step,
    setStep,
    access: newKeyAccess,
    setAccess,
    accountId,
    setAccountId,
    accountOptions,
    matchingBroken,
    rebindPending,
    rebinding,
    rebindBroken,
    dismissRebind: () => setRebindPending(false),
    canShareTenant: canShareTenant && !keyStaysInProject,
    accessProjects: keyStaysInProject
      ? projects.filter((project) => project.id === projectId)
      : projects,
    policy,
    supportedActions,
    connectionCheck,
    setRetry,
    oauthApp,
    canConfigureProvider,
    showErrors,
    setShowErrors,
    types,
    typesError,
    selectedSpec,
    setSelectedType,
    search,
    setSearch,
    projectId,
    setProjectId,
    displayName,
    setDisplayName,
    setConfig,
    syncEverything,
    setSyncEverything,
    setCredentials,
    savedKey,
    submitError: signInError ?? submitError,
    submitting: signingIn || submitting || databaseTables.loading,
    databaseTables: databaseTables.list,
    datatableOptions,
    datatablesLoading,
    effectiveConfig,
    effectiveCredentials,
    configErrors,
    credentialsErrors,
    filteredTypes: filterConnectorTypes(types, search),
    stages,
    projectOwned,
    finishingConnectorId,
    completeFinishing,
    ineligibleReason,
    stage,
    titles,
    account,
    advance,
    handleSubmit,
    handleSignIn,
    cancelSignIn,
  };
}
