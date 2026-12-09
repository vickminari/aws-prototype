from app.core.config import Settings
from app.services.queue.base import QueueMessage, QueueService
from app.services.queue.memory import InMemoryQueueService
from app.services.queue.sqs import SqsQueueService


def create_queue(settings: Settings) -> QueueService:
    """Cria a fila configurada por `QUEUE_BACKEND` (ARQ §5.10)."""
    if settings.queue_backend == "sqs":
        if settings.sqs_queue_url is None:
            raise ValueError("SQS_QUEUE_URL é obrigatório quando QUEUE_BACKEND=sqs")
        return SqsQueueService(
            settings.sqs_queue_url, settings.aws_region, settings.aws_endpoint_url
        )
    return InMemoryQueueService()


__all__ = [
    "InMemoryQueueService",
    "QueueMessage",
    "QueueService",
    "SqsQueueService",
    "create_queue",
]
