# Connector capability audit

Baseline: private main at `929eae8dd0`. The source registry exposes 56 connector types. The baseline writer registry has 13 types, including both Twilio and Lodge SMS. Gmail also has a separate send action. With the additions below, the runtime registers 71 sources and 43 governed writers. Gmail send remains separate. The table covers all 56 baseline sources.

| Registered connection | Governed writer operations or disposition |
|---|---|
| `airtable` | Record (create, update) |
| `arxiv` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `asana` | Task (create, update); Story (create) |
| `azure_blob` | Blob upload within the selected container and prefix. |
| `bluesky` | Publish a text post as a selected handle using its Bluesky-hosted session token. |
| `clinicaltrials_gov` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `coinbase_market_data` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `coingecko` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `college_basketball_data` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `college_football_data` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `courtlistener_recap` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `docusign` | Envelope (create, update) |
| `dropbox_sign` | SignatureRequest (create, update) |
| `epicor` | Update a keyed row through an updatable Business Activity Query. |
| `espn` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `firecrawl` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `fred` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `gdelt` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `github` | Create an issue in a selected repository with Issues write permission. |
| `gmail` | Sending already uses the gmail.send grant and delivery adapter. |
| `google_calendar` | Event (create, update, cancel) |
| `google_directory` | Create a mailbox alias for a directory user with the administrator alias grant. |
| `google_drive` | Row (create, update, move) |
| `hackernews` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `http_dataset` | The configured HTTP read contract defines no mutation schema. |
| `hubspot` | Company (create, update); Contact (create, update); Deal (create, update); Note (create) |
| `hyperliquid_market_data` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `icloud_contacts` | Create a vCard in the configured address book. Existing contact UUIDs cannot be overwritten. |
| `jira` | Create an issue in a selected project using its issue type and required fields. |
| `lodge_project_assets` | Internal project inventory. Asset modifications use Lodge asset APIs. |
| `lodge_project_operations` | Internal activity projection. Commands belong to the originating Lodge operation. |
| `lodge_sms` | Message (create) |
| `machine_telemetry` | Observation ingestion. Device commands would require a separate device-control contract. |
| `notion` | Create a child page under a page shared with the integration. |
| `nws` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `onedrive` | Create a folder within the selected OneDrive or SharePoint document library. |
| `openalex` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `openfda` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `paperless_parts` | Update the status of a specified quote revision. |
| `postgres_readonly` | The existing connection enforces read-only transactions. Use the PostgreSQL connection for writes to an explicitly selected table and key. |
| `quickbooks` | Account (create, update); Vendor (create, update); Customer (create, update); Item (create, update); Class (create, update); Department (create, update); Purchase (create, update); Bill (create, update); BillPayment (create, update); Invoice (create, update); Payment (create, update); JournalEntry (create, update); Deposit (create, update); CreditMemo (create, update); VendorCredit (create, update); SalesReceipt (create, update); RefundReceipt (create, update); Transfer (create, update); PurchaseOrder (create, update) |
| `quo` | Message (create); Contact (create, update); Task (create, update); Conversation (update) |
| `reddit` | Submit a text post in a selected subreddit with a user OAuth token carrying submit permission. |
| `rss_atom` | Syndication feed. Publishing is specific to the originating CMS. |
| `s3` | Object upload within the selected bucket and prefix. |
| `salesloft` | CadenceMembership (create, remove); Person (create, update) |
| `sec_edgar` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `slack` | Message (create, update) |
| `sysml_v2` | Create an element in a commit against an explicit remote branch and reviewed parent commit. File imports have no remote branch. |
| `twilio` | Message (create) |
| `usgs_earthquakes` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `web_pages` | Fetching a URL gives no authority or protocol for editing the underlying site. |
| `wikidata` | Update a label for an explicitly selected item using a Wikimedia bearer token and the reviewed revision. |
| `yahoo_finance` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `yahoo_finance_live_market_data` | Published data or retrieval service. No upstream mutation of the ingested records is defined by this source. |
| `zoominfo` | Contact (enrich) |

## Added enterprise connections

| Connection | Reads | Governed write | Connection requirements |
|---|---|---|---|
| Snowflake | Selected table | Insert a row | Organization-account identifier, warehouse and OAuth token |
| Databricks SQL | Selected table | Insert a row | Workspace hostname, SQL warehouse ID and access token |
| BigQuery | Selected table | Insert a row | Project, dataset and Google OAuth access token with query-job and table access |
| Azure SQL Database | Selected table | Insert a row | Database hostname, database user and verified TLS |
| Amazon Redshift | Selected table | Insert a row | Provisioned or serverless endpoint, database user and verified TLS |
| Managed PostgreSQL and MySQL | Selected table | Insert a row | AWS RDS or Aurora, Azure Database, or Cloud SQL service DNS matching the TLS certificate. PostgreSQL also accepts publicly reachable self-hosted databases. |
| Cosmos DB for NoSQL | Documents in one container | Create an item | Account key, database and container |
| DynamoDB | Items in one table | Conditional create | AWS credentials with DescribeTable, Scan and PutItem |
| Workday | Selected single-instance custom objects | Set custom object fields | Workday services hostname, tenant, object alias, parent IDs and bearer token |
| SAP S/4HANA Cloud | Purchase orders | Create a purchase order | SAP system and bearer token for the V4 purchase order service |
| Oracle Fusion Cloud ERP | Purchase requisition headers | Create a requisition header | Fusion application hostname and Procurement bearer token |
| Oracle NetSuite | Purchase orders | Create a purchase order or update its memo | SuiteTalk REST account and bearer token |
| ERPNext | Any record type the API user may read, including line items and custom types | Create a draft, update fields on a record or one of its lines, or submit a record | Site address reachable over public HTTPS and a user's API key and secret |
| Salesforce | Case identity, subject, description, status, origin, priority and timestamps | Create a case | My Domain hostname and API-enabled bearer token |
| ServiceNow | Incident records | Create an incident | Instance hostname and Table API bearer token with incident access |

SQL connections require a stable unique key column and a configured target table. Grant SELECT for ingestion and INSERT for row creation. Supply a provider CA bundle when the database certificate uses a private trust root. Applications using manually entered bearer tokens must replace them at expiration. Tenant-specific required fields, permissions, triggers and business rules apply to every operation.

Operational references include the [SAP purchase order service](https://help.sap.com/docs/SAP_S4HANA_CLOUD/bb9f1469daf04bd894ab2167f8132a1a/649d14483a984b788f3753ac88b37810.html), [Workday custom objects](https://developer.workday.com/doc/vjs1621308998420.md), [Fusion requisitions](https://docs.oracle.com/en/cloud/saas/procurement/26d/fapra/op-purchaserequisitions-post.html), [NetSuite purchase orders](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_161165602348.html), [Salesforce records](https://developer.salesforce.com/docs/platform/api-rest/guide/using-resources-working-with-records.html) and [ServiceNow Table API](https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html).
