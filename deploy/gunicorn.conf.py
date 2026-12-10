"""Gunicorn settings for the production image. nginx on port 8080 proxies to this."""

import os

bind = "127.0.0.1:8000"
workers = int(os.environ.get("WEB_CONCURRENCY", "2"))
threads = int(os.environ.get("GUNICORN_THREADS", "2"))
timeout = 30
graceful_timeout = 20
# Recycle workers now and then so slow memory growth can't build up.
max_requests = 1000
max_requests_jitter = 100
accesslog = "-"
errorlog = "-"
# nginx sets X-Forwarded-For and X-Forwarded-Proto; it connects from loopback only.
forwarded_allow_ips = "127.0.0.1"
# Trust X-Forwarded-Proto only through Django (SECURE_PROXY_SSL_HEADER), never in Gunicorn.
secure_scheme_headers = {}
