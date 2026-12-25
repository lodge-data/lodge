import { defineText } from "@/lib/i18n";

/** ``billingUnit`` is the quantity an overage price is quoted per; mirrors
 *  backend ``metering/policy.py`` ``BILLING_UNITS``. */

export const RESOURCE_METRICS = [
  {
    metric: "storage_bytes",
    label: defineText("Blob and warehouse storage (GiB)"),
    unit: 1024 ** 3,
    billingUnit: defineText("GiB-month"),
  },
  {
    metric: "database_bytes",
    label: defineText("PostgreSQL storage (GiB)"),
    unit: 1024 ** 3,
    billingUnit: defineText("GiB-month"),
  },
  {
    metric: "realtime_messages",
    label: defineText("Collaboration messages"),
    unit: 1,
    billingUnit: defineText("100,000 messages"),
  },
  {
    metric: "realtime_connection_ms",
    label: defineText("Collaboration connection hours"),
    unit: 3600000,
    billingUnit: defineText("connection-hour"),
  },
  {
    metric: "api_calls",
    label: defineText("API requests"),
    unit: 1,
    billingUnit: defineText("1,000 requests"),
  },
  {
    metric: "compute_ms",
    label: defineText("Compute (vCPU-seconds)"),
    unit: 1000,
    billingUnit: defineText("vCPU-hour"),
  },
  {
    metric: "cpu_ms",
    label: defineText("Worker CPU seconds"),
    unit: 1000,
    billingUnit: defineText("CPU-hour"),
  },
  {
    metric: "storage_operations",
    label: defineText("Storage operations"),
    unit: 1,
    billingUnit: defineText("100,000 operations"),
  },
  {
    metric: "external_provider_requests",
    label: defineText("External provider operations"),
    unit: 1,
    billingUnit: defineText("1,000 requests"),
  },
  {
    metric: "egress_bytes",
    label: defineText("API response transfer (GiB)"),
    unit: 1024 ** 3,
    billingUnit: defineText("GiB transferred"),
  },
] as const;

export const CAPACITY_METRICS = new Set(["storage_bytes", "database_bytes"]);
