#!/bin/sh
# AI-RJ backup (ENG-101): Postgres dump + editable content + irreplaceable media, with retention.
#
#   BACKUP_DIR=/backups DATA_DIR=/data CONTENT_DIR=/content DATABASE_URL=postgresql://... ./backup.sh
#
# Produces $BACKUP_DIR/<UTC timestamp>/ containing
#   postgres.dump     pg_dump custom format (restore with scripts/restore.sh / pg_restore)
#   base/             pg_basebackup (base.tar.gz + pg_wal.tar.gz; first needed WAL file in base/WAL_START)
#                     for point-in-time recovery with the WAL archive: `restore.sh <dir> --db --target-time T`.
#                     PG_BASEBACKUP=auto (default: try, warn if the role lacks REPLICATION) | 1 (must
#                     succeed) | 0 (skip). Needs a replication pg_hba entry (ops/postgres/pg_hba.conf).
#   station.db        SQLite file instead, when DATABASE_URL is unset or sqlite (online .backup copy
#                     if the sqlite3 CLI exists, plain copy otherwise)
#   content.tar.gz    $CONTENT_DIR (programs, personas, clocks, guardrails, ...)
#   media.tar.gz      $DATA_DIR/{music,safe,jingles,beds,fallback} (rendered/cache/tmp/hls are derived: skipped)
#   SHA256SUMS        checksums of the above
# then deletes backup folders older than RETENTION_DAYS (default 14). Optional off-site copy:
#   BACKUP_S3_URI=s3://bucket/prefix (aws CLI) or minio/bucket/prefix (MinIO `mc`, alias preconfigured)
# WAL_ARCHIVE_DIR (the Postgres archive_command target, compose volume `walarchive`): after retention,
# WAL older than the oldest kept base backup is removed with pg_archivecleanup; with BACKUP_S3_URI the
# archive is synced off-site too. Without base backups only the daily dumps are restorable.
# POSIX sh: runs in the postgres:16 image (compose `backup` service, k8s CronJob) or on the VM.
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
DATA_DIR="${DATA_DIR:-/data}"
CONTENT_DIR="${CONTENT_DIR:-/content}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
MEDIA_DIRS="${MEDIA_DIRS:-music safe jingles beds fallback}"
PG_BASEBACKUP="${PG_BASEBACKUP:-auto}"
WAL_ARCHIVE_DIR="${WAL_ARCHIVE_DIR:-}"

# DATABASE_URL may also come from a secret file (DATABASE_URL_FILE).
if [ -n "${DATABASE_URL_FILE:-}" ] && [ -r "${DATABASE_URL_FILE}" ]; then
  DATABASE_URL="$(tr -d '\r\n' < "$DATABASE_URL_FILE")"
fi
DATABASE_URL="${DATABASE_URL:-}"

log() { echo "[backup $(date -u +%H:%M:%S)] $*"; }

ts="$(date -u +%Y%m%dT%H%M%SZ)"
out="$BACKUP_DIR/$ts"
mkdir -p "$out"
log "writing $out"

case "$DATABASE_URL" in
  postgres*)
    # libpq does not understand SQLAlchemy's driver suffix (postgresql+psycopg://)
    pg_url="$(echo "$DATABASE_URL" | sed -e 's#^postgresql+[a-z0-9]*://#postgresql://#' -e 's#^postgres+[a-z0-9]*://#postgresql://#')"
    log "pg_dump"
    pg_dump --format=custom --no-owner --no-privileges --file "$out/postgres.dump" "$pg_url"
    if [ "$PG_BASEBACKUP" != "0" ]; then
      log "pg_basebackup (PITR base)"
      if pg_basebackup --dbname="$pg_url" --pgdata="$out/base" --format=tar --gzip --wal-method=stream \
           --checkpoint=fast --label="airj $ts" --no-password; then
        # first WAL segment this base needs (WAL pruning keeps everything from the oldest kept one)
        tar -xzOf "$out/base/base.tar.gz" backup_label 2>/dev/null \
          | sed -n 's/^START WAL LOCATION: .*(file \([0-9A-F]*\)).*/\1/p' > "$out/base/WAL_START" || true
        log "base backup ok (WAL start $(cat "$out/base/WAL_START" 2>/dev/null))"
      else
        rm -rf "$out/base"
        if [ "$PG_BASEBACKUP" = "1" ]; then log "pg_basebackup FAILED"; exit 1; fi
        log "WARNING: pg_basebackup failed (REPLICATION role / pg_hba?): dump only, no PITR base"
      fi
    fi
    ;;
  ""|sqlite*)
    db="${DATABASE_URL#sqlite:///}"
    [ -n "$db" ] && [ "$db" != "$DATABASE_URL" ] || db="$DATA_DIR/station.db"
    if [ -f "$db" ]; then
      if command -v sqlite3 >/dev/null 2>&1; then
        sqlite3 "$db" ".backup '$out/station.db'"
      else
        cp "$db" "$out/station.db"
      fi
      log "sqlite copied from $db"
    else
      log "no database found ($db): skipping"
    fi
    ;;
  *) log "unsupported DATABASE_URL scheme: skipping database" ;;
esac

if [ -d "$CONTENT_DIR" ]; then
  tar -czf "$out/content.tar.gz" -C "$(dirname "$CONTENT_DIR")" "$(basename "$CONTENT_DIR")"
  log "content archived"
else
  log "no content dir $CONTENT_DIR: skipping"
fi

present=""
for d in $MEDIA_DIRS; do
  [ -d "$DATA_DIR/$d" ] && present="$present $d"
done
if [ -n "$present" ]; then
  # shellcheck disable=SC2086
  tar -czf "$out/media.tar.gz" -C "$DATA_DIR" $present
  log "media archived:$present"
fi

(cd "$out" && find . -type f ! -name SHA256SUMS | sort | xargs sha256sum > SHA256SUMS 2>/dev/null || true)

if [ -n "${BACKUP_S3_URI:-}" ]; then
  if command -v aws >/dev/null 2>&1 && [ "${BACKUP_S3_URI#s3://}" != "$BACKUP_S3_URI" ]; then
    aws s3 cp --recursive "$out" "$BACKUP_S3_URI/$ts" && log "uploaded to $BACKUP_S3_URI/$ts"
  elif command -v mc >/dev/null 2>&1; then
    mc cp --recursive "$out" "$BACKUP_S3_URI/$ts" && log "uploaded to $BACKUP_S3_URI/$ts"
  else
    log "WARNING: BACKUP_S3_URI set but neither aws nor mc is installed: off-site copy skipped"
  fi
  if [ -n "$WAL_ARCHIVE_DIR" ] && [ -d "$WAL_ARCHIVE_DIR" ]; then
    if command -v aws >/dev/null 2>&1 && [ "${BACKUP_S3_URI#s3://}" != "$BACKUP_S3_URI" ]; then
      aws s3 sync "$WAL_ARCHIVE_DIR" "$BACKUP_S3_URI/wal" && log "WAL archive synced to $BACKUP_S3_URI/wal"
    elif command -v mc >/dev/null 2>&1; then
      mc mirror --overwrite "$WAL_ARCHIVE_DIR" "$BACKUP_S3_URI/wal" && log "WAL archive mirrored to $BACKUP_S3_URI/wal"
    fi
  fi
fi

# Retention: only folders that look like our timestamps.
find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '20*T*Z' -mtime +"$RETENTION_DAYS" \
  -exec rm -rf {} + 2>/dev/null || true

# WAL archive retention: keep everything the oldest remaining base backup needs for PITR.
if [ -n "$WAL_ARCHIVE_DIR" ] && [ -d "$WAL_ARCHIVE_DIR" ] && [ -w "$WAL_ARCHIVE_DIR" ]; then
  oldest="$(ls -1 "$BACKUP_DIR"/20*T*Z/base/WAL_START 2>/dev/null | sort | head -n 1)"
  start=""
  [ -n "$oldest" ] && start="$(tr -d '\r\n' < "$oldest")"
  if [ -n "$start" ] && command -v pg_archivecleanup >/dev/null 2>&1; then
    pg_archivecleanup "$WAL_ARCHIVE_DIR" "$start" && log "WAL archive pruned before $start"
  fi
fi
log "done ($(du -sh "$out" | cut -f1))"
