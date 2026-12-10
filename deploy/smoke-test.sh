#!/bin/bash
# Smoke-test a built image against a throwaway PostgreSQL: health, static files, server info,
# and 503 with the database stopped. Usage: deploy/smoke-test.sh IMAGE
set -euo pipefail

image="${1:?usage: deploy/smoke-test.sh IMAGE}"
net="callie-smoke-$$"
db="callie-smoke-db-$$"
web="callie-smoke-web-$$"
port="${SMOKE_PORT:-18080}"
url="http://127.0.0.1:${port}"

cleanup() { docker rm -f "$web" "$db" >/dev/null 2>&1 || true; docker network rm "$net" >/dev/null 2>&1 || true; }
trap cleanup EXIT

app_env=(
  -e DATABASE_URL="postgres://callie:callie@${db}:5432/callie"
  -e SECRET_KEY=smoke-test-only-not-secret
  -e ALLOWED_HOSTS=callie.example.com
  -e CSRF_TRUSTED_ORIGINS=https://callie.example.com
  -e TRUST_X_FORWARDED_PROTO=True
  -e SECURE_SSL_REDIRECT=True
  -e INSTANCE_NAME=smoke-test
  -e AI_MODEL=test
)

status() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
expect() {
  local want="$1"; shift
  local got; got="$(status "$@")"
  if [ "$got" != "$want" ]; then echo "FAIL: $* -> $got, want $want"; exit 1; fi
  echo "ok: $* -> $got"
}

docker network create "$net" >/dev/null
docker run -d --name "$db" --network "$net" \
  -e POSTGRES_DB=callie -e POSTGRES_USER=callie -e POSTGRES_PASSWORD=callie \
  postgres:18-alpine >/dev/null
until docker exec "$db" pg_isready -U callie -d callie >/dev/null 2>&1; do sleep 1; done
sleep 2

echo "--- image checks"
docker run --rm --entrypoint sh "$image" -c \
  'test "$(id -u)" != 0 && test ! -e /app/.env && ! ls /app/.env* 2>/dev/null && echo "ok: non-root, no .env"'

echo "--- migrate"
docker run --rm --network "$net" "${app_env[@]}" "$image" migrate >/dev/null

echo "--- web"
docker run -d --name "$web" --network "$net" -p "127.0.0.1:${port}:8080" "${app_env[@]}" "$image" >/dev/null
for _ in $(seq 1 30); do
  [ "$(status "$url/healthz/")" = 200 ] && break
  sleep 1
done

# Plain HTTP, the instance IP as Host, and HTTPS redirect on: still 200, not 301 or 400.
expect 200 -H "Host: 10.128.0.5" "$url/healthz/"
expect 200 "$url/healthz/"
# Other routes keep ALLOWED_HOSTS and the HTTPS redirect.
expect 400 -H "Host: 10.128.0.5" "$url/server_info/"
expect 301 -H "Host: callie.example.com" "$url/server_info/"
expect 200 -H "Host: callie.example.com" -H "X-Forwarded-Proto: https" "$url/server_info/"
# nginx serves collected static files.
expect 200 "$url/static/admin/css/base.css"

body="$(curl -s -H "Host: callie.example.com" -H "X-Forwarded-Proto: https" "$url/server_info/")"
grep -q '"instance": "smoke-test"' <<<"$body" || { echo "FAIL: instance name missing"; exit 1; }
if grep -q "smoke-test-only-not-secret" <<<"$body"; then echo "FAIL: secret in /server_info/"; exit 1; fi
echo "ok: /server_info/ has the instance name and no secret"

echo "--- memory (web: nginx + Gunicorn, idle after the requests above)"
docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' "$web"

echo "--- database stopped"
docker stop "$db" >/dev/null
expect 503 -H "Host: 10.128.0.5" "$url/healthz/"

echo "smoke test passed"
