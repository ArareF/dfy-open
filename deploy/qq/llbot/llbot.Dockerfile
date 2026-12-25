# 备用 QQ 的协议桥（怎么切见 docs/部署.md）：LuckyLilliaBot（LLBot），只做协议转换，不碰 ptrace。
# 正式上线前请在服务器上先 docker pull 确认版本，把下面的 LLBOT_IMAGE 钉死到具体 tag@sha256。
ARG LLBOT_IMAGE=linyuchen/llbot:latest
FROM ${LLBOT_IMAGE}

RUN command -v iptables >/dev/null 2>&1 || ( \
    apt-get update \
    && apt-get install -y --no-install-recommends iptables \
    && rm -rf /var/lib/apt/lists/* \
  )
COPY deploy/entrypoint.sh deploy/qq/llbot/llbot_start.sh /opt/dfy/
RUN chmod 755 /opt/dfy/*.sh

ENTRYPOINT ["/opt/dfy/entrypoint.sh"]
CMD ["/opt/dfy/llbot_start.sh"]
