#!/bin/sh
# Restore an AI-RJ backup made by scripts/backup.sh (ENG-101). See docs/runbooks/restore.md.
#
#   ./restore.sh /backups/20261007T020000Z [--db] [--content] [--media] [--yes]
#   ./restore.sh /backups/20261007T020000Z --db --target-time '2026-10-08 09:30:00+00' [--yes]
#   ./restore.sh /backups/20261007T020000Z --db --pitr                (replay all archived WAL)
#
# With no component flag everything present in the backup is restored. Stop the orchestrator
# and API first (Liquidsoap can keep playing the safe playlist).
#
# Logical restore (default): pg_restore --clean --if-exists of postgres.dump into DATABASE_URL (the
# database must exist), or the SQLite file.
#
# Point-in-time recovery (--target-time T or --pitr): needs the backup's base/ (pg_basebackup) and the
# WAL archive (WAL_ARCHIVE_DIR / --wal-archive, default /wal-archive). Runs where the Postgres data
# directory is mounted (PGDATA / --pgdata, default /var/lib/postgresql/data) with Postgres STOPPED
# (compose: `docker compose --profile restore run --rm pitr-restore ...`). The current contents of
# PGDATA are moved into PGDATA/pitr-previous-<ts>/ (delete it once the restore is verified), the base
# backup is unpacked, and recovery.signal + restore_command/recovery_target_time are written. The next
# Postgres start replays WAL up to T (inclusive) and promotes. T is any timestamptz literal; give the
# zone explicitly ('2026-10-08 09:30:00+00'), otherwise the server's TimeZone applies.
set -eu

usage() { echo "usage: $0 <backup-dir> [--db] [--content] [--media] [--yes] [--target-time T | --pitr] [--pgdata DIR] [--wal-archive DIR]"; exit 2; }
src="${1:-}"
[ -n "$src" ] && [ -d "$src" ] || usage
shift
DATA_DIR="${DATA_DIR:-/data}"
CONTENT_DIR="${CONTENT_DIR:-/content}"
PGDATA="${PGDATA:-/var/lib/postgresql/data}"
WAL_ARCHIVE_DIR="${WAL_ARCHIVE_DIR:-/wal-archive}"
if [ -n "${DATABASE_URL_FILE:-}" ] && [ -r "${DATABASE_URL_FILE}" ]; then
  DATABASE_URL="$(tr -d '\r\n' < "$DATABASE_URL_FILE")"
fi
DATABASE_URL="${DATABASE_URL:-}"

want_db=0 want_content=0 want_media=0 yes=0 pitr=0 target_time=""
while [ $# -gt 0 ]; do
  case "$1" in
    --db) want_db=1 ;; --content) want_content=1 ;; --media) want_media=1 ;; --yes) yes=1 ;;
    --pitr) pitr=1 ;;
    --target-time) [ $# -ge 2 ] || usage; target_time="$2"; pitr=1; shift ;;
    --target-time=*) target_time="${1#--target-time=}"; pitr=1 ;;
    --pgdata) [ $# -ge 2 ] || usage; PGDATA="$2"; shift ;;
    --wal-archive) [ $# -ge 2 ] || usage; WAL_ARCHIVE_DIR="$2"; shift ;;
    *) echo "unknown option $1"; usage ;;
  esac
  shift
done
[ $want_db$want_content$want_media = 000 ] && { want_db=1; want_content=1; want_media=1; }
case "$target_time" in *"'"*) echo "--target-time must not contain quotes"; exit 2 ;; esac

if [ -f "$src/SHA256SUMS" ]; then
  (cd "$src" && sha256sum -c --quiet SHA256SUMS) || { echo "checksum mismatch: refusing to restore"; exit 1; }
fi

if [ $pitr -eq 1 ]; then
  [ $want_db -eq 1 ] || { echo "--target-time/--pitr restore the database: add --db"; exit 2; }
  [ -f "$src/base/base.tar.gz" ] || { echo "no base backup in $src/base (taken with PG_BASEBACKUP)"; exit 1; }
  [ -d "$WAL_ARCHIVE_DIR" ] || { echo "WAL archive $WAL_ARCHIVE_DIR not found (--wal-archive)"; exit 1; }
  what="PITR into PGDATA=$PGDATA up to ${target_time:-the end of the WAL archive} (WAL from $WAL_ARCHIVE_DIR)"
else
  what="DB=$(echo "$DATABASE_URL" | sed 's#://[^@]*@#://***@#')"
fi

if [ $yes -ne 1 ]; then
  printf 'Restore %s into DATA_DIR=%s CONTENT_DIR=%s %s ? [y/N] ' "$src" "$DATA_DIR" "$CONTENT_DIR" "$what"
  read -r ans; [ "$ans" = y ] || [ "$ans" = Y ] || { echo aborted; exit 1; }
fi

pitr_restore() {
  if [ -f "$PGDATA/postmaster.pid" ]; then
    echo "$PGDATA/postmaster.pid exists: stop Postgres first"; exit 1
  fi
  ts="$(date -u +%Y%m%dT%H%M%SZ)"
  mkdir -p "$PGDATA"
  if [ -n "$(ls -A "$PGDATA" 2>/dev/null)" ]; then
    keep="$PGDATA/pitr-previous-$ts"
    mkdir "$keep"
    for f in "$PGDATA"/* "$PGDATA"/.[!.]*; do
      [ -e "$f" ] || continue
      case "$f" in "$keep"|"$PGDATA"/pitr-previous-*) continue ;; esac
      mv "$f" "$keep/"
    done
    echo "previous data directory moved to $keep"
  fi
  tar -xzf "$src/base/base.tar.gz" -C "$PGDATA"
  if [ -f "$src/base/pg_wal.tar.gz" ]; then
    mkdir -p "$PGDATA/pg_wal"
    tar -xzf "$src/base/pg_wal.tar.gz" -C "$PGDATA/pg_wal"
  fi
  {
    echo ""
    echo "# --- point-in-time recovery written by scripts/restore.sh at $ts ---"
    echo "restore_command = 'cp $WAL_ARCHIVE_DIR/%f %p'"
    if [ -n "$target_time" ]; then
      echo "recovery_target_time = '$target_time'"
      echo "recovery_target_inclusive = on"
    fi
    echo "recovery_target_action = 'promote'"
  } >> "$PGDATA/postgresql.auto.conf"
  touch "$PGDATA/recovery.signal"
  if [ "$(id -u)" = 0 ] && id postgres >/dev/null 2>&1; then
    chown -R postgres:postgres "$PGDATA"
  fi
  chmod 700 "$PGDATA"
  echo "PITR prepared: start Postgres; it replays WAL to ${target_time:-the end of the archive} and promotes."
  echo "Check: SELECT pg_is_in_recovery();  (false when done)  then remove the recovery lines from"
  echo "postgresql.auto.conf (ALTER SYSTEM RESET restore_command, recovery_target_time ...) and take a new backup."
}

if [ $want_db -eq 1 ]; then
  if [ $pitr -eq 1 ]; then
    pitr_restore
  elif [ -f "$src/postgres.dump" ]; then
    pg_url="$(echo "$DATABASE_URL" | sed -e 's#^postgresql+[a-z0-9]*://#postgresql://#')"
    [ -n "$pg_url" ] || { echo "DATABASE_URL is required to restore postgres.dump"; exit 1; }
    pg_restore --clean --if-exists --no-owner --no-privileges --dbname "$pg_url" "$src/postgres.dump"
    echo "postgres restored"
  elif [ -f "$src/station.db" ]; then
    db="${DATABASE_URL#sqlite:///}"
    [ -n "$db" ] && [ "$db" != "$DATABASE_URL" ] || db="$DATA_DIR/station.db"
    mkdir -p "$(dirname "$db")"
    if [ -f "$db" ]; then cp "$db" "$db.before-restore"; fi
    cp "$src/station.db" "$db"
    echo "sqlite restored to $db (previous copy: $db.before-restore)"
  fi
fi

if [ $want_content -eq 1 ] && [ -f "$src/content.tar.gz" ]; then
  parent="$(dirname "$CONTENT_DIR")"
  mkdir -p "$parent"
  tmp="$(mktemp -d)"
  tar -xzf "$src/content.tar.gz" -C "$tmp"
  mkdir -p "$CONTENT_DIR"
  cp -a "$tmp"/*/. "$CONTENT_DIR"/
  rm -rf "$tmp"
  echo "content restored to $CONTENT_DIR"
fi

if [ $want_media -eq 1 ] && [ -f "$src/media.tar.gz" ]; then
  mkdir -p "$DATA_DIR"
  tar -xzf "$src/media.tar.gz" -C "$DATA_DIR"
  echo "media restored into $DATA_DIR"
fi
echo "restore finished: start orchestrator + API again and run the checks in docs/runbooks/restore.md"
