"""Ponto de entrada do worker: `python -m app.worker` (target `worker` do Dockerfile).

Lê a configuração, liga o log e transforma SIGTERM/SIGINT em pedido de parada para o
`runner`.
"""

import logging
import signal
import threading

from app.core.config import get_settings
from app.worker.runner import logger, run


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
