"""Generate local-only credentials. Never replace an existing .env."""

import os
import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1]
template = (root / ".env.example").read_text()
for key in ("DJANGO_SECRET_KEY", "POSTGRES_PASSWORD", "RABBITMQ_DEFAULT_PASS"):
    template = template.replace(f"{key}=\n", f"{key}={secrets.token_urlsafe(48)}\n")

os.umask(0o077)
with (root / ".env").open("x") as env:
    env.write(template)
