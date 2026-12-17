#!/usr/bin/env bash
set -euo pipefail

base="http://$(docker compose port nginx 80)"
curl -fsS --max-time 10 "$base/api/health/" | grep -Fx '{"status":"ok"}'
curl -fsS --max-time 10 "$base/" | grep 'RoomAI' > /dev/null
curl -fsS --max-time 10 "$base/room.svg" | grep "<svg" > /dev/null

docker compose exec -T nginx nginx -t
docker compose exec -T backend python manage.py check
docker compose exec -T backend python manage.py migrate --check
docker compose exec -T backend python manage.py makemigrations --check --dry-run
docker compose exec -T backend python - < infrastructure/rabbitmq/check.py
docker compose exec -T backend python manage.py shell -c '
from uuid import uuid4
from django.core.cache import cache
key = f"smoke-{uuid4()}"
cache.set(key, "ok", timeout=10)
if cache.get(key) != "ok":
    raise RuntimeError("Redis cache unavailable")
cache.delete(key)
'
