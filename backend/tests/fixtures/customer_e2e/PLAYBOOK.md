# Managed Pipelines Customer E2E Playbook

This is the customer-path playbook for managed pipelines. It covers the same
path an operator should run for a new customer: onboarding/config, connector or
file ingestion, DataTable profiling, transform joins, ontology mapping,
entity-resolution, analysis, drift, backfill, and rerun idempotency.

The checked-in local fixture pack is intentionally small enough for unit,
browser, and Playwright runs. The production rehearsal should use the same
schema with at least 10k accounts, 50k contacts, 100k activity/ticket rows, and
one 500k+ row fact table.

## Fixture Pack

Base path: `backend/tests/fixtures/customer_e2e`.

CRM and customer operations tables:

| Fixture | Canonical key | Purpose |
| --- | --- | --- |
| `backend/tests/fixtures/customer_e2e/crm/accounts.csv` | `account_id` | Account dimension and owner/region properties |
| `backend/tests/fixtures/customer_e2e/crm/contacts.csv` | `contact_id` | Contact dimension linked to accounts |
| `backend/tests/fixtures/customer_e2e/crm/users.csv` | `owner_id` | Sales and success owner dimension |
| `backend/tests/fixtures/customer_e2e/crm/opportunities.csv` | `opportunity_id` | Pipeline value and stage facts |
| `backend/tests/fixtures/customer_e2e/crm/orders.csv` | `order_id` | Booked customer order facts |
| `backend/tests/fixtures/customer_e2e/crm/invoices.csv` | `invoice_id` | Paid/open/overdue invoice facts |
| `backend/tests/fixtures/customer_e2e/crm/interactions.csv` | `interaction_id` | Touchpoints with sentiment and owner |
| `backend/tests/fixtures/customer_e2e/crm/tickets.csv` | `ticket_id` | Support cases with severity and open/closed state |
| `backend/tests/fixtures/customer_e2e/crm/product_usage.csv` | `usage_id` | Product adoption and active usage facts |
| `backend/tests/fixtures/customer_e2e/crm/messy_crm_export.csv` | `row_id` | Drift fixture: renamed columns, duplicate keys, null identity, missing FK, casing drift |

Market stream tables:

| Fixture | Canonical key | Purpose |
| --- | --- | --- |
| `backend/tests/fixtures/customer_e2e/market/market_symbols.csv` | `symbol` | Join dimension for instruments |
| `backend/tests/fixtures/customer_e2e/market/coinbase_ticks.csv` | `product_id`, `timestamp` | Coinbase live-ish tick stream |
| `backend/tests/fixtures/customer_e2e/market/coingecko_market_chart.csv` | `coin_id`, `timestamp` | CoinGecko price/volume window |
| `backend/tests/fixtures/customer_e2e/market/yahoo_intraday_bars.csv` | `ticker`, `timestamp` | Intraday equity bars |

Transform fixtures:

| Fixture | Output |
| --- | --- |
| `backend/tests/fixtures/customer_e2e/transforms/account_health.sql` | `account_health` |
| `backend/tests/fixtures/customer_e2e/transforms/combined_market_prices.sql` | `combined_market_prices` |

## Run Order

1. Create a fresh tenant and project named `Acme Foundry Onboarding Fixture`.
2. In Admin, configure or confirm connector capabilities for tight polling:
   Coinbase market data at 5 minutes, CoinGecko at 15 minutes with `days=1`,
   and Yahoo Finance intraday bars at 1 minute or 5 minutes.
3. For local verification, ingest every CSV in the fixture pack through the same
   DataTable upload or connector materialization path the customer will use.
4. Confirm the resulting DataTables use the fixture filenames as display names,
   preserve row counts, and expose the columns listed in the fixture tables.
5. Create transforms from:
   `backend/tests/fixtures/customer_e2e/transforms/account_health.sql` and
   `backend/tests/fixtures/customer_e2e/transforms/combined_market_prices.sql`.
6. Open Admin > Ontology Operations and profile the CRM tables in dimension
   order: users, accounts, contacts, market symbols.
7. Generate and review tabular ontology proposals for the dimension tables.
   Approve only mappings whose identity rules use the canonical keys above.
8. Materialize dimension mappings.
9. Profile, propose, approve, and materialize fact/activity mappings:
   opportunities, orders, invoices, interactions, tickets, product usage,
   Coinbase ticks, CoinGecko market chart rows, and Yahoo intraday bars.
10. Configure entity-resolution rules:
    Account exact `account_id`, Account normalized `account_name`, Contact exact
    `email`, User exact `owner_id`, MarketInstrument exact `symbol`.
11. Create the managed pipelines described below and run each once manually.
12. Open the DataTable detail, output spreadsheet, ontology graph, and analysis
    workspace to verify all consumer surfaces read from governed outputs.

## Managed Pipeline Graph

Customer health pipeline:

```text
crm_source_sync
  -> account_health_transform
  -> crm_ontology_materialization
  -> crm_entity_resolution
  -> account_health_analysis
```

Market stream pipeline:

```text
market_source_sync
  -> combined_market_prices_transform
  -> market_ontology_materialization
  -> market_analysis
```

Required node semantics:

- `crm_source_sync` and `market_source_sync` are connector sync nodes when a
  connector is configured, or manual DataTable upload checkpoints in the local
  fixture run.
- Transform nodes must record input fingerprints for every source DataTable.
- Ontology materialization nodes must reference approved mapping versions only.
- Entity-resolution nodes must run after ontology materialization and must record
  counts, duplicate suppressions, and error samples.
- Analysis nodes consume governed outputs and never mutate ingestion config.

## Browser And E2E Assertions

After the first manual run:

- Admin > Pipelines shows the pipeline as active, with trigger sources and
  sensor visibility populated.
- The run history answers why the run happened, which definition version ran,
  which input fingerprints were used, and which outputs were produced.
- `account_health` contains every account and has nonzero `open_ticket_count`,
  `severe_open_ticket_count`, `monthly_active_users`, `late_stage_pipeline`, and
  `overdue_invoice_amount` where the fixture data requires them.
- `combined_market_prices` joins Coinbase, CoinGecko, Yahoo, and
  `market_symbols` without dropping BTC, ETH, AAPL, PLTR, or NVDA.
- Ontology graph contains Account, Contact, User, Ticket, ProductUsage,
  Opportunity, Order, Invoice, Interaction, MarketInstrument, and
  PriceObservation entities.
- Relationship mappings connect contacts, tickets, usage, opportunities, orders,
  invoices, and interactions back to accounts.
- The analysis workspace can answer:
  - Which accounts have high ticket severity and low active usage?
  - Which owners have the most late-stage opportunity value?
  - Which contacts are linked to open critical tickets?
  - Which market symbols have diverging Coinbase/CoinGecko crypto prices?

## Drift And Rerun Drill

1. Ingest `backend/tests/fixtures/customer_e2e/crm/messy_crm_export.csv` as a
   replacement or overlay source for account/contact/opportunity data.
2. Confirm profile drift is detected:
   renamed columns `acct_id`, `company`, `arr`, and `region_text`; duplicate
   account rows; null account identity; missing account FK target `A999`; stage
   casing drift.
3. Confirm stale mappings fail closed until an operator refreshes the profile
   and explicitly approves the next mapping version.
4. Approve the refreshed mapping with deterministic identity rules:
   `acct_id -> Account.account_id`, normalized `company -> Account.account_name`,
   `contact_email -> Contact.email`.
5. Rerun materialization and entity resolution.
6. Confirm existing accounts update instead of duplicating, missing FK rows land
   in bounded failure samples, and duplicate rows are reconciled by the active
   entity-resolution rule.
7. Start a full-pipeline backfill for `2026-05-01T00:00:00Z` through
   `2026-05-07T00:00:00Z`.
8. Rerun the same backfill and confirm output counts and entity contribution
   fingerprints are idempotent.

## Acceptance Evidence

Capture these artifacts before marking the customer path clear:

- Screenshot or Playwright snapshot of Admin > Pipelines showing trigger
  sources, sensors, DAG, latest run, and backfill history.
- Run detail JSON for the first manual run, one retry/advance run, one drift
  failure, and one successful backfill.
- DataTable row counts for every fixture table and both transform outputs.
- Ontology materialization run counts and bounded failed-row samples.
- Entity-resolution report counts for merged duplicate accounts and contacts.
- Analysis workspace answers for the four questions above.
- Console log summary showing zero application errors during the browser pass.

## Automated Fixture Gate

`backend/tests/unit/misc/test_customer_e2e_fixtures.py` validates the checked-in
fixture pack and this playbook together. It checks declared row counts, primary
keys, foreign-key coverage, drift failure modes, market-stream joinability,
transform table references, and that this document names every fixture path used
by the playbook.
