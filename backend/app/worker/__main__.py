"""Ponto de entrada do worker: `python -m app.worker` (target `worker` do Dockerfile).

Lê a configuração, liga o log, monta o worker e transforma SIGTERM/SIGINT em pedido de
parada (ver `runner.py`).
"""

import logging

from app.core.config import get_settings
from app.worker.runner import build_worker, install_signal_handlers


def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level.upper())
    worker = build_worker(settings)
    install_signal_handlers(worker)
    worker.run()


if __name__ == "__main__":
    main()
