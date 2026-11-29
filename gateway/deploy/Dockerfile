FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --gid 10001 paimon \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin paimon

RUN install -d -m 0700 -o paimon -g paimon /data

WORKDIR /app

COPY pyproject.toml /app/
COPY src /app/src
COPY web /app/web

RUN python -m pip install --no-cache-dir .

USER 10001:10001

ENTRYPOINT ["paimon-gateway"]
