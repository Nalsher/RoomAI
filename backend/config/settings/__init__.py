import os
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
# Only tasks explicitly opting in return a transient reply to the calling client.
CELERY_RESULT_BACKEND = "rpc://"
CELERY_TASK_ROUTES = {"apps.catalog.tasks.search_catalog": {"queue": "catalog"}}
CELERY_TASK_QUEUES = tuple(
    Queue(
        name,
        routing_key=name,
        queue_arguments={
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": f"{name}.dlq",
        },
    )
    for name in ("roomai", "catalog")
)

CATALOG_ADAPTERS = {
    "divan": "apps.catalog.adapters.divan.DivanAdapter",
    "lemana": "apps.catalog.adapters.lemana.LemanaAdapter",
    "yandex_market": "apps.catalog.adapters.yandex_market.YandexMarketAdapter",
    "wildberries": "apps.catalog.adapters.wildberries.WildberriesAdapter",
    "hoff": "apps.catalog.adapters.hoff.HoffAdapter",
}
# Add a slug here only after its live pilot has passed acceptance.
CATALOG_VERIFIED_SOURCES: frozenset[str] = frozenset()
