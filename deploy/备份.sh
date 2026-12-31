#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
exec 9>data/deploy.lock
flock -n 9
mkdir -p data/backups
docker compose --env-file .env -f deploy/compose.yaml run --rm --no-deps backup
