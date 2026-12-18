"""Verify queue isolation and a real JSON round trip, without calling a store."""

import django

from config import celery_app

django.setup()

from apps.catalog.tasks import search_catalog

with celery_app.connection_for_read() as connection:
    channel = connection.channel()
    for name in ("roomai", "catalog"):
        tasks = channel.queue_declare(queue=name, passive=True)
        dlq = channel.queue_declare(queue=f"{name}.dlq", passive=True)
        if not tasks.consumer_count or dlq.consumer_count:
            raise RuntimeError(f"Incorrect RabbitMQ consumers for {name}")

queues = celery_app.control.inspect(timeout=5).active_queues() or {}
workers = {
    host.split("@", 1)[0]: {queue["name"] for queue in bindings}
    for host, bindings in queues.items()
}
if workers.get("celery") != {"roomai"} or workers.get("catalog") != {"catalog"}:
    raise RuntimeError("Workers must listen on their own queue")

# A reserved unregistered slug exercises routing even after live adapters ship.
reply = search_catalog.delay(
    positions=[{"id": "probe", "query": "probe", "city": "Москва"}], sources=["__probe__"]
).get(timeout=15)
if (
    reply["candidates"] != {"probe": []}
    or reply["sources"]["__probe__"]["status"] != "unknown_source"
):
    raise RuntimeError("Unexpected catalog task reply")
print("RabbitMQ queues and catalog RPC OK")
