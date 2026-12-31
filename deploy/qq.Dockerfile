# 上游已停，底子从服务器的离线包装回来。
FROM dfy-qq-base:sl-2.4.0
LABEL org.dfy.deploy=true
RUN apt-get update && apt-get install -y --no-install-recommends xdotool xclip \
    && rm -rf /var/lib/apt/lists/*
COPY qq_start.sh qq_window.py /opt/dfy/
ENTRYPOINT ["bash", "/opt/dfy/qq_start.sh"]
