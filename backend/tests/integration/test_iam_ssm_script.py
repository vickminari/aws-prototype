"""`infra/scripts/12_iam_ssm.sh` and `infra/ec2/load-env.sh` with a fake AWS CLI."""

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
ACCOUNT_ID = "123456789012"
QUEUE_URL = "https://sqs.us-east-2.amazonaws.com/123456789012/proto2-media-jobs"
QUEUE_ARN = "arn:aws:sqs:us-east-2:123456789012:proto2-media-jobs"
SECRET_VALUES = {
    "/proto1/prod/DATABASE_URL": "postgresql://test-secret",
    "/proto1/prod/JWT_SECRET": "jwt-test-secret",
    "/proto1/prod/CSRF_SECRET": "csrf-test-secret",
}

FAKE_AWS = r"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\0' "$@" >> "$AWS_CALLS_FILE"
printf '\n\0' >> "$AWS_CALLS_FILE"
for argument in "$@"; do
  if [[ "$argument" == file://* ]]; then
    file_path="${argument#file://}"
    if command -v cygpath >/dev/null 2>&1; then
      file_path="$(cygpath -u "$file_path")"
    fi
    if [[ -f "$file_path" ]]; then
      printf '%s\0' "$argument" >> "$AWS_FILES_FILE"
      cat "$file_path" >> "$AWS_FILES_FILE"
      printf '\n\0' >> "$AWS_FILES_FILE"
    fi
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
  "sts get-caller-identity") echo "$ACCOUNT_ID" ;;
  "sqs get-queue-url")
    if [[ "${QUEUE_EXISTS:-true}" != "true" ]]; then exit 254; fi
    echo "$QUEUE_URL" ;;
  "sqs get-queue-attributes") echo "$QUEUE_ARN" ;;
  "s3api head-bucket") ;;
  "iam get-role")
    if [[ " ${EXISTING_ROLES:-} " == *" $(option --role-name "$@") "* ]]; then
      echo '{}'
    else
      exit 254
    fi ;;
  "iam get-instance-profile")
    if [[ " $* " == *" --query "* ]]; then
      profile="$(option --instance-profile-name "$@")"
      if [[ " ${EXISTING_PROFILES:-} " == *" $profile "* ]]; then
        echo "$profile"
      fi
    elif [[ " ${EXISTING_PROFILES:-} " == *" $(option --instance-profile-name "$@") "* ]]; then
      echo '{}'
    else
      exit 254
    fi ;;
  "iam list-attached-role-policies") echo '[]' ;;
  "ssm get-parameter")
    name="$(option --name "$@")"
    if [[ " ${EXISTING_PARAMETERS:-} " == *" $name "* ]]; then
      echo 'existing-parameter'
    elif [[ "$name" == /proto1/prod/* ]]; then
      case "$name" in
        /proto1/prod/DATABASE_URL) echo 'postgresql://test-secret' ;;
        /proto1/prod/JWT_SECRET) echo 'jwt-test-secret' ;;
        /proto1/prod/CSRF_SECRET) echo 'csrf-test-secret' ;;
      esac
    else
      exit 254
    fi ;;
  "ssm put-parameter") ;;
  "ssm get-parameters-by-path") echo '' ;;
esac
"""

FAKE_LOAD_ENV_AWS = r"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\0' "$@" >> "$AWS_CALLS_FILE"
printf '\n\0' >> "$AWS_CALLS_FILE"
name=""
while [ "$#" -gt 1 ]; do
  if [ "$1" = "--path" ]; then name="$2"; break; fi
  shift
done
case "$name" in
  /proto2/prod/)
    printf '/proto2/prod/S3_BUCKET\tproto2-media-test\n'
    printf '/proto2/prod/QUEUE_BACKEND\tsqs\n' ;;
  /proto1/prod/)
    printf '/proto1/prod/S3_BUCKET\tproto1-avatars-test\n' ;;
  *) exit 1 ;;
esac
"""


def _bash_executable() -> str | None:
    if os.name == "nt":
        git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if git_bash.is_file():
            return str(git_bash)
    return shutil.which("bash")


def _records(path: Path) -> list[tuple[str, ...]]:
    if not path.is_file():
        return []
    return [
        tuple(argument.decode() for argument in entry.split(b"\0")[:-1])
        for entry in path.read_bytes().split(b"\n\0")
        if entry
    ]


def _file_payloads(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    return {
        reference.decode(): payload.decode()
        for entry in path.read_bytes().split(b"\n\0")
        if b"\0" in entry
        for reference, payload in [entry.split(b"\0", 1)]
    }


@pytest.fixture
def iam_ssm_runner(tmp_path):
    bash = _bash_executable()
    if bash is None:
        pytest.skip("Bash is required to exercise the infrastructure script.")

    repo = tmp_path / "repo"
    scripts = repo / "infra" / "scripts"
    policies = repo / "infra" / "policies"
    scripts.mkdir(parents=True)
    policies.mkdir(parents=True)
    for name in ("00_env.sh", "lib.sh"):
        shutil.copy(REPO_ROOT / "infra" / "scripts" / name, scripts / name)
    shutil.copy(REPO_ROOT / "infra" / "policies" / "ec2-trust-policy.json", policies)
    for name in ("app-role-policy.json", "worker-role-policy.json"):
        policy = REPO_ROOT / "infra" / "policies" / name
        if policy.is_file():
            shutil.copy(policy, policies)
    script_source = REPO_ROOT / "infra" / "scripts" / "12_iam_ssm.sh"
    if script_source.is_file():
        shutil.copy(script_source, scripts)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_aws = bin_dir / "aws"
    fake_aws.write_text(FAKE_AWS, encoding="utf-8", newline="\n")
    fake_aws.chmod(fake_aws.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    calls_file = tmp_path / "aws-calls.log"
    files_file = tmp_path / "aws-files.log"

    def run(
        script_text: str | None = None,
        queue_outputs: bool = True,
        queue_exists: bool = True,
        existing_parameters: str = "",
        csrf_trusted_origins: str | None = None,
    ):
        script = scripts / "12_iam_ssm.sh"
        if script_text is not None:
            script.write_text(script_text, encoding="utf-8", newline="\n")
        output_file = repo / "infra" / ".state" / "outputs.env"
        if queue_outputs:
            output_file.parent.mkdir(parents=True, exist_ok=True)
            output_file.write_text(
                f"SQS_QUEUE_URL={QUEUE_URL}\nSQS_QUEUE_ARN={QUEUE_ARN}\n",
                encoding="utf-8",
            )
        env = os.environ.copy()
        env.update(
            {
                "PATH": os.pathsep.join((str(bin_dir), env.get("PATH", ""))),
                "AWS_CALLS_FILE": str(calls_file),
                "AWS_FILES_FILE": str(files_file),
                "ACCOUNT_ID": ACCOUNT_ID,
                "AWS_REGION": "us-east-2",
                "OWNER": "PedroTest",
                "SUFIXO": "teste81",
                "QUEUE_URL": QUEUE_URL,
                "QUEUE_ARN": QUEUE_ARN,
                "QUEUE_EXISTS": str(queue_exists).lower(),
                "EXISTING_PARAMETERS": existing_parameters,
                "EXISTING_ROLES": "",
                "EXISTING_PROFILES": "",
            }
        )
        if csrf_trusted_origins is not None:
            env["CSRF_TRUSTED_ORIGINS"] = csrf_trusted_origins
        result = subprocess.run(
            [bash, str(script)],
            cwd=repo,
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        return result, _records(calls_file), _file_payloads(files_file), repo

    return run


def test_iam_script_creates_roles_profiles_and_least_privilege_policies(iam_ssm_runner):
    result, calls, payloads, _repo = iam_ssm_runner()

    assert result.returncode == 0, result.stderr
    for role in ("proto2-app-role", "proto2-worker-role"):
        assert ("iam", "create-role") in [call[:2] for call in calls]
        assert any(
            call[:2] == ("iam", "create-role") and call[call.index("--role-name") + 1] == role
            for call in calls
        )
        assert any(
            call[:2] == ("iam", "create-instance-profile")
            and call[call.index("--instance-profile-name") + 1] == role
            for call in calls
        )
        assert any(
            call[:2] == ("iam", "add-role-to-instance-profile")
            and call[call.index("--instance-profile-name") + 1] == role
            and call[call.index("--role-name") + 1] == role
            for call in calls
        )
        attached = [
            call[call.index("--policy-arn") + 1]
            for call in calls
            if call[:2] == ("iam", "attach-role-policy")
            and call[call.index("--role-name") + 1] == role
        ]
        assert {
            "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore",
            "arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy",
        } <= set(attached)

    inline_policies = {}
    for call in calls:
        if call[:2] == ("iam", "put-role-policy"):
            role = call[call.index("--role-name") + 1]
            inline_policies[role] = json.loads(payloads[call[call.index("--policy-document") + 1]])

    assert inline_policies["proto2-app-role"] == {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ManageUserMedia",
                "Effect": "Allow",
                "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
                "Resource": "arn:aws:s3:::proto2-media-teste81/users/*",
            },
            {
                "Sid": "ReadAvatars",
                "Effect": "Allow",
                "Action": "s3:GetObject",
                "Resource": "arn:aws:s3:::proto2-media-teste81/avatars/*",
            },
            {
                "Sid": "ListMediaBucket",
                "Effect": "Allow",
                "Action": "s3:ListBucket",
                "Resource": "arn:aws:s3:::proto2-media-teste81",
            },
            {
                "Sid": "PublishJobs",
                "Effect": "Allow",
                "Action": "sqs:SendMessage",
                "Resource": QUEUE_ARN,
            },
            {
                "Sid": "ReadAppParameters",
                "Effect": "Allow",
                "Action": ["ssm:GetParametersByPath", "ssm:GetParameter"],
                "Resource": "arn:aws:ssm:us-east-2:123456789012:parameter/proto2/prod*",
            },
        ],
    }
    worker = inline_policies["proto2-worker-role"]
    worker_actions = {statement["Sid"]: statement["Action"] for statement in worker["Statement"]}
    assert worker_actions["ManageUserMedia"] == [
        "s3:GetObject",
        "s3:PutObject",
    ]
    assert worker_actions["ConsumeJobs"] == [
        "sqs:ReceiveMessage",
        "sqs:DeleteMessage",
        "sqs:ChangeMessageVisibility",
        "sqs:GetQueueAttributes",
    ]
    assert all("proto1" not in str(statement["Resource"]) for statement in worker["Statement"])
    assert not any("sqs:SendMessage" in statement["Action"] for statement in worker["Statement"])
    assert all(
        "parameter/proto2/prod" in resource
        for statement in worker["Statement"]
        if statement["Sid"] == "ReadAppParameters"
        for resource in [statement["Resource"]]
    )


def test_iam_script_copies_secrets_without_printing_them_and_uses_sqs_output(iam_ssm_runner):
    result, calls, _payloads, _repo = iam_ssm_runner()

    assert result.returncode == 0, result.stderr
    assert all(secret not in result.stdout + result.stderr for secret in SECRET_VALUES.values())
    puts = {
        call[call.index("--name") + 1]: call[call.index("--value") + 1]
        for call in calls
        if call[:2] == ("ssm", "put-parameter") and "--value" in call
    }
    for source, value in SECRET_VALUES.items():
        target = source.replace("/proto1/", "/proto2/")
        assert puts[target] == value
    assert puts["/proto2/prod/SQS_QUEUE_URL"] == QUEUE_URL
    assert puts["/proto2/prod/S3_BUCKET"] == "proto2-media-teste81"
    assert puts["/proto2/prod/QUEUE_BACKEND"] == "sqs"
    assert puts["/proto2/infra/ORIGIN_VERIFY_SECRET"]
    assert all(
        call[call.index("--type") + 1] == "SecureString"
        for call in calls
        if call[:2] == ("ssm", "put-parameter")
    )
    verification = [call for call in calls if call[:2] == ("ssm", "get-parameters-by-path")]
    assert verification
    assert all("--with-decryption" not in call for call in verification)
    assert not any(
        call[:2] == ("ssm", "put-parameter")
        and call[call.index("--name") + 1] == "/proto2/prod/CSRF_TRUSTED_ORIGINS"
        for call in calls
    )


def test_iam_script_can_add_cloudfront_origin_later_without_overwriting_parameters(
    iam_ssm_runner,
):
    existing = [
        "/proto2/prod/DATABASE_URL",
        "/proto2/prod/JWT_SECRET",
        "/proto2/prod/CSRF_SECRET",
        "/proto2/prod/S3_BUCKET",
        "/proto2/prod/STORAGE_BACKEND",
        "/proto2/prod/AWS_REGION",
        "/proto2/prod/LOG_LEVEL",
        "/proto2/prod/QUEUE_BACKEND",
        "/proto2/prod/SQS_QUEUE_URL",
        "/proto2/prod/USER_QUOTA_BYTES",
        "/proto2/infra/ORIGIN_VERIFY_SECRET",
    ]
    result, calls, _payloads, _repo = iam_ssm_runner(
        existing_parameters=" ".join(existing),
        csrf_trusted_origins="https://d1234567890abc.cloudfront.net",
    )

    assert result.returncode == 0, result.stderr
    puts = [
        call[call.index("--name") + 1] for call in calls if call[:2] == ("ssm", "put-parameter")
    ]
    assert puts == ["/proto2/prod/CSRF_TRUSTED_ORIGINS"]


def test_iam_script_discovers_queue_when_local_outputs_are_missing(iam_ssm_runner):
    result, calls, _payloads, _repo = iam_ssm_runner(queue_outputs=False)

    assert result.returncode == 0, result.stderr
    assert any(call[:2] == ("sqs", "get-queue-url") for call in calls)
    assert any(call[:2] == ("sqs", "get-queue-attributes") for call in calls)


def test_iam_script_requires_queue_before_creating_roles(iam_ssm_runner):
    result, calls, _payloads, _repo = iam_ssm_runner(queue_outputs=False, queue_exists=False)

    assert result.returncode != 0
    assert "SQS_QUEUE_URL" in result.stderr
    assert not any(call[:2] == ("iam", "create-role") for call in calls)
    assert not any(call[:2] == ("ssm", "put-parameter") for call in calls)


@pytest.fixture
def load_env_runner(tmp_path):
    bash = _bash_executable()
    if bash is None:
        pytest.skip("Bash is required to exercise the infrastructure script.")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_aws = bin_dir / "aws"
    fake_aws.write_text(FAKE_LOAD_ENV_AWS, encoding="utf-8", newline="\n")
    fake_aws.chmod(fake_aws.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    calls_file = tmp_path / "aws-calls.log"
    app_dir = tmp_path / "app"
    app_dir.mkdir()

    def run(param_path: str | None = None):
        env = os.environ.copy()
        env.update(
            {
                "PATH": os.pathsep.join((str(bin_dir), env.get("PATH", ""))),
                "AWS_CALLS_FILE": str(calls_file),
                "APP_DIR": str(app_dir),
            }
        )
        if param_path is not None:
            env["PARAM_PATH"] = param_path
        else:
            env.pop("PARAM_PATH", None)
        result = subprocess.run(
            [bash, str(REPO_ROOT / "infra" / "ec2" / "load-env.sh")],
            cwd=REPO_ROOT,
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        return result, _records(calls_file), app_dir

    return run


@pytest.mark.parametrize(
    ("param_path", "expected_path", "expected_value"),
    [
        (None, "/proto2/prod/", "S3_BUCKET=proto2-media-test"),
        ("/proto1/prod/", "/proto1/prod/", "S3_BUCKET=proto1-avatars-test"),
    ],
)
def test_load_env_uses_proto2_default_and_keeps_proto1_override(
    load_env_runner, param_path, expected_path, expected_value
):
    result, calls, app_dir = load_env_runner(param_path)

    assert result.returncode == 0, result.stderr
    assert any(
        call[:3] == ("ssm", "get-parameters-by-path", "--path") and call[3] == expected_path
        for call in calls
    )
    assert expected_value in (app_dir / ".env").read_text(encoding="utf-8")
