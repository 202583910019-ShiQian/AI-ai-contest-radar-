FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    RADAR_CONFIG=/app/config.yaml \
    RADAR_DB=/data/radar.db

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY contest_radar ./contest_radar
COPY config.yaml .

RUN useradd --uid 1000 --create-home radar && mkdir -p /data && chown radar /data
USER radar
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=60s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)"

CMD ["python", "-m", "contest_radar", "serve"]
