#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec 9>data/deploy.lock
flock -n 9
git pull --ff-only
compose=(docker compose --env-file .env -f deploy/compose.yaml)
"${compose[@]}" config --quiet
# 不附带时间的打包记录，没变的镜像才认得出没变，不跟着重启
BUILDX_NO_DEFAULT_ATTESTATIONS=1 "${compose[@]}" build
# create 不启动程序，先确定网络，再装宿主规则。
"${compose[@]}" create
bash deploy/firewall.sh
"${compose[@]}" up -d --remove-orphans
docker image prune -f --filter label=org.dfy.deploy=true
