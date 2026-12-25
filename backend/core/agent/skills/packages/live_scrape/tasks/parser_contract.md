# Parser contract for a deterministic extraction operation

The operation node is where extraction happens. Its source is validated by the
transform-only AST policy and then run in a sandbox with an import allowlist.
The obvious first attempt is rejected. These are the rules that actually bind.

## Parsing HTML

**`pandas.read_html` is blocked.** So is every other `pandas.read_*`
(`read_csv`, `read_json`, `read_xml`, ...). They can fetch a URL, so the policy
treats them as I/O and rejects the source at authoring time. Reaching for
`pd.read_html` on a page of tables is the single most common way to get an
operation refused.

Use one of these instead:

- **`lxml.html`** — the default. Its import root is already approved, so it
  needs no `package_requirements` and no operator approval. `fromstring` plus
  XPath handles tables, lists, and repeated cards.
- **`beautifulsoup4`** — more forgiving on malformed markup, but it is a
  requestable package: declare `package_requirements: ["beautifulsoup4"]` and
  the operator must approve it before the workflow runs. Only ask when `lxml`
  genuinely cannot do the job.
- **stdlib `html.parser`** — always available, no approval, but verbose and it
  will happily hand you the header row as data. Use it only for trivial cases.

Parsing markdown instead of HTML is fine when the connector requested the
`markdown` format and the records are a clean table or list. Regex over markdown
with `re` needs no approval at all. Prefer HTML when the structure carries
attributes worth keeping (ids, hrefs, data attributes).

## No URLs in function source

The policy rejects any source containing a literal `http://`, `https://`,
`ftp://`, or `s3://`, including inside comments and docstrings. URLs belong in
the connector's config, not in the parser. Do not paste an example URL into a
docstring; the whole function will be refused.

## The run interface

Exactly `def run(context):` with no other parameters. `context` is a plain dict.

```python
inputs = context.get("inputs", [])
```

`inputs` is a **list of input asset dicts**, not a mapping. Do not use
`context.inputs`, `inputs.values()`, `inputs.items()`, or `getattr`. Find the
one you want by `asset_kind`, `role`, or `upstream_node_key`, then read
`input_asset.get("rows", [])`.

Return a manifest, never a bare list or DataFrame:

```python
return {
    "outputs": [
        {
            "asset_kind": "datatable",
            "role": "graduates",
            "display_name": "Graduates",
            "columns": [...],
            "rows": output_rows,
        }
    ]
}
```

The runtime materializes those rows through the governed DataTable writer. For a
very large fan-out, call the provided `emit_output(...)` once per item and
return `{"outputs": []}` rather than accumulating a giant list.

`open` is blocked, as are `.run`, `.open`, `.system`, and the other process and
filesystem attributes. There is no network access from operation code by design:
ingestion is the connector's job, not the parser's.

## The drift guard

Assert the input/output relationship and raise when it breaks:

```python
if pages and not records:
    raise ValueError(  # source structure changed: 0 records parsed from fetched pages
        "no records parsed"
    )
```

**The exception's message never reaches the operator.** The runtime surfaces the
exception *type* and the *source line text* of each user frame, and deliberately
suppresses `str(exc)` because user code controls it at runtime. That is why the
diagnosis above sits in a comment on the `raise` line: the operator sees the
line, not the string. Write the raise so the line itself explains the failure.

Raising is correct here. A failed node is recoverable; a silently emptied
ontology is not.

## Provenance and idempotency

Carry the source URL and retrieval time from the connector row onto every record
you emit. The connector row already has `url` and `fetched_at`; propagate them
rather than stamping a fresh timestamp in the parser, so a record's provenance
points at the fetch that actually produced it.

Choose the upsert key from the record's own stable identity. If the records have
no natural identity, the connector's source URL plus record index is the
fallback, but understand what it means: rows are then positional, and a reordered
page rewrites the records. Prefer a real identifier whenever the source has one.

## Checklist before wiring the node

- Parser uses `lxml.html`, `bs4` (declared), stdlib `html.parser`, or `re`
- No `pandas.read_*` call anywhere in the source
- No URL literal anywhere in the source, comments included
- `def run(context)` exactly; `inputs` treated as a list
- Returns `{"outputs": [{"asset_kind": "datatable", ...}]}`
- Drift guard raises, with the diagnosis on the raised line
- Source URL and retrieval time carried onto every record
- Upsert key is the record's stable identity where one exists
