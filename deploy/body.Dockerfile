# 身体：编排核心（设计文档第 14 节）
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends iptables ffmpeg \
 && rm -rf /var/lib/apt/lists/*
# 进程用这个非 root 用户跑（entrypoint.sh 降权）；宿主机上的 data/ 也归这个 uid
RUN groupadd -g 10001 dfy && useradd -u 10001 -g dfy -M -d /nonexistent -s /usr/sbin/nologin dfy

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 HOME=/tmp
WORKDIR /app
# 依赖按锁文件先装（带哈希）：改代码不会让这一层失效，每次部署装到的版本也一样
COPY deploy/requirements/body.txt ./deploy/requirements/
RUN pip install --no-cache-dir --require-hashes -r deploy/requirements/body.txt
# 听写他发的语音的模型（dfy/hear.py，config.HEAR_MODEL_DIR）：固定版本下进镜像，按哈希核对；运行时不出网
ARG WHISPER_REVISION=536b0662742c02347bc0e980a01041f333bce120
RUN python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-small', \
      revision='${WHISPER_REVISION}', local_dir='/app/models/faster-whisper-small', \
      allow_patterns=['config.json', 'model.bin', 'tokenizer.json', 'vocabulary.txt'])" \
 && echo "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671  /app/models/faster-whisper-small/model.bin" \
    | sha256sum -c - \
 && rm -rf /app/models/faster-whisper-small/.cache /tmp/.cache
# 认是什么声音的模型（dfy/tags.py，config.TAGS_MODEL_DIR）：CED-base 官方导出的 ONNX，onnxruntime 跑（上面已随 faster-whisper 装好）
ARG CED_REVISION=db3e14a8db4c21b56b165261c39649741a900e7f
RUN python -c "from huggingface_hub import snapshot_download; snapshot_download('mispeech/ced-base', \
      revision='${CED_REVISION}', local_dir='/app/models/ced-base', allow_patterns=['model.onnx'])" \
 && echo "1cb33c4300b6c52ae099a5af72058982e673ec79862855961b8b8c10eeaba74c  /app/models/ced-base/model.onnx" \
    | sha256sum -c - \
 && rm -rf /app/models/ced-base/.cache /tmp/.cache
# 可编辑安装：config.ROOT 按源码位置算，data/ 才落在 /app/data。依赖上面装好了，这里不再解析
COPY pyproject.toml ./
COPY dfy ./dfy
RUN pip install --no-cache-dir --no-deps -e .
COPY tests ./tests
COPY scripts ./scripts
# 工作室单元测试只导入源码；运行环境和作品仍在独立容器。
COPY studio ./studio
# 只给测试用：身体不跑插件，插件跑在工作室里
COPY plugins ./plugins
COPY deploy/entrypoint.sh deploy/health.sh ./deploy/
RUN chmod 755 deploy/*.sh
# 监视器存折好的结果的地方（compose.yaml 挂命名卷，属主照这里的）
RUN mkdir /cache && chown dfy:dfy /cache
# 代码版本记进 boot 事件，离线回放时对照（compose.yaml 从环境变量 DFY_VERSION 传进来）
ARG DFY_VERSION=
ENV DFY_VERSION=${DFY_VERSION}

ENTRYPOINT ["/app/deploy/entrypoint.sh"]
# 常驻入口：档案没冷启动过会拒绝启动，先 docker compose run 冷启动（dfy/cold_start.py）
CMD ["python", "-m", "dfy"]
