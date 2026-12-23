# The support agent web service: the API and its page in one small image.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

COPY requirements-api.txt ./
RUN pip install -r requirements-api.txt

# .dockerignore is an allowlist, so this copies only the files the service needs.
COPY . .

# The SQLite file lives in /data so a volume can keep it. The service runs as a non-root user.
RUN useradd --create-home --uid 10001 app && mkdir -p /data && chown -R app:app /data
ENV DB_PATH=/data/support.db
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '8000'), timeout=4)"

# Render sets PORT; locally it is 8000.
CMD ["sh", "-c", "uvicorn api:app --host 0.0.0.0 --port ${PORT:-8000}"]
