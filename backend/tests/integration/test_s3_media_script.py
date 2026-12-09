import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "infra" / "scripts" / "10_s3_media.sh"


def _bash_executable() -> str | None:
    if os.name == "nt":
        git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if git_bash.is_file():
            return str(git_bash)
    return shutil.which("bash")


def _bash_path(path: Path, bash: str) -> str:
    if os.name != "nt":
        return str(path)
    cygpath = Path(bash).parent.parent / "usr" / "bin" / "cygpath.exe"
    result = subprocess.run(
        [str(cygpath), "-u", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _aws_commands(log_path: Path) -> list[tuple[str, ...]]:
    entries = log_path.read_bytes().split(b"\n\0")
    return [
        tuple(argument.decode() for argument in entry.split(b"\0")[:-1])
        for entry in entries
        if entry
    ]


def _option(command: tuple[str, ...], option: str) -> str:
    return command[command.index(option) + 1]


def _file_payloads(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    payloads = {}
    for entry in path.read_bytes().split(b"\n\0"):
        if b"\0" in entry:
            reference, payload = entry.split(b"\0", 1)
            payloads[reference.decode()] = payload.decode()
    return payloads


def _option_payload(command: tuple[str, ...], option: str, payloads: dict[str, str]) -> str:
    value = _option(command, option)
    if value.startswith("file://"):
        return payloads[value]
    return value


@pytest.fixture
def run_s3_media_script(tmp_path):
    bash = _bash_executable()
    if bash is None:
        pytest.skip("Bash is required to exercise the infrastructure script.")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_path = tmp_path / "aws-calls.log"
    payload_path = tmp_path / "aws-file-arguments.log"
    fake_aws = bin_dir / "aws"
    fake_aws.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
printf '%s\\0' "$@" >> "$AWS_CALLS_FILE"
printf '\\n\\0' >> "$AWS_CALLS_FILE"
for argument in "$@"; do
  if [[ "$argument" == file://* ]]; then
    config_path="${argument#file://}"
    if command -v cygpath >/dev/null 2>&1; then
      config_path="$(cygpath -u "$config_path")"
    fi
    if [[ -f "$config_path" ]]; then
      printf '%s\\0' "$argument" >> "$AWS_FILE_ARGUMENTS_FILE"
      cat "$config_path" >> "$AWS_FILE_ARGUMENTS_FILE"
      printf '\\n\\0' >> "$AWS_FILE_ARGUMENTS_FILE"
    fi
  fi
done
if [[ "$*" == *"${AWS_FAIL_MATCH:-__no_failure__}"* && -n "${AWS_FAIL_MATCH:-}" ]]; then
  exit 19
fi
if [[ "$1 $2" == "s3api head-bucket" ]]; then
  exit 1
fi
if [[ "$1 $2" == "sts get-caller-identity" ]]; then
  printf 'arn:aws:iam::123456789012:user/test\\n'
fi
""",
        encoding="utf-8",
        newline="\n",
    )
    fake_aws.chmod(fake_aws.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    environment = os.environ.copy()
    environment.update(
        {
            "AWS_CALLS_FILE": _bash_path(log_path, bash),
            "AWS_FILE_ARGUMENTS_FILE": _bash_path(payload_path, bash),
            "AWS_REGION": "us-east-2",
            "AWS_DEFAULT_REGION": "us-east-2",
            "OWNER": "PedroTest",
            "SUFIXO": "teste79",
            "PATH": os.pathsep.join((str(bin_dir), environment["PATH"])),
        }
    )

    def run(
        fail_match: str | None = None,
        cloudfront_origin: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        run_environment = environment.copy()
        if fail_match:
            run_environment["AWS_FAIL_MATCH"] = fail_match
        if cloudfront_origin:
            run_environment["CLOUDFRONT_ORIGIN"] = cloudfront_origin
        return subprocess.run(
            [bash, SCRIPT_PATH.relative_to(REPO_ROOT).as_posix()],
            cwd=REPO_ROOT,
            env=run_environment,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )

    return run, log_path


def test_s3_media_script_provisions_private_bucket_and_browser_cors(run_s3_media_script):
    run, log_path = run_s3_media_script
    result = run()
    assert result.returncode == 0, result.stderr

    commands = _aws_commands(log_path)
    payloads = _file_payloads(log_path.parent / "aws-file-arguments.log")
    bucket = "proto2-media-teste79"

    public_access = next(c for c in commands if c[:2] == ("s3api", "put-public-access-block"))
    assert _option(public_access, "--bucket") == bucket
    public_access_config = _option_payload(
        public_access, "--public-access-block-configuration", payloads
    )
    for setting in (
        "BlockPublicAcls=true",
        "IgnorePublicAcls=true",
        "BlockPublicPolicy=true",
        "RestrictPublicBuckets=true",
    ):
        assert setting in public_access_config

    ownership = next(c for c in commands if c[:2] == ("s3api", "put-bucket-ownership-controls"))
    assert _option(ownership, "--bucket") == bucket
    assert "BucketOwnerEnforced" in _option_payload(ownership, "--ownership-controls", payloads)

    encryption = next(c for c in commands if c[:2] == ("s3api", "put-bucket-encryption"))
    assert _option(encryption, "--bucket") == bucket
    encryption_config = json.loads(
        _option_payload(encryption, "--server-side-encryption-configuration", payloads)
    )
    assert (
        encryption_config["Rules"][0]["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"]
        == "AES256"
    )

    tagging = next(c for c in commands if c[:2] == ("s3api", "put-bucket-tagging"))
    assert _option(tagging, "--bucket") == bucket
    tagging_config = _option_payload(tagging, "--tagging", payloads)
    assert "Key=Project,Value=proto2" in tagging_config
    assert "Key=Owner,Value=PedroTest" in tagging_config

    cors = next(c for c in commands if c[:2] == ("s3api", "put-bucket-cors"))
    assert _option(cors, "--bucket") == bucket
    cors_config = json.loads(_option_payload(cors, "--cors-configuration", payloads))
    cors_rule = cors_config["CORSRules"][0]
    assert cors_rule["AllowedOrigins"] == ["http://localhost:5173"]
    assert {"POST", "GET"} <= set(cors_rule["AllowedMethods"])
    assert cors_rule["ExposeHeaders"] == ["ETag"]
    assert cors_rule["MaxAgeSeconds"] == 3000

    assert not any(c[:2] == ("s3api", "put-bucket-versioning") for c in commands)
    assert any(c[:2] == ("s3api", "get-bucket-versioning") for c in commands)
    assert any(c[:2] == ("s3api", "get-bucket-cors") for c in commands)
    assert any(c[:2] == ("s3api", "get-bucket-lifecycle-configuration") for c in commands)


def test_s3_media_script_uses_only_cloudfront_origin_when_provided(run_s3_media_script):
    # Em produção só a CloudFront envia ao bucket; o dev usa o storage local (ARQ §12)
    run, log_path = run_s3_media_script
    result = run(cloudfront_origin="https://d1234567890abc.cloudfront.net")
    assert result.returncode == 0, result.stderr

    commands = _aws_commands(log_path)
    payloads = _file_payloads(log_path.parent / "aws-file-arguments.log")
    cors = next(c for c in commands if c[:2] == ("s3api", "put-bucket-cors"))
    cors_config = json.loads(_option_payload(cors, "--cors-configuration", payloads))
    assert cors_config["CORSRules"][0]["AllowedOrigins"] == [
        "https://d1234567890abc.cloudfront.net",
    ]


def test_s3_media_script_applies_lifecycle_and_copies_avatars_without_changing_source(
    run_s3_media_script,
):
    run, log_path = run_s3_media_script
    result = run()
    assert result.returncode == 0, result.stderr

    commands = _aws_commands(log_path)
    bucket = "proto2-media-teste79"
    lifecycle = next(
        c for c in commands if c[:2] == ("s3api", "put-bucket-lifecycle-configuration")
    )
    assert _option(lifecycle, "--bucket") == bucket
    lifecycle_config = _option(lifecycle, "--lifecycle-configuration")
    assert "media-bucket-lifecycle.json" in lifecycle_config

    lifecycle_policy = json.loads(
        (REPO_ROOT / "infra" / "policies" / "media-bucket-lifecycle.json").read_text(
            encoding="utf-8"
        )
    )
    assert any(
        rule.get("AbortIncompleteMultipartUpload", {}).get("DaysAfterInitiation") == 1
        for rule in lifecycle_policy["Rules"]
    )
    assert any(
        rule.get("Filter", {}).get("Prefix") == "users/_pending/"
        and rule.get("Expiration", {}).get("Days") == 1
        for rule in lifecycle_policy["Rules"]
    )

    avatar_sync = next(c for c in commands if c[:2] == ("s3", "sync"))
    assert avatar_sync[2] == "s3://proto1-avatars-teste79/avatars/"
    assert avatar_sync[3] == f"s3://{bucket}/avatars/"
    source_bucket_commands = [
        c for c in commands if any("proto1-avatars-teste79" in arg for arg in c)
    ]
    assert source_bucket_commands == [avatar_sync]
    assert not any(c[:2] == ("s3", "rm") for c in commands)
    assert not any(c[0] in {"rds", "dynamodb"} for c in commands)


def test_s3_media_script_stops_if_lifecycle_configuration_fails(run_s3_media_script):
    run, log_path = run_s3_media_script
    result = run(fail_match="put-bucket-lifecycle-configuration")

    assert result.returncode != 0
    assert log_path.is_file(), result.stderr
    commands = _aws_commands(log_path)
    assert any(c[:2] == ("s3api", "put-bucket-lifecycle-configuration") for c in commands)
    assert not any(c[:2] == ("s3", "sync") for c in commands)
