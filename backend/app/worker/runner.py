"""Laço de consumo do worker (ARQ §5.10, #72).

O worker é um ponto de entrada fino, como um controller: recebe uma mensagem por vez e
chama o `processing_service`. Aqui ficam só as decisões sobre a mensagem:

- job `ready`, `failed` ou `skipped` → a mensagem é apagada;
- corpo inválido (sem `file_id` UUID) → apagada, sem processar;
- erro transitório (S3, banco, FFmpeg) → mantida: volta após o visibility timeout;
- erro transitório no 3º recebimento → mantida, e o arquivo vira `failed`
  (`PROCESSING_ERROR`); o redrive da fila a move para a DLQ;
- SIGTERM durante o job → devolvida na hora (visibilidade 0); o próximo worker refaz o job.

Enquanto o job roda, um heartbeat estende a visibilidade da mensagem, para que um vídeo
longo não volte à fila no meio da transcodificação.
"""

import logging
import signal
import threading
from collections.abc import Callable
from types import FrameType
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import SessionLocal
from app.services import processing_service
from app.services.queue import QueueMessage, QueueService, create_queue
from app.services.storage import StorageService, create_storage

# Mesmos valores da fila proto2-media-jobs (ARQ §8.12)
VISIBILITY_TIMEOUT_SECONDS = 1800
HEARTBEAT_INTERVAL_SECONDS = 600
MAX_RECEIVES = 3
WAIT_SECONDS = 20

logger = logging.getLogger("app.worker")

JobProcessor = Callable[[Session, StorageService, UUID, Settings], str]


class JobInterrupted(BaseException):
    """Levantada pelo tratamento do SIGTERM quando chega no meio de um job.

    Herda de `BaseException`, como o `KeyboardInterrupt`, para não ser tratada como um
    erro comum por `except Exception` no caminho (e então engolida ou retentada).
    """


class Heartbeat:
    """Estende a visibilidade da mensagem em intervalos, numa thread, até o fim do job."""

    def __init__(
        self, queue: QueueService, message: QueueMessage, interval: float, visibility: int
    ) -> None:
        self.queue = queue
        self.message = message
        self.interval = interval
        self.visibility = visibility
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._beat, name="heartbeat", daemon=True)

    def __enter__(self) -> "Heartbeat":
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._done.set()
        self._thread.join()

    def _beat(self) -> None:
        while not self._done.wait(self.interval):
            try:
                self.queue.extend_visibility(self.message, self.visibility)
            except Exception:
                logger.exception("Falha ao estender a visibilidade da mensagem %s", self.message.id)


class Worker:
    def __init__(
        self,
        queue: QueueService,
        storage: StorageService,
        session_factory: Callable[[], Session],
        settings: Settings,
        *,
        processor: JobProcessor = processing_service.process_job,
        heartbeat_interval: float = HEARTBEAT_INTERVAL_SECONDS,
        visibility_timeout: int = VISIBILITY_TIMEOUT_SECONDS,
        max_receives: int = MAX_RECEIVES,
        wait_seconds: int = WAIT_SECONDS,
        idle_seconds: float = 1.0,
    ) -> None:
        self.queue = queue
        self.storage = storage
        self.session_factory = session_factory
        self.settings = settings
        self.processor = processor
        self.heartbeat_interval = heartbeat_interval
        self.visibility_timeout = visibility_timeout
        self.max_receives = max_receives
        self.wait_seconds = wait_seconds
        self.idle_seconds = idle_seconds
        self.stop = threading.Event()
        self._in_job = False

    def run(self) -> None:
        """Consome a fila até `stop` ser sinalizado (SIGTERM/SIGINT)."""
        logger.info("Worker pronto (fila: %s)", type(self.queue).__name__)
        while not self.stop.is_set():
            if not self.run_once():
                # Fila vazia ou fora do ar: o SQS já esperou no long polling; a pausa
                # evita um laço apertado na fila em memória e quando a fila falha
                self.stop.wait(self.idle_seconds)
        logger.info("Worker encerrado")

    def run_once(self) -> bool:
        """Recebe e trata no máximo uma mensagem; devolve se havia mensagem."""
        try:
            messages = self.queue.receive(max_messages=1, wait_seconds=self.wait_seconds)
        except Exception:
            logger.exception("Falha ao receber mensagens da fila")
            return False
        for message in messages:
            self.handle(message)
        return bool(messages)

    def handle(self, message: QueueMessage) -> None:
        file_id = _file_id(message)
        if file_id is None:
            logger.warning("Mensagem %s sem file_id válido; descartada", message.id)
            self._delete(message)
            return

        logger.info(
            "Job do arquivo %s (recebimento %d de %d)",
            file_id,
            message.receive_count,
            self.max_receives,
        )
        try:
            self._in_job = True
            with Heartbeat(self.queue, message, self.heartbeat_interval, self.visibility_timeout):
                try:
                    with self.session_factory() as db:
                        result = self.processor(db, self.storage, file_id, self.settings)
                finally:
                    self._in_job = False
        except JobInterrupted:
            logger.info("Worker encerrado durante o job do arquivo %s; mensagem devolvida", file_id)
            self._release(message)
            return
        except Exception:
            logger.exception("Erro transitório no job do arquivo %s", file_id)
            if message.receive_count >= self.max_receives:
                self._give_up(file_id)
            return

        logger.info("Job do arquivo %s concluído: %s", file_id, result)
        self._delete(message)

    def request_stop(self) -> None:
        """Chamado pelo SIGTERM/SIGINT: não recebe mais e interrompe o job em andamento."""
        self.stop.set()
        if self._in_job:
            raise JobInterrupted()

    def _give_up(self, file_id: UUID) -> None:
        try:
            with self.session_factory() as db:
                processing_service.mark_failed(db, file_id, "PROCESSING_ERROR")
        except Exception:
            logger.exception("Falha ao marcar o arquivo %s como failed", file_id)
            return
        logger.warning(
            "Arquivo %s falhou %d vezes; marcado failed, a mensagem segue para a DLQ",
            file_id,
            self.max_receives,
        )

    def _delete(self, message: QueueMessage) -> None:
        try:
            self.queue.delete(message)
        except Exception:
            # A mensagem volta à fila; o job é idempotente e será ignorado (skipped)
            logger.exception("Falha ao apagar a mensagem %s", message.id)

    def _release(self, message: QueueMessage) -> None:
        try:
            self.queue.extend_visibility(message, 0)
        except Exception:
            # Sem a devolução, a mensagem volta sozinha após o visibility timeout
            logger.exception("Falha ao devolver a mensagem %s à fila", message.id)


def install_signal_handlers(worker: Worker) -> None:
    """Liga SIGTERM (docker stop, deploy, scale-in do ASG) e SIGINT (Ctrl+C) ao worker."""

    def _handle(signum: int, _frame: FrameType | None) -> None:
        logger.info("Sinal %s recebido; encerrando", signal.Signals(signum).name)
        worker.request_stop()

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)


def build_worker(settings: Settings) -> Worker:
    """Monta o worker com a fila, o storage e o banco configurados."""
    return Worker(create_queue(settings), create_storage(settings), SessionLocal, settings)


def _file_id(message: QueueMessage) -> UUID | None:
    try:
        return UUID(str(message.body["file_id"]))
    except (KeyError, TypeError, ValueError):
        return None
