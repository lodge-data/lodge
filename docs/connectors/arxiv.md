# arXiv connector

The arXiv connector searches the public arXiv API and ingests matching
papers as PDF documents. It is a pure document source: it does not
create DataTables directly.

## 1. Decide the corpus

Choose a bounded query before creating the connector. The connector
supports:

| Field | Required | Default | Notes |
|---|---:|---|---|
| Query | Yes | `large language models` | Search terms across title, abstract, authors, and metadata. |
| Category | No | `cs.CL` | Optional arXiv category such as `cs.AI` or `stat.ML`. |
| From year | No | `2020` | Earliest submitted year. |
| To year | No | Current configured default | Latest submitted year. |
| Max results | Yes | `25` | Maximum papers downloaded in one sync. |
| Sort by | No | `submittedDate` | `relevance`, `lastUpdatedDate`, or `submittedDate`. |
| Sort order | No | `descending` | `ascending` or `descending`. |
| Mailto | No | Blank | Optional contact email sent in the User-Agent. |
| Estimated PDF bytes | No | `1500000` | Preview estimate only; real sync downloads actual PDFs. |

No credentials are required.

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**arXiv**. Keep the document ingest mode set to `extract`.

## 3. Sync behavior

Each sync searches arXiv, downloads the bounded PDF set, and emits each
paper as a Lodge document. The downstream document pipeline can then:

- extract text from the PDF
- chunk the document
- create embeddings and vectors
- extract ontology entities when ontology extraction is enabled

The connector does not materialize tables. If the preview says arXiv
will create tables, that is a regression in the connector output-kind
metadata.

## Troubleshooting

**The result set is too broad.**
Narrow the category, year range, or query and lower `max_results`.

**PDF download fails for a paper.**
Retry the sync. arXiv metadata and PDF availability can briefly diverge
for very recent submissions.

