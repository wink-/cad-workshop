# syntax=docker/dockerfile:1
FROM python:3.12-slim

ARG TARGETARCH

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/cad/.cad/venv \
    PATH="/opt/cad/.cad/venv/bin:$PATH" \
    CAD_WORKSPACE=/data

# Runtime shared libraries required by OpenCascade (cadquery-ocp), OpenCV, and PDFium.
# Intentionally excludes Node.js / npm.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        libexpat1 \
        libgl1 \
        libglib2.0-0 \
        libgomp1 \
        libsm6 \
        libx11-6 \
        libxext6 \
        libxrender1 \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system cad \
    && useradd --system --gid cad --home-dir /data --shell /usr/sbin/nologin cad \
    && mkdir -p /data /opt/cad \
    && chown -R cad:cad /data /opt/cad

WORKDIR /opt/cad

COPY pyproject.toml uv.lock .python-version ./

RUN python -m pip install --no-cache-dir uv==0.13.9 \
    && uv sync --locked --no-build --no-dev --no-cache --no-install-project --python /usr/local/bin/python \
    && python -m pip uninstall -y uv

COPY cad AGENTS.md README.md ./
COPY workshop ./workshop
COPY setup ./setup
COPY templates ./templates
COPY library ./library
COPY profiles/print ./profiles/print
COPY examples ./examples
COPY .agents/skills ./.agents/skills

RUN printf '#!/bin/sh\nset -eu\ncd /opt/cad\nexec /opt/cad/.cad/venv/bin/python -Es -m workshop "$@"\n' > /usr/local/bin/cad \
    && chmod 0755 /usr/local/bin/cad /opt/cad/cad \
    && chown -R cad:cad /opt/cad /data

USER cad

VOLUME /data
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-Es", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/auth/status', timeout=4)"]

CMD ["cad", "start", "--serve", "--bind", "0.0.0.0", "--port", "8765", "--no-open"]
