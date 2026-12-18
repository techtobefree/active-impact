#!/bin/bash
# A command on Active Impact's server, Hetzner's `apps` (docs/design/DEPLOYMENT.md):
# scripts/box.sh '<command>'; none opens a shell. stdin goes through, so a commit's source can be
# piped up (deploy.sh). The box is the one deploy.known_hosts pins, its address and its host key: a
# box answering with another key is refused.
k="$(dirname "$0")/../deploy.known_hosts"
exec ssh -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile="$k" "root@$(awk 'NF {print $1; exit}' "$k")" "$@"
