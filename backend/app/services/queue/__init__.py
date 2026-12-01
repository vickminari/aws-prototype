from app.core.config import Settings
from app.services.queue.memory import MemoryQueue


def create_queue(settings: Settings) -> MemoryQueue:
    """Create the queue backend used by the API until the SQS adapter is available."""
    if settings.queue_backend != "memory":
        raise NotImplementedError("O backend SQS da fila ainda não está disponível")
    return MemoryQueue()


__all__ = ["MemoryQueue", "create_queue"]
