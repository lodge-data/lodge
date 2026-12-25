import type { OperationFormState } from "@/modules/admin/entityTypes/types";
import { defineSourceText, defineText, localizeText } from "@/lib/i18n";

export const ACTION_EXECUTION_ADAPTERS = [
  {
    value: "noop",
    label: "Lodge changes only",
    description: "Apply the object and relationship changes configured in this action.",
  },
  {
    value: "function",
    label: "Run a Function",
    description: "Run a governed Lodge Function with this object and the action inputs.",
    tooltip:
      "A Function is reusable code that performs a specific, repeatable task—such as calculating a value, transforming fields, or calling a service. Unlike an agent task, it follows the code you define instead of deciding what to do with AI. Lodge runs it in a governed sandbox and records the result with the action.",
  },
  {
    value: "agent_task",
    label: "Run an agent task",
    description: "Queue a cancellable agent task and show its progress with the action run.",
  },
  {
    value: "notification",
    label: "Notify a project member",
    description: "Create an in-app notification for a specific project member.",
  },
  {
    value: "email",
    label: "Send an email",
    description: "Send the approved action payload through a configured email provider.",
  },
  {
    value: "connector_write",
    label: defineText("Write to a connected app"),
    description: defineText(
      "Create, update, or remove a record in a connected app such as Slack, Asana, Google Sheets, HubSpot, or QuickBooks.",
    ),
  },
  {
    value: "webhook",
    label: "Call a webhook",
    description: "Deliver the action event to a governed webhook subscription.",
  },
  {
    value: "media_comparison",
    label: "Compare before and after media",
    description: "Queue a cancellable comparison of two project files.",
  },
  {
    value: "observation_identity_correction",
    label: "Correct observation identity",
    description: "Apply a governed correction to an asserted observation cohort.",
  },
  {
    value: "resource_task",
    label: "Assign operational resources",
    description: "Select capable operational objects and queue a governed resource task.",
  },
  {
    value: "route_planning",
    label: "Plan a route",
    description: "Queue route planning for resource and stop IDs supplied by action inputs.",
  },
] as const;

export function adapterLabel(value: string): string {
  return localizeText(
    ACTION_EXECUTION_ADAPTERS.find((adapter) => adapter.value === value)?.label ?? value,
  );
}

export function adapterConfigurationError(form: OperationFormState): string | null {
  const config = form.adapterConfig;
  switch (form.executionAdapter) {
    case "function":
      return required(config.function_id, "Choose the Function this action should run.");
    case "agent_task":
      return required(config.agent_task_id, "Choose the agent task this action should run.");
    case "notification":
      return required(config.user_id, "Choose the project member to notify.");
    case "connector_write":
      return required(config.connector_id, "Choose a connection.")
        ?? required(config.record_type, "Choose a record type.")
        ?? required(config.operation, "Choose create or update.");
    case "webhook":
      return required(config.webhook_subscription_id, "Choose the webhook subscription to call.");
    case "media_comparison":
      return (
        required(config.before_file_id, "Choose the before file.") ??
        required(config.after_file_id, "Choose the after file.")
      );
    case "resource_task": {
      const roles = Array.isArray(config.roles) ? config.roles : [];
      if (!roles.length) return "Add at least one resource role.";
      for (const role of roles) {
        if (!isRecord(role) || !text(role.name)) return "Give every resource role a name.";
        const selector = isRecord(role.selector) ? role.selector : {};
        if (!Array.isArray(selector.entity_types) || !selector.entity_types.length) {
          return "Choose at least one object type for every resource role.";
        }
        if (!text(selector.capability_property)) {
          return "Choose the property that stores resource capabilities.";
        }
        if (!Array.isArray(selector.required_capabilities) || !selector.required_capabilities.length) {
          return "Add at least one required capability for every resource role.";
        }
      }
      return null;
    }
    case "route_planning":
      return (
        required(config.resource_entity_ids_parameter, "Choose the input containing resource IDs.") ??
        required(config.stop_entity_ids_parameter, "Choose the input containing stop IDs.")
      );
    case "email": {
      const from = text(config.from_address);
      const reply = text(config.reply_to);
      if (from && !from.includes("@")) return "Enter a valid sender email address.";
      if (reply && !reply.includes("@")) return "Enter a valid reply-to email address.";
      return null;
    }
    default:
      return null;
  }
}

export function adapterConfigurationSummary(
  form: OperationFormState,
  appNames: Record<string, string> = {},
  recordLabel?: string,
): string {
  const config = form.adapterConfig;
  switch (form.executionAdapter) {
    case "function":
      return `Function ${text(config.function_id)}`;
    case "agent_task":
      return `Agent task ${text(config.agent_task_id)}`;
    case "notification":
      return `Project member ${text(config.user_id)}`;
    case "connector_write":
      return defineSourceText("{app} {operation} {recordType}", {
        app: appNames[text(config.connector_type)] ?? text(config.connector_type),
        operation: text(config.operation),
        recordType: recordLabel || text(config.record_type),
      });
    case "webhook":
      return `Webhook ${text(config.webhook_subscription_id)}`;
    case "email":
      return `${text(config.provider) || "Configured default"} email provider`;
    case "media_comparison":
      return `Before ${text(config.before_file_id)}; after ${text(config.after_file_id)}`;
    case "observation_identity_correction":
      return "Observation cohort supplied when the action runs";
    case "resource_task":
      return `${Array.isArray(config.roles) ? config.roles.length : 0} resource role(s)`;
    case "route_planning":
      return `${text(config.profile) || "delivery"} route using action inputs`;
    default:
      return "No external execution";
  }
}

function required(value: unknown, message: string): string | null {
  return text(value) ? null : message;
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}
