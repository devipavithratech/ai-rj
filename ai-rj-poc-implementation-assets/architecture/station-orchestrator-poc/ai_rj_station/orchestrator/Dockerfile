# Orchestrator image (build context: ./orchestrator). Also used by the probe CronJob/service.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg espeak-ng tzdata ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Every package (adk/, models/, guardrails/, tts/, audio/, clock/, selector/, ...) — see .dockerignore
COPY . .
# Runs as root like before: /data is a host bind mount in compose. To harden, chown the volume
# and add `USER 10001` (k8s: securityContext.runAsUser + fsGroup).
CMD ["python", "station.py"]
