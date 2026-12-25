# Preserve the deployed WOPI/core release while applying Debian security fixes.
FROM collabora/code:24.04.10.1.1@sha256:98bfe4bbd18d5faa77f7e3dc0b87309a8d0252c1f4fc81a7f1d9f7a58d4b6ce8
USER root
RUN . /etc/os-release \
    && test "$VERSION_ID" = 12 \
    && sed -i 's/stable/bookworm/g' /etc/apt/sources.list.d/debian.sources \
    && mv /etc/apt/sources.list.d/collabora.list /etc/apt/sources.list.d/collabora.list.disabled \
    && dpkg-query -W -f='${Package} ${Version}\n' | grep -E '^(coolwsd|collaboraoffice|code-brand)' > /tmp/core.before \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --reinstall debconf perl-base \
    && apt-get upgrade -y \
    && dpkg-query -W -f='${Package} ${Version}\n' | grep -E '^(coolwsd|collaboraoffice|code-brand)' > /tmp/core.after \
    && cmp /tmp/core.before /tmp/core.after \
    && mv /etc/apt/sources.list.d/collabora.list.disabled /etc/apt/sources.list.d/collabora.list \
    && rm -rf /var/lib/apt/lists/* /tmp/core.before /tmp/core.after
USER cool
