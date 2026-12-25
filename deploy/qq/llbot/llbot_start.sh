#!/bin/sh
# 逃生舱协议桥启动脚本（LLBot）：
# 每次启动按 .env 自动写入 OneBot 11 配置（只开正向 WebSocket :3001 + Bearer Token + array 消息段格式 + 不报自己发的，
# 关闭 HTTP 与反向 WS），然后交给 LLBot 原入口。
set -eu
: "${DFY_QQ_TOKEN:?.env 里没有 DFY_QQ_TOKEN（ASCII，比如 openssl rand -hex 32）}"

cfg_dir="${LLBOT_CONFIG_DIR:-/app/llbot/config}"
mkdir -p "$cfg_dir"
(
  umask 077
  node -e '
    const fs = require("fs");
    const path = require("path");
    const [dir, account] = process.argv.slice(1);
    const token = process.env.DFY_QQ_TOKEN;
    const ob11 = {
      enable: true,
      connect: [
        {
          type: "ws",
          enable: true,
          host: "0.0.0.0",
          port: 3001,
          token,
          messageFormat: "array",
          reportSelfMessage: false,
          heartInterval: 30000,
          enableForcePushEvent: true,
        },
      ],
    };
    const targets = ["default_config.json", "config.json"];
    if (account) targets.push(`config_${account}.json`);
    for (const name of targets) {
      const file = path.join(dir, name);
      let data = {};
      try { data = JSON.parse(fs.readFileSync(file, "utf8")); } catch {}
      data.ob11 = ob11;
      data.satori = { ...(data.satori || {}), enable: false };
      data.milky = { ...(data.milky || {}), enable: false };
      data.webui = { ...(data.webui || {}), enable: true, host: "0.0.0.0", port: 3080 };
      fs.writeFileSync(file, JSON.stringify(data, null, 2) + "\n");
    }
  ' "$cfg_dir" "${DFY_QQ_ACCOUNT:-}"
)

if [ -n "${LLBOT_ORIG_CMD:-}" ]; then
  exec sh -c "$LLBOT_ORIG_CMD"
fi
for candidate in /start.sh /entrypoint.sh /app/start.sh /app/llbot/start.sh; do
  if [ -x "$candidate" ]; then
    exec "$candidate"
  fi
done
if [ -f /app/llbot/llbot.js ]; then
  exec node /app/llbot/llbot.js
fi
echo "未找到 LLBot 镜像入口，请在 compose.qq-llbot.yaml 设 LLBOT_ORIG_CMD" >&2
exit 1
