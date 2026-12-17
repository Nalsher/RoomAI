import json
from argparse import ArgumentParser
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder

from apps.catalog.agent import FurnitureSearchAgent
from apps.catalog.contracts import CATEGORIES, SearchRequirements


class Command(BaseCommand):
    help = "Search active regional catalogs and return verified offers as JSON."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("category", choices=CATEGORIES)
        parser.add_argument("--region", required=True)
        parser.add_argument("--source", action="append", choices=settings.FURNITURE_ADAPTERS)
        parser.add_argument("--query", default="")
        parser.add_argument("--min-price")
        parser.add_argument("--max-price")
        parser.add_argument("--limit", type=int, default=20)
        parser.add_argument("--refresh", action="store_true")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            requirements = SearchRequirements(
                category=options["category"],
                query=options["query"],
                min_price=Decimal(options["min_price"]) if options["min_price"] else None,
                max_price=Decimal(options["max_price"]) if options["max_price"] else None,
            )
            result = FurnitureSearchAgent().search(
                requirements,
                options["region"],
                sources=tuple(options["source"]) if options["source"] else None,
                refresh=options["refresh"],
                limit=options["limit"],
            )
        except (ValueError, InvalidOperation) as exc:
            raise CommandError("Check region, prices and limit") from exc
        self.stdout.write(json.dumps(asdict(result), cls=DjangoJSONEncoder, ensure_ascii=False))
        if not {"ok", "cache"}.intersection(result.statuses.values()):
            raise CommandError("No source could be searched. Check source activation and statuses.")
