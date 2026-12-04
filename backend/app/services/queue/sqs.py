"""Fila SQS (produção) e ElasticMQ (dev, via `AWS_ENDPOINT_URL`) (ARQ §5.10).

Credenciais vêm do role da instância em produção. O visibility timeout e a DLQ são
atributos da própria fila (ARQ §8.12), não deste código.
"""

import json
from typing import Any

from app.services.queue.base import QueueMessage, QueueService

# Limites do SQS para ReceiveMessage
MAX_BATCH = 10
MAX_WAIT_SECONDS = 20


class SqsQueueService(QueueService):
    def __init__(self, queue_url: str, region: str, endpoint_url: str | None = None) -> None:
        import boto3

        self.queue_url = queue_url
        self.client = boto3.client("sqs", region_name=region, endpoint_url=endpoint_url)

    def publish(self, message: dict[str, Any]) -> None:
        self.client.send_message(QueueUrl=self.queue_url, MessageBody=json.dumps(message))

    def receive(self, max_messages: int = 1, wait_seconds: int = 20) -> list[QueueMessage]:
        response = self.client.receive_message(
            QueueUrl=self.queue_url,
            MaxNumberOfMessages=max(1, min(max_messages, MAX_BATCH)),
            WaitTimeSeconds=max(0, min(wait_seconds, MAX_WAIT_SECONDS)),
            MessageSystemAttributeNames=["ApproximateReceiveCount"],
        )
        return [
            QueueMessage(
                id=raw["MessageId"],
                receipt=raw["ReceiptHandle"],
                body=json.loads(raw["Body"]),
                receive_count=int(raw.get("Attributes", {}).get("ApproximateReceiveCount", 1)),
            )
            for raw in response.get("Messages", [])
        ]

    def delete(self, message: QueueMessage) -> None:
        self.client.delete_message(QueueUrl=self.queue_url, ReceiptHandle=message.receipt)

    def extend_visibility(self, message: QueueMessage, seconds: int) -> None:
        self.client.change_message_visibility(
            QueueUrl=self.queue_url,
            ReceiptHandle=message.receipt,
            VisibilityTimeout=seconds,
        )
