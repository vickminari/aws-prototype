"""`infra/scripts/11_sqs.sh` (#80) com um `aws` falso no PATH.

O falso registra cada chamada (e o conteúdo dos arquivos `file://`) e responde como o
SQS: `get-queue-url` falha para filas inexistentes, `create-queue` devolve a URL e
`get-queue-attributes` devolve o ARN. A validação contra a AWS de verdade fica no report 11.
"""

import json
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = "infra/scripts/11_sqs.sh"
ACCOUNT_URL = "https://sqs.us-east-2.amazonaws.com/123456789012"
ARN_PREFIX = "arn:aws:sqs:us-east-2:123456789012"

FAKE_AWS = r"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\0' "$@" >> "$AWS_CALLS_FILE"
printf '\n\0' >> "$AWS_CALLS_FILE"
for argument in "$@"; do
  if [[ "$argument" == file://* ]]; then
    printf '%s\0' "$argument" >> "$AWS_FILES_FILE"
    cat "${argument#file://}" >> "$AWS_FILES_FILE"
    printf '\n\0' >> "$AWS_FILES_FILE"
  fi
done
option() {
  local name="$1"; shift
  while [ "$#" -gt 1 ]; do
    if [ "$1" = "$name" ]; then printf '%s' "$2"; return; fi
    shift
  done
}
case "$1 $2" in
  "sts get-caller-identity") echo "arn:aws:sts::123456789012:assumed-role/test" ;;
  "sqs get-queue-url")
    name="$(option --queue-name "$@")"
    if [[ " ${EXISTING_QUEUES:-} " == *" $name "* ]]; then
      echo "{\"QueueUrl\": \"$ACCOUNT_URL/$name\"}"
    else
      echo "An error occurred (AWS.SimpleQueueService.NonExistentQueue)" >&2
      exit 254
    fi ;;
  "sqs create-queue") echo "$ACCOUNT_URL/$(option --queue-name "$@")" ;;
  "sqs get-queue-attributes")
    url="$(option --queue-url "$@")"
    echo "$ARN_PREFIX:${url##*/}" ;;
esac
"""


def _records(path: Path) -> list[bytes]:
    if not path.is_file():
        return []
    return [entry for entry in path.read_bytes().split(b"\n\0") if entry]


@pytest.fixture
def run_script(tmp_path):
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("Bash é necessário para rodar o script de infra")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_aws = bin_dir / "aws"
    fake_aws.write_text(FAKE_AWS, encoding="utf-8", newline="\n")
    fake_aws.chmod(fake_aws.stat().st_mode | stat.S_IXUSR)
    calls_file = tmp_path / "aws-calls.log"
    files_file = tmp_path / "aws-files.log"

    def run(existing_queues: str = "", owner: str = "GabrielTest"):
        # Copia o script para não gravar em infra/.state do repositório
        scripts = tmp_path / "repo" / "infra" / "scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        for name in ("00_env.sh", "lib.sh", "11_sqs.sh"):
            shutil.copy(REPO_ROOT / "infra" / "scripts" / name, scripts / name)
        env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "AWS_CALLS_FILE": str(calls_file),
            "AWS_FILES_FILE": str(files_file),
            "ACCOUNT_URL": ACCOUNT_URL,
            "ARN_PREFIX": ARN_PREFIX,
            "EXISTING_QUEUES": existing_queues,
            "OWNER": owner,
        }
        result = subprocess.run(
            [bash, str(scripts / "11_sqs.sh")],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        calls = [
            tuple(arg.decode() for arg in record.split(b"\0")[:-1])
            for record in _records(calls_file)
        ]
        files = dict(record.split(b"\0", 1) for record in _records(files_file))
        files = {ref.decode(): payload.decode() for ref, payload in files.items()}
        outputs = scripts.parent / ".state" / "outputs.env"
        return result, calls, files, outputs

    return run


def _option(call: tuple[str, ...], name: str) -> str:
    return call[call.index(name) + 1]


def _created(calls, files) -> dict[str, tuple[dict, str]]:
    """Nome da fila → (atributos, tags) de cada `create-queue`, na ordem das chamadas."""
    created = {}
    for call in calls:
        if call[:2] == ("sqs", "create-queue"):
            attributes = json.loads(files[_option(call, "--attributes")])
            created[_option(call, "--queue-name")] = (attributes, _option(call, "--tags"))
    return created


def test_creates_dlq_then_queue_with_architecture_attributes(run_script):
    result, calls, files, outputs = run_script()

    assert result.returncode == 0, result.stderr
    created = _created(calls, files)
    assert list(created) == ["proto2-media-jobs-dlq", "proto2-media-jobs"]

    dlq, dlq_tags = created["proto2-media-jobs-dlq"]
    assert dlq == {"MessageRetentionPeriod": "1209600", "SqsManagedSseEnabled": "true"}
    assert dlq_tags == "Project=proto2,Owner=GabrielTest"

    queue, queue_tags = created["proto2-media-jobs"]
    redrive = json.loads(queue.pop("RedrivePolicy"))
    assert queue == {
        "VisibilityTimeout": "1800",
        "ReceiveMessageWaitTimeSeconds": "20",
        "MessageRetentionPeriod": "345600",
        "SqsManagedSseEnabled": "true",
    }
    assert redrive == {
        "deadLetterTargetArn": f"{ARN_PREFIX}:proto2-media-jobs-dlq",
        "maxReceiveCount": "3",
    }
    assert queue_tags == "Project=proto2,Owner=GabrielTest"


def test_saves_urls_and_arns_to_outputs(run_script):
    result, _calls, _files, outputs = run_script()

    assert result.returncode == 0, result.stderr
    saved = dict(line.split("=", 1) for line in outputs.read_text().splitlines())
    assert saved == {
        "SQS_DLQ_URL": f"{ACCOUNT_URL}/proto2-media-jobs-dlq",
        "SQS_DLQ_ARN": f"{ARN_PREFIX}:proto2-media-jobs-dlq",
        "SQS_QUEUE_URL": f"{ACCOUNT_URL}/proto2-media-jobs",
        "SQS_QUEUE_ARN": f"{ARN_PREFIX}:proto2-media-jobs",
    }


@pytest.mark.parametrize("existing", ["proto2-media-jobs", "proto2-media-jobs-dlq"])
def test_stops_without_changes_when_a_queue_already_exists(run_script, existing):
    result, calls, _files, outputs = run_script(existing_queues=existing)

    assert result.returncode == 1
    assert f"A fila {existing} já existe" in result.stderr
    assert not any(call[:2] == ("sqs", "create-queue") for call in calls)
    assert not outputs.exists()


def test_requires_owner(run_script):
    result, calls, _files, _outputs = run_script(owner="")

    assert result.returncode == 1
    assert "export OWNER=" in result.stderr
    assert calls == []
