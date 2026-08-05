FROM python:3.11-slim

WORKDIR /app

# 阿里云 Debian 源：默认 deb.debian.org 在服务器上极慢（同 PyPI 问题）
RUN sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
# 阿里云镜像：默认 PyPI 在服务器上仅 10kB/s，镜像站达 MB/s
RUN pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ \
    --trusted-host mirrors.aliyun.com -r requirements.txt

COPY src/ ./src/
COPY scenarios/ ./scenarios/
COPY frontend/ ./frontend/
COPY run.py .

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD curl -f http://localhost:8000/api/health || exit 1

CMD ["uvicorn", "src.api.server:app", "--host", "0.0.0.0", "--port", "8000"]
