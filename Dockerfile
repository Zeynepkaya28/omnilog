# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY pyproject.toml README.md ./
COPY omnilog ./omnilog
RUN pip install . && useradd --system --uid 10001 omnilog

COPY examples ./examples
COPY docker/config.yaml /etc/omnilog/config.yaml

USER omnilog
EXPOSE 8080 5514/udp 5514/tcp
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health').status==200 else 1)"
ENTRYPOINT ["python", "-m", "omnilog", "--config", "/etc/omnilog/config.yaml"]
