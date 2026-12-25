# 她的声音：身体自己的念的服务（voice/server.py）。
# 只在 voice_inner 上（内部网络），只有身体连得到，跑起来不出网；她改不到这里。
# 模型文件不进镜像，从命名卷 voice_model 只读挂进 /model（compose.yaml，怎么放进去看 docs/部署.md）。
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends libsndfile1 \
 && rm -rf /var/lib/apt/lists/*
# 不叫 voice：Debian 自带一个同名的系统组（管语音设备的）
RUN groupadd -g 10005 dfyvoice && useradd -u 10005 -g 10005 -M -d /nonexistent -s /usr/sbin/nologin dfyvoice
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
# torch 单独从 CPU 版的源装：默认的源会带上显卡那一套
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.10.0
RUN pip install --no-cache-dir numpy==2.5.5 scipy==1.18.1 safetensors==0.8.0 tokenizers==0.22.2 \
    soundfile==0.14.0 onnxruntime==1.32.0
COPY voice /opt/dfy/voice
WORKDIR /opt/dfy
USER 10005:10005
CMD ["python", "-m", "voice.server"]
