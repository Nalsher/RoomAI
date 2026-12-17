import os
from pathlib import Path
from urllib.parse import quote

from django.core.exceptions import ImproperlyConfigured
from kombu import Queue


def required(name: str) -> str:
    if value := os.getenv(name):
        return value
    raise ImproperlyConfigured(f"Set {name} in the environment")


SECRET_KEY = required("DJANGO_SECRET_KEY")
DEBUG = False
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "rest_framework",
    "apps.users",
    "apps.projects",
    "apps.catalog",
    "apps.generations",
    "apps.payments",
    "apps.integrations",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "users.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{validator}"}
    for validator in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]
REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
}

LANGUAGE_CODE = "ru"
TIME_ZONE = "UTC"
USE_TZ = True

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("POSTGRES_DB", "roomai"),
        "USER": os.getenv("POSTGRES_USER", "roomai"),
        "PASSWORD": required("POSTGRES_PASSWORD"),
        "HOST": os.getenv("POSTGRES_HOST", "127.0.0.1"),
        "PORT": os.getenv("POSTGRES_PORT", "5432"),
        "OPTIONS": {"connect_timeout": 3},
    }
}
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0"),
        "TIMEOUT": 300,
        "OPTIONS": {"socket_connect_timeout": 2, "socket_timeout": 2},
    }
}

STORAGES = {
    "default": {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "endpoint_url": os.getenv("S3_ENDPOINT_URL"),
            "region_name": os.getenv("S3_REGION_NAME"),
            "bucket_name": os.getenv("S3_BUCKET_NAME"),
            "access_key": os.getenv("S3_ACCESS_KEY_ID"),
            "secret_key": os.getenv("S3_SECRET_ACCESS_KEY"),
            "signature_version": "s3v4",
            "default_acl": None,
            "querystring_auth": True,
            "querystring_expire": 300,
            "file_overwrite": False,
        },
    }
}

CELERY_BROKER_URL = (
    f"amqp://{quote(os.getenv('RABBITMQ_DEFAULT_USER', 'roomai'), safe='')}:"
    f"{quote(required('RABBITMQ_DEFAULT_PASS'), safe='')}@"
    f"{os.getenv('RABBITMQ_HOST', '127.0.0.1')}:5672//"
)
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_DEFAULT_QUEUE = "roomai"
CELERY_TASK_QUEUES = (
    Queue(
        "roomai",
        routing_key="roomai",
        queue_arguments={
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": "roomai.dlq",
        },
    ),
)


# Each provider also needs an explicit ProductSource.is_active opt-in.
FURNITURE_ENABLED_SOURCES = frozenset(
    slug.strip()
    for slug in os.getenv("FURNITURE_ENABLED_SOURCES", "divan").split(",")
    if slug.strip()
)
FURNITURE_CACHE_TTL = 300
FURNITURE_FEED_ADAPTERS = {
    slug: {
        "adapter": f"apps.catalog.adapters.feeds.{adapter}",
        "options": {
            "directory": Path(os.getenv("FURNITURE_FEED_DIR", "/feeds")),
            "image_hosts": tuple(
                host.strip().lower()
                for host in os.getenv(f"{slug.upper()}_IMAGE_HOSTS", "").split(",")
                if host.strip()
            ),
        },
    }
    for slug, adapter in (
        ("hoff", "HoffAdapter"),
        ("lemana", "LemanaAdapter"),
        ("wildberries", "WildberriesAdapter"),
        ("yandex_market", "YandexMarketAdapter"),
    )
}
FURNITURE_ADAPTERS = {
    "divan": {
        "adapter": "apps.catalog.adapters.divan.DivanAdapter",
        "options": {
            "pages": int(os.getenv("DIVAN_CATALOG_PAGES", "1")),
            "timeout": 6,
        },
    },
    **FURNITURE_FEED_ADAPTERS,
}
YANDEX_MARKET_MODE = os.getenv("YANDEX_MARKET_MODE", "feed")
if YANDEX_MARKET_MODE == "public":
    FURNITURE_ADAPTERS["yandex_market"] = {
        "adapter": "apps.catalog.adapters.market.MarketCatalogAdapter",
        "options": {},
    }
elif YANDEX_MARKET_MODE != "feed":
    raise ImproperlyConfigured("Expected YANDEX_MARKET_MODE=feed or public")

FURNITURE_DEEPLINKS = {
    slug: os.getenv(f"{slug.upper()}_DEEPLINK", "") for slug in FURNITURE_ADAPTERS
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"catalog": {"class": "logging.StreamHandler"}},
    "loggers": {"apps.catalog": {"handlers": ["catalog"], "level": "INFO", "propagate": False}},
}
