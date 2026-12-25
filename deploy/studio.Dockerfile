# 独立工作室（设计文档第 5 节）：作品程序可以上公网，不挂身体数据；作品展示页（studio_site）也用这个镜像。
# 她逛用的浏览器也在这里：登着她账号的 chromium 开在虚拟屏幕上、一直开着（studio/browser.py）。
# chromium 关了自带沙盒、天天渲染不可信的网页：定期 docker compose build --pull --no-cache studio，
# 不然 apt 这一层一直命中缓存，chromium 永远停在第一次构建时的版本
FROM debian:trixie-slim

# xvfb：那个一直开着的 chromium 的虚拟屏幕；ffmpeg：油管、B 站细看和听时，从流里只截那几秒（plugins/video.py 的 Ffmpeg）
RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium xvfb ffmpeg python3 python3-venv curl iptables procps util-linux fonts-noto-cjk ca-certificates \
 && rm -rf /var/lib/apt/lists/*
# 浏览器的下载一律拒绝，写成托管策略长期生效（plugins/browser/cdp.py 每次连上也会再设一遍）
RUN mkdir -p /etc/chromium/policies/managed \
 && printf '{"DownloadRestrictions": 3}\n' > /etc/chromium/policies/managed/dfy.json
RUN groupadd -g 10003 studio && useradd -u 10003 -g 10003 -M -d /workspace -s /bin/sh studio
COPY deploy/requirements/studio.txt /opt/dfy/requirements.txt
# --system-site-packages：venv 里的 pip 才肯 pip install --user，装进作品目录的 ~/.local（重启不丢）。
# 系统那边只有 Debian 自带的几个包；服务以 root 跑，root 的 ~/.local 在只读的根文件系统上，作品碰不到。
# 逛、新闻的代码要的包（yt-dlp、feedparser、websockets 这些）也装在这个 venv 里：它们声明的命令用的是 /opt/venv/bin/python
RUN python3 -m venv --system-site-packages /opt/venv && /opt/venv/bin/pip install --no-cache-dir --require-hashes -r /opt/dfy/requirements.txt
# plugins/common.py 是服务和插件共用的样板；整个 plugins/ 是逛、新闻的代码（新手装备）：
# 第一次启动时拷进作品目录的 工具/plugins/（studio/starter.py），以后跑的是作品目录里那一份。登录脚本从这里跑
COPY plugins /opt/dfy/plugins
COPY studio /opt/dfy/studio
COPY deploy/entrypoint.sh deploy/health.sh /opt/dfy/
# /workspace 是作品目录（compose.yaml 挂持久卷），/snapshots 是旧版的快照卷，/secrets 是只读挂进来的凭证，
# /accounts 是她的账号（浏览器的用户目录、B 站和油管的凭证）
RUN chmod 755 /opt/dfy/*.sh && mkdir -p /workspace /snapshots /secrets /accounts && chmod 700 /snapshots
# 账号在哪、浏览器的调试端口和虚拟屏幕：服务原样交给作品进程（studio/__main__.py 的 WORKER_ENV），登录脚本也按它们找。
# deno（油管的 JavaScript，yt-dlp 调它）往 stderr 写任何东西 yt-dlp 都当失败：关掉它的更新检查
ENV BILI_HOME=/accounts/bili YOUTUBE_HOME=/accounts/youtube BROWSER_CDP=http://127.0.0.1:9223 DISPLAY=:99 DENO_NO_UPDATE_CHECK=1
WORKDIR /opt/dfy
ENTRYPOINT ["/opt/dfy/entrypoint.sh"]
CMD ["/opt/venv/bin/python", "-m", "studio"]
