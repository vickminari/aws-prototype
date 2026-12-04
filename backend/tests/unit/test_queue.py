"""Contrato da fila de processamento (ARQ §5.10, #71).

Os mesmos testes rodam na `InMemoryQueueService` e no `SqsQueueService` (com `moto`).
A fixture `queue` devolve a fila e uma função `expire()` que faz o visibility timeout
vencer: na memória avança o relógio injetado; no SQS do `moto` espera o tempo real
(o timeout da fila de teste é de 1 s).
"""

import time
from collections.abc import Callable, Iterator

import boto3
import pytest
from moto import mock_aws

from app.core.config import Settings
from app.services.queue import (
    InMemoryQueueService,
    QueueMessage,
    QueueService,
    SqsQueueService,
    create_queue,
)

REGION = "us-east-2"
VISIBILITY_SECONDS = 1
JOB = {"file_id": "0b7f3c1e-1111-4222-8333-944455556666", "media_type": "video"}


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(params=["memory", "sqs"])
def queue(request) -> Iterator[tuple[QueueService, Callable[[], None]]]:
    if request.param == "memory":
        clock = FakeClock()
        service = InMemoryQueueService(visibility_timeout=VISIBILITY_SECONDS, clock=clock)
        yield service, lambda: clock.advance(VISIBILITY_SECONDS + 0.5)
        return

    with mock_aws():
        client = boto3.client("sqs", region_name=REGION)
        url = client.create_queue(
            QueueName="proto2-media-jobs-test",
            Attributes={"VisibilityTimeout": str(VISIBILITY_SECONDS)},
        )["QueueUrl"]
        yield SqsQueueService(url, REGION), lambda: time.sleep(VISIBILITY_SECONDS + 0.5)


def receive_one(service: QueueService) -> QueueMessage:
    messages = service.receive(max_messages=1, wait_seconds=0)
    assert len(messages) == 1
    return messages[0]


def test_publish_receive_and_delete(queue):
    service, expire = queue

    service.publish(JOB)
    message = receive_one(service)

    assert message.body == JOB
    assert message.receive_count == 1
    assert message.id
    assert message.receipt

    service.delete(message)
    expire()
    assert service.receive(max_messages=1, wait_seconds=0) == []


def test_received_message_is_hidden_until_visibility_expires(queue):
    service, _expire = queue

    service.publish(JOB)
    receive_one(service)

    assert service.receive(max_messages=1, wait_seconds=0) == []


def test_message_not_deleted_returns_with_higher_receive_count(queue):
    service, expire = queue

    service.publish(JOB)
    first = receive_one(service)
    expire()
    second = receive_one(service)

    assert second.id == first.id
    assert second.body == JOB
    assert second.receive_count == 2


def test_extend_visibility_keeps_message_hidden_after_original_timeout(queue):
    service, expire = queue

    service.publish(JOB)
    message = receive_one(service)
    service.extend_visibility(message, 60)
    expire()

    assert service.receive(max_messages=1, wait_seconds=0) == []


def test_extend_visibility_zero_returns_message_immediately(queue):
    service, _expire = queue

    service.publish(JOB)
    message = receive_one(service)
    service.extend_visibility(message, 0)

    again = receive_one(service)
    assert again.id == message.id
    assert again.receive_count == 2


def test_receive_respects_max_messages(queue):
    service, _expire = queue

    for index in range(3):
        service.publish({**JOB, "file_id": f"file-{index}"})

    assert len(service.receive(max_messages=2, wait_seconds=0)) == 2


def test_create_queue_memory_by_default():
    assert isinstance(create_queue(Settings(_env_file=None)), InMemoryQueueService)


def test_create_queue_sqs_uses_configured_url():
    with mock_aws():
        url = boto3.client("sqs", region_name=REGION).create_queue(QueueName="jobs")["QueueUrl"]
        settings = Settings(
            _env_file=None, queue_backend="sqs", sqs_queue_url=url, aws_region=REGION
        )

        service = create_queue(settings)

        assert isinstance(service, SqsQueueService)
        service.publish(JOB)
        assert receive_one(service).body == JOB


def test_create_queue_sqs_without_url_raises():
    # O validator de Settings já barra essa combinação; model_copy pula a validação
    settings = Settings(_env_file=None).model_copy(update={"queue_backend": "sqs"})

    with pytest.raises(ValueError, match="SQS_QUEUE_URL"):
        create_queue(settings)
