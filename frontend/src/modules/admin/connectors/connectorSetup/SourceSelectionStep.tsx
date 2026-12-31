import { defineSourceText } from "@/lib/i18n";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { SchemaForm, type SchemaFormDataTableOption } from "../SchemaForm";
import { ReachPicker } from "./ReachPicker";
import { ResourceBrowser } from "./ResourceBrowser";
import { RESOURCE_PICKERS, pickerFields as fieldsForPicker } from "./resourcePickers";
import { stripDisplayName } from "../schemaUtils";

const ESSENTIAL: Record<string, string[]> = {
  airtable: ["base_ids"],
  arxiv: ["query", "category", "from_year", "to_year"],
  azure_blob: ["account_url", "container", "prefix"],
  bluesky: ["handles"],
  clinicaltrials_gov: ["query_term"],
  coinbase_market_data: ["product_ids"],
  coingecko: ["coin_ids", "vs_currency"],
  college_basketball_data: ["streams", "season", "year", "team", "conference"],
  college_football_data: ["streams", "year", "team", "conference"],
  courtlistener_recap: [
    "resource",
    "court_id",
    "docket_id",
    "docket_number",
    "case_name",
  ],
  docusign: ["start_date", "webhook_enabled"],
  dropbox_sign: ["webhook_enabled", "test_mode"],
  firecrawl: [
    "operation",
    "seed_mode",
    "seed_items",
    "seed_datatable_id",
    "seed_column",
    "query_template",
    "extraction_schema",
    "extraction_prompt",
  ],
  fred: ["series_ids"],
  gdelt: ["queries"],
  erpnext: ["site_url", "record_types"],
  github: ["repos"],
  gmail: ["query", "label_ids"],
  google_calendar: ["calendar_ids"],
  google_drive: ["drive_id", "folder_id"],
  hackernews: ["streams"],
  hubspot: ["objects"],
  http_dataset: [
    "dataset_url",
    "data_format",
    "output_table_name",
    "primary_key",
    "auth_type",
  ],
  hyperliquid_market_data: ["symbols"],
  icloud_contacts: ["addressbook_name"],
  lodge_project_assets: ["query_terms", "lookback_days"],
  lodge_project_operations: ["lookback_days"],
  meta_ads: ["ad_account_id", "objects", "insights_lookback_days"],
  notion: ["start_date"],
  nws: ["states"],
  onedrive: ["drive_id", "folder_id"],
  openalex: ["query", "from_year", "to_year"],
  openfda: ["drugs"],
  postgres_readonly: ["host", "database", "username", "schema", "tables"],
  quickbooks: ["entities"],
  reddit: ["subreddits", "sort"],
  rss_atom: ["seed_mode", "feed_urls", "seed_datatable_id", "seed_url_column"],
  s3: ["bucket", "region", "prefix"],
  salesloft: ["objects"],
  sec_edgar: ["ciks", "filing_types"],
  sysml_v2: ["base_url", "project_id", "commit_id", "file_asset_id"],
  usgs_earthquakes: ["feed"],
  web_pages: ["seed_mode", "seed_urls", "seed_datatable_id", "seed_column"],
  wikidata: ["query"],
  wix: ["site_id", "objects"],
  yahoo_finance: ["tickers", "range", "interval"],
  yahoo_finance_live_market_data: ["symbols"],
  zoominfo: ["searches", "max_enrich_per_run"],
};

/** What signing in records itself, so nobody has to find and type it. */
const RECORDED_BY_SIGN_IN: Record<string, string[]> = { slack: ["workspace_id"] };

export function SourceSelectionStep({
  spec,
  accountId,
  projectId,
  canBrowse,
  reach,
  reachOwner,
  value,
  onChange,
  everything,
  onEverythingChange,
  errors,
  datatableOptions,
  datatablesLoading,
  fixed = [],
}: {
  spec: ConnectorTypeSpec;
  accountId?: string;
  projectId: string;
  canBrowse: boolean;
  /** The login's reach, for choosing part of it when not its owner. */
  reach?: SchemaFormValue;
  /** Whose login it is, when not the person setting up. */
  reachOwner?: string | null;
  value: SchemaFormValue;
  onChange: (value: SchemaFormValue) => void;
  everything?: boolean;
  onEverythingChange?: (everything: boolean) => void;
  errors: Record<string, string>;
  datatableOptions: SchemaFormDataTableOption[];
  datatablesLoading: boolean;
  /** Settings that belong to the sign-in, left out when changing a saved connection. */
  fixed?: string[];
}) {
  const schema = stripDisplayName(spec.config_schema);
  const primary = new Set(
    ESSENTIAL[spec.connector_type] ?? Object.keys(schema.properties ?? {}),
  );
  // A required field without a default must never disappear into advanced options.
  for (const key of schema.required ?? [])
    if (schema.properties?.[key]?.default === undefined) primary.add(key);
  if (value.auth_type && value.auth_type !== "none")
    for (const key of [
      "auth_username",
      "auth_header_name",
      "auth_query_param",
      "auth_value_prefix",
    ])
      primary.add(key);
  const hasPicker = Boolean(accountId && RESOURCE_PICKERS[spec.connector_type]);
  const pickerFields = hasPicker ? fieldsForPicker(spec.connector_type) : [];
  const needsItems = (schema.required ?? []).includes(
    RESOURCE_PICKERS[spec.connector_type]?.itemField ?? "",
  );
  const recorded = accountId
    ? (RECORDED_BY_SIGN_IN[spec.connector_type] ?? []).filter((key) => reach?.[key])
    : [];
  const hidden = new Set([...pickerFields, ...recorded, ...fixed]);
  const advanced = new Set(
    Object.keys(schema.properties ?? {}).filter(
      (key) => !primary.has(key) && !hidden.has(key),
    ),
  );
  const props = {
    schema,
    value,
    onChange,
    errors,
    datatableOptions,
    datatablesLoading,
  };
  return (
    <div className="space-y-4">
      {accountId && hasPicker && canBrowse && (
        <ResourceBrowser
          key={`${accountId}:${spec.connector_type}`}
          accountId={accountId}
          projectId={projectId}
          provider={spec.connector_type}
          providerName={spec.display_name}
          value={value}
          onChange={onChange}
          everything={everything}
          onEverythingChange={onEverythingChange}
          pickOnly={needsItems}
        />
      )}
      {accountId && hasPicker && !canBrowse && (
        <ReachPicker
          provider={spec.connector_type}
          providerName={spec.display_name}
          reach={reach ?? {}}
          owner={reachOwner}
          value={value}
          onChange={onChange}
          accountId={accountId}
          projectId={projectId}
        />
      )}
      <SchemaForm
        {...props}
        hiddenFields={new Set([...advanced, ...hidden])}
        idPrefix="add-connector-config"
      />
      {advanced.size > 0 && (
        <details
          open={
            Object.keys(errors).some((key) => advanced.has(key)) || undefined
          }
          className="border-t pt-3"
        >
          <summary className="cursor-pointer text-sm">
            {defineSourceText("Advanced settings")}
          </summary>
          <div className="pt-3">
            <SchemaForm
              {...props}
              hiddenFields={new Set([...primary, ...hidden])}
              idPrefix="add-connector-advanced"
            />
          </div>
        </details>
      )}
    </div>
  );
}
