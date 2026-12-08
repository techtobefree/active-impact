#!/bin/bash
# Backs up the live database (docs/design/DEPLOYMENT.md, "Backups"). Run on the box: dumps it into
# /opt/active-impact/backups/<UTC time>.sql.gz and prints that path. deploy.sh runs it before every
# ship and keeps a copy on the dev box.
set -euo pipefail
cd /opt/active-impact
mkdir -p backups
f=backups/$(date -u +%Y%m%d-%H%M%S).sql.gz
# </dev/null: piped in by deploy.sh, the script is stdin, which exec would read
docker compose -f docker-compose.prod.yml exec -T postgres pg_dump -U postgres impact </dev/null | gzip > "$f.part"
mv "$f.part" "$f"
echo "$f"
