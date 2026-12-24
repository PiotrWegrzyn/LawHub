FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
# git: the importer writes the law corpus as a git repository.
# poppler-utils: reads the Sejm's PDFs when somebody opens an act for the first time.
RUN apt-get update && apt-get install -y --no-install-recommends git poppler-utils && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
RUN pip install --upgrade pip
COPY . .
RUN pip install ".[postgres]" \
    && DJANGO_DEBUG=0 DJANGO_SECRET_KEY=build-only python manage.py collectstatic --noinput

RUN useradd --create-home lawhub && mkdir -p /app/data && chown -R lawhub /app/data
USER lawhub

# Hosting platforms set PORT. Migrations run in the deploy workflow, not on
# boot, so cold starts stay fast and the startup probe isn't waiting on them.
CMD ["sh", "-c", "exec uvicorn config.asgi:application --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
