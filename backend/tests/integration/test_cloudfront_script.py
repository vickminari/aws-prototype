"""`infra/scripts/15_cloudfront.sh` (#84) com `aws` e `curl` falsos no PATH.

O `aws` falso registra as chamadas (e o conteúdo dos arquivos `file://`) e responde como a
CloudFront, o ELB e a Parameter Store; o `curl` falso devolve o 503 do ALB sem instâncias.
A validação contra a AWS de verdade fica no report 15.
"""

import json
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
ALB_DNS = "proto2-alb-123.us-east-2.elb.amazonaws.com"
SECRET = "ab" * 32
POLICY_IDS = {
    "Managed-CachingDisabled": "cp-disabled",
    "Managed-CachingOptimized": "cp-optimized",
    "Managed-AllViewerExceptHostHeader": "orp-all-viewer",
    "Managed-SecurityHeadersPolicy": "rhp-security",
}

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
query=""
previous=""
for argument in "$@"; do
  [ "$previous" = "--query" ] && query="$argument"
  previous="$argument"
done
case "$1 $2" in
  "sts get-caller-identity") echo "arn:aws:sts::123456789012:assumed-role/test" ;;
  "elbv2 describe-load-balancers") echo "$ALB_DNS" ;;
  "ssm get-parameter") echo "$ORIGIN_SECRET" ;;
  "cloudfront list-distributions") echo "${EXISTING_DISTRIBUTION:-None}" ;;
  "cloudfront list-cache-policies" | "cloudfront list-origin-request-policies" | \
  "cloudfront list-response-headers-policies")
    for name in Managed-CachingDisabled:cp-disabled Managed-CachingOptimized:cp-optimized \
        Managed-AllViewerExceptHostHeader:orp-all-viewer \
        Managed-SecurityHeadersPolicy:rhp-security; do
      if [[ "$query" == *"'${name%%:*}'"* ]]; then echo "${name#*:}"; exit 0; fi
    done
    echo None ;;
  "cloudfront create-distribution-with-tags")
    arn="arn:aws:cloudfront::123456789012:distribution/E2TESTE"
    printf 'E2TESTE\td123.cloudfront.net\t%s\n' "$arn" ;;
esac
"""

FAKE_CURL = r"""#!/usr/bin/env bash
headers=""
url=""
previous=""
for argument in "$@"; do
  [ "$previous" = "-D" ] && headers="$argument"
  previous="$argument"
  url="$argument"
done
if [ -n "$headers" ]; then
  {
    printf 'HTTP/2 503\r\n'
    printf 'strict-transport-security: max-age=31536000\r\n'
    printf 'x-cache: Error from cloudfront\r\n'
  } > "$headers"
  printf '503'
elif [[ "$url" == http://*cloudfront.net/ ]]; then
  printf '301 https://d123.cloudfront.net/'
else
  printf '000'
  exit 28
fi
"""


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
    calls_file = tmp_path / "aws-calls.log"
    files_file = tmp_path / "aws-files.log"

    def run(*, existing: str = "", secret: str = SECRET, owner: str = "GabrielTest"):
        # Copia os scripts para não gravar em infra/.state do repositório
        repo = tmp_path / "repo"
        scripts = repo / "infra" / "scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        (repo / "infra" / "cloudfront").mkdir(exist_ok=True)
        for name in ("00_env.sh", "lib.sh", "15_cloudfront.sh"):
            shutil.copy(REPO_ROOT / "infra" / "scripts" / name, scripts / name)
        shutil.copy(
            REPO_ROOT / "infra" / "cloudfront" / "proto2-cdn.json",
            repo / "infra" / "cloudfront" / "proto2-cdn.json",
        )
        env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "AWS_CALLS_FILE": str(calls_file),
            "AWS_FILES_FILE": str(files_file),
            "ALB_DNS": ALB_DNS,
            "ORIGIN_SECRET": secret,
            "EXISTING_DISTRIBUTION": existing,
            "OWNER": owner,
        }
        result = subprocess.run(
            [bash, str(scripts / "15_cloudfront.sh")],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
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


def _created_config(calls, files) -> dict:
    [create] = [c for c in calls if c[:2] == ("cloudfront", "create-distribution-with-tags")]
    reference = create[create.index("--distribution-config-with-tags") + 1]
    return json.loads(files[reference])


def test_creates_distribution_in_front_of_the_alb(run_script):
    result, calls, files, _outputs = run_script()

    assert result.returncode == 0, result.stderr
    config = _created_config(calls, files)
    distribution = config["DistributionConfig"]
    assert distribution["Comment"] == "proto2-cdn"
    assert distribution["PriceClass"] == "PriceClass_100"
    assert distribution["ViewerCertificate"] == {"CloudFrontDefaultCertificate": True}
    assert distribution["CallerReference"].startswith("proto2-cdn-")

    [origin] = distribution["Origins"]["Items"]
    assert origin["DomainName"] == ALB_DNS
    assert origin["CustomOriginConfig"]["OriginProtocolPolicy"] == "http-only"
    assert origin["CustomOriginConfig"]["HTTPPort"] == 80
    assert origin["CustomHeaders"]["Items"] == [
        {"HeaderName": "X-Origin-Verify", "HeaderValue": SECRET}
    ]
    assert {"Key": "Owner", "Value": "GabrielTest"} in config["Tags"]["Items"]
    assert {"Key": "Project", "Value": "proto2"} in config["Tags"]["Items"]


def test_behaviors_use_the_managed_policies(run_script):
    result, calls, files, _outputs = run_script()

    assert result.returncode == 0, result.stderr
    distribution = _created_config(calls, files)["DistributionConfig"]
    behaviors = {"*": distribution["DefaultCacheBehavior"]}
    behaviors |= {item["PathPattern"]: item for item in distribution["CacheBehaviors"]["Items"]}
    assert set(behaviors) == {"*", "/api/*", "/assets/*"}

    for behavior in behaviors.values():
        assert behavior["TargetOriginId"] == "proto2-alb"
        assert behavior["ViewerProtocolPolicy"] == "redirect-to-https"
        assert behavior["ResponseHeadersPolicyId"] == POLICY_IDS["Managed-SecurityHeadersPolicy"]

    api = behaviors["/api/*"]
    assert set(api["AllowedMethods"]["Items"]) == {
        "GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"
    }  # fmt: skip
    assert api["CachePolicyId"] == POLICY_IDS["Managed-CachingDisabled"]
    assert api["OriginRequestPolicyId"] == POLICY_IDS["Managed-AllViewerExceptHostHeader"]

    spa = behaviors["*"]
    assert spa["AllowedMethods"]["Items"] == ["GET", "HEAD"]
    assert spa["CachePolicyId"] == POLICY_IDS["Managed-CachingDisabled"]
    assert spa["OriginRequestPolicyId"] == POLICY_IDS["Managed-AllViewerExceptHostHeader"]

    assets = behaviors["/assets/*"]
    assert assets["CachePolicyId"] == POLICY_IDS["Managed-CachingOptimized"]
    assert "OriginRequestPolicyId" not in assets


def test_secret_is_never_printed(run_script):
    result, _calls, _files, outputs = run_script()

    assert result.returncode == 0, result.stderr
    assert SECRET not in result.stdout
    assert SECRET not in result.stderr
    assert SECRET not in outputs.read_text()


def test_saves_outputs_and_reports_the_alb_503(run_script):
    result, _calls, _files, outputs = run_script()

    assert result.returncode == 0, result.stderr
    saved = dict(line.split("=", 1) for line in outputs.read_text().splitlines())
    assert saved["CDN_DISTRIBUTION_ID"] == "E2TESTE"
    assert saved["CDN_DOMAIN"] == "d123.cloudfront.net"
    assert saved["CDN_ORIGIN"] == "https://d123.cloudfront.net"
    assert "HTTP 503: o ALB aceitou o header" in result.stdout
    assert "CSRF_TRUSTED_ORIGINS=https://d123.cloudfront.net" in result.stdout


def test_stops_when_a_distribution_already_uses_the_alb(run_script):
    result, calls, _files, outputs = run_script(existing="E1EXISTENTE")

    assert result.returncode == 1
    assert "E1EXISTENTE já usa o proto2-alb" in result.stderr
    assert not any(call[:2] == ("cloudfront", "create-distribution-with-tags") for call in calls)
    assert not outputs.exists()


@pytest.mark.parametrize("secret", ["", "nao-hexadecimal*", "a" * 129])
def test_rejects_an_invalid_secret(run_script, secret):
    result, calls, _files, _outputs = run_script(secret=secret)

    assert result.returncode == 1
    assert "ORIGIN_VERIFY_SECRET" in result.stderr
    assert not any(call[:2] == ("cloudfront", "create-distribution-with-tags") for call in calls)
