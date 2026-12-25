import type { SurfaceSlo } from "./AdminSLOComponents";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

interface SurfaceGuidance {
  title: LocalizedText;
  detail: LocalizedText;
  actionLabel: LocalizedText;
  href: string;
}

export function isIdleSurface(surface: SurfaceSlo): boolean {
  if (!surface.available || surface.status !== "unknown") return false;
  if (surface.surface === "ingestion") {
    return surface.measured === "no terminal documents";
  }
  if (surface.surface === "jobs") {
    return surface.measured.startsWith("no terminal jobs");
  }
  if (surface.surface === "realtime" || surface.surface === "api") {
    return surface.measured === "0";
  }
  return false;
}

export function surfaceGuidance(surface: SurfaceSlo): SurfaceGuidance {
  if (surface.status === "ok") {
    return {
      title: defineText("No action needed"),
      detail: defineText(
        "This surface is currently meeting the tracked target.",
      ),
      actionLabel: defineText("Open surface"),
      href: surfaceHref(surface.surface),
    };
  }

  if (surface.surface === "realtime") {
    return isIdleSurface(surface)
      ? {
          title: defineText("No recent collaboration"),
          detail: defineText(
            "No realtime collaboration session opened in this window. That is normal for an idle workspace; open Realtime only if users expected collaboration to be active.",
          ),
          actionLabel: defineText("Open Realtime"),
          href: "/admin/realtime",
        }
      : {
          title: defineText("Check collaboration health"),
          detail: defineText(
            "Open Realtime to confirm the service is reachable and see whether users are actively connected.",
          ),
          actionLabel: defineText("Open Realtime"),
          href: "/admin/realtime",
        };
  }

  if (surface.surface === "api") {
    return isIdleSurface(surface)
      ? {
          title: defineText("No recent API traffic"),
          detail: defineText(
            "No API requests were recorded in this window. That can simply mean the deployment was idle; open Usage if traffic was expected.",
          ),
          actionLabel: defineText("Open Usage"),
          href: "/admin/usage",
        }
      : {
          title: defineText("Confirm usage tracking"),
          detail: defineText(
            "Open Usage to confirm requests are being recorded and inspect active callers.",
          ),
          actionLabel: defineText("Open Usage"),
          href: "/admin/usage",
        };
  }

  if (surface.surface === "api_latency") {
    return {
      title: defineText("Connect latency monitoring"),
      detail: defineText(
        "Open Observability to connect the metrics source used for latency dashboards and alerting.",
      ),
      actionLabel: defineText("Open Observability"),
      href: "/admin/observability",
    };
  }
  if (surface.surface === "search") {
    return {
      title: defineText("Check search operations"),
      detail: defineText(
        "Open Search to inspect indexing health and run maintenance actions.",
      ),
      actionLabel: defineText("Open Search"),
      href: "/admin/search",
    };
  }
  if (surface.surface === "ingestion") {
    return isIdleSurface(surface)
      ? {
          title: defineText("No recent completed ingestion"),
          detail: defineText(
            "No documents completed ingestion in this window. That is fine when no one uploaded or synced documents recently.",
          ),
          actionLabel: defineText("Open Asset Health"),
          href: "/admin/asset-health",
        }
      : {
          title: defineText("Review ingestion health"),
          detail: defineText(
            "Open Asset Health to find failed or incomplete assets and queue repairs.",
          ),
          actionLabel: defineText("Open Asset Health"),
          href: "/admin/asset-health",
        };
  }
  if (surface.surface === "jobs") {
    return isIdleSurface(surface)
      ? {
          title: defineText("No recent completed pipeline jobs"),
          detail: defineText(
            "No pipeline jobs completed in this window. That is normal when no workflows were triggered recently.",
          ),
          actionLabel: defineText("Open Observability"),
          href: "/admin/observability",
        }
      : {
          title: defineText("Review pipeline runs"),
          detail: defineText(
            "Inspect failed or long-running runs from the affected project's pipeline workspace; Observability links the deployment-level traces and metrics.",
          ),
          actionLabel: defineText("Open Observability"),
          href: "/admin/observability",
        };
  }

  return {
    title: defineText("Review this surface"),
    detail: defineText(
      "Open Observability for deployment traces, metrics, and linked monitoring dashboards.",
    ),
    actionLabel: defineText("Open Observability"),
    href: "/admin/observability",
  };
}

function surfaceHref(surface: string): string {
  if (surface === "realtime") return "/admin/realtime";
  if (surface === "api") return "/admin/usage";
  if (surface === "api_latency") return "/admin/observability";
  if (surface === "search") return "/admin/search";
  if (surface === "ingestion") return "/admin/asset-health";
  return "/admin/observability";
}
