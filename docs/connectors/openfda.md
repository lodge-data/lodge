# openFDA connector

The openFDA connector materializes drug safety and regulatory data from
FDA's public [openFDA Drug APIs](https://open.fda.gov/apis/drug/). It is
designed for evidence-atlas work where operators need large, typed tables
instead of nested raw JSON.

The connector uses:

| openFDA endpoint | Output |
|---|---|
| Drug adverse events (`/drug/event`) | Grouped FAERS count facets and bounded raw event samples |
| Drug labeling (`/drug/label`) | Label warning, indication, adverse-reaction, route, and openFDA harmonization fields |
| Drugs@FDA (`/drug/drugsfda`) | Application, sponsor, product, submission, and approval-document chronology |

An API key is optional. openFDA allows use without a key, but an API key
raises the daily request quota for regular scheduled runs.

## 1. Choose Drug Substances

The `drugs` field is matched against
`patient.drug.openfda.substance_name` for adverse-event records and
`openfda.substance_name` for label and Drugs@FDA records.

Use substance names, not brand names, for the primary query. Brand names
are still materialized as a count facet and label field.

## 2. Configure

| Field | Required | Default | Notes |
|---|---:|---|---|
| Drug substances | Yes | None | Max 12 substances per connector. |
| FAERS count facets | No | All facets | Selects grouped adverse-event dimensions such as reaction, indication, reporter country, brand, and manufacturer. |
| Count rows per facet | No | `500` | openFDA count queries return at most 1000 terms with an API key; public unauthenticated runs are capped at 500. |
| Sample event records per drug | No | `100` | Pulls recent raw event samples sorted by received date. Set to `0` to skip. |
| Label records per drug | No | `25` | Pulls recent SPL labels sorted by effective time. |
| Drugs@FDA records per drug | No | `25` | Pulls application/submission records. |
| Output DataTable prefix | No | `OpenFDA Drug Safety` | Prefix for the four output tables. |
| Delay between openFDA requests | No | `250` ms | Sequential pacing for no-key rate limits. |
| openFDA API key | No | None | Stored encrypted when provided. |

## 3. Output DataTables

Each sync can create four DataTables:

| Table | Primary key | Purpose |
|---|---|---|
| `{prefix} FAERS Count Facts` | `drug_query`, `facet_key`, `term` | High-volume grouped safety facts for ontology mapping and dashboards. |
| `{prefix} FAERS Event Samples` | `drug_query`, `safety_report_id` | Recent raw-event samples flattened for auditability and qualitative review. |
| `{prefix} Label Snapshots` | `drug_query`, `label_id` | Current label sections and openFDA harmonized product metadata. |
| `{prefix} DrugsFDA Submissions` | `drug_query`, `application_number`, `submission_type`, `submission_number`, `document_key` | Approval and labeling-submission chronology with document links. |

The count-facts table includes `ontology_hint` values so downstream
tabular ontology configuration can map rows into adverse reactions,
drug products, indications, manufacturers, demographics, and reporting
geography without guessing from column names alone.

## 4. Responsible Use

openFDA warns that API results are unvalidated and should not be used to
make medical-care decisions. Treat FAERS count facts as signal-generating
pharmacovigilance data, not incidence rates or causal estimates. Reports
can include duplicates, incomplete fields, off-label use, reporter bias,
and multiple products per case.

For research deliverables, keep the connector output tied to its
`source_url`, `openfda_last_updated`, and `fetched_at` fields so readers
can audit exactly which public API query produced each row.

## Troubleshooting

**"openFDA returned no adverse-event records".**
The first configured substance did not match
`patient.drug.openfda.substance_name`. Check spelling and try the query
directly against `https://api.fda.gov/drug/event.json`.

**Rate-limit failures.**
Reduce the number of substances or facets, raise
`request_delay_milliseconds`, or add an openFDA API key.

**Counts are not incidence rates.**
FAERS reports are spontaneous adverse-event reports. A high count means
many matching reports in openFDA, not that the reaction is common among
all exposed patients.
