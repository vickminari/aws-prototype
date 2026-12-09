"""`infra/scripts/19_app_resiliencia.sh` (#130) com um `aws` falso no PATH.

O `aws` falso registra as chamadas (e o conteúdo dos arquivos `file://`) e responde como o
ELB e o Auto Scaling. A validação contra a AWS de verdade fica no report 19.
"""

import json
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
TG_ARN = "arn:aws:elasticloadbalancing:us-east-2:123456789012:targetgroup/proto2-tg-app/4501e6a6"
ALB_ARN = "arn:aws:elasticloadbalancing:us-east-2:123456789012:loadbalancer/app/proto2-alb/9f8e7d6c"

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
all="$*"
case "$1 $2" in
  "sts get-caller-identity") echo "arn:aws:sts::123456789012:assumed-role/test" ;;
  "elbv2 describe-target-groups")
    [ "${MISSING_TG:-0}" = "1" ] && exit 254
    if [[ "$all" == *"LoadBalancerArns[0]"* ]]; then
      echo "${TG_ALB_ARN-$ALB_ARN}"
    elif [[ "$all" == *"TargetGroupArn"* ]]; then
      echo "$TG_ARN"
    fi ;;
  "autoscaling describe-auto-scaling-groups")
    if [[ "$all" == *"length(AutoScalingGroups)"* ]]; then echo "${EXISTING_ASG:-1}"; fi ;;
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

    def run(**extra_env: str):
        # Copia os scripts para não gravar em infra/.state do repositório
        scripts = tmp_path / "repo" / "infra" / "scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        for name in ("00_env.sh", "lib.sh", "19_app_resiliencia.sh"):
            shutil.copy(REPO_ROOT / "infra" / "scripts" / name, scripts / name)
        env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "AWS_CALLS_FILE": str(calls_file),
            "AWS_FILES_FILE": str(files_file),
            "TG_ARN": TG_ARN,
            "ALB_ARN": ALB_ARN,
            "OWNER": "VictorTest",
            **extra_env,
        }
        result = subprocess.run(
            [bash, str(scripts / "19_app_resiliencia.sh")],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        calls = [
            tuple(arg.decode() for arg in record.split(b"\0")[:-1])
            for record in _records(calls_file)
        ]
        files = {}
        for record in _records(files_file):
            reference, payload = record.split(b"\0", 1)
            files[reference.decode()] = payload.decode()
        return result, calls, files

    return run


def _calls_of(calls, service: str, operation: str) -> list[tuple[str, ...]]:
    return [call for call in calls if call[:2] == (service, operation)]


def _option(call: tuple[str, ...], name: str) -> str:
    return call[call.index(name) + 1]


def _changes_anything(calls) -> bool:
    return any(call[1] in ("modify-target-group", "put-scaling-policy") for call in calls)


def test_health_check_tolerates_a_busy_instance(run_script):
    """5 falhas de 15 s (75 s) e timeout de 10 s, em vez de 3 falhas e 5 s (#88)."""
    result, calls, _files = run_script()

    assert result.returncode == 0, result.stderr
    [modify] = _calls_of(calls, "elbv2", "modify-target-group")
    assert _option(modify, "--target-group-arn") == TG_ARN
    assert _option(modify, "--health-check-path") == "/api/health/live"
    assert _option(modify, "--health-check-interval-seconds") == "15"
    assert _option(modify, "--health-check-timeout-seconds") == "10"
    assert _option(modify, "--healthy-threshold-count") == "2"
    assert _option(modify, "--unhealthy-threshold-count") == "5"


def test_scales_on_requests_per_instance(run_script):
    result, calls, files = run_script()

    assert result.returncode == 0, result.stderr
    [put] = _calls_of(calls, "autoscaling", "put-scaling-policy")
    assert _option(put, "--auto-scaling-group-name") == "proto2-asg-app"
    assert _option(put, "--policy-name") == "proto2-app-req"
    assert _option(put, "--policy-type") == "TargetTrackingScaling"
    config = json.loads(files[_option(put, "--target-tracking-configuration")])
    assert config == {
        "PredefinedMetricSpecification": {
            "PredefinedMetricType": "ALBRequestCountPerTarget",
            "ResourceLabel": "app/proto2-alb/9f8e7d6c/targetgroup/proto2-tg-app/4501e6a6",
        },
        "TargetValue": 1200.0,
    }


def test_request_target_can_be_changed(run_script):
    result, calls, files = run_script(REQUESTS_PER_INSTANCE="900")

    assert result.returncode == 0, result.stderr
    [put] = _calls_of(calls, "autoscaling", "put-scaling-policy")
    config = json.loads(files[_option(put, "--target-tracking-configuration")])
    assert config["TargetValue"] == 900.0


@pytest.mark.parametrize("value", ["0", "-5", "mil", ""])
def test_rejects_an_invalid_request_target(run_script, value):
    result, calls, _files = run_script(REQUESTS_PER_INSTANCE=value)

    assert result.returncode == 1
    assert "REQUESTS_PER_INSTANCE" in result.stderr
    assert not _changes_anything(calls)


@pytest.mark.parametrize(
    ("extra_env", "message"),
    [
        ({"MISSING_TG": "1"}, "Target group proto2-tg-app não encontrado"),
        ({"TG_ALB_ARN": "None"}, "não está ligado a nenhum ALB"),
        ({"EXISTING_ASG": "0"}, "ASG proto2-asg-app não encontrado"),
    ],
)
def test_stops_without_changes_when_a_resource_is_missing(run_script, extra_env, message):
    result, calls, _files = run_script(**extra_env)

    assert result.returncode == 1
    assert message in result.stderr
    assert not _changes_anything(calls)


def test_prints_the_verification(run_script):
    result, calls, _files = run_script()

    assert result.returncode == 0, result.stderr
    assert _calls_of(calls, "autoscaling", "describe-policies")
    assert "proto2-app-req" in result.stdout


def test_api_runs_two_processes_in_production():
    """A t3.small tem 2 vCPU; o Uvicorn lê WEB_CONCURRENCY quando não recebe --workers."""
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.app.yml").read_text(encoding="utf-8"))

    assert compose["services"]["api"]["environment"]["WEB_CONCURRENCY"] == "2"
