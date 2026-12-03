FROM debian:12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends icecast2 gettext-base curl ca-certificates mime-support \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /etc/icecast
COPY icecast.xml.tmpl /etc/icecast/icecast.xml.tmpl
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD curl -fsS http://localhost:8000/status-json.xsl >/dev/null || exit 1
ENTRYPOINT ["/entrypoint.sh"]
