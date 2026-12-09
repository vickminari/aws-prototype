"""Fila em memória para testes e dev sem ElasticMQ (ARQ §5.10).

Reproduz o que importa do SQS: a mensagem recebida fica invisível até o visibility
timeout vencer, volta com `receive_count` maior se não for apagada e só sai da fila
com `delete`. Vale só dentro do processo: a API e o worker não a compartilham.
"""

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from app.services.queue.base import QueueMessage, QueueService

# Mesmo visibility timeout da proto2-media-jobs (ARQ §8.12)
DEFAULT_VISIBILITY_SECONDS = 1800


@dataclass
class _StoredMessage:
    id: str
    body: str
    receive_count: int = 0
    visible_at: float = 0.0
    receipt: str | None = None


class InMemoryQueueService(QueueService):
    def __init__(
        self,
        visibility_timeout: float = DEFAULT_VISIBILITY_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.visibility_timeout = visibility_timeout
        self._clock = clock
        self._messages: list[_StoredMessage] = []
        # A API atende rotas síncronas em várias threads
        self._lock = threading.Lock()

    def publish(self, message: dict[str, Any]) -> None:
        # Serializa como o SQS: o corpo recebido é uma cópia e precisa ser JSON válido
        body = json.dumps(message)
        with self._lock:
            self._messages.append(_StoredMessage(id=str(uuid4()), body=body))

    def receive(self, max_messages: int = 1, wait_seconds: int = 20) -> list[QueueMessage]:
        # Não espera: em memória nada chega enquanto o próprio processo está bloqueado
        received: list[QueueMessage] = []
        with self._lock:
            now = self._clock()
            for stored in self._messages:
                if len(received) >= max_messages:
                    break
                if stored.visible_at > now:
                    continue
                stored.receive_count += 1
                stored.receipt = str(uuid4())
                stored.visible_at = now + self.visibility_timeout
                received.append(
                    QueueMessage(
                        id=stored.id,
                        receipt=stored.receipt,
                        body=json.loads(stored.body),
                        receive_count=stored.receive_count,
                    )
                )
        return received

    def delete(self, message: QueueMessage) -> None:
        with self._lock:
            self._messages = [m for m in self._messages if m.receipt != message.receipt]

    def extend_visibility(self, message: QueueMessage, seconds: int) -> None:
        with self._lock:
            for stored in self._messages:
                if stored.receipt == message.receipt:
                    stored.visible_at = self._clock() + seconds
                    return
