#!/usr/bin/env sh
# Nightly backup: PostgreSQL dump + uploaded files (payslips, documents, exports).
# Run from the repo root, e.g. from cron at 01:30:
#   30 1 * * * cd /opt/payrolls && ./deploy/backup.sh >> /var/log/payrolls-backup.log 2>&1
# Copy ./backups to another machine or cloud storage as well: a backup on the same disk
# does not survive a disk failure. Keep .env.prod with it (separately and securely):
# the database is useless without the encryption keys in it.
set -eu

KEEP_DAYS="${KEEP_DAYS:-30}"
STAMP="$(date +%Y-%m-%d_%H%M)"
DIR="./backups"
COMPOSE="docker compose --env-file .env.prod -f docker-compose.prod.yml"
mkdir -p "$DIR"

echo "[$STAMP] database"
$COMPOSE exec -T db pg_dump -U payrolls -d payrolls -Fc > "$DIR/db_$STAMP.dump"

echo "[$STAMP] files"
docker run --rm -v payrolls_minio-data:/data:ro -v "$(pwd)/backups:/backup" alpine \
    tar czf "/backup/files_$STAMP.tar.gz" -C /data .

echo "[$STAMP] removing backups older than $KEEP_DAYS days"
find "$DIR" -name 'db_*.dump' -mtime +"$KEEP_DAYS" -delete
find "$DIR" -name 'files_*.tar.gz' -mtime +"$KEEP_DAYS" -delete
echo "[$STAMP] done"
