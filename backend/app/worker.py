"""Ponto de entrada do worker: `python -m app.worker` (target `worker` do Dockerfile).

Provisório (#71): cria a fila configurada, para falhar cedo se a configuração estiver
errada, e espera o `SIGTERM`. Não recebe mensagens de propósito: receber sem apagar
faria cada job voltar à fila e, após 3 recebimentos, ir para a DLQ. O laço de consumo,
as retentativas e o encerramento com job em andamento chegam na #72 (ARQ §5.10).
"""

import logging
import signal
import threading

from app.core.config import Settings, get_settings
from app.services.queue import create_queue

logger = logging.getLogger("app.worker")


def run(settings: Settings, stop: threading.Event) -> None:
    """Cria a fila e bloqueia até `stop` ser sinalizado."""
    queue = create_queue(settings)
    logger.info("Worker pronto (fila: %s); consumo de jobs chega na #72", type(queue).__name__)
    stop.wait()
    logger.info("Worker encerrado")


def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level.upper())
    stop = threading.Event()

    def _request_stop(signum: int, _frame: object) -> None:
        logger.info("Sinal %s recebido; encerrando", signal.Signals(signum).name)
        stop.set()

    # SIGTERM: docker stop, deploy ou scale-in do ASG; SIGINT: Ctrl+C no terminal
    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    run(settings, stop)


if __name__ == "__main__":
    main()
