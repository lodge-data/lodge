FROM mcr.microsoft.com/playwright/python:v1.63.0-noble@sha256:72bd171a9ffc2b4b59532aaa6210e21014d07093120dc25528870c0b840da1f0

# The release sets this to a fingerprint of Debian's security and updates
# archives, so the upgrade below reruns exactly when Debian publishes fixes.
ARG SECURITY_REFRESH=manual

RUN : "$SECURITY_REFRESH" \
    && apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends python3.12-venv ca-certificates curl gnupg \
    && rm -rf /var/lib/apt/lists/*

# Install the verified Chrome build from Google's package pool by exact file
# and sha256. The repository's stable index lists only the newest build, so
# pinning a version through it breaks the image build whenever Google ships.
ARG CHROME_DEB_VERSION=157.0.8103.78-1
ARG CHROME_DEB_SHA256=4d740636b5c96f687798602c5aad6a5a270f44dd02e48db0638ae77aa4867b1b
RUN curl -fsSL -o /tmp/google-chrome.deb \
      "https://dl.google.com/linux/chrome/deb/pool/main/g/google-chrome-stable/google-chrome-stable_${CHROME_DEB_VERSION}_amd64.deb" \
    && echo "${CHROME_DEB_SHA256}  /tmp/google-chrome.deb" | sha256sum -c - \
    && apt-get update \
    && apt-get install -y --no-install-recommends /tmp/google-chrome.deb \
    && rm -f /etc/apt/sources.list.d/google-chrome.list /etc/apt/sources.list.d/google-chrome.sources \
    && google-chrome --version \
    && rm -rf /tmp/google-chrome.deb /var/lib/apt/lists/* /ms-playwright

RUN python -m venv /opt/snapshotter-venv \
    && /opt/snapshotter-venv/bin/pip install --no-cache-dir \
         requests==2.34.2 playwright==1.63.0 \
    && /opt/snapshotter-venv/bin/pip uninstall --yes pip setuptools wheel \
    && /usr/bin/python3 -m pip uninstall --break-system-packages --yes \
         virtualenv filelock msgpack urllib3 setuptools wheel pip \
    && rm -rf /root/.cache/pip /root/.cache/virtualenv

ENV PATH=/opt/snapshotter-venv/bin:$PATH HOME=/home/pwuser \
    XDG_CONFIG_HOME=/tmp/chrome-config XDG_CACHE_HOME=/tmp/chrome-cache

WORKDIR /app
COPY capture.py capture_limits.py /app/
USER pwuser

CMD ["python", "/app/capture.py"]
