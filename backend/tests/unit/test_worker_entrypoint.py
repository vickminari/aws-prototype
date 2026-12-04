"""Ponto de entrada provisório do worker (#71): sobe, não consome a fila e encerra no SIGTERM."""

import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

from app.core.config import Settings
from app.services.queue import InMemoryQueueService
from app.worker.runner import run

BACKEND_DIR = Path(__file__).resolve().parents[2]


def test_run_returns_when_stop_is_set():
    stop = threading.Event()
    stop.set()

    run(Settings(_env_file=None), stop)


def test_run_does_not_consume_messages(monkeypatch):
    queue = InMemoryQueueService()
    queue.publish({"file_id": "f", "media_type": "video"})
    monkeypatch.setattr("app.worker.runner.create_queue", lambda _settings: queue)
    stop = threading.Event()
    stop.set()

    run(Settings(_env_file=None), stop)

    assert len(queue.receive(max_messages=10, wait_seconds=0)) == 1


def test_module_exits_cleanly_on_sigterm():
    env = {**os.environ, "QUEUE_BACKEND": "memory", "LOG_LEVEL": "INFO"}
    process = subprocess.Popen(
        [sys.executable, "-m", "app.worker"],
        cwd=BACKEND_DIR,
        env=env,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert "Worker pronto" in process.stderr.readline()
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=10) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
