#!/bin/sh
# 它的 QQ 的启动（deploy/qq.Dockerfile）：防火墙已经写好，这里以 root 写 OneBot 配置，再交给 SnowLuma 原来的入口。
# 每次启动都按 .env 重写：只开一个正向 WebSocket（3001，只有 qq_inner 上连得到），带 DFY_QQ_TOKEN，
# 消息按段上报（array），不上报它自己发的，不开 HTTP。关掉 SnowLuma 自带的 #sl（谁发都会用她的号报版本）。WebUI 里改的网络设置重启后不算数，以这里为准。
# SnowLuma 优先读按号命名的 onebot_<QQ号>.json（mode=snapshot 表示就以它为准），没有才读 onebot.json：两份都写
set -eu
: "${DFY_QQ_TOKEN:?.env 里没有 DFY_QQ_TOKEN（ASCII，比如 openssl rand -hex 32）}"

config=/app/data/config
mkdir -p "$config"
(
  umask 077
  node -e '
    const fs = require("fs");
    const [dir, account] = process.argv.slice(1);
    const networks = {
      httpServers: [], httpClients: [], wsClients: [],
      wsServers: [{name: "dfy", host: "0.0.0.0", port: 3001, path: "/", role: "Universal",
                   accessToken: process.env.DFY_QQ_TOKEN, messageFormat: "array", reportSelfMessage: false}],
    };
    const statusCommand = {enabled: false};
    fs.writeFileSync(`${dir}/onebot.json`, JSON.stringify({networks, statusCommand}, null, 2) + "\n");
    if (account) fs.writeFileSync(`${dir}/onebot_${account}.json`, JSON.stringify({mode: "snapshot", networks, statusCommand}, null, 2) + "\n");
  ' "$config" "${DFY_QQ_ACCOUNT:-}"
)

exec /root/start.sh
