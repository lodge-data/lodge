#!/usr/bin/env bash
set -euo pipefail

# psycopg2 is intentionally source-built so production images link against the
# distro libpq/OpenSSL/PCRE stack instead of shipping psycopg2-binary's bundled
# native libraries. Keep CI runners explicit about the native build inputs.
apt_cmd=(apt-get install -y build-essential libpq-dev)

if command -v sudo >/dev/null 2>&1; then
  sudo apt-get update
  sudo "${apt_cmd[@]}"
else
  apt-get update
  "${apt_cmd[@]}"
fi
