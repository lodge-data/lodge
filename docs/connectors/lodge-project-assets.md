# Lodge Project Assets Connector

Use the Lodge Project Assets connector to read Lodge project asset metadata as a connector source. It is intended for internal catalog, operations, and automation workflows that need a structured table of assets already managed by Lodge.

## Configuration

- Select the Lodge Project Assets connector in Admin > Connectors.
- Choose the project scope and asset filters.
- Run a preview before enabling scheduled syncs.

## Output

The connector materializes asset rows such as kind, identity, ownership, status, and timestamps. It does not replace the asset APIs; it provides a tabular source for repeatable Lodge-native workflows.
