import type { ConnectorLogoSpec } from "./connectorLogoTypes";
import { defineText } from "@/lib/i18n";

export const CORE_CONNECTOR_LOGOS: Record<string, ConnectorLogoSpec> = {
  machine_telemetry: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Machine telemetry"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0F766E" />
        <path
          d="M5 17h5l2.5-6 4 11 3-8 2 3H27"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="2.2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </>
    ),
  },
  jira: {
    kind: "image",
    label: defineText("Jira Cloud"),
    src: "/connector-logos/jira.svg",
  },
  asana: {
    kind: "image",
    label: defineText("Asana"),
    src: "/connector-logos/asana.svg",
  },
  slack: {
    kind: "image",
    label: defineText("Slack"),
    src: "/connector-logos/slack.png",
  },
  hubspot: {
    kind: "image",
    label: defineText("HubSpot"),
    src: "/connector-logos/hubspot.png",
  },
  salesloft: {
    kind: "image",
    label: defineText("Salesloft"),
    src: "/connector-logos/salesloft.svg",
  },
  zoominfo: {
    kind: "image",
    label: defineText("ZoomInfo"),
    src: "/connector-logos/zoominfo.svg",
  },
  epicor: {
    kind: "image",
    label: defineText("Epicor"),
    src: "/connector-logos/epicor.png",
  },
  paperless_parts: {
    kind: "image",
    label: defineText("Paperless Parts"),
    src: "/connector-logos/paperless-parts.png",
  },
  azure_blob: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Azure Blob Storage"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0078D4" />
        <path
          d="M9 21.5 15 7h5l3 14.5h-4l-.6-3.3h-5.5l-1.3 3.3H9Zm5.2-6.7h3.6l-1-5.2-2.6 5.2Z"
          fill="#FFFFFF"
        />
      </>
    ),
  },
  http_dataset: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("HTTP Dataset"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#334155" />
        <path
          d="M8 10h16v12H8z"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="1.8"
        />
        <path d="M8 14h16M13 14v8M19 14v8" stroke="#FFFFFF" strokeWidth="1.3" />
      </>
    ),
  },
  web_pages: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Web Pages"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#18181B" />
        <circle
          cx="16"
          cy="16"
          r="9"
          fill="none"
          stroke="#FAFAFA"
          strokeWidth="1.8"
        />
        <path
          d="M7 16h18M16 7c3 3.2 4.2 6.2 4.2 9S19 21.8 16 25M16 7c-3 3.2-4.2 6.2-4.2 9S13 21.8 16 25"
          fill="none"
          stroke="#FAFAFA"
          strokeWidth="1.4"
        />
      </>
    ),
  },
  openalex: {
    kind: "image",
    label: defineText("OpenAlex"),
    src: "/connector-logos/openalex.svg",
  },
  openfda: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("openFDA"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0B3D91" />
        <path d="M7 9h18v14H7z" fill="#FFFFFF" />
        <path
          d="M10 13h5M10 16h4M10 19h5"
          stroke="#0B3D91"
          strokeWidth="1.4"
          strokeLinecap="round"
        />
        <path
          d="M18 19V13h4M18 16h3.5"
          stroke="#0B3D91"
          strokeWidth="1.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </>
    ),
  },
  arxiv: {
    kind: "image",
    label: defineText("arXiv"),
    src: "/connector-logos/arxiv.svg",
  },
  airtable: {
    kind: "image",
    label: defineText("Airtable"),
    src: "/connector-logos/airtable.svg",
  },
  bluesky: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Bluesky"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#1083FE" />
        <path
          d="M16 22.5c-2.5-4-7-7-7-11.5 0-2 1.5-3 3-3 2 0 4 2 4 5 0-3 2-5 4-5 1.5 0 3 1 3 3 0 4.5-4.5 7.5-7 11.5z"
          fill="#FFFFFF"
        />
      </>
    ),
  },
  coinbase_market_data: {
    kind: "image",
    label: defineText("Coinbase Market Data"),
    src: "/connector-logos/coinbase.svg",
  },
  meta_ads: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Meta Ads"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0668E1" />
        <path
          d="M7.5 20.5c0-4.2 2.4-9 5.3-9 2 0 3.4 2.2 4.4 4.2 1.1-2 2.6-4.2 4.5-4.2 2.9 0 4.8 4.8 4.8 9 0 2-1.1 3-2.5 3-1.8 0-3-1.8-4.8-5l-1.5-2.6-1.4 2.6c-1.8 3.2-3.1 5-5.3 5-2 0-3.5-1.1-3.5-3Z"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="2.1"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </>
    ),
  },
  erpnext: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("ERPNext"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0089FF" />
        <path
          d="M11 9.5h10M11 16h8M11 22.5h10M11 9.5v13"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="2.6"
          strokeLinecap="round"
        />
      </>
    ),
  },
  wix: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Wix Stores"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#111111" />
        <path
          d="M6 11.5 8.5 20.5 11 13.5 13.5 20.5 16 11.5M18.5 11.5v9M21.5 11.5 26 20.5M26 11.5l-4.5 9"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </>
    ),
  },
  managed_postgres: {
    kind: "image",
    label: defineText("PostgreSQL"),
    src: "/connector-logos/postgresql.svg",
  },
  azure_sql: { kind: "plug", label: defineText("Azure SQL Database") },
  bigquery: { kind: "plug", label: defineText("Google BigQuery") },
  cosmos_db: { kind: "plug", label: defineText("Azure Cosmos DB for NoSQL") },
  databricks: { kind: "plug", label: defineText("Databricks SQL") },
  dynamodb: { kind: "plug", label: defineText("Amazon DynamoDB") },
  managed_mysql: { kind: "plug", label: defineText("Managed MySQL") },
  netsuite: { kind: "plug", label: defineText("NetSuite") },
  oracle_fusion: { kind: "plug", label: defineText("Oracle Fusion Cloud ERP") },
  quo: { kind: "plug", label: defineText("Quo") },
  redshift: { kind: "plug", label: defineText("Amazon Redshift") },
  salesforce: { kind: "plug", label: defineText("Salesforce") },
  sap_s4hana: { kind: "plug", label: defineText("SAP S/4HANA Cloud") },
  servicenow: { kind: "plug", label: defineText("ServiceNow") },
  snowflake: { kind: "plug", label: defineText("Snowflake") },
  workday: { kind: "plug", label: defineText("Workday") },
};
