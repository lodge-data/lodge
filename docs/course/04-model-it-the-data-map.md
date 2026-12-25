---
title: "Lesson 4: Model it, the Data Map"
description: Decide what kinds of record your project has, what details each one carries, and how tables become linked records, in Lodge and from your AI.
---

import Screenshot from '@site/src/components/Screenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Lesson 4: Model it, the Data Map

<VideoEmbed src="Qj-EYn4xKoM" title="Lesson 4: Model it, the Data Map" caption="Watch the lesson, or read it step by step below." />

A table is rows. Your operation is things: suppliers, plants, shipments, and
the problems between them. The Data Map is where Lodge turns rows into
**records** of those things and links them, so a delivery exception knows
which supplier raised it and which plant it hurts.

Three ideas carry the whole Data Map:

- A **kind** is a type of record, such as Supplier or Delivery exception.
- A **detail** is a value a record carries, such as a supplier's country or an
  exception's severity.
- A **link** connects two records, such as a delivery exception raised by a
  supplier.

## In Lodge

### The kinds

Open **Data Map**, then **Design**, then **Blueprint**. The Blueprint lists the
project's kinds in two groups. **Real-world kinds** are the things your
operation is made of. **Work kinds** are the things your team works on, such
as delivery exceptions that move from Needs review to Resolved.

<Screenshot id="data-map-kinds" caption="Supply operations has three real-world kinds and one work kind. New kind adds another." />

### The details of a kind

Select a kind to open it. Each detail has a type, such as text, number or
date, and is either **static** or changes over time.

<Screenshot id="kind-details" caption="The Delivery exception kind and its details." />

Static or changing is the important choice. A supplier's name is static. A
shipment's location, a person's role, or an exception's status change over
time. Lodge keeps every dated value of a changing detail instead of
overwriting it, so you can ask what was true on any date.

### From table to records

A **mapping** tells Lodge how a table's rows become records: which column
names the record, which columns become details, and which columns point at
other records to make links. Open a table and select **Ontology mapping** to
see its mapping and the records it produces.

<Screenshot id="table-mapping" caption="The Suppliers table has one active mapping, to the Supplier kind. Lineage shows the records it made." />

When the table gets new rows or a new version, Lodge updates the records. You
do not rebuild anything by hand.

### A record and its links

Open any record to see its details and its links. EXC-1042 is one delivery
exception. Its **Relationships** tab shows the supplier that raised it, the
plant it affects and the shipment it is about.

<Screenshot id="record-relationships" caption="EXC-1042 linked to Northstar Components, its facility and its shipment." />

## From your AI

Your AI follows the same rules Lodge does. It must say for every new detail
whether it is static or changes over time, and it writes changing facts with
the dates they held, never as one flat value.

> What details does a Delivery exception have, and which of them change over
> time?

Your AI calls `get_entity_type` for the kind and lists each detail with its
type and whether it is dated.

> Which supplier raised EXC-1042, and which plant does it affect?

It calls `query_entities` to find the record, then `get_entity_relationships`,
and answers with the linked supplier, facility and shipment.

> Add a Carrier kind with a name and a home country, and map the carrier
> column of carrier-rates.csv to it.

It calls `create_entity_type`, then `create_tabular_ontology_mapping` for the
table, then `materialize_tabular_mapping` to build the records. For a change
this size, ask it to work on a branch so you can review first. That is
Lesson 5.

## What you learned

- **Kinds** are types of record, **details** are their values, and **links**
  connect them.
- Mark each detail static or changing. Changing details keep their history.
- A **mapping** turns a table's rows into records and keeps them current.

Next: [Lesson 5: Change safely with branches](./05-change-safely.md).
