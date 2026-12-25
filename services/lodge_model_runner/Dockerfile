# Execution image for Lodge's built-in tabular runner on Azure ML serverless
# compute. The runner source is published separately as an immutable Azure ML
# code asset; this image carries only the pinned Python runtime. Library
# versions match lodge_model_serving so trained artifacts load unchanged there.
FROM python:3.12.14-slim@sha256:7a8b475003c4fe15a2cd4e55e5cfc2f3560bdc9333d624f24cdd6d4340fd7a17

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && \
    apt-get upgrade -y && \
    rm -rf /var/lib/apt/lists/*
COPY requirements.lock /opt/lodge-model-runner/requirements.lock
RUN pip install --no-cache-dir -r /opt/lodge-model-runner/requirements.lock
RUN python -m pip uninstall --yes pip
