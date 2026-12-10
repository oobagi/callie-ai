# syntax=docker/dockerfile:1
# Production image: nginx (port 8080) in front of Gunicorn, one container per app server.
# Build for the cloud with: docker build --platform linux/amd64 -t callie .
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends nginx tini \
    && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled /etc/nginx/conf.d \
    && useradd --system --create-home --home-dir /home/app app

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Placeholder values exist only for this command. Real ones come from the environment at run time.
RUN SECRET_KEY=collectstatic-only DATABASE_URL=sqlite://:memory: \
    python manage.py collectstatic --noinput \
    && test ! -e .env \
    && chmod +x deploy/entrypoint.sh \
    && cp deploy/nginx.conf /etc/nginx/nginx.conf

ARG GIT_SHA=""
ENV GIT_SHA=${GIT_SHA}

USER app
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz/', timeout=4)"

# tini -g sends stop signals to nginx and Gunicorn too, not just the script.
ENTRYPOINT ["tini", "-g", "--", "/app/deploy/entrypoint.sh"]
CMD ["web"]
