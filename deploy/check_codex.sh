#!/bin/sh
# 只在 Linux x86_64 上构建和断网验收。不会读取项目环境、启动生产服务或发送模型请求。
set -eu
image=dfy-codex:0.178.0
dir=$(mktemp -d)
trap 'rm -f "$dir/cli.tgz"; rmdir "$dir"' EXIT
curl -fsSL --retry 2 https://registry.npmjs.org/@openai/codex/-/codex-0.178.0-linux-x64.tgz -o "$dir/cli.tgz"
docker build --network none -t "$image" -f "$(dirname "$0")/codex.Dockerfile" "$dir"

offline() {
    docker run --rm -i --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
        --tmpfs /tmp:rw,noexec,nosuid,nodev,size=128m,mode=1777 \
        --tmpfs /job:rw,noexec,nosuid,nodev,size=128m,uid=10009,gid=10009,mode=0700 \
        --memory 768m --pids-limit 96 "$@"
}
offline --entrypoint /bin/codex "$image" --version
test "$(docker image inspect --format '{{.Config.User}}' "$image")" = 10009:10009
check_auth() {
    if result=$(printf '%s\n' 'offline' | offline "$image" "$@" 2>&1); then
        echo '未登录时意外成功' >&2
        exit 1
    fi
    printf '%s\n' "$result" | grep -F 'Not logged in'
}
check_auth &
pid=$!
check_auth --enable image_generation -
wait "$pid"
