from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.catalog.factory import launch_blockers


class Command(BaseCommand):
    help = "Check required catalog sources before release without contacting stores."

    def handle(self, *args: Any, **options: Any) -> None:
        if blockers := launch_blockers():
            raise CommandError(", ".join(f"{slug}={status}" for slug, status in blockers.items()))
        self.stdout.write("Required catalog adapters enabled and marked live-verified")
