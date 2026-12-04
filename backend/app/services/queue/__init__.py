from app.core.config import Settings
from app.services.queue.base import QueueMessage, QueueService
from app.services.queue.memory import InMemoryQueueService


def create_queue(settings: Settings) -> QueueService:
    """Cria a fila configurada por `QUEUE_BACKEND` (ARQ §5.10)."""
    if settings.queue_backend != "memory":
        raise NotImplementedError("O backend SQS da fila ainda não está disponível")
    return InMemoryQueueService()


__all__ = ["InMemoryQueueService", "QueueMessage", "QueueService", "create_queue"]
