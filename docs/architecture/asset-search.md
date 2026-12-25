# Asset search

Global asset search (`GET /api/search/assets`) reads current governed SQL rows.
It works when OpenSearch is disabled or unavailable. An external index can
accelerate workspace candidate discovery; it does not authorize global search
results or supply its counts.

Search matches unstemmed, case-insensitive terms in names and descriptions.
Multiple terms match with OR semantics. Names receive three times the text
weight of descriptions, and an exact name receives an additional promotion.
Literal substring matches also find partial names and punctuation. Responses
contain complete stored names and descriptions.

Kind, project, owner, archive, tag, glossary and quality filters apply before
pagination and counts. Multiple tags or glossary terms require every selected
value. Quality status uses the latest visible run of every enabled rule.
Search uses the current tenant, branch and asset read policies; chats remain
private to their owner and personal publications to their publisher. A system
administrator with no home tenant can select a tenant with `X-Tenant-Id`.
Tenant-bound administrators retain their home tenant. A project API key can
only search its assigned projects.

The total is exact. Pages contain at most 200 results and retain the requested
offset, including offsets beyond 10,000. Each of the six facets contains up to
50 buckets ordered by descending count and then label. Facet counts describe
the complete filtered result set, regardless of page. Hidden assets cannot
contribute hits, totals or facet buckets.
