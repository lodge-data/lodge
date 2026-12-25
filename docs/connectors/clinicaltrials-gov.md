# ClinicalTrials.gov connector

The ClinicalTrials.gov connector pulls a bounded study search from the
public [ClinicalTrials.gov API v2](https://clinicaltrials.gov/data-api/api)
and materializes normalized clinical-trial tables for research, ontology
mapping, dashboards, and exports.

No credentials are required.

## 1. Configure The Search

The connector sends the configured value as the API `query.term`
parameter. Operators must provide the search query for the project.

Use the ClinicalTrials.gov search UI or API documentation to validate
complex expressions before scheduling a large run.

## 2. Configure

| Field | Required | Default | Notes |
|---|---:|---|---|
| Search query | Yes | None | ClinicalTrials.gov `query.term` expression. |
| Maximum studies | No | `1000` | Bounded number of studies to fetch for one sync run. Max 5000. |
| Page size | No | `1000` | API page size. Max 1000. |
| Output table prefix | No | `ClinicalTrials` | Prefix for all normalized output DataTables. |
| HTTP User-Agent | No | Lodge default | Sent on every request. |
| Per-request timeout | No | `60` seconds | Range 5-180 seconds. |

## 3. Output DataTables

Each sync can create six DataTables:

| Table | Primary key | Purpose |
|---|---|---|
| `{prefix} Studies` | `nct_id` | One row per trial, including status, phase, enrollment, dates, title, study type, and source URL. |
| `{prefix} Sponsors` | `nct_id`, `sponsor_role`, `sponsor_name` | Lead and collaborating organizations. |
| `{prefix} Conditions` | `nct_id`, `condition` | Trial conditions and disease terms. |
| `{prefix} Interventions` | `nct_id`, `intervention_index` | Arms and interventions from the protocol section. |
| `{prefix} Outcomes` | `nct_id`, `outcome_type`, `outcome_index` | Primary, secondary, and other outcomes. |
| `{prefix} Locations` | `nct_id`, `location_index` | Facility, city, state, country, and geographic coordinates when supplied. |

The connector declares `row_per_entity` as its default ontology model
because each normalized row is a canonical study, sponsor link,
condition link, intervention, outcome, or location observation.

## 4. Sync Behavior

The connector performs a bounded full-refresh read of the API result
window. On repeat syncs, existing DataTables are updated through the
normal connector table transaction path using the primary keys above.

The API is public and unauthenticated. Keep scheduled runs bounded with
`max_studies` and `page_size`, especially for broad terms that can match
tens of thousands of records.

## Troubleshooting

**"ClinicalTrials.gov rejected the search query".**
The `query.term` syntax is invalid. Test the search in the
ClinicalTrials.gov UI or simplify the expression.

**The run returns fewer rows than expected.**
Check `max_studies`; it deliberately caps one sync run. Also remember
that normalized child tables can have more or fewer rows than the
studies table depending on the presence of sponsors, conditions,
outcomes, and locations.
