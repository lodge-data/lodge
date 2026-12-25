"""The version of the bytes a cached response holds.

A stored response outlives deployments: nothing in its identity names the build
that computed it. This number takes that role. Bump it whenever the code that
computes or serializes a cached response (see ``format_contract.SOURCES``) could
render the same stored data differently, and every stored response of the old
version becomes unreachable at once.

``format_contract.json`` records a hash of that code beside the version it was
recorded under, and ``tests/unit/test_read_cache_format_contract.py`` fails when
the code and the record disagree. The author then either bumps this number
(and re-records) or re-records with a one-line justification that the change
cannot alter response bytes.
"""

READ_CACHE_FORMAT_VERSION = 9
