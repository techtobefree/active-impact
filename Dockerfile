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
# --proxy-headers trusts the front's X-Forwarded-Proto so request.url.scheme is https in
# prod, from the address in FORWARDED_ALLOW_IPS alone (docker-compose.prod.yml; 127.0.0.1 unset).
# --timeout-graceful-shutdown: an open page's stream never ends by itself (app/live.py:
# each page someone is looking at, and a lead screen's roster), so a stop gives it 3 s,
# then closes it; the page reconnects, to the new build.
CMD ["sh", "-c", "python -m app.db --init && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --no-access-log --timeout-graceful-shutdown 3"]
