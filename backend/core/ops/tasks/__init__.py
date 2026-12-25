"""Task handler modules for the scheduled task registry.

Each module exports a single `run_*` function taking a Session and
returning None. The scheduler invokes these from its tick loop.
"""
