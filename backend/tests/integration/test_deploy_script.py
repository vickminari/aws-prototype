"""`infra/scripts/18_deploy.sh` (#87) com `aws`, `curl` e `sleep` falsos no PATH.

O `aws` falso registra as chamadas e responde como a Parameter Store, o Auto Scaling e a
CloudFront; o `curl` falso responde pelo GHCR, pelo GitHub (arquivos e comparação de
commits) e pelo /api/health. A validação contra a AWS de verdade fica no report 18.
"""

import json
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
NEW_TAG = "0123456789abcdef0123456789abcdef01234567"
CURRENT_TAG = "fedcba9876543210fedcba9876543210fedcba98"
REFRESH_PREFERENCES = {
    "MinHealthyPercentage": 100,
    "MaxHealthyPercentage": 200,
    "SkipMatching": False,
}

FAKE_AWS = r"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\0' "$@" >> "$AWS_CALLS_FILE"
printf '\n\0' >> "$AWS_CALLS_FILE"
all="$*"
case "$1 $2" in
  "sts get-caller-identity") echo "arn:aws:sts::123456789012:assumed-role/test" ;;
  "ssm get-parameter")
    [ -n "$CURRENT_TAG" ] || exit 254
    echo "$CURRENT_TAG" ;;
  "autoscaling describe-auto-scaling-groups")
    if [[ "$all" == *DesiredCapacity* ]]; then
      if [[ "$all" == *proto2-asg-worker* ]]; then
        echo "$WORKER_DESIRED"
      else
        echo "$APP_DESIRED"
      fi
    fi ;;
  "autoscaling describe-instance-refreshes")
    if [[ "$all" == *"length(@)"* ]]; then
      echo "${REFRESH_RUNNING:-0}"
    else
      # Primeira consulta em andamento, depois o resultado
      counter="$AWS_CALLS_FILE.polls"
      polls=$(( $(cat "$counter" 2>/dev/null || echo 0) + 1 ))
      echo "$polls" > "$counter"
      if [ "$polls" -le 2 ]; then
        printf 'InProgress\t50\n'
      else
        printf '%s\t100\n' "${REFRESH_RESULT:-Successful}"
      fi
    fi ;;
  "autoscaling start-instance-refresh")
    if [[ "$all" == *proto2-asg-worker* ]]; then
      echo "refresh-worker"
    else
      echo "refresh-app"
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
    [[ "$url" == *"/manifests/$NEW_TAG" ]] || exit 22 ;;
  https://raw.githubusercontent.com/*)
    [[ -n "${MISSING_FILE:-}" && "$url" == *"/${MISSING_FILE}" ]] && exit 22
    [[ "$url" == *"/$NEW_TAG/docker-compose."* ]] || exit 22 ;;
  https://api.github.com/*)
    [ "${COMPARE_FAILS:-0}" = "1" ] && exit 22
    [[ "$url" == *"/compare/$NEW_TAG...$CURRENT_TAG" ]] || exit 22
    printf '%s' "$COMPARE_JSON" ;;
  https://d123.cloudfront.net/api/health)
    [ "$output" != "/dev/null" ] && printf '{"status":"ok","db":"ok"}' > "$output"
    printf '%s' "${HEALTH_CODE:-200}" ;;
  *) exit 7 ;;
esac
"""

FAKE_SLEEP = "#!/usr/bin/env bash\n/bin/sleep 0.01\n"


def _records(path: Path) -> list[bytes]:
    if not path.is_file():
        return []
    return [entry for entry in path.read_bytes().split(b"\n\0") if entry]


def _executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _compare(behind_by: int = 0, files: tuple[str, ...] = ()) -> str:
    return json.dumps(
        {
            "ahead_by": behind_by,
            "files": [{"filename": name, "status": "added"} for name in files],
        }
    )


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

    def run(
        *,
        image_tag: str = NEW_TAG,
        current_tag: str = CURRENT_TAG,
        app_desired: str = "1",
        worker_desired: str = "1",
        compare_json: str | None = None,
        **extra_env: str,
    ):
        # Copia os scripts para não gravar em infra/.state do repositório
        repo = tmp_path / "repo"
        scripts = repo / "infra" / "scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        for name in ("00_env.sh", "lib.sh", "18_deploy.sh"):
            shutil.copy(REPO_ROOT / "infra" / "scripts" / name, scripts / name)
        env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "AWS_CALLS_FILE": str(calls_file),
            "IMAGE_TAG": image_tag,
            "NEW_TAG": NEW_TAG,
            "CURRENT_TAG": current_tag,
            "APP_DESIRED": app_desired,
            "WORKER_DESIRED": worker_desired,
            "COMPARE_JSON": compare_json if compare_json is not None else _compare(),
            "OWNER": "JailsonTest",
            **extra_env,
        }
        result = subprocess.run(
            [bash, str(scripts / "18_deploy.sh")],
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
        probe_log = repo / "infra" / ".state" / f"deploy-{NEW_TAG[:7]}-disponibilidade.log"
        return result, calls, probe_log

    return run


def _calls_of(calls, service: str, operation: str) -> list[tuple[str, ...]]:
    return [call for call in calls if call[:2] == (service, operation)]


def _option(call: tuple[str, ...], name: str) -> str:
    return call[call.index(name) + 1]


def _changes_anything(calls) -> bool:
    changes = ("put-parameter", "start-instance-refresh")
    return any(call[1] in changes for call in calls)


def test_records_the_sha_and_refreshes_both_groups(run_script):
    result, calls, _probe = run_script()

    assert result.returncode == 0, result.stderr
    [put] = _calls_of(calls, "ssm", "put-parameter")
    assert _option(put, "--name") == "/proto2/prod/IMAGE_TAG"
    assert _option(put, "--value") == NEW_TAG
    assert "--overwrite" in put

    refreshes = {
        _option(call, "--auto-scaling-group-name"): call
        for call in _calls_of(calls, "autoscaling", "start-instance-refresh")
    }
    assert set(refreshes) == {"proto2-asg-app", "proto2-asg-worker"}
    for call in refreshes.values():
        assert _option(call, "--strategy") == "Rolling"
        assert json.loads(_option(call, "--preferences")) == REFRESH_PREFERENCES

    # O parâmetro é gravado antes do refresh: as instâncias novas leem o SHA no boot
    names = [call[1] for call in calls]
    assert names.index("put-parameter") < names.index("start-instance-refresh")
    assert "Pronto. /proto2/prod/IMAGE_TAG = " + NEW_TAG in result.stdout


def test_prints_the_rollback_command_with_the_previous_sha(run_script):
    result, _calls, _probe = run_script()

    assert result.returncode == 0, result.stderr
    assert f"Para voltar: IMAGE_TAG={CURRENT_TAG} bash infra/scripts/18_deploy.sh" in (
        result.stdout
    )
    assert "O SHA novo contém o atual: deploy para a frente" in result.stdout


def test_measures_availability_during_the_refresh(run_script):
    result, _calls, probe = run_script()

    assert result.returncode == 0, result.stderr
    lines = probe.read_text().splitlines()
    assert lines, "o curl em laço não registrou nada"
    assert all(line.endswith(" 200") for line in lines)
    assert f"{len(lines)} de {len(lines)} respostas com HTTP 200" in result.stdout


def test_reports_the_responses_that_were_not_200(run_script):
    result, _calls, probe = run_script(HEALTH_CODE="502")

    assert result.returncode == 1
    assert "Respostas diferentes de 200" in result.stdout
    assert probe.read_text().splitlines()[0].endswith(" 502")
    assert "não respondeu 200 depois do deploy" in result.stderr


@pytest.mark.parametrize("asg", ["app", "worker"])
def test_group_at_zero_is_not_refreshed(run_script, asg):
    desired = {"app_desired": "1", "worker_desired": "1", f"{asg}_desired": "0"}

    result, calls, _probe = run_script(**desired)

    assert result.returncode == 0, result.stderr
    refreshed = [
        _option(call, "--auto-scaling-group-name")
        for call in _calls_of(calls, "autoscaling", "start-instance-refresh")
    ]
    assert f"proto2-asg-{asg}" not in refreshed
    assert f"proto2-asg-{asg} em 0 instâncias: a próxima já nasce com o SHA novo" in result.stdout
    assert _calls_of(calls, "ssm", "put-parameter")


def test_runs_without_the_worker_group(run_script):
    result, calls, _probe = run_script(worker_desired="None")

    assert result.returncode == 0, result.stderr
    [refresh] = _calls_of(calls, "autoscaling", "start-instance-refresh")
    assert _option(refresh, "--auto-scaling-group-name") == "proto2-asg-app"
    assert "proto2-asg-worker não existe" in result.stdout


def test_creates_the_parameter_when_it_does_not_exist(run_script):
    result, calls, _probe = run_script(current_tag="")

    assert result.returncode == 0, result.stderr
    [put] = _calls_of(calls, "ssm", "put-parameter")
    assert _option(put, "--type") == "SecureString"
    assert "--overwrite" not in put
    assert "Para voltar" not in result.stdout


@pytest.mark.parametrize("image_tag", ["", "dev", NEW_TAG[:7], NEW_TAG.upper()])
def test_stops_without_a_full_commit_sha(run_script, image_tag):
    result, calls, _probe = run_script(image_tag=image_tag)

    assert result.returncode == 1
    assert "SHA completo" in result.stderr
    assert not _changes_anything(calls)


@pytest.mark.parametrize("image", ["api", "web", "worker"])
def test_stops_when_an_image_is_not_published(run_script, image):
    result, calls, _probe = run_script(MISSING_IMAGE=image)

    assert result.returncode == 1
    assert f"Não há imagem {image} com a tag {NEW_TAG} no GHCR" in result.stderr
    assert not _changes_anything(calls)


@pytest.mark.parametrize("file", ["docker-compose.app.yml", "docker-compose.worker.yml"])
def test_stops_when_the_commit_lacks_a_compose_file(run_script, file):
    result, calls, _probe = run_script(MISSING_FILE=file)

    assert result.returncode == 1
    assert f"não contém o {file}" in result.stderr
    assert not _changes_anything(calls)


def test_refuses_a_sha_that_does_not_know_a_migration_in_production(run_script):
    compare = _compare(
        behind_by=3,
        files=(
            "backend/app/main.py",
            "backend/alembic/versions/20261210_abc_adiciona_coluna.py",
        ),
    )

    result, calls, _probe = run_script(compare_json=compare)

    assert result.returncode == 1
    assert "20261210_abc_adiciona_coluna.py" in result.stderr
    assert "Alembic do SHA novo falharia" in result.stderr
    assert not _changes_anything(calls)


def test_allows_a_rollback_without_migrations_in_between(run_script):
    compare = _compare(behind_by=2, files=("frontend/src/App.tsx",))

    result, calls, _probe = run_script(compare_json=compare)

    assert result.returncode == 0, result.stderr
    assert "não tem 2 commit(s) do atual, mas nenhum deles traz migração" in result.stdout
    assert _calls_of(calls, "ssm", "put-parameter")


def test_stops_when_github_cannot_compare(run_script):
    result, calls, _probe = run_script(COMPARE_FAILS="1")

    assert result.returncode == 1
    assert "SKIP_MIGRATION_CHECK=1" in result.stderr
    assert not _changes_anything(calls)


def test_migration_check_can_be_skipped(run_script):
    result, calls, _probe = run_script(COMPARE_FAILS="1", SKIP_MIGRATION_CHECK="1")

    assert result.returncode == 0, result.stderr
    assert "comparação de migrações pulada" in result.stdout
    assert _calls_of(calls, "ssm", "put-parameter")


def test_same_sha_skips_the_comparison(run_script):
    result, _calls, _probe = run_script(current_tag=NEW_TAG, COMPARE_FAILS="1")

    assert result.returncode == 0, result.stderr
    assert "Mesmo SHA em produção" in result.stdout
    assert "Para voltar" not in result.stdout


def test_stops_when_a_refresh_is_already_running(run_script):
    result, calls, _probe = run_script(REFRESH_RUNNING="1")

    assert result.returncode == 1
    assert "Já existe um instance refresh em andamento" in result.stderr
    assert not _changes_anything(calls)


def test_stops_when_the_app_group_does_not_exist(run_script):
    result, calls, _probe = run_script(app_desired="None")

    assert result.returncode == 1
    assert "proto2-asg-app não encontrado" in result.stderr
    assert not _changes_anything(calls)


@pytest.mark.parametrize("status", ["Failed", "Cancelled"])
def test_fails_when_the_refresh_does_not_succeed(run_script, status):
    result, _calls, _probe = run_script(REFRESH_RESULT=status)

    assert result.returncode == 1
    assert f"proto2-asg-app({status})" in result.stderr
    assert "rode o script com o SHA anterior" in result.stderr
