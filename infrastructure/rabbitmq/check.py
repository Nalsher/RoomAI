"""Check the real worker and queue topology without sending any tasks."""

from config import celery_app

with celery_app.connection_for_read() as connection:
    channel = connection.channel()
    tasks = channel.queue_declare(queue="roomai", passive=True)
    dlq = channel.queue_declare(queue="roomai.dlq", passive=True)
    if not tasks.consumer_count or dlq.consumer_count:
        raise RuntimeError("Expected consumers on roomai only")
    print("RabbitMQ queues OK")
