# 备用 QQ 的底层（怎么切见 docs/部署.md）：有头完整 Linux QQ + PMHQ 纯内存 Hook。
# 正式上线前请在服务器上先 docker pull 确认版本，把下面的 PMHQ_IMAGE 钉死到具体 tag@sha256，切勿在线上漂移 latest。
ARG PMHQ_IMAGE=linyuchen/pmhq:latest
FROM ${PMHQ_IMAGE}

RUN command -v iptables >/dev/null 2>&1 || ( \
    apt-get update \
    && apt-get install -y --no-install-recommends iptables curl \
    && rm -rf /var/lib/apt/lists/* \
  )
COPY deploy/entrypoint.sh deploy/qq/llbot/pmhq_start.sh /opt/dfy/
RUN chmod 755 /opt/dfy/*.sh

ENTRYPOINT ["/opt/dfy/entrypoint.sh"]
CMD ["/opt/dfy/pmhq_start.sh"]
