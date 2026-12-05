"""Ponto de entrada do worker: `python -m app.worker` monta o worker e encerra no SIGTERM."""

import os
import signal
import subprocess
import sys
from pathlib import Path

from app.core.config import Settings
from app.services.queue import InMemoryQueueService
from app.services.storage import LocalStorageService
from app.worker.runner import build_worker

BACKEND_DIR = Path(__file__).resolve().parents[2]


def test_build_worker_uses_configured_queue_and_storage():
    worker = build_worker(Settings(_env_file=None))

    assert isinstance(worker.queue, InMemoryQueueService)
    assert isinstance(worker.storage, LocalStorageService)
    assert worker.max_receives == 3
    assert worker.wait_seconds == 20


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
        assert "Worker encerrado" in process.stderr.read()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
