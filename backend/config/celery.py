import os

from celery import Celery, bootsteps
from celery.worker.consumer import Consumer
from kombu import Queue

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("roomai")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


class DeclareDeadLetterQueue(bootsteps.StartStopStep):
    """Declare the DLQ on each connection without consuming it as a task queue."""

    requires = ("celery.worker.consumer.connection:Connection",)

    def start(self, consumer: Consumer) -> None:
        for name in ("roomai.dlq", "catalog.dlq"):
            Queue(name)(consumer.connection).declare()


app.steps["consumer"].add(DeclareDeadLetterQueue)
