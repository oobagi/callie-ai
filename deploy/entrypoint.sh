#!/bin/bash
# Commands: web (nginx + Gunicorn, default), migrate (run once per deploy), or any command.
set -euo pipefail

case "${1:-web}" in
  web)
    gunicorn --config deploy/gunicorn.conf.py config.wsgi:application &
    nginx -e stderr -g "daemon off;" &
    # Exit when either process stops, so the platform restarts the container.
    status=0
    wait -n || status=$?
    kill -TERM $(jobs -p) 2>/dev/null || true
    wait || true
    exit "$status"
    ;;
  migrate)
    python manage.py migrate --noinput
    exec python manage.py createcachetable
    ;;
  *)
    # e.g. the procrastinate worker (#7): docker run IMAGE python manage.py procrastinate worker
    exec "$@"
    ;;
esac
