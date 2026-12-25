import { useEffect, useMemo, useState, type Dispatch, type SetStateAction } from "react";
import { IconInfoCircle } from "@tabler/icons-react";

import { apiFetch } from "@/api/client";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { Subscription } from "@/modules/admin/AdminWebhooksComponents";
import type { EntityType, OperationFormState } from "@/modules/admin/entityTypes/types";
import { listMembers, type ProjectMember } from "@/modules/members/api";
import { ConnectorWriteTarget } from "@/modules/connections/ConnectorWriteTarget";
import { ActionApprovalBoundary } from "./ActionApprovalBoundary";
import { AgentTaskPicker } from "@/modules/pipelines/inspectors/AgentTaskPicker";
import { FunctionPicker } from "@/modules/pipelines/inspectors/FunctionPicker";
import { cn } from "@/lib/utils";
import { defineSourceText, localizeText } from "@/lib/i18n";
import {
  ACTION_EXECUTION_ADAPTERS,
  adapterConfigurationError,
} from "./ActionExecutionAdapterModel";

type Props = {
  projectId: string;
  /** The action being edited, when it already exists. Lets execution-target
   * pickers fall back to a read-only view for a caller who can read this
   * action but cannot manage functions or agent tasks. */
  operationTypeId?: string;
  entityTypes: EntityType[];
  form: OperationFormState;
  onFormChange: Dispatch<SetStateAction<OperationFormState>>;
};

export function ActionExecutionStep({
  projectId,
  operationTypeId,
  entityTypes,
  form,
  onFormChange,
}: Props) {
  const [members, setMembers] = useState<ProjectMember[]>([]);
  const [webhooks, setWebhooks] = useState<Subscription[]>([]);
  const [lookupError, setLookupError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    Promise.allSettled([
      listMembers(projectId).then((result) => result.members),
      apiFetch<Subscription[]>(
        `/webhook-subscriptions?project_id=${encodeURIComponent(projectId)}&enabled_only=true`,
      ),
    ])
      .then(([memberResult, webhookResult]) => {
        if (!active) return;
        if (memberResult.status === "fulfilled") {
          setMembers(memberResult.value);
        }
        if (webhookResult.status === "fulfilled") {
          setWebhooks(webhookResult.value.filter((webhook) => webhook.enabled));
        }
        const failures = [memberResult, webhookResult].filter(
          (result) => result.status === "rejected",
        );
        setLookupError(
          failures.length
            ? "Some project execution targets are unavailable to this account."
            : null,
        );
      });
    return () => {
      active = false;
    };
  }, [projectId]);

  const error = adapterConfigurationError(form);

  function chooseAdapter(executionAdapter: string) {
    onFormChange((current) => ({
      ...current,
      executionAdapter,
      adapterConfig: defaultConfig(executionAdapter, current.adapterConfig),
    }));
  }

  function setConfig(key: string, value: unknown) {
    onFormChange((current) => ({
      ...current,
      adapterConfig: { ...current.adapterConfig, [key]: value },
    }));
  }

  return (
    <div className="space-y-5">
      <div>
        <h3 className="text-base font-semibold">What should this action execute?</h3>
        <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
          Choose the real governed capability Lodge should invoke. Object and relationship
          changes configured earlier still run with it.
        </p>
      </div>

      <fieldset>
        <legend className="text-sm font-medium">Execution target</legend>
        <div className="mt-2 grid grid-cols-1 border border-border md:grid-cols-2">
          {ACTION_EXECUTION_ADAPTERS.map((adapter) => (
            <label
              key={adapter.value}
              className={cn(
                "flex cursor-pointer gap-3 border-b border-border px-3 py-3 md:odd:border-r",
                form.executionAdapter === adapter.value && "bg-surface-selected",
              )}
            >
              <input
                type="radio"
                name="action-adapter"
                className="mt-1 accent-primary"
                checked={form.executionAdapter === adapter.value}
                onChange={() => chooseAdapter(adapter.value)}
              />
              <span className="min-w-0">
                <span className="flex items-center gap-1.5 text-sm font-medium">
                  {localizeText(adapter.label)}
                  {"tooltip" in adapter ? (
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <span
                          role="button"
                          tabIndex={0}
                          aria-label={defineSourceText("About {label}", {
                            label: localizeText(adapter.label),
                          })}
                          className="inline-flex shrink-0 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                          onClick={(event) => event.preventDefault()}
                        >
                          <IconInfoCircle className="size-3.5" aria-hidden="true" />
                        </span>
                      </TooltipTrigger>
                      <TooltipContent className="max-w-xs">
                        {adapter.tooltip}
                      </TooltipContent>
                    </Tooltip>
                  ) : null}
                </span>
                <span className="block text-xs text-muted-foreground">{localizeText(adapter.description)}</span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>

      <AdapterConfiguration
        projectId={projectId}
        operationTypeId={operationTypeId}
        entityTypes={entityTypes}
        form={form}
        members={members}
        webhooks={webhooks}
        lookupError={lookupError}
        setConfig={setConfig}
      />

      {error ? (
        <p role="alert" className="border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive">
          {error}
        </p>
      ) : null}

      <ActionApprovalBoundary key={projectId} projectId={projectId} form={form} onFormChange={onFormChange} />
    </div>
  );
}

function AdapterConfiguration({
  projectId,
  operationTypeId,
  entityTypes,
  form,
  members,
  webhooks,
  lookupError,
  setConfig,
}: {
  projectId: string;
  operationTypeId?: string;
  entityTypes: EntityType[];
  form: OperationFormState;
  members: ProjectMember[];
  webhooks: Subscription[];
  lookupError: string | null;
  setConfig: (key: string, value: unknown) => void;
}) {
  const config = form.adapterConfig;
  if (form.executionAdapter === "noop" || form.executionAdapter === "observation_identity_correction") {
    return null;
  }

  return (
    <fieldset className="border border-border p-3">
      <legend className="px-1 text-sm font-medium">Configure this target</legend>
      {form.executionAdapter === "connector_write" ? (
        <ConnectorWriteTarget
          projectId={projectId}
          config={form.adapterConfig}
          setConfig={setConfig}
          inputNames={form.inputs.map((input) => input.name).filter(Boolean)}
        />
      ) : null}

      {form.executionAdapter === "function" ? (
        <FunctionPicker
          projectId={projectId}
          operationTypeId={operationTypeId}
          value={config.function_id}
          onChange={(value) => setConfig("function_id", value)}
        />
      ) : null}
      {form.executionAdapter === "agent_task" ? (
        <AgentTaskPicker
          projectId={projectId}
          operationTypeId={operationTypeId}
          operationParameters={form.inputs}
          value={config.agent_task_id}
          onChange={(value) => setConfig("agent_task_id", value)}
        />
      ) : null}
      {form.executionAdapter === "notification" ? (
        <LabeledSelect
          label="Project member"
          value={stringValue(config.user_id)}
          onChange={(value) => setConfig("user_id", value)}
          options={members.map((member) => ({
            value: member.user_id,
            label: member.display_name || member.email || member.user_id,
          }))}
          placeholder="Choose who should be notified"
        />
      ) : null}
      {form.executionAdapter === "webhook" ? (
        <LabeledSelect
          label="Webhook subscription"
          value={stringValue(config.webhook_subscription_id)}
          onChange={(value) => setConfig("webhook_subscription_id", value)}
          options={webhooks.map((webhook) => ({ value: webhook.id, label: webhook.name }))}
          placeholder="Choose a configured webhook"
        />
      ) : null}
      {form.executionAdapter === "email" ? (
        <EmailConfiguration config={config} setConfig={setConfig} />
      ) : null}
      {form.executionAdapter === "media_comparison" ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <LabeledInput label="Before file ID" value={stringValue(config.before_file_id)} onChange={(value) => setConfig("before_file_id", value)} />
          <LabeledInput label="After file ID" value={stringValue(config.after_file_id)} onChange={(value) => setConfig("after_file_id", value)} />
        </div>
      ) : null}
      {form.executionAdapter === "resource_task" ? (
        <ResourceRoleConfiguration entityTypes={entityTypes} config={config} setConfig={setConfig} />
      ) : null}
      {form.executionAdapter === "route_planning" ? (
        <RouteConfiguration form={form} setConfig={setConfig} />
      ) : null}
      {lookupError && ["notification", "webhook"].includes(form.executionAdapter) ? (
        <p className="mt-2 text-xs text-destructive">{lookupError}</p>
      ) : null}
    </fieldset>
  );
}

function EmailConfiguration({ config, setConfig }: { config: Record<string, unknown>; setConfig: (key: string, value: unknown) => void }) {
  return (
    <div className="space-y-3">
      <LabeledSelect
        label="Email provider"
        value={stringValue(config.provider)}
        onChange={(value) => setConfig("provider", value)}
        options={[
          { value: "resend", label: "Resend" },
          { value: "gmail", label: "Gmail" },
          { value: "smtp", label: "SMTP" },
        ]}
        placeholder="Use the configured default"
      />
      <div className="grid gap-3 sm:grid-cols-2">
        <LabeledInput label="From address (optional)" value={stringValue(config.from_address)} onChange={(value) => setConfig("from_address", value)} />
        <LabeledInput label="Reply-to address (optional)" value={stringValue(config.reply_to)} onChange={(value) => setConfig("reply_to", value)} />
      </div>
      <p className="text-xs text-muted-foreground">
        Recipients, subject, and body come from action inputs or the target object's email fields and remain visible at approval.
      </p>
    </div>
  );
}

function ResourceRoleConfiguration({ entityTypes, config, setConfig }: { entityTypes: EntityType[]; config: Record<string, unknown>; setConfig: (key: string, value: unknown) => void }) {
  const role = useMemo(() => resourceRole(config), [config]);
  const selector = role.selector as Record<string, unknown>;
  const selectedTypes = Array.isArray(selector.entity_types) ? selector.entity_types.filter((item): item is string => typeof item === "string") : [];
  const update = (next: Record<string, unknown>) => setConfig("roles", [{ ...role, ...next }]);
  const updateSelector = (next: Record<string, unknown>) => update({ selector: { ...selector, ...next } });
  return (
    <div className="space-y-3">
      <LabeledInput label="Resource role" value={stringValue(role.name)} onChange={(value) => update({ name: value })} />
      <div>
        <span className="text-xs font-medium">Eligible object types</span>
        <div className="mt-1 grid grid-cols-2 border border-border">
          {entityTypes.filter((type) => type.stratum === "operational").map((type) => (
            <label key={type.name} className="flex gap-2 border-b border-border px-2 py-2 text-xs odd:border-r">
              <input type="checkbox" checked={selectedTypes.includes(type.name)} onChange={() => updateSelector({ entity_types: selectedTypes.includes(type.name) ? selectedTypes.filter((name) => name !== type.name) : [...selectedTypes, type.name] })} />
              {type.display_name}
            </label>
          ))}
        </div>
      </div>
      <div className="grid gap-3 sm:grid-cols-[1fr_1fr_7rem]">
        <LabeledInput label="Capability property" value={stringValue(selector.capability_property)} onChange={(value) => updateSelector({ capability_property: value })} placeholder="capabilities" />
        <LabeledInput label="Required capabilities" value={stringList(selector.required_capabilities)} onChange={(value) => updateSelector({ required_capabilities: commaList(value) })} placeholder="drive, refrigerated" />
        <LabeledInput label="Count" type="number" value={String(selector.count ?? 1)} onChange={(value) => updateSelector({ count: Math.max(1, Math.min(32, Number(value) || 1)) })} />
      </div>
    </div>
  );
}

function RouteConfiguration({ form, setConfig }: { form: OperationFormState; setConfig: (key: string, value: unknown) => void }) {
  const inputOptions = form.inputs.map((input) => ({ value: input.name, label: input.label || input.name }));
  return (
    <div className="grid gap-3 sm:grid-cols-3">
      <LabeledSelect label="Resource ID input" value={stringValue(form.adapterConfig.resource_entity_ids_parameter)} onChange={(value) => setConfig("resource_entity_ids_parameter", value)} options={inputOptions} placeholder="Choose an action input" />
      <LabeledSelect label="Stop ID input" value={stringValue(form.adapterConfig.stop_entity_ids_parameter)} onChange={(value) => setConfig("stop_entity_ids_parameter", value)} options={inputOptions} placeholder="Choose an action input" />
      <LabeledSelect label="Route profile" value={stringValue(form.adapterConfig.profile) || "delivery"} onChange={(value) => setConfig("profile", value)} options={[{ value: "delivery", label: "Delivery" }, { value: "sales", label: "Sales" }]} placeholder="Choose a profile" />
    </div>
  );
}

function LabeledInput({ label, value, onChange, placeholder, type = "text" }: { label: string; value: string; onChange: (value: string) => void; placeholder?: string; type?: string }) {
  return <label className="block"><span className="text-xs font-medium">{label}</span><input type={type} className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm" value={value} placeholder={placeholder} onChange={(event) => onChange(event.target.value)} /></label>;
}

function LabeledSelect({ label, value, onChange, options, placeholder }: { label: string; value: string; onChange: (value: string) => void; options: Array<{ value: string; label: string }>; placeholder: string }) {
  return <label className="block"><span className="text-xs font-medium">{label}</span><select className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm" value={value} onChange={(event) => onChange(event.target.value)}><option value="">{placeholder}</option>{options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label>;
}

function defaultConfig(adapter: string, current: Record<string, unknown>): Record<string, unknown> {
  if (adapter === "resource_task") return { roles: [resourceRole(current)] };
  if (adapter === "route_planning") return { profile: "delivery" };
  return {};
}

function resourceRole(config: Record<string, unknown>): Record<string, unknown> {
  const roles = Array.isArray(config.roles) ? config.roles : [];
  const existing = roles[0];
  if (existing && typeof existing === "object" && !Array.isArray(existing)) return existing as Record<string, unknown>;
  return { name: "resource", selector: { entity_types: [], capability_property: "capabilities", required_capabilities: [], count: 1 } };
}

function stringValue(value: unknown): string { return typeof value === "string" ? value : ""; }
function stringList(value: unknown): string { return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string").join(", ") : ""; }
function commaList(value: string): string[] { return value.split(",").map((item) => item.trim()).filter(Boolean); }
