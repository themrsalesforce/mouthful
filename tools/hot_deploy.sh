#!/bin/sh
# Copy repo files into a running container and reload gunicorn without
# restarting it, so pending setup envelopes in /dev/shm survive.
# This script has no built-in host. Point it at your own server.
#
# Required:
#   DEPLOY_HOST          SSH host name or address
# Optional:
#   DEPLOY_USER          SSH user (default: ubuntu)
#   DEPLOY_CONTAINER     container name (default: morselogue)
#   DEPLOY_SSH           extra options for ssh and scp, such as "-i ~/.ssh/deploy"
#   DEPLOY_BACKUP_CMD    remote command to run before the copy
#
# Example:
#   DEPLOY_HOST=203.0.113.10 \
#   DEPLOY_BACKUP_CMD='sudo /opt/mouthful/daily-backup' \
#   tools/hot_deploy.sh app.py static/journal.js
set -eu
cd "$(dirname "$0")/.."
: "${DEPLOY_HOST:?Set DEPLOY_HOST to the SSH host.}"
user="${DEPLOY_USER:-ubuntu}"
container="${DEPLOY_CONTAINER:-morselogue}"
remote="${user}@${DEPLOY_HOST}"
[ $# -gt 0 ] || { echo "Name the files to deploy." >&2; exit 2; }
for f in "$@"; do [ -f "$f" ] || { echo "Missing $f" >&2; exit 2; }; done

quote() {
  printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

D=$(mktemp -d)
trap 'rm -rf "$D"' EXIT
tar -cf "$D/release.tar" "$@"
if [ -n "${DEPLOY_BACKUP_CMD:-}" ]; then
  # shellcheck disable=SC2086
  ssh ${DEPLOY_SSH:-} "$remote" "$DEPLOY_BACKUP_CMD"
fi
# shellcheck disable=SC2086
scp -q ${DEPLOY_SSH:-} "$D/release.tar" "$remote:/tmp/mouthful-release.tar"

files=""
for f in "$@"; do
  files="$files $(quote "$f")"
done
container_q=$(quote "$container")
# shellcheck disable=SC2086
ssh ${DEPLOY_SSH:-} "$remote" "set -eu
  container=$container_q
  echo setup-links-before: \$(sudo docker exec \"\$container\" sh -c 'ls /dev/shm | grep -c journal-handoff' || true)
  T=\$(mktemp -d)
  tar -xf /tmp/mouthful-release.tar -C \"\$T\"
  rm -f /tmp/mouthful-release.tar
  for f in $files; do
    sudo docker cp \"\$T/\$f\" \"\$container:/app/\$f\"
    sudo docker exec -u 0 \"\$container\" chmod 644 \"/app/\$f\"
  done
  rm -rf \"\$T\"
  sudo docker kill -s HUP \"\$container\" >/dev/null
  sleep 5
  for f in $files; do
    echo \"\$(sudo docker exec \"\$container\" sha256sum /app/\$f)\"
  done
  echo setup-links-after: \$(sudo docker exec \"\$container\" sh -c 'ls /dev/shm | grep -c journal-handoff' || true)
"
