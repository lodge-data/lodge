"""How much of one shell command's output the model reads inline.

The shell session, the shell tool's history budget, and the staged ``lodge``
CLI's inline threshold all derive from these two values, so changing one
cannot silently cut output another part promises arrives whole.
"""

# stdout keeps its head (results print in order); stderr keeps its tail (the
# exception is last). Both are cut at a line boundary and carry a pointer to
# the complete file.
STDOUT_PREVIEW_CHARS = 20_000
STDERR_PREVIEW_CHARS = 4_000

__all__ = ["STDERR_PREVIEW_CHARS", "STDOUT_PREVIEW_CHARS"]
