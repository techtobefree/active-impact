#!/usr/bin/env bash
# Ships a commit of Active Impact to its server (docs/design/DEPLOYMENT.md): ./deploy.sh [commit],
# origin/main by default, so push first. The commit's source goes up and its image is built there,
# tagged by it (active-impact-app:<tag>, the newest 5 kept, so an undo builds nothing); the
# database is backed up, on the box and here; the commit's docker-compose.prod.yml and .env's TAG
# bring the app up on it, migrating as it boots; its Caddyfile goes into Lit's Caddy, the box's
# front door, reloaded as Lit's up.sh does; then a live check, which only reads.
set -euo pipefail
cd "$(dirname "$0")"
box() {  # a command on the box, its host key pinned: a box answering with another is refused
  ssh -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile=deploy.known_hosts root@192.241.130.180 "$@"
}
here=/shared/impact-live/backups  # the backups' copy on the dev box

git fetch -q origin
ref=${1:-origin/main}
tag=$(git rev-parse --short "$ref")
echo "shipping $tag ($(git log -1 --format=%s "$ref" | cut -c1-70))"

git archive --format=tar "$ref" | gzip | box "set -e
s=/opt/active-impact/src-$tag; rm -rf \$s; mkdir -p \$s; tar -xz -C \$s
docker image inspect active-impact-app:$tag >/dev/null 2>&1 || docker build -q -t active-impact-app:$tag \$s >/dev/null"
echo "  active-impact-app:$tag on the box (built, unless it was there)"

b=$(box 'bash -s' < scripts/backup.sh)
: "${b:?the backup named no file}"
mkdir -p "$here"
box "cat /opt/active-impact/$b" > "$here/${b#backups/}.part"
mv "$here/${b#backups/}.part" "$here/${b#backups/}"
echo "  backed up: /opt/active-impact/$b on the box, $here/${b#backups/} here"

box "bash -s $tag" <<'BOX'
# This script is bash's stdin, so each command here that reads stdin reads </dev/null instead.
set -euo pipefail
tag=$1
cd /opt/active-impact
dc="docker compose -f docker-compose.prod.yml"
was=$(sed -n 's/^TAG=//p' .env)
cp "src-$tag/docker-compose.prod.yml" .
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

# The site, in Lit's Caddy: one it refuses is put back as it was, so Lit's own reloads go on.
site=/root/lit/sites/active-impact.caddy
if cmp -s site.new "$site"; then rm site.new; else
  if [ -e "$site" ]; then cp -p "$site" site.before; else rm -f site.before; fi
  mv site.new "$site"
  out=$(cd /root/lit && docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile </dev/null 2>&1) || {
    if [ -e site.before ]; then mv site.before "$site"; else rm -f "$site"; fi
    echo "!! Caddy kept its last config: $out" >&2; exit 1; }
  rm -f site.before
  echo "  Caddy reloaded on the site"
fi
docker images active-impact-app --format '{{.Repository}}:{{.Tag}}' | tail -n +6 | xargs -r docker rmi >/dev/null 2>&1 || true
BOX

# Live, reading only: each of the site's names runs the tag over HTTPS, its certificate valid, and
# Lit's site, behind the same Caddy, still answers.
{ read -r names; read -r lit; } < <(box 'set -a; . /opt/active-impact/.env; echo "$SITE_ADDRESS" | tr , " "; sed -n "s/^LIT_URL=//p" /root/lit/.env')
bad=0
for name in $names; do
  v=
  for i in $(seq 30); do  # a new name's certificate takes a moment
    v=$(curl -sf --max-time 10 "https://$name/api/version") && break
    sleep 2
  done
  if [[ $v == *"\"$tag\""* ]]; then echo "✓ https://$name runs $tag"
  else echo "✗ https://$name/api/version: ${v:-no answer (certificate or server)}"; bad=1; fi
done
r=$(curl -s -o /dev/null --max-time 15 -w '%{http_code}' "$lit/signin")
if [ "$r" = 200 ]; then echo "✓ Lit answers at $lit"; else echo "✗ Lit's $lit/signin: $r"; bad=1; fi
exit $bad
