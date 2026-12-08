# Active Impact app image. Self-contained: runs DB migrations then serves.
FROM python:3.12-slim
WORKDIR /srv
# Install deps first for layer caching.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV PORT=8000
EXPOSE 8000
# `app.db --init` runs `alembic upgrade head` -- idempotent, safe on every boot.
# --proxy-headers trusts Caddy's X-Forwarded-Proto so request.url.scheme is https
# in prod (safe: the app has no published ports -- only Caddy can reach it).
# --timeout-graceful-shutdown: an open lead screen's roster stream never ends by
# itself (app/live.py), so a stop gives it 3 s, then closes it; the screen reconnects.
CMD ["sh", "-c", "python -m app.db --init && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=* --timeout-graceful-shutdown 3"]
