# Web edge image: React player/admin build (web/, Vite) served by nginx, which also proxies
# /api/, /ws/, the streams and /hls/ (web/nginx.conf). Used by compose and Kubernetes.
#   docker build -f ops/web/Dockerfile -t ai-rj-web .

# ---- 1. build the React app ------------------------------------------------------------------
FROM node:22-alpine AS build
WORKDIR /app
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- 2. nginx edge -----------------------------------------------------------------------------
FROM nginx:1.27-alpine
COPY --from=build /app/dist/ /usr/share/nginx/html/
RUN mkdir -p /etc/nginx/templates
COPY web/nginx.conf /etc/nginx/templates/default.conf.template
# Compose-style defaults; override per environment (k8s: see k8s/13-web.yaml).
ENV NGINX_RESOLVER=127.0.0.11 API_UPSTREAM=api:8080 ICECAST_UPSTREAM=icecast:8000 \
    NGINX_TRUSTED_PROXY=127.0.0.1/32
HEALTHCHECK --interval=15s --timeout=3s CMD wget -qO- http://127.0.0.1/healthz >/dev/null || exit 1
