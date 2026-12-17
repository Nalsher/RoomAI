from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

SOURCES = (
    ("lemana", "Лемана ПРО", "https://lemanapro.ru/"),
    ("divan", "Divan.ru", "https://www.divan.ru/"),
    ("hoff", "Hoff", "https://hoff.ru/"),
    ("wildberries", "Wildberries", "https://www.wildberries.ru/"),
    ("yandex_market", "Яндекс Маркет", "https://market.yandex.ru/"),
)

CATEGORIES = (
    ("sofas", "Диваны"),
    ("beds", "Кровати"),
    ("tables", "Столы"),
    ("wardrobes", "Шкафы"),
    ("lighting", "Освещение"),
    ("decor", "Декор"),
)


def seed_catalog(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    db = schema_editor.connection.alias
    sources = apps.get_model("catalog", "ProductSource").objects.using(db)
    categories = apps.get_model("catalog", "Category").objects.using(db)
    for slug, name, url in SOURCES:
        sources.get_or_create(
            slug=slug,
            defaults={
                "name": name,
                "base_url": url,
                "is_active": False,
                "affiliate_enabled": False,
            },
        )
    for slug, name in CATEGORIES:
        categories.get_or_create(slug=slug, defaults={"name": name})


class Migration(migrations.Migration):
    dependencies = (("catalog", "0001_initial"),)
    # Preserve references and any subsequent edits on rollback.
    operations = (migrations.RunPython(seed_catalog, migrations.RunPython.noop),)
