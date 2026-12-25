#!/bin/bash
# Boots soffice in --accept mode (listening on a local socket for UNO
# bridge connections), waits for the socket to be open, then execs
# uvicorn. tini is PID 1 (see Dockerfile ENTRYPOINT) so signals from
# `docker stop` propagate to BOTH this script's child processes:
# soffice in the background and uvicorn in the foreground.
set -euo pipefail

# Headless soffice listening on 127.0.0.1:2002 with the UNO URP
# (Universal Network Objects Remote Protocol). --norestore avoids the
# "we crashed, recover docs" dialog on each restart. --nologo /
# --nodefault skip splash + new-doc dialogs. --invisible hides the
# (nonexistent) window manager interactions.
soffice \
    --headless \
    --norestore \
    --nologo \
    --nodefault \
    --invisible \
    --accept='socket,host=127.0.0.1,port=2002;urp;StarOffice.ServiceManager' \
    &
SOFFICE_PID=$!

# Wait up to 30s for the UNO socket to accept connections. soffice
# typically opens it within 1-3 seconds on a warm profile, longer on
# the first boot. We poll instead of fixed-sleeping so the container
# becomes responsive as soon as possible.
for _ in $(seq 1 60); do
    if exec 3<>/dev/tcp/127.0.0.1/2002 2>/dev/null; then
        exec 3<&- 3>&-
        break
    fi
    sleep 0.5
done

# Final check before exec'ing uvicorn — if soffice never came up,
# crash early instead of running a sidecar that can't do work.
if ! exec 3<>/dev/tcp/127.0.0.1/2002 2>/dev/null; then
    echo "soffice never opened UNO socket on :2002" >&2
    kill "$SOFFICE_PID" 2>/dev/null || true
    exit 1
fi
exec 3<&- 3>&-

# uvicorn takes over PID; tini (PID 1) reaps the backgrounded soffice
# on shutdown via the orphaned-child signal path.
exec uvicorn app.main:app --host 0.0.0.0 --port 9100 --log-level info
