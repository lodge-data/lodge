"""Connector spec (config and credential JSON schema) for ``http_dataset``."""

from __future__ import annotations

from backend.core.connectors.sources.http_dataset.auth import (
    AUTH_API_KEY_HEADER,
    AUTH_API_KEY_QUERY,
    AUTH_BASIC,
    AUTH_BEARER,
    AUTH_NONE,
    AUTH_TYPES,
)
from backend.core.connectors.sources.http_dataset.date_window import MAX_WINDOW_DATES
from backend.core.connectors.sources.http_dataset.paging import MAX_SWEEP_COMBINATIONS
from backend.core.connectors.sources.http_dataset.records import (
    RECORD_ORIENTATIONS,
    ROW_ORIENTATION,
)
from backend.core.connectors.sources.spec import (
    SECRET_MARKER,
    AuthScheme,
    AuthSchemes,
    ConfigSpec,
)

FORMATS = (
    "csv",
    "json",
    "jsonl",
    "html_table",
    "zip_csv",
    "zip_json",
    "zip_jsonl",
    "gzip_csv",
    "gzip_json",
    "gzip_jsonl",
)
REQUEST_PROFILES = ("standard", "browser_compatible")
TEXT_ENCODINGS = ("utf-8", "windows-1252", "latin-1")
DEFAULT_MATERIALIZATION_BATCH_ROWS = 25_000
MAX_MATERIALIZATION_BATCH_ROWS = 100_000


def build_config_spec(connector_type: str) -> ConfigSpec:
    string_array = {"type": "array", "items": {"type": "string"}}
    return ConfigSpec(
        connector_type=connector_type,
        display_name="HTTP Dataset",
        documentation_url="https://docs.lodgelabs.ai/getting-started/connect-your-data",
        config_schema={
            "type": "object",
            "required": ["dataset_url", "data_format", "output_table_name", "primary_key"],
            "properties": {
                "dataset_url": {
                    "type": "string",
                    "format": "uri",
                    "description": (
                        "URL of the dataset. With date_window it may carry "
                        "{date} (yyyy-mm-dd) or {date:<strftime>} placeholders, "
                        "e.g. https://example.org/reports/{date:%Y%m%d}_prices.csv."
                    ),
                },
                "http_method": {
                    "type": "string",
                    "enum": ["GET", "POST"],
                    "default": "GET",
                    "description": (
                        "Request method. Many authoritative datasets expose "
                        "their query API as POST only; those return 405 to a "
                        "GET no matter how the URL is written."
                    ),
                },
                "request_body": {
                    "type": "string",
                    "description": (
                        "JSON body sent with a POST, as an object or array. "
                        "Required when http_method is POST. Sent on the first "
                        "request only, never replayed to a redirect target."
                    ),
                },
                "pagination": {
                    "type": "string",
                    "title": "Pagination",
                    "description": (
                        "JSON object describing how to walk this query to "
                        "its last page. Without it the connector reads only "
                        "the first page and reports success, which looks "
                        "identical to a complete dataset.\n"
                        "Fields: mode ('page_number' | 'offset' | 'cursor'), "
                        "param (the page/offset/cursor parameter name), "
                        "location ('query' | 'body_json'; body_json writes "
                        "into request_body and accepts dotted paths like "
                        "'filters.page'), start (default 1, or 0 for "
                        "offset), page_size and page_size_param, "
                        "next_cursor_path and has_more_path (dotted paths "
                        "into the JSON response), max_pages (default 100).\n"
                        "The walk ends on has_more=false, a null cursor, or "
                        "an empty page. Hitting max_pages while the API "
                        "still reports more results fails the sync rather "
                        "than returning a partial table.\n"
                        'USAspending example: {"mode":"page_number",'
                        '"param":"page","location":"body_json",'
                        '"page_size_param":"limit","page_size":100,'
                        '"has_more_path":"page_metadata.hasNext",'
                        '"max_pages":100}'
                    ),
                },
                "parameter_sweep": {
                    "type": "string",
                    "title": "Parameter sweep",
                    "description": (
                        "JSON array of axes to iterate, running the full "
                        "paginated walk once per combination. Use it when "
                        "an API caps what one query returns and expects the "
                        "question to be partitioned (per fiscal year, per "
                        "keyword) instead of paged past.\n"
                        "Each axis: param, location ('query' | 'body_json'), "
                        "values (non-empty array), and an optional label -- "
                        "the column name under which that axis's value is "
                        "recorded on every row it produced, so rows from "
                        "different queries stay distinguishable once merged.\n"
                        "Axes combine as a cartesian product, capped at "
                        f"{MAX_SWEEP_COMBINATIONS} combinations.\n"
                        'Example: [{"param":"filters.keywords",'
                        '"location":"body_json","label":"keyword",'
                        '"values":[["artillery"],["energetics"]]}]'
                    ),
                },
                "date_window": {
                    "type": "string",
                    "title": "Date window",
                    "description": (
                        "JSON object for datasets published as one file per "
                        "day. Every {date} / {date:<strftime>} placeholder in "
                        "dataset_url (and in request_body strings) is filled "
                        "once per calendar date from sync day + "
                        "start_offset_days through sync day + end_offset_days, "
                        "inclusive, oldest first. The date is an outer loop "
                        "around parameter_sweep and pagination.\n"
                        "Fields: timezone (IANA name that decides which day "
                        "'today' is; default UTC), start_offset_days and "
                        "end_offset_days (integers, negative is the past; "
                        f"at most {MAX_WINDOW_DATES} dates), label (optional "
                        "column that records the yyyy-mm-dd date on every row "
                        "that date produced), missing ('fail' | 'skip'; "
                        "default 'fail').\n"
                        "With 'skip', a 404 or 410 for a date's file is recorded "
                        "under skipped_dates instead of failing the sync, so a "
                        "file that is not published yet does not break it. "
                        "Any other HTTP error still fails. For a backfill, use a "
                        "large negative start_offset_days.\n"
                        'Example: {"timezone":"America/New_York",'
                        '"start_offset_days":-3,"end_offset_days":1,'
                        '"label":"market_date","missing":"skip"}'
                    ),
                },
                "data_format": {"type": "string", "enum": list(FORMATS)},
                "text_encoding": {
                    "type": "string",
                    "enum": list(TEXT_ENCODINGS),
                    "default": "utf-8",
                },
                "csv_header_row": {
                    "type": "integer",
                    "default": 0,
                    "minimum": 0,
                    "title": "CSV header row",
                    "description": (
                        "0-based line number of the header row in a csv, "
                        "zip_csv, or gzip_csv file. Lines above it (report "
                        "titles, dates, notes) are ignored; blank lines are "
                        "skipped.\n"
                        "Example: 4 for a file whose first four lines are a "
                        "title, a date, a blank line, and a note."
                    ),
                },
                "output_table_name": {"type": "string"},
                "primary_key": string_array,
                "required_columns": string_array,
                "records_path": {
                    "type": "string",
                    "title": "Records path",
                    "description": (
                        "Dotted path to the rows inside a JSON payload. A "
                        "segment is an object key, or a 0-based index when "
                        "the value at that point is an array (negative "
                        "counts from the end).\n"
                        "Leave empty when the payload is already the array "
                        "of rows.\n"
                        'Example: \'data.items\' for {"data":{"items":[...]}}; '
                        "'1' for the World Bank's [metadata, rows] envelope."
                    ),
                },
                "record_orientation": {
                    "type": "string",
                    "enum": list(RECORD_ORIENTATIONS),
                    "default": ROW_ORIENTATION,
                    "title": "Record orientation",
                    "description": (
                        "How the JSON selection is laid out. 'rows' (the "
                        "default) expects an array of objects, one per row.\n"
                        "'columns' expects an object of equal-length "
                        "parallel arrays -- a column per field -- and zips "
                        "them into one row per index. Time-series APIs "
                        "answer this way; any scalar beside the arrays "
                        "describes the whole selection and is repeated on "
                        "every row.\n"
                        "Example: records_path 'hourly' with 'columns' for "
                        'Open-Meteo\'s {"hourly":{"time":[...],'
                        '"temperature_2m":[...]}}.'
                    ),
                },
                "flatten_columns": {
                    **string_array,
                    "title": "Flatten columns",
                    "description": (
                        "Object-valued columns to expand into one column "
                        "per nested key, named 'column_key'. Use it when an "
                        "API nests the fields you want to map inside an "
                        "attribute bag.\n"
                        "Name only the bags you want expanded: anything not "
                        "listed is kept whole and stored as JSON text, which "
                        "is what a geometry or any other structured value "
                        "needs in order to stay readable.\n"
                        "Example: ['properties'] for GeoJSON, which gives "
                        "'properties_mag' and 'properties_place' while "
                        "leaving 'geometry' intact."
                    ),
                },
                "row_filter": {
                    "type": "string",
                    "title": "Row filter",
                    "description": (
                        "JSON object that keeps only the rows whose column "
                        "matches; every other row is dropped before it reaches "
                        "the table. Fields: column, plus exactly one of pattern "
                        "(a regular expression that must match the WHOLE value; "
                        "use '.*' for prefixes and contains) or values (an array "
                        "of exact strings).\n"
                        "The sync fails if column is not in the data, naming the "
                        "columns that are.\n"
                        'Examples: {"column":"Node","pattern":'
                        "\"(ALTE|WEC)\\\\..*\"} keeps nodes starting 'ALTE.' or "
                        '\'WEC.\'; {"column":"state","values":["WI","MN"]}.'
                    ),
                },
                "archive_member": {"type": "string"},
                "source_row_number_column": {"type": "string"},
                "html_table_index": {
                    "type": "integer",
                    "default": 0,
                    "minimum": 0,
                },
                "snapshot_filename": {"type": "string"},
                "max_download_bytes": {
                    "type": "integer",
                    "default": 100000000,
                    "minimum": 1024,
                    "maximum": 1000000000,
                },
                "request_timeout_seconds": {
                    "type": "integer",
                    "default": 120,
                    "minimum": 1,
                    "maximum": 600,
                },
                "materialization_batch_rows": {
                    "type": "integer",
                    "default": DEFAULT_MATERIALIZATION_BATCH_ROWS,
                    "minimum": 1_000,
                    "maximum": MAX_MATERIALIZATION_BATCH_ROWS,
                },
                "request_profile": {
                    "type": "string",
                    "enum": list(REQUEST_PROFILES),
                    "default": "standard",
                },
                "auth_type": {
                    "type": "string",
                    "enum": list(AUTH_TYPES),
                    "default": "none",
                    "title": "Authentication",
                    "description": (
                        "How to authenticate the request. 'none' for public "
                        "datasets; otherwise the key/password goes in Credentials "
                        "below."
                    ),
                },
                "auth_header_name": {
                    "type": "string",
                    "title": "Header name",
                    "description": (
                        "The request header the API key goes in, such as X-API-Key "
                        "or Authorization. The provider's API docs name it."
                    ),
                },
                "auth_value_prefix": {
                    "type": "string",
                    "title": "Header prefix",
                    "description": (
                        "Text sent before the key in that header, if the provider "
                        "asks for it. For example 'Token ' sends 'Token <key>'."
                    ),
                },
                "auth_query_param": {
                    "type": "string",
                    "title": "Key parameter name",
                    "description": (
                        "The name the key goes under in the web address, such as "
                        "api_key. Put other, non-secret values such as an email "
                        "directly in the dataset URL."
                    ),
                },
                "auth_username": {
                    "type": "string",
                    "title": "Username",
                    "description": (
                        "The account name or email you sign in to the provider "
                        "with. The password goes in its own field."
                    ),
                },
            },
        },
        credentials_schema={
            "type": "object",
            "properties": {
                "api_key": {
                    "type": "string",
                    "format": "password",
                    SECRET_MARKER: True,
                    "title": "API key or token",
                    "description": (
                        "The key or token the provider gave you. Lodge encrypts it "
                        "and never shows it again."
                    ),
                },
                "password": {
                    "type": "string",
                    "format": "password",
                    SECRET_MARKER: True,
                    "title": "Password",
                    "description": (
                        "The password for that username. Lodge encrypts it and "
                        "never shows it again."
                    ),
                },
            },
        },
        supports_oauth=False,
        auth=AuthSchemes(
            selector="auth_type",
            schemes={
                AUTH_NONE: AuthScheme(title="No sign-in"),
                AUTH_API_KEY_HEADER: AuthScheme(
                    title="API key in a request header",
                    settings=["auth_header_name"],
                    optional_settings=["auth_value_prefix"],
                    credentials=["api_key"],
                ),
                AUTH_API_KEY_QUERY: AuthScheme(
                    title="API key in the web address",
                    settings=["auth_query_param"],
                    credentials=["api_key"],
                ),
                AUTH_BEARER: AuthScheme(title="Bearer token", credentials=["api_key"]),
                AUTH_BASIC: AuthScheme(
                    title="Username and password",
                    settings=["auth_username"],
                    credentials=["password"],
                ),
            },
        ),
    )
