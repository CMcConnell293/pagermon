# PagerMon server image. Build: docker build -t pagermon server/
# Debian (trixie) based Python image; runtime packages from requirements.txt.
FROM python:3.13-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PAGERMON_DATA_DIR=/data \
    PAGERMON_STATIC_MANIFEST=1

RUN groupadd --system --gid 1000 pagermon \
 && useradd --system --uid 1000 --gid pagermon --home-dir /app \
      --shell /usr/sbin/nologin pagermon

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
# Static files with hashed names. A throw-away key: no secret is stored
# in the image, and DATA_DIR is not used at build time.
RUN PAGERMON_SECRET_KEY=build-only PAGERMON_DATA_DIR=/tmp/build-data \
      python manage.py collectstatic --noinput -v0 \
 && rm -rf /tmp/build-data \
 && python -m compileall -q /app \
 && chmod 0755 /app/docker-entrypoint.sh \
 && mkdir -p /data && chown pagermon:pagermon /data

VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"

# Starts as root only to fix /data ownership, then runs as 'pagermon'.
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["serve"]
