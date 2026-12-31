# 部署：念日语和中文的服务，模型和念中文的程序只读挂载。
FROM python:3.12-slim
LABEL org.dfy.deploy=true
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libsndfile1 \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml /app/
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.10.0 \
    && python -c 'import subprocess,tomllib; subprocess.check_call(["pip","install","--no-cache-dir",*tomllib.load(open("pyproject.toml","rb"))["project"]["optional-dependencies"]["voice"]])'
COPY deploy/voice /app/voice
USER 10005:10005
CMD ["python", "-m", "voice.server"]
