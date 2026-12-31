# 装东西的在前、代码在最后，改代码时前面的都不用重装
FROM python:3.12-slim AS base
LABEL org.dfy.deploy=true
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg git nodejs npm \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml /app/
RUN python -c 'import subprocess,tomllib; subprocess.check_call(["pip","install","--no-cache-dir",*tomllib.load(open("pyproject.toml","rb"))["project"]["dependencies"]])'
RUN mkdir -p /state/login && chown -R 10009:10009 /state

FROM scratch AS code
COPY dfy /dfy
COPY sandbox /sandbox
COPY coder /coder
COPY deploy/backup.py deploy/her.py /deploy/

FROM base AS runtime
COPY --from=code / /app/
USER 10009:10009

FROM base AS browser
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN playwright install --with-deps chromium \
    && apt-get update && apt-get install -y --no-install-recommends xvfb xauth x11vnc novnc websockify socat \
    && rm -rf /var/lib/apt/lists/*
# 保留上面的 Playwright Chromium 给 coder 无头截图用；她日常上网改用正式版 Google Chrome 直接启动（不带 --enable-automation）。
RUN apt-get update && apt-get install -y --no-install-recommends fonts-noto-cjk \
    && playwright install chrome \
    && rm -rf /var/lib/apt/lists/*
COPY deploy/browser.sh /app/deploy/browser.sh
USER 10009:10009
CMD ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24 -nolisten tcp", "bash", "/app/deploy/browser.sh"]

FROM browser AS coder
USER root
ARG CODEX_VERSION=0.180.0
# 换版本前先核对 coder/worker.py 用到的参数
RUN npm install -g "@openai/codex@${CODEX_VERSION}" && npm cache clean --force
COPY --from=code / /app/
USER 10009:10009
CMD ["python", "-m", "coder", "/run/coder.env"]
