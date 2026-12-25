#!/bin/sh
# healthcheck 用：执行检查命令，连续失败几次就杀掉主进程（init 的子进程）。
# Docker 单机版不会因为 unhealthy 重启容器；主进程一死，init（tini）跟着退出，restart 策略把容器拉起来。
# 以主进程的 uid 运行（compose.yaml 里用 setpriv 降权）：同一个 uid 才杀得了它，也不靠 root 的能力。
#
#     health.sh <检查命令...>
#
# 启动宽限：主进程起来还不到 HEALTH_GRACE_SECONDS 秒就只报失败、不杀。
# compose 的 start_period 只管 Docker 记不记这次失败，探测照样在跑；不宽限的话，上次停得久、
# 存活信号早过期了，新进程还没写出第一次信号就会被杀，陷入重启循环。
set -u
TRIES=3
GAP_SECONDS=5
GRACE_SECONDS=${HEALTH_GRACE_SECONDS:-300}

# 进程起来了多少秒：/proc/<pid>/stat 第 22 列是开机后第几个时钟滴答启动的
age_seconds() {
  stat=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
  # 第 2 列是带括号的进程名，里面可能有空格：从最后一个右括号后面开始数，第 3 列成了第 1 个
  rest=${stat##*) }
  # shellcheck disable=SC2086
  set -- $rest
  shift 19
  started=$1
  read -r up _ < /proc/uptime
  hz=$(getconf CLK_TCK 2>/dev/null || echo 100)
  echo $(( ${up%.*} - started / hz ))
}

i=0
while [ "$i" -lt "$TRIES" ]; do
  "$@" && exit 0
  i=$((i + 1))
  if [ "$i" -lt "$TRIES" ]; then sleep "$GAP_SECONDS"; fi
done

for f in /proc/[0-9]*/status; do
  if grep -q '^PPid:[[:space:]]*1$' "$f" 2>/dev/null; then
    pid=${f#/proc/}
    pid=${pid%/status}
    age=$(age_seconds "$pid") || continue
    if [ "$age" -lt "$GRACE_SECONDS" ]; then
      echo "连续 $TRIES 次检查失败，但 $pid 才起来 $age 秒，宽限期内不杀" >&2
      continue
    fi
    echo "连续 $TRIES 次检查失败，杀掉主进程 $pid" >&2
    kill -9 "$pid" && echo "已杀 $pid" >&2
  fi
done
exit 1
