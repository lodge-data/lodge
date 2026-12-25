"""Ingesters — turn non-file connector records into Documents.

File-source connectors (Google Drive, OneDrive) dispatch their
records through the `HANDLERS` registry in
`backend/core/ingestion/handlers.py` because every record is a
file with a mime type and a (category, mode) pair that selects the
appropriate byte-level handler. Database and API sources don't
have byte content — a Postgres row is just a dict — so they route
through a simpler path here that formats the record data as text
and hands it to `pipeline.process_file` as a plain-text document.

Adding a new ingestion shape (e.g. typed record with schema,
webhook payload, gRPC message) is a new module under this package.
"""
