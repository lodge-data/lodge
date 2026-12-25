---
title: "Lesson 6: Find the source of every value"
description: Trace any value in Lodge back to the table row or document it came from, in Lodge and from your AI.
---

import Screenshot from '@site/src/components/Screenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Lesson 6: Find the source of every value

<VideoEmbed src="o_WML2t15-0" title="Lesson 6: Find the source of every value" caption="Watch the lesson, or read it step by step below." />

Rosa sees that EXC-1042 is marked critical. Before she escalates it, she wants
to know who said so and when. In Lodge every value carries where it came from,
so she can follow it back to the exact row it was read from.

## In Lodge

### Every value names its source

Open a record and its **Facts** tab. Each value has a chip that names the
table or document it came from.

<Screenshot id="record-facts" caption="EXC-1042's severity came from the Delivery exceptions table." />

### Ask where a value came from

<VideoEmbed src="nQE_Gs6pghc" title="How to find where a value came from" caption="A short how-to video. The steps are written out here too." />

Right-click a value. **Where this value came from** offers three ways to look:

- **View source row** opens the row the value was read from.
- **Show lineage** follows the value back step by step.
- **Why this value** explains how Lodge picked this value when sources
  disagree.

<Screenshot id="value-menu" caption="Right-click any value to ask where it came from." />

### Follow the trail

**Show lineage** opens the **Source trail**. Read it from the top: where the
value started, each row and step it passed through, and the value itself. Each
row names the version of the table it was in and the columns that were used.

<Screenshot id="source-trail" caption="Severity traced to row 1 of the Delivery exceptions table. The table was uploaded, so that is where the value starts." />

A trail says where it stops. Here it stops at the table, because the table was
uploaded. A table built from a spreadsheet or a connected system traces back
further, to the spreadsheet cell or the source record. **Full lineage** shows
everything upstream, not only the path to this value.

Values read from documents work the same way. The trail ends at the page and
the passage the value was read from.

## From your AI

Your AI can show its work the same way. Ask it to cite where a value came from
and it reads the same trail.

> Why is EXC-1042 critical? Show me where that value came from.

Your AI calls `get_entity` for EXC-1042. The record comes back with each
value's source, so it can answer with the table, the row and when Lodge read
it.

> Which document says Northstar Components is the supplier for the battery
> housing? Quote the passage.

For values read from documents, it calls `get_document_page` to read the page
and `verify_document_quote` to check the quote word for word before giving it
to you. If the quote is not on the page, Lodge says so and the AI tells you.

When an AI answers from Lodge, ask it to name its sources. A value with no
source is a value to question.

## What you learned

- Every value names the table or document it came from.
- Right-click a value to open its row, its lineage, or why it won.
- The **Source trail** reads from the source down to the value, and says where
  it stops.
- Your AI can cite the same sources, and can verify a quote before it uses it.

Next: [Lesson 7: Automate the routine](./07-automate.md).
