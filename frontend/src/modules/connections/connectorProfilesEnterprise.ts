import { defineText } from "@/lib/i18n";
import type { ConnectorProfile } from "./connectorProfiles";

export const ENTERPRISE_CONNECTOR_PROFILES: Record<string, ConnectorProfile> = {
  azure_sql: {
    category: "data_engineering",
    tagline: defineText("Read and insert rows in Azure SQL Database"),
    description: defineText(
      "Select a database, schema, table and unique key. Lodge connects over TLS and can insert rows into that table with a database user that has insert permission.",
    ),
    reads: [defineText("Rows from the selected table")],
    madeBy: "Microsoft",
  },
  bigquery: {
    category: "data_engineering",
    tagline: defineText("Read and insert rows in a BigQuery table"),
    description: defineText(
      "Connect a Google Cloud project and choose a dataset, table and unique key. Lodge can read that table and insert rows when the account has permission to run queries and write table data.",
    ),
    reads: [defineText("Rows from the selected table")],
    madeBy: "Google",
  },
  cosmos_db: {
    category: "data_engineering",
    tagline: defineText("Read documents and create items in Cosmos DB"),
    description: defineText(
      "Choose one database and container in Azure Cosmos DB for NoSQL. Lodge reads its documents and can create an item with its partition key.",
    ),
    reads: [defineText("Documents in the selected container")],
    madeBy: "Microsoft",
  },
  databricks: {
    category: "data_engineering",
    tagline: defineText("Read and insert rows through a SQL warehouse"),
    description: defineText(
      "Connect a Databricks SQL warehouse and select a catalog, schema and table. Lodge reads the table by its unique key and can insert rows.",
    ),
    reads: [defineText("Rows from the selected table")],
    madeBy: "Databricks",
  },
  dynamodb: {
    category: "data_engineering",
    tagline: defineText("Read and add items in a DynamoDB table"),
    description: defineText(
      "Choose an AWS region and table. Lodge scans its items and can add an item only when the supplied key is available.",
    ),
    reads: [defineText("Items in the selected table")],
    madeBy: "Amazon Web Services",
  },
  erpnext: {
    category: "enterprise",
    tagline: defineText("Read and update any ERPNext record"),
    description: defineText(
      "Connect your ERPNext site with a user's API key. Choose the records to read, such as orders, stock, work orders or your own custom types. After you approve a change, Lodge can create a record or update its fields and lines. It checks for newer changes in ERPNext before it saves.",
    ),
    reads: [
      defineText("Items, stock, customers and suppliers"),
      defineText("Sales, purchase and work orders with their lines"),
      defineText("Any other record type you name"),
    ],
    madeBy: "Frappe",
  },
  managed_mysql: {
    category: "data_engineering",
    tagline: defineText("Read and insert rows in a managed MySQL table"),
    description: defineText(
      "Connect MySQL on Amazon RDS or Aurora, Azure Database or Google Cloud SQL. Choose a table and unique key for reads, and grant insert permission to add rows over TLS.",
    ),
    reads: [defineText("Rows from the selected table")],
    madeBy: "MySQL",
  },
  managed_postgres: {
    category: "data_engineering",
    tagline: defineText("Read and insert rows in a PostgreSQL table"),
    description: defineText(
      "Connect PostgreSQL on Amazon RDS or Aurora, Azure Database or Google Cloud SQL. Lodge reads the selected table by its unique key and can insert new rows over a verified TLS connection.",
    ),
    reads: [defineText("Rows from the selected table")],
    madeBy: "PostgreSQL",
  },
  netsuite: {
    category: "enterprise",
    tagline: defineText("Create purchase orders and update their memos"),
    description: defineText(
      "Connect your NetSuite account through SuiteTalk REST to read purchase orders. Lodge can create an order or change the memo on an existing one.",
    ),
    reads: [defineText("Purchase orders")],
    madeBy: "Oracle NetSuite",
  },
  oracle_fusion: {
    category: "enterprise",
    tagline: defineText("Read and create purchase requisition headers"),
    description: defineText(
      "Connect Oracle Fusion Cloud Procurement to bring requisition headers into Lodge. Create a header using the fields your procurement setup requires.",
    ),
    reads: [defineText("Purchase requisition headers")],
    madeBy: "Oracle",
  },
  redshift: {
    category: "data_engineering",
    tagline: defineText("Read and insert rows in an Amazon Redshift table"),
    description: defineText(
      "Connect a provisioned cluster or a serverless endpoint over TLS. Select a table and unique key to read rows and insert new ones.",
    ),
    reads: [defineText("Rows from the selected table")],
    madeBy: "Amazon Web Services",
  },
  salesforce: {
    category: "crm_sales",
    tagline: defineText("Read Salesforce cases and create new cases"),
    description: defineText(
      "Connect a Salesforce domain to read case subjects, descriptions, statuses and priorities. Lodge can open a case with the fields required by your organization.",
    ),
    reads: [defineText("Cases and their status, priority and timestamps")],
    madeBy: "Salesforce",
  },
  sap_s4hana: {
    category: "enterprise",
    tagline: defineText("Read and create SAP purchase orders"),
    description: defineText(
      "Connect the SAP S/4HANA Cloud purchase order service to read orders. Lodge can submit a new purchase order through the same service.",
    ),
    reads: [defineText("Purchase orders")],
    madeBy: "SAP",
  },
  servicenow: {
    category: "enterprise",
    tagline: defineText("Read and create ServiceNow incidents"),
    description: defineText(
      "Connect a ServiceNow instance through the Table API. Lodge reads incidents and can create an incident using the fields your instance requires.",
    ),
    reads: [defineText("Incident records")],
    madeBy: "ServiceNow",
  },
  snowflake: {
    category: "data_engineering",
    tagline: defineText("Read and insert rows in a Snowflake table"),
    description: defineText(
      "Choose a warehouse, database, schema and table. Lodge reads rows using the unique key you select and can insert new rows into the same table.",
    ),
    reads: [defineText("Rows from the selected table")],
    madeBy: "Snowflake",
  },
  meta_ads: {
    category: "crm_sales",
    tagline: defineText("Sync Meta Ads performance and manage campaigns"),
    description: defineText(
      "Connect a Meta ad account with a Business Manager system user token to sync campaigns, ad sets, ads, and daily performance insights. Approved writebacks can create or pause ads, adjust budgets, and create ad creatives.",
    ),
    reads: [
      defineText("Campaigns, ad sets, and ads"),
      defineText("Daily spend, clicks, purchases, and ROAS"),
    ],
    madeBy: "Meta",
  },
  wix: {
    category: "crm_sales",
    tagline: defineText("Sync Wix store orders and manage products and fulfillment"),
    description: defineText(
      "Connect a Wix store with an account API key and site ID to bring in orders, line items, products, inventory, collections, and coupons. Approved writebacks can create or update products, update inventory, fulfill orders with tracking, and manage discount coupons.",
    ),
    reads: [
      defineText("Orders and line items"),
      defineText("Products, inventory, collections, and coupons"),
    ],
    madeBy: "Wix",
  },
  workday: {
    category: "enterprise",
    tagline: defineText("Read and update Workday custom objects"),
    description: defineText(
      "Choose a single-instance custom object and the parent records it belongs to in your Workday tenant. Lodge reads those objects and can update their fields.",
    ),
    reads: [defineText("Single-instance custom objects for selected parents")],
    madeBy: "Workday",
  },
};
