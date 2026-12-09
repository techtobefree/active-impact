#!/bin/sh
# Backs up the live database (docs/design/DEPLOYMENT.md, "Backups"). Run in the box's backup service
# (docker-compose.prod.yml), whose working directory is the backups: dumps the database into <UTC
# time>.sql.gz, whole or not at all, keeps the newest 30 backups, removing no other file, and prints
# the new one's name. The service runs it each day as `backup.sh daily` (<UTC time>-daily.sql.gz);
# deploy.sh before each ship.
set -eu
f=$(date -u +%Y%m%d-%H%M%S)
[ "${1:-}" = daily ] && f=$f-daily
pg_dump -Z 6 -f "$f.sql.gz.part" || { rm -f "$f.sql.gz.part"; exit 1; }  # PGHOST etc. from the service
mv "$f.sql.gz.part" "$f.sql.gz"
ls | grep -xE '[0-9]{8}-[0-9]{6}(-daily)?\.sql\.gz' | sort -r | tail -n +31 | while read -r old; do rm -f "$old"; done
echo "$f.sql.gz"
