#!/bin/sh
# 部署、她的沙盒：宿主执行，容器拿不到这些规则。
set -eu
modprobe br_netfilter
sysctl -w net.bridge.bridge-nf-call-iptables=1
iptables -S DOCKER-USER >/dev/null 2>&1 || iptables -N DOCKER-USER
iptables-restore --noflush <<'RULES'
*filter
:DFY-FORWARD - [0:0]
:DFY-INPUT - [0:0]
:DFY-PUBLIC - [0:0]
-F DFY-FORWARD
-F DFY-INPUT
-F DFY-PUBLIC
-A DFY-FORWARD -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
-A DFY-FORWARD -s 172.30.70.3 -d 172.30.70.2 -p tcp -m multiport --dports 3001,3002 -j ACCEPT
-A DFY-FORWARD -d 172.30.70.2 -j DROP
-A DFY-FORWARD -d 172.30.72.2 -j DROP
-A DFY-FORWARD -d 172.30.66.2 -p tcp --dport 9222 ! -s 172.30.66.3 -j DROP
-A DFY-FORWARD -s 172.30.65.2 -d 172.30.65.3 -p tcp --dport 8084 -j ACCEPT
-A DFY-FORWARD -s 172.30.67.3 -d 172.30.65.3 -p tcp --dport 8084 -j ACCEPT
-A DFY-FORWARD -s 172.30.66.2 -d 172.30.65.2 -p tcp --dport 8091 -j ACCEPT
-A DFY-FORWARD -s 172.30.67.2 -d 172.30.67.3 -p tcp --dport 8091 -j ACCEPT
-A DFY-FORWARD -s 172.30.67.2 -d 172.30.67.4 -p tcp --dport 8084 -j ACCEPT
-A DFY-FORWARD -s 172.30.67.2 -d 172.30.67.5 -p tcp --dport 8181 -j ACCEPT
-A DFY-FORWARD -s 172.30.67.2 -j DROP
-A DFY-FORWARD -s 172.30.65.2 -j DROP
-A DFY-FORWARD -s 172.30.67.3 -j DROP
-A DFY-FORWARD -s 172.30.66.2 -j DFY-PUBLIC
-A DFY-FORWARD -s 172.30.70.2 -j DFY-PUBLIC
-A DFY-FORWARD -s 172.30.72.2 -j DFY-PUBLIC
-A DFY-PUBLIC -d 0.0.0.0/8 -j DROP
-A DFY-PUBLIC -d 10.0.0.0/8 -j DROP
-A DFY-PUBLIC -d 100.64.0.0/10 -j DROP
-A DFY-PUBLIC -d 127.0.0.0/8 -j DROP
-A DFY-PUBLIC -d 169.254.0.0/16 -j DROP
-A DFY-PUBLIC -d 172.16.0.0/12 -j DROP
-A DFY-PUBLIC -d 192.168.0.0/16 -j DROP
-A DFY-PUBLIC -d 198.18.0.0/15 -j DROP
-A DFY-PUBLIC -d 224.0.0.0/4 -j DROP
-A DFY-PUBLIC -d 240.0.0.0/4 -j DROP
-A DFY-INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
-A DFY-INPUT -i hk-sandbox -s 172.30.65.2 -j DROP
-A DFY-INPUT -i hk-browser -s 172.30.66.2 -j DROP
-A DFY-INPUT -i hk-coder -s 172.30.67.2 -j DROP
-A DFY-INPUT -i hk-coder -s 172.30.67.3 -j DROP
-A DFY-INPUT -i hk-qq -s 172.30.70.2 -j DROP
-A DFY-INPUT -i hk-qq-out -s 172.30.72.2 -j DROP
COMMIT
RULES
iptables -C DOCKER-USER -j DFY-FORWARD 2>/dev/null || iptables -I DOCKER-USER 1 -j DFY-FORWARD
iptables -C INPUT -j DFY-INPUT 2>/dev/null || iptables -I INPUT 1 -j DFY-INPUT
iptables -C FORWARD -j DOCKER-USER 2>/dev/null || iptables -I FORWARD 1 -j DOCKER-USER
