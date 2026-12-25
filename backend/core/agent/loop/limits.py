"""Final safety limits for the core agent loop."""

# Far-off runaway backstop, NOT a work limit. The loop compacts every turn
# (maybe_compact), so context stays bounded no matter how long it runs. Real
# deliverables run ~40-200 turns; this only catches a truly non-terminating
# loop as a final cost guard.
MAX_ITERATIONS = 1000
