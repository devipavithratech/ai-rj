#!/bin/sh
# Render the config from environment variables, then run Icecast in the foreground.
# Each password may instead come from a file: NAME_FILE=/run/secrets/... (Docker/k8s secrets).
#
# Directory listing (ENG-095), off by default:
#   ICECAST_YP=1                      add <directory> blocks and mark the live mounts public
#   ICECAST_YP_URLS="url1 url2"       YP endpoints (default: the Xiph directory)
#   ICECAST_YP_TIMEOUT=15             seconds per YP request
#   ICECAST_STREAM_NAME / _DESCRIPTION / _GENRE / _URL   what directories show (tools/distribution.py --env
#                                     prints these from content/station.yaml)
# ICECAST_RENDER_ONLY=1 renders the config to ICECAST_CONF_OUT (or stdout with "-") and exits: used by
# ops/check_configs.sh.
set -e
for name in ICECAST_SOURCE_PASSWORD ICECAST_RELAY_PASSWORD ICECAST_ADMIN_PASSWORD; do
  file_var="${name}_FILE"
  eval "file=\${$file_var:-}"
  if [ -n "$file" ] && [ -r "$file" ]; then
    eval "$name=\$(cat \"\$file\" | tr -d '\r\n')"
  fi
done
: "${ICECAST_SOURCE_PASSWORD:=hackme}"
: "${ICECAST_RELAY_PASSWORD:=hackme-relay}"
: "${ICECAST_ADMIN_PASSWORD:=hackme-admin}"
: "${ICECAST_LOGDIR:=/var/log/icecast2}"
: "${ICECAST_HOSTNAME:=localhost}"
: "${ICECAST_MAX_CLIENTS:=200}"
: "${ICECAST_YP:=0}"
: "${ICECAST_YP_URLS:=http://dir.xiph.org/cgi-bin/yp-cgi}"
: "${ICECAST_YP_TIMEOUT:=15}"
: "${ICECAST_STREAM_NAME:=AI-RJ Radio}"
: "${ICECAST_STREAM_DESCRIPTION:=AI-hosted radio}"
: "${ICECAST_STREAM_GENRE:=Various}"
: "${ICECAST_STREAM_URL:=http://${ICECAST_HOSTNAME}/}"

# XML-escape free text that ends up inside elements (a station name with "&" must not break the config).
xml_escape() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }
ICECAST_STREAM_NAME=$(xml_escape "$ICECAST_STREAM_NAME")
ICECAST_STREAM_DESCRIPTION=$(xml_escape "$ICECAST_STREAM_DESCRIPTION")
ICECAST_STREAM_GENRE=$(xml_escape "$ICECAST_STREAM_GENRE")
ICECAST_STREAM_URL=$(xml_escape "$ICECAST_STREAM_URL")

if [ "$ICECAST_YP" = "1" ] || [ "$ICECAST_YP" = "true" ]; then
  ICECAST_PUBLIC=1
  ICECAST_DIRECTORY_BLOCK=""
  for url in $ICECAST_YP_URLS; do
    ICECAST_DIRECTORY_BLOCK="${ICECAST_DIRECTORY_BLOCK}  <directory>
    <yp-url-timeout>${ICECAST_YP_TIMEOUT}</yp-url-timeout>
    <yp-url>$(xml_escape "$url")</yp-url>
  </directory>
"
  done
else
  ICECAST_PUBLIC=0
  ICECAST_DIRECTORY_BLOCK="  <!-- directory listing disabled (ICECAST_YP=0) -->"
fi
export ICECAST_SOURCE_PASSWORD ICECAST_RELAY_PASSWORD ICECAST_ADMIN_PASSWORD ICECAST_LOGDIR \
       ICECAST_HOSTNAME ICECAST_MAX_CLIENTS ICECAST_PUBLIC ICECAST_DIRECTORY_BLOCK \
       ICECAST_STREAM_NAME ICECAST_STREAM_DESCRIPTION ICECAST_STREAM_GENRE ICECAST_STREAM_URL
TMPL="${ICECAST_TMPL:-/etc/icecast/icecast.xml.tmpl}"
OUT="${ICECAST_CONF_OUT:-/etc/icecast/icecast.xml}"
VARS='${ICECAST_SOURCE_PASSWORD} ${ICECAST_RELAY_PASSWORD} ${ICECAST_ADMIN_PASSWORD} ${ICECAST_LOGDIR}
${ICECAST_HOSTNAME} ${ICECAST_MAX_CLIENTS} ${ICECAST_PUBLIC} ${ICECAST_DIRECTORY_BLOCK} ${ICECAST_STREAM_NAME}
${ICECAST_STREAM_DESCRIPTION} ${ICECAST_STREAM_GENRE} ${ICECAST_STREAM_URL}'
if [ "${ICECAST_RENDER_ONLY:-0}" = "1" ] && [ "$OUT" = "-" ]; then
  envsubst "$VARS" < "$TMPL"
  exit 0
fi
envsubst "$VARS" < "$TMPL" > "$OUT"
[ "${ICECAST_RENDER_ONLY:-0}" = "1" ] && exit 0
chown icecast2:icecast "$OUT" 2>/dev/null || true
exec icecast2 -c "$OUT"
