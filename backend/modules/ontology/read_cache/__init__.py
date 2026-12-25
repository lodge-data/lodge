"""Stored responses for entity reads whose answer is the same for every caller.

``fence`` decides, from the project's change log and a few existence probes,
whether a response can differ between callers and which data version it was
computed at. ``identity`` names a request in every dimension that is not data,
``store`` keeps the encoded bytes, and ``change_log`` keeps the version log
short. The routes that use it live in ``backend/api/ontology``; they keep
authentication, authorization and auditing on every request.
"""
