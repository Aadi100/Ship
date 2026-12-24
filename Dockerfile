# Ship control plane. It drives the host's Docker through the mounted socket.
FROM docker:28-cli AS dockercli

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    RDEPLOY_DATA_DIR=/data RDEPLOY_BIND=0.0.0.0 RDEPLOY_PORT=8800
RUN apt-get update && apt-get install -y --no-install-recommends git openssh-client ca-certificates gzip findutils \
    && rm -rf /var/lib/apt/lists/*
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=dockercli /usr/local/libexec/docker/cli-plugins/docker-buildx /usr/local/libexec/docker/cli-plugins/docker-buildx
COPY --from=dockercli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
WORKDIR /opt/rdeploy
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY rdeploy ./rdeploy
COPY web ./web
VOLUME /data
EXPOSE 8800
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8800/api/state',timeout=4)" || exit 1
CMD ["python", "-m", "rdeploy.main"]
