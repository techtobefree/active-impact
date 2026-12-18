#!/usr/bin/env bash
# The box's backups home (docs/design/DEPLOYMENT.md, "Backups"), run by each deploy:
# scripts/pull-backups.sh [here], /shared/impact-live/backups by default. Each of the box's not yet
# here comes in, whole or not at all, and here keeps the newest 30 of each kind, the daily ones and
# the deploy's, counted apart, as the box does (scripts/backup.sh). A line for what came; a loud line,
# and exit 1, when one fails to come or the box's newest daily backup is over 26 hours old: that is
# how a dead backup loop is found.
set -uo pipefail
umask 077  # what a backup holds is every secret the app keeps (scripts/backup.sh)
here=${1:-/shared/impact-live/backups} keep=30 bad=0 n=0
box="$(dirname "$0")/box.sh"
mkdir -p "$here"
there=$("$box" "ls /root/active-impact/backups" </dev/null 2>&1) || { echo "✗ the box's backups: $there"; exit 1; }
for kind in -daily ''; do
  name="[0-9]{8}-[0-9]{6}$kind\.sql\.gz"  # a backup's of this kind, as scripts/backup.sh names it
  for b in $({ grep -xE "$name" <<<"$there"; ls "$here" | grep -xE "$name"; } | sort -u | tail -n $keep); do
    [ -e "$here/$b" ] && continue
    if "$box" "cat /root/active-impact/backups/$b" </dev/null > "$here/$b.part" && mv "$here/$b.part" "$here/$b"
    then n=$((n + 1))
    else rm -f "$here/$b.part"; echo "✗ bringing home $b failed"; bad=1; fi
  done
  ls "$here" | grep -xE "$name" | sort -r | tail -n +$((keep + 1)) | while read -r old; do rm -f "$here/$old"; done
done
echo "  $n of the box's backups brought home to $here, the newest $keep of each kind kept"
daily=$(grep -xE '[0-9]{8}-[0-9]{6}-daily\.sql\.gz' <<<"$there" | sort | tail -1)
late="its backup service is not making them (docker compose logs backup)"
if [ -z "$daily" ]; then echo "✗ no daily backup on the box: $late"; bad=1
elif (( $(date +%s) - $(date -ud "${daily:0:8} ${daily:9:2}:${daily:11:2}:${daily:13:2}" +%s) > 26 * 3600 )); then
  echo "✗ the box's newest daily backup is $daily, over 26 hours old: $late"; bad=1
else echo "✓ the box's newest daily backup is $daily"; fi
exit $bad
