# Hyperliquid Market Data Connector

Use the Hyperliquid Market Data connector to materialize public market data from Hyperliquid into Lodge tables for monitoring, analysis, and downstream transforms.

## Configuration

- Select the Hyperliquid Market Data connector in Admin > Connectors.
- Configure the symbols or markets to sync.
- Save the connector, then run a preview to confirm the returned rows and schema.

## Output

The connector writes normalized market rows into project-scoped datatables. Use freshness policies and managed pipelines when the table feeds dashboards, alerts, or trading research workflows.
