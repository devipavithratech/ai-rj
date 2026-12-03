# API image (FastAPI, Agent E). Build context: the project root, because the API imports the
# orchestrator packages:   docker build -f api/Dockerfile -t ai-rj-api .
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/orchestrator:/app \
    CONTENT_DIR=/content DATA_DIR=/data
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg tzdata ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY orchestrator/requirements.txt /tmp/req-orchestrator.txt
COPY api/ /app/api/
RUN pip install --no-cache-dir -r /tmp/req-orchestrator.txt \
 && if [ -f /app/api/requirements.txt ]; then pip install --no-cache-dir -r /app/api/requirements.txt; \
    else pip install --no-cache-dir "fastapi>=0.110" "uvicorn[standard]>=0.29"; fi
COPY orchestrator/ /app/orchestrator/
# Optional voice-note ASR helpers (imported as the `realtime` package from /app).
COPY realtime/ /app/realtime/
# Editable station content is baked in as the release default; compose bind-mounts ./content over
# it, k8s copies it onto the shared volume (see k8s/12-api.yaml initContainer).
COPY content/ /content/
# Runs as root like before: /data is a host bind mount in compose. To harden, chown the volume
# and add `USER 10001` (k8s: securityContext.runAsUser + fsGroup).
WORKDIR /app/api
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=4s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3)" || exit 1
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*"]
