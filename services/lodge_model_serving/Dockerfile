FROM python:3.12.14-slim@sha256:7a8b475003c4fe15a2cd4e55e5cfc2f3560bdc9333d624f24cdd6d4340fd7a17

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /runtime
RUN apt-get update && \
    apt-get upgrade -y && \
    rm -rf /var/lib/apt/lists/*
COPY services/lodge_model_serving/requirements.lock /runtime/requirements.lock
RUN pip install --no-cache-dir --require-hashes -r /runtime/requirements.lock
COPY services/lodge_model_serving /runtime/lodge_model_serving

USER 65532:65532
EXPOSE 8080
CMD ["python", "-m", "uvicorn", "lodge_model_serving.app:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1", "--no-access-log"]
