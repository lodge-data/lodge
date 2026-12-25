import type { ModelDeployment, ModelServingProfile } from "./api";
import { formatMicroUsd } from "./format";

type Translate = (value: string) => string;

export interface DeploymentPresentationMessages {
  azureBilled: string;
  azureBilling: string;
  azureCouldNotAttributeCost: string;
  azureReconciliation: string;
  billedAfterDeploymentStops: string;
  costUnavailable: string;
  estimateUnavailable: string;
  lodgeEstimate: string;
  notEstimated: string;
  pending: string;
  reconciliationFailed: string;
  servingProfileUnavailable: string;
}

const englishMessages: DeploymentPresentationMessages = {
  azureBilled: "Azure billed",
  azureBilling: "Azure billing",
  azureCouldNotAttributeCost: "Azure could not attribute cost",
  azureReconciliation: "Azure reconciliation",
  billedAfterDeploymentStops: "Billed after deployment stops",
  costUnavailable: "Cost unavailable",
  estimateUnavailable: "Estimate unavailable",
  lodgeEstimate: "Lodge estimate",
  notEstimated: "Not estimated",
  pending: "Pending",
  reconciliationFailed: "Reconciliation failed",
  servingProfileUnavailable: "Serving profile unavailable",
};

export function deploymentPresentationMessages(
  i18nT: Translate,
): DeploymentPresentationMessages {
  return {
    azureBilled: i18nT("Azure billed"),
    azureBilling: i18nT("Azure billing"),
    azureCouldNotAttributeCost: i18nT("Azure could not attribute cost"),
    azureReconciliation: i18nT("Azure reconciliation"),
    billedAfterDeploymentStops: i18nT("Billed after deployment stops"),
    costUnavailable: i18nT("Cost unavailable"),
    estimateUnavailable: i18nT("Estimate unavailable"),
    lodgeEstimate: i18nT("Lodge estimate"),
    notEstimated: i18nT("Not estimated"),
    pending: i18nT("Pending"),
    reconciliationFailed: i18nT("Reconciliation failed"),
    servingProfileUnavailable: i18nT("Serving profile unavailable"),
  };
}

const ACTIVE_DEPLOYMENT_STATES = new Set([
  "queued",
  "provisioning",
  "ready",
  "stopping",
]);

export function deploymentHardware(
  deployment: ModelDeployment,
  profiles: ModelServingProfile[],
  messages: DeploymentPresentationMessages = englishMessages,
): { primary: string; secondary: string } {
  const profile = profiles.find(
    (candidate) => candidate.id === deployment.serving_profile_id,
  );
  if (!profile) {
    return {
      primary: messages.servingProfileUnavailable,
      secondary: `${deployment.provider} · ${deployment.region}`,
    };
  }
  return {
    primary: profile.display_name,
    secondary: `${profile.workload_profile_name} · ${profile.cpu_millicores / 1000} vCPU · ${Math.round(profile.memory_mib / 1024)} GiB`,
  };
}

export function deploymentCost(
  deployment: ModelDeployment,
  messages: DeploymentPresentationMessages = englishMessages,
): {
  primary: string;
  secondary: string;
} {
  if (deployment.actual_cost_microusd !== null) {
    return {
      primary: formatMicroUsd(
        deployment.actual_cost_microusd,
        deployment.cost_currency,
      ),
      secondary: messages.azureBilled,
    };
  }
  if (deployment.accrued_cost_microusd > 0) {
    return {
      primary: formatMicroUsd(
        deployment.accrued_cost_microusd,
        deployment.cost_currency,
      ),
      secondary: messages.lodgeEstimate,
    };
  }
  if (deployment.cost_reconciliation_status === "error") {
    return {
      primary: messages.reconciliationFailed,
      secondary: messages.azureBilling,
    };
  }
  if (deployment.cost_reconciliation_status === "unattributed") {
    return {
      primary: messages.costUnavailable,
      secondary: messages.azureCouldNotAttributeCost,
    };
  }
  if (ACTIVE_DEPLOYMENT_STATES.has(deployment.status)) {
    return {
      primary: messages.estimateUnavailable,
      secondary: messages.billedAfterDeploymentStops,
    };
  }
  return {
    primary: messages.pending,
    secondary: messages.azureReconciliation,
  };
}

export function requestCostCeiling(
  profile: ModelServingProfile | undefined,
  messages: DeploymentPresentationMessages = englishMessages,
): string {
  if (!profile) return "—";
  if (profile.request_cost_ceiling_microusd <= 0) {
    return messages.notEstimated;
  }
  return formatMicroUsd(profile.request_cost_ceiling_microusd);
}
