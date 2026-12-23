#!/usr/bin/env bash
# Ships a commit of Active Impact to its server (docs/design/DEPLOYMENT.md): ./deploy.sh [commit],
# origin/main by default, so push first. The commit's source goes up and its image is built there,
# tagged by it (active-impact-app:<tag>, the newest 5 kept, so an undo builds nothing); its
# docker-compose.prod.yml and scripts/backup.sh go into place and its backup service backs the
# database up (on a new box, none yet: nothing), then every backup of the box's not yet here comes
# home (scripts/pull-backups.sh); .env's TAG brings the app up on it, migrating as it boots; its
# Caddyfile goes to the box's front, Vouch's Caddy, validated, then reloaded; then a live check,
# which only reads.
set -euo pipefail
cd "$(dirname "$0")"
box=scripts/box.sh  # a command on the box

git fetch -q origin
ref=${1:-origin/main}
tag=$(git rev-parse --short "$ref")
echo "shipping $tag ($(git log -1 --format=%s "$ref" | cut -c1-70))"
git show "$ref:docker-compose.prod.yml" | grep -qx '  backup:' || {  # its backup runs in it, below
  echo "!! $tag has no backup service: an undo reaches only commits with one"; exit 1; }

git archive --format=tar "$ref" | gzip | $box "set -e
s=/root/active-impact/src-$tag; rm -rf \$s; mkdir -p \$s; tar -xz -C \$s
docker image inspect active-impact-app:$tag >/dev/null 2>&1 || docker build -q -t active-impact-app:$tag \$s >/dev/null"
echo "  active-impact-app:$tag on the box (built, unless it was there)"

b=$($box "set -e; cd /root/active-impact; cp src-$tag/docker-compose.prod.yml src-$tag/scripts/backup.sh .
  if docker volume inspect active-impact_pgdata >/dev/null 2>&1; then
    docker compose --progress quiet -f docker-compose.prod.yml run --rm --no-deps -T backup sh /backup.sh
  else echo none; fi" </dev/null)
: "${b:?the backup named no file}"
if [ "$b" = none ]; then echo "  no database on the box yet, so no backup: a new box (DEPLOYMENT.md)"
else echo "  backed up: /root/active-impact/backups/$b"; fi
bad=0
scripts/pull-backups.sh || bad=1

$box "bash -s $tag" <<'BOX'
# This script is bash's stdin, so each command here that reads stdin reads </dev/null instead.
set -euo pipefail
tag=$1
cd /root/active-impact
dc="docker compose -f docker-compose.prod.yml"
was=$(sed -n 's/^TAG=//p' .env)
grep -q '^TAG=' .env && sed -i "s/^TAG=.*/TAG=$tag/" .env || echo "TAG=$tag" >> .env
set -a; . ./.env; set +a
sed "s|{\$SITE_ADDRESS}|${SITE_ADDRESS:?}|" "src-$tag/Caddyfile" > site.new
rm -rf "src-$tag"

echo "  up on $tag (was ${was:-none}), migrating as it boots"
$dc up -d --remove-orphans --quiet-pull </dev/null 2>&1 | grep -vE 'Running|Waiting|Healthy|Creat|Start' || true
for i in $(seq 90); do
  $dc exec -T app python -c 'import urllib.request as u; u.urlopen("http://localhost:8000/api/health", timeout=3)' </dev/null 2>/dev/null && break
  [ "$i" -lt 90 ] || { echo "!! not healthy:"; $dc logs --tail 40 app </dev/null; exit 1; }
  sleep 2
done
echo "  healthy"

# The site, on the front: validated, then reloaded; a file it refuses is put back as it was, since a
# bad one stops the front at its next start, every app's site with it (Vouch's RUNBOOK, "The front").
site=/root/sites/active-impact.caddy
if cmp -s site.new "$site"; then rm site.new; else
  if [ -e "$site" ]; then cp -p "$site" site.before; else rm -f site.before; fi
  mv site.new "$site"
  front() { docker exec front caddy "$1" --config /etc/caddy/Caddyfile --adapter caddyfile </dev/null 2>&1; }
  out=$(front validate && front reload) || {
    if [ -e site.before ]; then mv site.before "$site"; else rm -f "$site"; fi
    echo "!! the front kept its last config: $(tail -3 <<<"$out")" >&2; exit 1; }
  rm -f site.before
  echo "  the front reloaded on the site"
fi
docker images active-impact-app --format '{{.Repository}}:{{.Tag}}' | tail -n +6 | xargs -r docker rmi >/dev/null 2>&1 || true
BOX

# Live, reading only: each of the site's names runs the tag over HTTPS, its certificate valid.
names=$($box 'set -a; . /root/active-impact/.env; echo "$SITE_ADDRESS" | tr , " "')
for name in $names; do
  v=
  for i in $(seq 30); do  # a new name's certificate takes a moment
    v=$(curl -sfL --max-time 10 "https://$name/api/version") && break
    sleep 2
  done
  if [[ $v == *"\"$tag\""* ]]; then echo "✓ https://$name runs $tag"
  else echo "✗ https://$name/api/version: ${v:-no answer (certificate or server)}"; bad=1; fi
done
exit $bad
