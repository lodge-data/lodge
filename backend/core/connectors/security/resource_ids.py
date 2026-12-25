"""Provider resource identifier validation."""

import re

# Permissive pattern for folder/drive IDs across all supported providers.
#
# Google Drive IDs are URL-safe base64 (A-Za-z0-9_-, typically 25-80 chars).
# Microsoft Graph drive item IDs are opaque strings that can include `!`
# as a separator and run longer (e.g. 0123456789ABCDEF!123) and can also
# appear short (e.g. "root"). This regex allows everything both providers
# use while still rejecting path-traversal characters (`/`, `..`, `\`),
# URL scheme characters (`:`, `%`), and whitespace — so the string is safe
# to interpolate into a fixed-prefix provider URL.
#
# Per-provider shape validation lives in each Source's ConfigSpec; this
# byte-level guard catches file-source path/URL injection during PATCH.
FOLDER_ID_RE = re.compile(r"^[A-Za-z0-9_!\-]{1,256}$")
