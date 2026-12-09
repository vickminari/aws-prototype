"""Laço do worker: consumo, retentativas, DLQ, heartbeat e SIGTERM (ARQ §5.10, #72).

A fila é a `InMemoryQueueService` com relógio controlado; o job (`processing_service`)
é trocado por uma função falsa, para testar só as decisões do worker: apagar ou não a
mensagem, desistir no 3º recebimento e devolver a mensagem quando o worker é encerrado.
"""

import json
import logging
import signal
import threading
import time
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import MediaProcessingError
from app.models import MediaObject
from app.services.queue import InMemoryQueueService
from app.services.storage.local import LocalStorageService
from app.worker.runner import Worker, install_signal_handlers

SETTINGS = Settings(_env_file=None)
VISIBILITY = 1800


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class SpyQueue(InMemoryQueueService):
    """Fila em memória que registra as chamadas do worker."""

    def __init__(self, clock: FakeClock) -> None:
        super().__init__(visibility_timeout=VISIBILITY, clock=clock)
        self.receive_calls: list[tuple[int, int]] = []
        self.extend_calls: list[int] = []
        self.deleted: list[str] = []
        self.fail_next_receive = False

    def receive(self, max_messages=1, wait_seconds=20):
        self.receive_calls.append((max_messages, wait_seconds))
        if self.fail_next_receive:
            self.fail_next_receive = False
            raise ConnectionError("fila fora do ar")
        return super().receive(max_messages, wait_seconds)

    def delete(self, message):
        self.deleted.append(message.id)
        super().delete(message)

    def extend_visibility(self, message, seconds):
        self.extend_calls.append(seconds)
        super().extend_visibility(message, seconds)

    def visible_now(self) -> list[dict]:
        """Espia as mensagens que um receive pegaria agora, sem recebê-las."""
        with self._lock:
            now = self._clock()
            return [
                {"body": json.loads(m.body), "receive_count": m.receive_count}
                for m in self._messages
                if m.visible_at <= now
            ]


class FakeJob:
    """Substitui `processing_service.process_job`."""

    def __init__(self, *results) -> None:
        # Cada chamada consome um item: um resultado ("ready"...) ou uma exceção
        self.results = list(results) or ["ready"]
        self.calls: list[UUID] = []

    def __call__(self, db, storage, file_id, settings):
        assert isinstance(db, Session)
        self.calls.append(file_id)
        result = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(result, BaseException):
            raise result
        if callable(result):
            return result()
        return result


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def queue(clock) -> SpyQueue:
    return SpyQueue(clock)


@pytest.fixture
def make_worker(queue, engine, tmp_path):
    storage = LocalStorageService(tmp_path / "media", csrf_secret="x" * 40)

    def create(job: FakeJob, **options) -> Worker:
        options = {"wait_seconds": 0, "idle_seconds": 0.01} | options
        return Worker(queue, storage, lambda: Session(engine), SETTINGS, processor=job, **options)

    return create


@pytest.fixture
def restore_signals():
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    yield
    for sig, handler in previous.items():
        signal.signal(sig, handler)


def publish(queue, file_id=None, media_type="video") -> UUID:
    file_id = file_id or uuid4()
    queue.publish(
        {"file_id": str(file_id), "media_type": media_type, "requested_at": "2026-12-05T12:00:00Z"}
    )
    return file_id


# --- consumo -------------------------------------------------------------------------


def test_receives_one_message_at_a_time_with_long_polling(queue, make_worker):
    worker = make_worker(FakeJob(), wait_seconds=20)

    worker.run_once()

    assert queue.receive_calls == [(1, 20)]


@pytest.mark.parametrize("result", ["ready", "failed", "skipped"])
def test_finished_job_deletes_the_message(queue, make_worker, result):
    file_id = publish(queue)
    job = FakeJob(result)

    assert make_worker(job).run_once() is True

    assert job.calls == [file_id]
    assert len(queue.deleted) == 1
    assert queue.visible_now() == []


def test_empty_queue_returns_false(queue, make_worker):
    job = FakeJob()

    assert make_worker(job).run_once() is False
    assert job.calls == []


@pytest.mark.parametrize(
    "body",
    [{"media_type": "video"}, {"file_id": "nao-e-uuid", "media_type": "video"}],
)
def test_invalid_message_is_discarded_without_processing(queue, make_worker, body):
    queue.publish(body)
    job = FakeJob()

    make_worker(job).run_once()

    assert job.calls == []
    assert len(queue.deleted) == 1


def test_logs_mention_the_file_id(queue, make_worker, caplog):
    file_id = publish(queue)

    with caplog.at_level(logging.INFO, logger="app.worker"):
        make_worker(FakeJob("ready")).run_once()

    assert str(file_id) in caplog.text


# --- retentativas e DLQ --------------------------------------------------------------


def test_transient_error_keeps_the_message_for_retry(queue, clock, make_worker):
    file_id = publish(queue)
    worker = make_worker(FakeJob(MediaProcessingError(), "ready"))

    worker.run_once()

    assert queue.deleted == []
    assert queue.visible_now() == []  # invisível até o visibility timeout vencer
    clock.advance(VISIBILITY + 1)
    [message] = queue.visible_now()
    assert message["body"]["file_id"] == str(file_id)
    assert message["receive_count"] == 1

    worker.run_once()
    assert len(queue.deleted) == 1


def test_third_receive_with_transient_error_marks_failed(
    queue, clock, make_worker, media_factory, db_session
):
    media = media_factory(media_type="video", status="queued")
    publish(queue, media.id)
    worker = make_worker(FakeJob(MediaProcessingError()))

    for _ in range(3):
        worker.run_once()
        clock.advance(VISIBILITY + 1)

    db_session.expire_all()
    media = db_session.get(MediaObject, media.id)
    assert (media.status, media.error_code) == ("failed", "PROCESSING_ERROR")
    # A mensagem não é apagada: o redrive da fila a move para a DLQ
    assert queue.deleted == []


def test_second_receive_with_transient_error_does_not_mark_failed(
    queue, clock, make_worker, media_factory, db_session
):
    media = media_factory(media_type="video", status="processing")
    publish(queue, media.id)
    worker = make_worker(FakeJob(MediaProcessingError()))

    for _ in range(2):
        worker.run_once()
        clock.advance(VISIBILITY + 1)

    db_session.expire_all()
    assert db_session.get(MediaObject, media.id).status == "processing"


def test_unexpected_error_is_treated_as_transient(queue, make_worker):
    publish(queue)

    make_worker(FakeJob(RuntimeError("banco fora do ar"))).run_once()

    assert queue.deleted == []


def test_receive_error_does_not_stop_the_loop(queue, make_worker):
    publish(queue)
    queue.fail_next_receive = True
    worker = make_worker(FakeJob("ready"))

    assert worker.run_once() is False
    assert worker.run_once() is True
    assert len(queue.deleted) == 1


# --- heartbeat -----------------------------------------------------------------------


def test_heartbeat_extends_visibility_while_the_job_runs(queue, make_worker):
    publish(queue)
    worker = make_worker(FakeJob(lambda: time.sleep(0.3) or "ready"), heartbeat_interval=0.05)

    worker.run_once()
    calls_after_job = len(queue.extend_calls)
    time.sleep(0.15)

    assert calls_after_job >= 2
    assert set(queue.extend_calls) == {VISIBILITY}
    assert len(queue.extend_calls) == calls_after_job  # parou com o fim do job


# --- encerramento (SIGTERM) ----------------------------------------------------------


def test_run_returns_immediately_when_stop_was_requested(queue, make_worker):
    publish(queue)
    job = FakeJob()
    worker = make_worker(job)
    worker.stop.set()

    worker.run()

    assert job.calls == []
    assert len(queue.visible_now()) == 1


def test_run_processes_until_stop_is_requested(queue, make_worker):
    publish(queue)
    publish(queue)
    worker = make_worker(FakeJob("ready"))

    def stop_when_empty():
        while queue.visible_now():
            time.sleep(0.01)
        worker.stop.set()

    stopper = threading.Thread(target=stop_when_empty)
    stopper.start()
    worker.run()
    stopper.join()

    assert len(queue.deleted) == 2


def test_sigterm_during_job_returns_the_message_and_stops(
    queue, make_worker, media_factory, db_session, restore_signals
):
    media = media_factory(media_type="video", status="processing")
    publish(queue, media.id)

    def receive_sigterm():
        # O ASG encerra a instância no meio do FFmpeg
        signal.raise_signal(signal.SIGTERM)
        return "ready"  # não deve chegar aqui

    worker = make_worker(FakeJob(receive_sigterm))
    install_signal_handlers(worker)

    worker.run()

    assert worker.stop.is_set()
    assert queue.deleted == []
    assert queue.extend_calls[-1] == 0
    # Visível de novo na hora, sem esperar os 30 min do visibility timeout
    [message] = queue.visible_now()
    assert message["body"]["file_id"] == str(media.id)
    assert message["receive_count"] == 1
    db_session.expire_all()
    assert db_session.get(MediaObject, media.id).status == "processing"


def test_sigterm_between_jobs_stops_without_receiving_again(queue, make_worker, restore_signals):
    worker = make_worker(FakeJob())
    install_signal_handlers(worker)

    signal.raise_signal(signal.SIGTERM)
    worker.run()

    assert worker.stop.is_set()
    assert queue.receive_calls == []
