import type { LocalizedText } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
/**
 * One-line taglines shown under each card in the connector library view.
 * Keys mirror the backend `SourceRegistry`.
 */
export const LIBRARY_DESCRIPTIONS: Record<string, LocalizedText> = {
  airtable: defineText("List Airtable bases accessible to a Personal Access Token."),
  arxiv: defineText("Search and ingest preprints from arXiv by topic or author."),
  asana:
    defineText("Sync Asana project tasks, and create, update, and comment on tasks."),
  azure_blob: defineText("Sync files and folders from Azure Blob Storage containers."),
  bluesky:
    defineText("Materialize public Bluesky author feeds via the AT Protocol AppView."),
  coinbase_market_data: defineText("Capture live public crypto market data from Coinbase."),
  coingecko: defineText("Materialize crypto price history from CoinGecko."),
  clinicaltrials_gov:
    defineText("Materialize ClinicalTrials.gov study records into normalized tables."),
  college_basketball_data:
    defineText("Materialize teams, games, ratings, stats, and recruiting from CBBD."),
  college_football_data:
    defineText("Materialize teams, games, ratings, stats, and recruiting from CFBD."),
  docusign:
    defineText("Track DocuSign envelopes and signers, keep signed PDFs, and send from templates."),
  dropbox_sign:
    defineText("Track Dropbox Sign requests and signers, keep signed PDFs, and send from templates."),
  courtlistener_recap:
    defineText("Ingest CourtListener RECAP/PACER documents, dockets, parties, and attorneys."),
  firecrawl:
    defineText("Scrape URLs via Firecrawl (SaaS or self-hosted) into a DataTable."),
  fred: defineText("Materialize FRED economic time series into a DataTable."),
  gdelt: defineText("Materialize global news articles matching GDELT DOC API queries."),
  github: defineText("Sync issues and pull requests from configured GitHub repositories."),
  gmail: defineText("Sync labels and email threads from a Gmail mailbox."),
  google_calendar:
    defineText("Sync events from chosen Google calendars and create or update events."),
  google_directory: defineText("Sync staff names, emails and account status from Google Workspace."),
  google_drive: defineText("Sync documents and folders from Google Drive."),
  hackernews: defineText("Materialize current Hacker News rankings into a DataTable."),
  hubspot: defineText("Sync HubSpot CRM records and write approved updates back to HubSpot."),
  hyperliquid_market_data:
    defineText("Capture public Hyperliquid market data for live analysis workflows."),
  http_dataset:
    defineText("Fetch bounded public CSV, JSON, and HTML datasets into DataTables."),
  icloud_contacts: defineText("Materialize iCloud Contacts as people rows via CardDAV."),
  lodge_project_assets:
    defineText("Materialize Lodge project asset metadata for internal catalog workflows."),
  lodge_project_operations:
    defineText("Materialize Lodge project operations for monitoring and automation."),
  notion: defineText("Sync pages, databases, and users from a Notion workspace."),
  nws: defineText("Sync National Weather Service alerts and forecast zones."),
  onedrive: defineText("Sync documents and folders from Microsoft OneDrive."),
  openalex: defineText("Search OpenAlex for scholarly works by topic, author, or DOI."),
  openfda: defineText("Materialize openFDA drug safety, label, and approval tables."),
  postgres_readonly: defineText("Read-only access to a PostgreSQL database."),
  quo: defineText("Read Quo activity and send texts or update contacts and tasks."),
  quickbooks: defineText("Sync company records and approved accounting data from QuickBooks Online."),
  twilio: defineText("Text people from your own Twilio account and read their replies."),
  lodge_sms: defineText("Text people from your organization's number. Lodge pays for the messages."),
  whatsapp: defineText("Message people on WhatsApp from your business number and read their replies."),
  slack:
    defineText("Read Slack channels and send messages and alerts to channels or people."),
  reddit: defineText("Materialize subreddit rankings via Reddit's anonymous JSON tier."),
  rss_atom:
    defineText("Materialize entries from public RSS or Atom feeds into a DataTable."),
  s3: defineText("Ingest objects from an Amazon S3 bucket via IAM access keys."),
  salesloft: defineText("Sync Salesloft people and cadences, and manage cadence enrollment."),
  sec_edgar: defineText("Materialize SEC EDGAR filings for configured CIK identifiers."),
  sysml_v2:
    defineText("Ingest SysML v2 engineering models from an API server or an uploaded JSON export."),
  usgs_earthquakes:
    defineText("Materialize public USGS earthquake feeds for maps and tests."),
  web_pages:
    defineText("Fetch URL lists quickly with automatic browser fallback for difficult pages."),
  wikidata: defineText("Run a SPARQL SELECT against Wikidata and materialize the rows."),
  yahoo_finance: defineText("Materialize OHLCV bars from Yahoo Finance."),
  yahoo_finance_live_market_data:
    defineText("Capture current Yahoo Finance market rows for configured symbols."),
  zoominfo: defineText(
    "Run saved ZoomInfo searches into tables, and enrich chosen contacts with approved credit spend.",
  ),
  epicor:
    defineText("Read production BAQs from Epicor Kinetic and receive its signed events."),
  espn: defineText(
    "Record ESPN games, plays, box scores, and win probability for basketball, football, baseball, hockey, and soccer.",
  ),
  erpnext: defineText(
    "Sync ERPNext orders, stock, work orders and custom records, and write approved changes back.",
  ),
  jira:
    defineText("Import issues and their full comment threads from chosen Jira Cloud projects."),
  machine_telemetry:
    defineText("Stream readings from a plant gateway or broker into one project."),
  meta_ads: defineText(
    "Sync Meta Ads campaigns, ad sets, ads, and daily ROAS insights, and write approved campaign or budget changes.",
  ),
  paperless_parts:
    defineText("Import Paperless Parts quotes and orders, and receive its signed events."),
  wix: defineText(
    "Sync Wix store orders, line items, products, and inventory, and write approved catalog, stock, fulfillment, or coupon updates.",
  ),
  azure_sql: defineText("Read and insert rows in Azure SQL Database"),
  bigquery: defineText("Read and insert rows in a BigQuery table"),
  cosmos_db: defineText("Read documents and create items in Cosmos DB"),
  databricks: defineText("Read and insert rows through a SQL warehouse"),
  dynamodb: defineText("Read and add items in a DynamoDB table"),
  managed_mysql: defineText("Read and insert rows in a managed MySQL table"),
  managed_postgres: defineText("Read and insert rows in a PostgreSQL table"),
  netsuite: defineText("Create purchase orders and update their memos"),
  oracle_fusion: defineText("Read and create purchase requisition headers"),
  redshift: defineText("Read and insert rows in an Amazon Redshift table"),
  salesforce: defineText("Read Salesforce cases and create new cases"),
  sap_s4hana: defineText("Read and create SAP purchase orders"),
  servicenow: defineText("Read and create ServiceNow incidents"),
  snowflake: defineText("Read and insert rows in a Snowflake table"),
  workday: defineText("Read and update Workday custom objects"),
};
