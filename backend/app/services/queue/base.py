"""Interface da fila de processamento (ARQ §5.10, ADR-021).

Mesmo padrão do storage: a API e o worker dependem só de `QueueService`; a
implementação vem de `create_queue(settings)` (`InMemoryQueueService` ou
`SqsQueueService`).
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class QueueMessage:
    """Mensagem recebida da fila.

    `receipt` identifica *esta* entrega (no SQS muda a cada recebimento) e é o que
    `delete` e `extend_visibility` usam. `receive_count` começa em 1 e cresce a cada
    vez que a mensagem volta para a fila sem ter sido apagada.
    """

    id: str
    receipt: str
    body: dict[str, Any]
    receive_count: int


class QueueService(ABC):
    """Fila de jobs com entrega *at-least-once* e visibility timeout."""

    @abstractmethod
    def publish(self, message: dict[str, Any]) -> None:
        """Envia um job (serializado como JSON)."""

    @abstractmethod
    def receive(self, max_messages: int = 1, wait_seconds: int = 20) -> list[QueueMessage]:
        """Recebe até `max_messages`, esperando até `wait_seconds` (long polling).

        As mensagens devolvidas ficam invisíveis até o visibility timeout vencer.
        """

    @abstractmethod
    def delete(self, message: QueueMessage) -> None:
        """Confirma o job: a mensagem sai da fila."""

    @abstractmethod
    def extend_visibility(self, message: QueueMessage, seconds: int) -> None:
        """Mantém a mensagem invisível por mais `seconds` a partir de agora.

        `seconds=0` devolve a mensagem à fila na hora (encerramento do worker).
        """
