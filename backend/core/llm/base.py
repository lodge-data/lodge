# The finish reasons meaning "the model ran out of output budget", spelled
# differently by different providers. A turn that ends this way is a fragment,
# so anything parsed out of it has to be treated as incomplete.
TRUNCATION_FINISH_REASONS = frozenset({"length", "max_tokens", "max_output_tokens"})
