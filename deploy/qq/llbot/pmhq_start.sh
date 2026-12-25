#!/bin/sh
# 逃生舱底层启动脚本（PMHQ）：
# 1. 强制跑有头完整 Linux QQ（ENABLE_HEADLESS=false），绝不退回无头模式（复刻 SnowLuma 低风控环境）。
# 2. 固化 machine-id 到持久卷 /root/.config/QQ/.dfy-machine-id，避免每次重建容器像换了一台电脑触发重新扫码或风控。
# 3. 交回 PMHQ 镜像自带入口。
set -eu

# 硬约束：强制关闭无头模式
export ENABLE_HEADLESS=false

mid_store=/root/.config/QQ/.dfy-machine-id
mkdir -p /root/.config/QQ
if [ -s "$mid_store" ]; then
  mid=$(cat "$mid_store")
elif [ -s /etc/machine-id ]; then
  mid=$(cat /etc/machine-id)
  printf '%s\n' "$mid" > "$mid_store"
else
  mid=$(cat /proc/sys/kernel/random/uuid | tr -d '-')
  printf '%s\n' "$mid" > "$mid_store"
fi
printf '%s\n' "$mid" > /etc/machine-id
if [ -d /var/lib/dbus ]; then
  printf '%s\n' "$mid" > /var/lib/dbus/machine-id
fi

if [ -n "${PMHQ_ORIG_CMD:-}" ]; then
  exec sh -c "$PMHQ_ORIG_CMD"
fi
for candidate in /start.sh /entrypoint.sh /app/start.sh /root/start.sh; do
  if [ -x "$candidate" ]; then
    exec "$candidate"
  fi
done
echo "未找到 PMHQ 镜像入口，请在 compose.qq-llbot.yaml 设 PMHQ_ORIG_CMD" >&2
exit 1
