#!/bin/sh
# 身体、工作室和它的 QQ 共用的入口（设计文档第 5、14 节）。
# 先以 root 在本容器的网络命名空间里写好防火墙，再降权去执行真正的命令。
# 降权之后进程没有 NET_ADMIN，改不回这些规则；容器每次启动都重新写一遍。
set -eu
: "${DFY_ROLE:?}" "${DFY_UID:?}"

# 有 IPv6 才写 ip6tables：内核没开 IPv6 时 ip6tables 起不来，那也就没有 IPv6 的路可走。
# 有 IPv6 却写不进规则就照常报错退出，不带着漏洞跑。
has_ipv6() {
  [ -e /proc/net/if_inet6 ]
}

# 只能上公网：碰不到宿主机、家里局域网、Tailscale 和其他容器（别人发起的连接照常回包）
egress_only() {
  iptables -A OUTPUT -o lo -j ACCEPT
  iptables -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
  for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 169.254.0.0/16; do
    iptables -A OUTPUT -d "$net" -j REJECT
  done
  # 现在的网络只用 IPv4；IPv6 出站一律拒绝，免得以后网络设置变了绕过上面的规则
  if has_ipv6; then
    ip6tables -A OUTPUT -o lo -j ACCEPT
    ip6tables -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    ip6tables -A OUTPUT -j REJECT
  fi
}

# 工作室的作品进程走代理时（.env 的 DFY_STUDIO_PROXY，比如 socks5://192.168.1.20:1080）：代理可能在局域网、
# 本机或 Tailscale 上，下面 egress_only 会拒绝这些地址，所以先放行到代理的那一个地址和端口（只认 IPv4）。
# 主机名在这里解析一次（容器的 DNS 是公网的，局域网、MagicDNS 的名字解析不了，写 IP 最稳）；
# 代理换了地址要重启工作室。解析不了、写得不对就照实报一句，不放行任何东西，作品连代理会照实失败
allow_proxy() {
  url=$1
  rest=${url#*://}
  rest=${rest##*@}
  rest=${rest%%/*}
  host=${rest%:*}
  port=${rest##*:}
  case "$port" in
    ''|*[!0-9]*) echo "DFY_STUDIO_PROXY 要写成 协议://主机:端口（IPv4 或域名），没放行：$url" >&2; return 0 ;;
  esac
  if [ "$host" = "$rest" ] || [ -z "$host" ]; then
    echo "DFY_STUDIO_PROXY 要写成 协议://主机:端口（IPv4 或域名），没放行：$url" >&2
    return 0
  fi
  addrs=$(getent ahostsv4 "$host" 2>/dev/null | awk '{print $1}' | sort -u) || addrs=
  if [ -z "$addrs" ]; then
    echo "解析不了代理主机 $host，没放行" >&2
    return 0
  fi
  for addr in $addrs; do
    iptables -A OUTPUT -d "$addr" -p tcp --dport "$port" -j ACCEPT
  done
}

# IPv6 进来的新连接一律丢弃（几个角色都只用 IPv4 通信）
no_ipv6_inbound() {
  if has_ipv6; then
    ip6tables -A INPUT -i lo -j ACCEPT
    ip6tables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    ip6tables -A INPUT -j DROP
  fi
}

case "$DFY_ROLE" in
  body)
    : "${DFY_STUDIO_SUBNET:?}" "${DFY_QQ_SUBNET:?}" "${DFY_VOICE_SUBNET:?}"
    # 工作室、它的 QQ、她的声音都不能反连身体：三张内部网段进来的新连接一律丢弃，只放行身体主动连过去的回包
    for net in "$DFY_STUDIO_SUBNET" "$DFY_QQ_SUBNET" "$DFY_VOICE_SUBNET"; do
      iptables -A INPUT -s "$net" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
      iptables -A INPUT -s "$net" -j DROP
    done
    no_ipv6_inbound
    ;;
  studio)
    : "${STUDIO_PORT:=8768}"
    # 作品进程（DFY_UID）连不了工作室自己的服务：它和服务同在一个网络命名空间，
    # 发往本机的包走 lo，要排在 lo 放行之前拒绝，不然作品能给自己再排一次 run（审查 B1）
    iptables -A OUTPUT -m owner --uid-owner "$DFY_UID" -p tcp --dport "$STUDIO_PORT" -j REJECT
    if has_ipv6; then
      ip6tables -A OUTPUT -m owner --uid-owner "$DFY_UID" -p tcp --dport "$STUDIO_PORT" -j REJECT
    fi
    if [ -n "${DFY_STUDIO_PROXY:-}" ]; then
      allow_proxy "$DFY_STUDIO_PROXY"
    fi
    egress_only
    # 入站只放行连服务端口的新连接（身体经 studio_inner 来）；作品自己在本机开的端口、chromium 的调试端口只有本机连得到
    iptables -A INPUT -i lo -j ACCEPT
    iptables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    iptables -A INPUT -p tcp --dport "$STUDIO_PORT" -j ACCEPT
    iptables -A INPUT -j DROP
    no_ipv6_inbound
    # 服务本身不降 uid：它要以 root 把文件交给作品用户、写作品改不了的记录（.studio/）、当作品进程的看管人
    # （studio/workspace.py、studio/reaper.py）。只去掉改防火墙的能力；作品进程由看管人再降成 DFY_UID、丢掉全部能力
    exec setpriv --bounding-set=-net_admin --inh-caps=-all -- "$@"
    ;;
  qq)
    # 它的 QQ（SnowLuma，deploy/qq.Dockerfile）：只能上公网连腾讯。OneBot 的 WebSocket（3001）只放行 qq_inner 上来的
    # （只有身体和试号脚本在上面）；WebUI（5099）和扫码的远程桌面（6081）只映射在宿主机本机，从 qq_inner 来的不放
    # （谁进得了它们谁就控制这个号）。VNC 原始端口 5900 和没开的 OneBot HTTP（3000）落到最后的 DROP
    : "${DFY_QQ_SUBNET:?}"
    egress_only
    iptables -A INPUT -i lo -j ACCEPT
    iptables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    iptables -A INPUT -s "$DFY_QQ_SUBNET" -p tcp --dport 3001 -j ACCEPT
    iptables -A INPUT ! -s "$DFY_QQ_SUBNET" -p tcp -m multiport --dports 5099,6081 -j ACCEPT
    iptables -A INPUT -j DROP
    no_ipv6_inbound
    # SnowLuma 的入口要以 root 改用户、chown、起桌面，再由 supervisord 以 DFY_UID 起 QQ 和 SnowLuma：只去掉改防火墙的能力
    exec setpriv --bounding-set=-net_admin --inh-caps=-all -- "$@"
    ;;
  qq_pmhq)
    # 备用 QQ 的底层（compose.qq-llbot.yaml）：有头完整 Linux QQ + PMHQ 纯内存注入。
    # 只能上公网连腾讯；入站只放行 qq_pmhq_net 上来连 13000 的 qq_llbot，以及宿主机本机映射进来的 noVNC（6080）扫码桌面
    : "${DFY_QQ_PMHQ_SUBNET:?}"
    egress_only
    iptables -A INPUT -i lo -j ACCEPT
    iptables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    iptables -A INPUT -s "$DFY_QQ_PMHQ_SUBNET" -p tcp --dport 13000 -j ACCEPT
    iptables -A INPUT ! -s "$DFY_QQ_PMHQ_SUBNET" -p tcp --dport 6080 -j ACCEPT
    iptables -A INPUT -j DROP
    no_ipv6_inbound
    exec setpriv --bounding-set=-net_admin --inh-caps=-all -- "$@"
    ;;
  qq_llbot)
    # 逃生舱协议桥（LLBot）：不碰 ptrace、保留 no-new-privileges；出站放行到 qq_pmhq_net:13000 和公网，
    # 入站只放行 qq_inner:3001（身体与探针）与宿主机本机映射进来的 WebUI（3080）
    : "${DFY_QQ_SUBNET:?}" "${DFY_QQ_PMHQ_SUBNET:?}"
    iptables -A OUTPUT -d "$DFY_QQ_PMHQ_SUBNET" -p tcp --dport 13000 -j ACCEPT
    egress_only
    iptables -A INPUT -i lo -j ACCEPT
    iptables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    iptables -A INPUT -s "$DFY_QQ_SUBNET" -p tcp --dport 3001 -j ACCEPT
    iptables -A INPUT ! -s "$DFY_QQ_SUBNET" -p tcp --dport 3080 -j ACCEPT
    iptables -A INPUT -j DROP
    no_ipv6_inbound
    exec setpriv --bounding-set=-net_admin --inh-caps=-all --no-new-privs -- "$@"
    ;;
  *)
    echo "未知角色：$DFY_ROLE" >&2
    exit 1
    ;;
esac

exec setpriv --reuid="$DFY_UID" --regid="$DFY_UID" --clear-groups \
  --inh-caps=-all --bounding-set=-all --no-new-privs -- "$@"
