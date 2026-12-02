FROM python:3.11-slim

# tzdata so TZ works: "today" must be the athlete's day, not UTC's.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TIP_DATA_DIR=/data \
    GARMIN_TOKENSTORE=/data/.garminconnect

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

COPY deploy/start.sh /app/start.sh
RUN chmod 755 /app/start.sh

EXPOSE 8080
CMD ["/app/start.sh"]
