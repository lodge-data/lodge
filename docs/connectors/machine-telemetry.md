# Machine telemetry connector

The Machine telemetry connector brings readings from plant machines into Lodge while
they happen. A gateway sends messages to Lodge over HTTPS, or Lodge subscribes to your
MQTT broker. Lodge keeps every message and turns the ones you map into table rows.

This page covers setup. [Machine telemetry](../machine-telemetry-intake.md) describes
the message formats, stream mapping, limits and server settings.

## 1. Before you start

Choose how data arrives:

- **HTTPS** (`https_push`): the gateway can make HTTPS POST requests to Lodge.
- **MQTT** (`mqtt`): the broker is reachable from Lodge. Give Lodge a broker user that
  can only read the topics it needs. A broker on a private network must be listed by
  the server operator in `LODGE_MACHINE_INTAKE_PRIVATE_BROKER_HOSTS`.

Sparkplug messages must use the JSON encoding. Lodge keeps protobuf messages but does
not decode them.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Machine telemetry**.

| Field | Required | Notes |
|---|---:|---|
| How data arrives | No | `https_push` (default) or `mqtt`. |
| Plant broker | For MQTT | Host, port (default 1883), TLS, username, client ID and extra topic filters. |
| Stream mapping | No | Which messages become rows, and their columns. When empty, Lodge uses its default machine and MES mapping. |
| Messages per live window | No | 1 to 50,000. Defaults to 5,000. |
| Broker password | No | Only for MQTT. |

A broker username or password requires TLS, unless the operator listed the broker as a
private host.

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Connect the gateway

For HTTPS, issue a gateway token from the connector step on the pipeline canvas. Lodge
shows the token once, and issuing a new one stops the old one. The gateway posts to
`/api/machine-intake/ingest` with the token as a bearer token. A request can hold up to
1,000 messages and 4 MiB.

For MQTT, Lodge connects with the settings you saved. The `machine-intake` service must
be running on the server.

## 4. Create the live pipeline

Connecting does not start a pipeline. On the connection's page, choose **Create a
pipeline for this connection**. The pipeline reads new messages in 5-second windows and
adds one row per reading to a table named **`<connector>`: `<stream>` readings**.
Existing rows are not changed.

Messages that arrive while the pipeline is stopped are kept, and it reads them when it
runs again. Lodge does not send commands to machines.

## Troubleshooting

**Messages arrive but no rows appear.**
Check that the live pipeline is running, then look at the ignored and rejected messages
in the connector step. An ignored message is valid but no stream maps it. A rejected
message has a reason code.

**The broker host is refused.**
It does not resolve to a public address. Ask the server operator to list it.
