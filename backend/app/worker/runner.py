"""Corpo do worker (ARQ §5.10).

Provisório (#71): cria a fila configurada, para falhar cedo se a configuração estiver
errada, e espera o sinal de parada. Não recebe mensagens de propósito: receber sem apagar
faria cada job voltar à fila e, após 3 recebimentos, ir para a DLQ. O laço de consumo,
as retentativas e o encerramento com job em andamento chegam na #72.
"""

import logging
import threading

from app.core.config import Settings
from app.services.queue import create_queue

logger = logging.getLogger("app.worker")


def run(settings: Settings, stop: threading.Event) -> None:
    """Cria a fila e bloqueia até `stop` ser sinalizado."""
    queue = create_queue(settings)
    logger.info("Worker pronto (fila: %s); consumo de jobs chega na #72", type(queue).__name__)
    stop.wait()
    logger.info("Worker encerrado")
