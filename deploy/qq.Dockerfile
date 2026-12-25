# 它的 QQ（docs/部署.md）：SnowLuma（真实的 Linux QQ + 注入 + OneBot 11 接口），登它自己的号。
# 11-05 从 NapCat 换过来：一晚上号被腾讯冻结了六次。
# SnowLuma 上游已停服且 Docker Hub 镜像已删：默认从服务器本地离线底子 dfy-qq-base:sl-2.4.0 构建（备份在两块盘上，见 docs/部署.md）。
# 套在底子镜像外面：先写防火墙（deploy/entrypoint.sh 的 qq 角色），再写 OneBot 配置（deploy/qq_start.sh），
# 最后交给它自己的 /root/start.sh（改用户、起桌面，supervisord 以 10004 起 QQ 和 SnowLuma）
ARG QQ_BASE_IMAGE=dfy-qq-base:sl-2.4.0
FROM ${QQ_BASE_IMAGE}

RUN command -v iptables >/dev/null 2>&1 || ( \
    apt-get update \
    && apt-get install -y --no-install-recommends iptables \
    && rm -rf /var/lib/apt/lists/* \
  )
COPY deploy/entrypoint.sh deploy/qq_start.sh /opt/dfy/
RUN chmod 755 /opt/dfy/*.sh

ENTRYPOINT ["/opt/dfy/entrypoint.sh"]
CMD ["/opt/dfy/qq_start.sh"]
