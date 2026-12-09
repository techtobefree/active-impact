#!/bin/bash
# A command on Active Impact's server: scripts/box.sh '<command>'; none opens a shell. stdin goes
# through, so a commit's source can be piped up (deploy.sh). The host key is deploy.known_hosts: a
# box answering with another is refused.
exec ssh -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile="$(dirname "$0")/../deploy.known_hosts" root@192.241.130.180 "$@"
