"""`infra/scripts/16_asg_app.sh` (#85) com `aws`, `curl` e `sleep` falsos no PATH.

O `aws` falso registra as chamadas (e o conteúdo dos arquivos `file://`) e responde como o
EC2, o IAM, o ELB, a Parameter Store e o Auto Scaling; o `curl` falso responde pelo GHCR, pelo
GitHub e pela CloudFront. A validação contra a AWS de verdade fica no report 16.
"""

import base64
import json
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
IMAGE_TAG = "0123456789abcdef0123456789abcdef01234567"
TG_ARN = "arn:aws:elasticloadbalancing:us-east-2:123456789012:targetgroup/proto2-tg-app/abc"
ROLE_POLICIES = "AmazonSSMManagedInstanceCore\tCloudWatchAgentServerPolicy"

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
  "ec2 describe-vpcs") echo "vpc-1" ;;
  "ec2 describe-subnets")
    if [[ "$all" == *proto1-public-a* ]]; then echo "subnet-a"; else echo "subnet-b"; fi ;;
  "ec2 describe-security-groups") echo "sg-app" ;;
  "iam get-instance-profile") echo "proto2-app-role" ;;
  "iam list-attached-role-policies") echo "$ROLE_POLICIES" ;;
  "elbv2 describe-target-groups") echo "$TG_ARN" ;;
  "ssm get-parameter")
    [ -n "$IMAGE_TAG" ] || exit 254
    echo "$IMAGE_TAG" ;;
  "ec2 describe-launch-templates") [ "${EXISTING_LT:-0}" = "1" ] || exit 254 ;;
  "autoscaling describe-auto-scaling-groups")
    if [[ "$all" == *"length(AutoScalingGroups)"* ]]; then echo "${EXISTING_ASG:-0}"; fi ;;
  "logs describe-log-groups") echo "0" ;;
  "ec2 create-launch-template") echo "lt-123" ;;
  "elbv2 describe-target-health")
    if [[ "$all" == *"TargetHealth.State"* && "$all" != *"Alvo:"* ]]; then
      echo "${TARGET_STATE:-healthy}"
    fi ;;
  "cloudfront list-distributions") echo "d123.cloudfront.net" ;;
esac
"""

FAKE_CURL = r"""#!/usr/bin/env bash
output=""
previous=""
url=""
for argument in "$@"; do
  [ "$previous" = "-o" ] && output="$argument"
  previous="$argument"
  url="$argument"
done
case "$url" in
  https://ghcr.io/token*) printf '{"token":"anonimo"}' ;;
  https://ghcr.io/v2/*)
    [[ -n "${MISSING_IMAGE:-}" && "$url" == *"-${MISSING_IMAGE}/manifests/"* ]] && exit 22
    [[ "$url" == *"/manifests/$IMAGE_TAG" ]] || exit 22 ;;
  https://raw.githubusercontent.com/*)
    [ "${MISSING_COMPOSE:-0}" = "1" ] && exit 22
    [[ "$url" == *"/$IMAGE_TAG/docker-compose.app.yml" ]] || exit 22 ;;
  https://d123.cloudfront.net/api/health)
    printf '{"status":"ok","db":"ok"}' > "$output"
    printf '200' ;;
  *) exit 7 ;;
esac
"""

FAKE_SLEEP = "#!/usr/bin/env bash\nexit 0\n"


def _records(path: Path) -> list[bytes]:
    if not path.is_file():
        return []
    return [entry for entry in path.read_bytes().split(b"\n\0") if entry]


def _executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def run_script(tmp_path):
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("Bash é necessário para rodar o script de infra")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _executable(bin_dir / "aws", FAKE_AWS)
    _executable(bin_dir / "curl", FAKE_CURL)
    _executable(bin_dir / "sleep", FAKE_SLEEP)
    calls_file = tmp_path / "aws-calls.log"
    files_file = tmp_path / "aws-files.log"

    def run(*, image_tag: str = IMAGE_TAG, role_policies: str = ROLE_POLICIES, **extra_env: str):
        # Copia os scripts para não gravar em infra/.state do repositório
        repo = tmp_path / "repo"
        scripts = repo / "infra" / "scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        (repo / "infra" / "ec2").mkdir(exist_ok=True)
        for name in ("00_env.sh", "lib.sh", "16_asg_app.sh"):
            shutil.copy(REPO_ROOT / "infra" / "scripts" / name, scripts / name)
        shutil.copy(
            REPO_ROOT / "infra" / "ec2" / "user-data-app.sh",
            repo / "infra" / "ec2" / "user-data-app.sh",
        )
        env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "AWS_CALLS_FILE": str(calls_file),
            "AWS_FILES_FILE": str(files_file),
            "IMAGE_TAG": image_tag,
            "ROLE_POLICIES": role_policies,
            "TG_ARN": TG_ARN,
            "OWNER": "JailsonTest",
            **extra_env,
        }
        result = subprocess.run(
            [bash, str(scripts / "16_asg_app.sh")],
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
        outputs = repo / "infra" / ".state" / "outputs.env"
        return result, calls, files, outputs

    return run


def _calls_of(calls, service: str, operation: str) -> list[tuple[str, ...]]:
    return [call for call in calls if call[:2] == (service, operation)]


def _option(call: tuple[str, ...], name: str) -> str:
    return call[call.index(name) + 1]


def _creates_anything(calls) -> bool:
    created = ("create-launch-template", "create-auto-scaling-group", "create-log-group")
    return any(call[1] in created for call in calls)


def test_launch_template_follows_the_architecture(run_script):
    result, calls, files, _outputs = run_script()

    assert result.returncode == 0, result.stderr
    [create] = _calls_of(calls, "ec2", "create-launch-template")
    assert _option(create, "--launch-template-name") == "proto2-lt-app"
    data = json.loads(files[_option(create, "--launch-template-data")])

    assert data["InstanceType"] == "t3.small"
    assert data["CreditSpecification"] == {"CpuCredits": "unlimited"}
    assert data["Monitoring"] == {"Enabled": True}
    assert data["ImageId"].startswith("resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023")
    assert data["IamInstanceProfile"] == {"Name": "proto2-app-role"}
    assert data["SecurityGroupIds"] == ["sg-app"]
    assert data["MetadataOptions"] == {
        "HttpEndpoint": "enabled",
        "HttpTokens": "required",
        "HttpPutResponseHopLimit": 2,
    }
    [disk] = data["BlockDeviceMappings"]
    assert disk["Ebs"] == {
        "VolumeSize": 20,
        "VolumeType": "gp3",
        "Encrypted": True,
        "DeleteOnTermination": True,
    }
    # Sem key pair: o acesso é pelo Session Manager
    assert "KeyName" not in data

    user_data = (REPO_ROOT / "infra" / "ec2" / "user-data-app.sh").read_bytes()
    assert base64.b64decode(data["UserData"]) == user_data

    tags = {spec["ResourceType"]: spec["Tags"] for spec in data["TagSpecifications"]}
    assert {"Key": "Name", "Value": "proto2-app"} in tags["instance"]
    assert {"Key": "Project", "Value": "proto2"} in tags["instance"]
    assert {"Key": "Owner", "Value": "JailsonTest"} in tags["volume"]


def test_group_is_behind_the_target_group_with_elb_health_check(run_script):
    result, calls, _files, _outputs = run_script()

    assert result.returncode == 0, result.stderr
    [create] = _calls_of(calls, "autoscaling", "create-auto-scaling-group")
    assert _option(create, "--auto-scaling-group-name") == "proto2-asg-app"
    assert _option(create, "--launch-template") == "LaunchTemplateId=lt-123,Version=$Latest"
    assert _option(create, "--min-size") == "1"
    assert _option(create, "--max-size") == "3"
    assert _option(create, "--desired-capacity") == "1"
    assert _option(create, "--vpc-zone-identifier") == "subnet-a,subnet-b"
    assert _option(create, "--target-group-arns") == TG_ARN
    assert _option(create, "--health-check-type") == "ELB"
    assert _option(create, "--health-check-grace-period") == "300"
    assert _option(create, "--default-instance-warmup") == "300"

    [retention] = _calls_of(calls, "logs", "put-retention-policy")
    assert _option(retention, "--log-group-name") == "/proto2/app"
    assert _option(retention, "--retention-in-days") == "7"


def test_scales_on_cpu_and_on_the_memory_of_the_group(run_script):
    result, calls, files, _outputs = run_script()

    assert result.returncode == 0, result.stderr
    policies = {
        _option(call, "--policy-name"): json.loads(
            files[_option(call, "--target-tracking-configuration")]
        )
        for call in _calls_of(calls, "autoscaling", "put-scaling-policy")
    }
    assert set(policies) == {"proto2-app-cpu-80", "proto2-app-mem-80"}

    cpu = policies["proto2-app-cpu-80"]
    assert cpu["TargetValue"] == 80.0
    assert cpu["PredefinedMetricSpecification"] == {
        "PredefinedMetricType": "ASGAverageCPUUtilization"
    }

    memory = policies["proto2-app-mem-80"]
    assert memory["TargetValue"] == 80.0
    assert memory["CustomizedMetricSpecification"] == {
        "MetricName": "mem_used_percent",
        "Namespace": "CWAgent",
        "Dimensions": [{"Name": "AutoScalingGroupName", "Value": "proto2-asg-app"}],
        "Statistic": "Average",
    }


def test_memory_policy_reads_what_the_cloudwatch_agent_publishes():
    config = json.loads((REPO_ROOT / "infra" / "ec2" / "cloudwatch-agent.json").read_text())
    metrics = config["metrics"]

    assert metrics["namespace"] == "CWAgent"
    assert metrics["metrics_collected"]["mem"]["measurement"] == ["mem_used_percent"]
    assert metrics["append_dimensions"]["AutoScalingGroupName"] == "${aws:AutoScalingGroupName}"
    # A política usa só esta dimensão: sem a agregação, a métrica sairia por instância
    assert ["AutoScalingGroupName"] in metrics["aggregation_dimensions"]


def test_nightly_schedule_takes_the_group_to_zero_and_back(run_script):
    result, calls, _files, _outputs = run_script()

    assert result.returncode == 0, result.stderr
    actions = {
        _option(call, "--scheduled-action-name"): call
        for call in _calls_of(calls, "autoscaling", "put-scheduled-update-group-action")
    }
    assert set(actions) == {"proto2-app-noite", "proto2-app-manha"}

    night = actions["proto2-app-noite"]
    assert _option(night, "--recurrence") == "0 0 * * *"
    assert _option(night, "--time-zone") == "America/Sao_Paulo"
    assert (_option(night, "--min-size"), _option(night, "--desired-capacity")) == ("0", "0")

    morning = actions["proto2-app-manha"]
    assert _option(morning, "--recurrence") == "0 7 * * *"
    assert (_option(morning, "--min-size"), _option(morning, "--desired-capacity")) == ("1", "1")


def test_schedule_hours_can_be_changed(run_script):
    result, calls, _files, _outputs = run_script(STOP_HOUR="02", START_HOUR="08")

    assert result.returncode == 0, result.stderr
    recurrences = {
        _option(call, "--scheduled-action-name"): _option(call, "--recurrence")
        for call in _calls_of(calls, "autoscaling", "put-scheduled-update-group-action")
    }
    assert recurrences == {"proto2-app-noite": "0 2 * * *", "proto2-app-manha": "0 8 * * *"}


def test_schedule_can_be_skipped(run_script):
    result, calls, _files, _outputs = run_script(NIGHTLY_SCHEDULE="0")

    assert result.returncode == 0, result.stderr
    assert not _calls_of(calls, "autoscaling", "put-scheduled-update-group-action")
    assert "NIGHTLY_SCHEDULE=0" in result.stdout


def test_saves_outputs_and_checks_the_public_address(run_script):
    result, _calls, _files, outputs = run_script()

    assert result.returncode == 0, result.stderr
    saved = dict(line.split("=", 1) for line in outputs.read_text().splitlines())
    assert saved["LT_APP_ID"] == "lt-123"
    assert saved["SG_APP_ID"] == "sg-app"
    assert saved["TG_APP_ARN"] == TG_ARN
    assert "Instância saudável no proto2-tg-app" in result.stdout
    assert 'https://d123.cloudfront.net/api/health → HTTP 200 {"status":"ok","db":"ok"}' in (
        result.stdout
    )


@pytest.mark.parametrize("image_tag", ["", "dev", IMAGE_TAG[:7], IMAGE_TAG.upper()])
def test_stops_without_a_full_commit_sha_in_image_tag(run_script, image_tag):
    result, calls, _files, _outputs = run_script(image_tag=image_tag)

    assert result.returncode == 1
    assert "/proto2/prod/IMAGE_TAG" in result.stderr
    assert not _creates_anything(calls)


@pytest.mark.parametrize("image", ["api", "web"])
def test_stops_when_an_image_is_not_published(run_script, image):
    result, calls, _files, _outputs = run_script(MISSING_IMAGE=image)

    assert result.returncode == 1
    assert f"Não há imagem {image} com a tag {IMAGE_TAG} no GHCR" in result.stderr
    assert not _creates_anything(calls)


def test_stops_when_the_commit_has_no_compose_file(run_script):
    result, calls, _files, _outputs = run_script(MISSING_COMPOSE="1")

    assert result.returncode == 1
    assert "não contém o docker-compose.app.yml" in result.stderr
    assert not _creates_anything(calls)


@pytest.mark.parametrize(
    ("extra_env", "message"),
    [
        ({"EXISTING_LT": "1"}, "Já existe o launch template proto2-lt-app"),
        ({"EXISTING_ASG": "1"}, "Já existe o ASG proto2-asg-app"),
    ],
)
def test_stops_when_it_already_ran(run_script, extra_env, message):
    result, calls, _files, outputs = run_script(**extra_env)

    assert result.returncode == 1
    assert message in result.stderr
    assert not _creates_anything(calls)
    assert not outputs.exists()


@pytest.mark.parametrize("missing", ["AmazonSSMManagedInstanceCore", "CloudWatchAgentServerPolicy"])
def test_stops_when_the_role_lacks_a_managed_policy(run_script, missing):
    policies = "\t".join(name for name in ROLE_POLICIES.split("\t") if name != missing)

    result, calls, _files, _outputs = run_script(role_policies=policies)

    assert result.returncode == 1
    assert f"não tem a policy {missing}" in result.stderr
    assert not _creates_anything(calls)


def test_fails_when_no_instance_gets_healthy(run_script):
    result, calls, _files, _outputs = run_script(TARGET_STATE="unhealthy")

    assert result.returncode == 1
    assert "Nenhuma instância saudável em 10 min" in result.stderr
    assert "user-data/<instância>" in result.stderr
    # 10 min de espera, uma consulta a cada 15 s
    assert len(_calls_of(calls, "elbv2", "describe-target-health")) == 40
