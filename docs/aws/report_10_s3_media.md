# Report 10 — Bucket de mídia proto2 (CORS e lifecycle)

| Campo | Valor |
|---|---|
| Responsável | `Pedro` |
| Issue | #79 |
| Data | 2026-12-04 |
| Região | `us-east-2` |
| Script relacionado | `infra/scripts/10_s3_media.sh` |
| Estado da execução na AWS | Script executado no CloudShell em 2026-12-04; testes de acesso direto e POST pré-assinado pendentes |

## 1. Objetivo

Criar o bucket privado de mídia da sprint 2 e copiar para ele os avatares da sprint 1,
sem trocar as chaves já gravadas no banco e sem modificar o bucket antigo. O bucket
recebe uploads diretos do navegador por formulários pré-assinados; o CORS permite que
o navegador envie esses formulários e leia a resposta do S3.

## 2. Pré-requisitos

- CloudShell autenticado na conta AWS do projeto, na região `us-east-2`.
- Repositório atualizado com `infra/scripts/10_s3_media.sh` e a policy de lifecycle.
- Bucket de origem `proto1-avatars-grupob31641132` existente na mesma conta.
- `OWNER` definido para o responsável pela execução. O sufixo deve ser o mesmo do bucket antigo.

## 3. Decisões e configurações

| Configuração | Valor | Por quê |
|---|---|---|
| Bucket | `proto2-media-grupob31641132` | Bucket novo da sprint 2, com o sufixo da sprint 1 |
| Block Public Access | As quatro opções habilitadas | Os objetos não devem ser acessíveis anonimamente |
| Object Ownership | `BucketOwnerEnforced` | Desabilita ACLs; o acesso é controlado por IAM e URLs pré-assinadas |
| Criptografia | SSE-S3 (`AES256`) | Criptografia padrão em repouso |
| Versionamento | Desligado | Não é necessário para esse bucket |
| Tags | `Project=proto2`, `Owner=<responsável>` | Identifica o projeto e a pessoa responsável |
| CORS inicial | `http://localhost:5173`; `POST`, `GET`, `HEAD`; expõe `ETag`; max age de 3000 s | Permite o upload direto no ambiente local |
| Lifecycle | Aborta multipart incompleto em 1 dia; expira `users/_pending/` após 1 dia | Evita multipart abandonado e uploads temporários esquecidos |

O CORS é necessário porque o navegador envia o arquivo diretamente para o S3, em
uma origem diferente da aplicação. Sem a permissão CORS, o navegador bloqueia a
requisição/resposta mesmo quando o formulário pré-assinado é válido.

O bucket continua privado porque CORS **não** concede acesso: ele só informa aos
navegadores quais origens podem fazer determinadas requisições. Block Public
Access permanece ligado; o acesso aos objetos é feito por URLs/formulários
pré-assinados com escopo e validade limitados.

## 4. Organização das chaves

Os objetos novos usam prefixos por usuário, conforme a seção 5.7 da arquitetura:

```text
users/{uid}/profile/{uuid}.{ext}
users/{uid}/images/{uuid}.{ext}
users/{uid}/audios/{uuid}.{ext}
users/{uid}/videos/{uuid}.{ext}
users/_pending/{upload-id}
```

Os avatares copiados da sprint 1 permanecem sob as mesmas chaves `avatars/...`.
Assim, a cópia não exige atualização das referências existentes no banco.

## 5. Execução no CloudShell

Na raiz do repositório, executar:

```bash
export AWS_REGION=us-east-2
export SUFIXO=grupob31641132
export OWNER="SeuNome"
bash infra/scripts/10_s3_media.sh
```

O script cria o bucket se ainda não existir, reforça suas configurações de
privacidade, aplica CORS e lifecycle, verifica que o versionamento não está
habilitado e copia `avatars/` com `aws s3 sync`. Ele não remove objetos do bucket
antigo nem altera o banco.

Depois que a distribuição da CloudFront existir (#84), trocar a origem do CORS
pela da distribuição executando novamente o script com o domínio dela (desde a
#90, com `CLOUDFRONT_ORIGIN` o CORS fica só com a CloudFront):

```bash
export CLOUDFRONT_ORIGIN=https://<distribuicao>.cloudfront.net
bash infra/scripts/10_s3_media.sh
```

## 6. Verificações manuais

O script imprime as configurações de Block Public Access, ownership,
criptografia, versionamento, tags, CORS e lifecycle. Registrar no report as
saídas de:

```bash
aws s3api get-bucket-cors --bucket proto2-media-grupob31641132
aws s3api get-bucket-lifecycle-configuration --bucket proto2-media-grupob31641132
```

### Evidências da execução no CloudShell (2026-12-04)

O script foi executado na região `us-east-2` e terminou com `Pronto. Bucket
privado: proto2-media-grupob31641132`. A origem foi encontrada; o bucket de
destino já existia e teve as configurações reforçadas. As capturas abaixo mostram
a preparação, o término do script, o bloqueio público, ownership, SSE-S3, tags,
CORS e regras de lifecycle.

![Variáveis e preparação da execução no CloudShell](img/report_10_s3_media_02_preparacao.png)

![Bucket de origem encontrado e execução do script; Block Public Access habilitado](img/report_10_s3_media_03_execucao.png)

![Ownership BucketOwnerEnforced e criptografia SSE-S3](img/report_10_s3_media_04_criptografia.png)

![Tags Project e Owner e configuração CORS](img/report_10_s3_media_05_cors_tags.png)

![Lifecycle de multipart incompleto e uploads temporários; script finalizado](img/report_10_s3_media_06_lifecycle.png)

Para validar que o bucket não é público, abrir a URL direta de um objeto copiado,
por exemplo:

```text
https://proto2-media-grupob31641132.s3.us-east-2.amazonaws.com/avatars/<chave-existente>
```

Resultado esperado: `403 AccessDenied`. O objeto deve ser lido apenas por uma
URL pré-assinada válida, não por acesso anônimo.

Também gerar no CloudShell um POST pré-assinado temporário com uma condição
`content-length-range`. O exemplo abaixo limita o teste a 1 KiB: o corpo pequeno
deve ser aceito e o corpo de 1025 bytes recusado pelo S3. O POST e sua resposta
são feitos em memória; a URL e os campos pré-assinados não são impressos.
Usar uma chave de teste em `users/_pending/`, que é expirada pelo lifecycle.

```bash
python3 - <<'PY'
import boto3
import urllib.error
import urllib.request
import uuid

bucket = "proto2-media-grupob31641132"
key = f"users/_pending/manual-{uuid.uuid4().hex}.bin"
post = boto3.client("s3", region_name="us-east-2").generate_presigned_post(
    Bucket=bucket,
    Key=key,
    Conditions=[["content-length-range", 1, 1024]],
    ExpiresIn=300,
)

def upload(data):
    boundary = f"----proto2-{uuid.uuid4().hex}"
    body = bytearray()
    for name, value in post["fields"].items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(f"{value}\r\n".encode())
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(b'Content-Disposition: form-data; name="file"; filename="test.bin"\r\n')
    body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
    body.extend(data)
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    request = urllib.request.Request(
        post["url"],
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code

print("Arquivo pequeno:", upload(b"teste"))
print("Acima do limite:", upload(b"x" * 1025))
PY
```

Resultados esperados: o arquivo pequeno retorna sucesso HTTP (`204`); o arquivo
acima do limite retorna erro HTTP (`400`). O request é feito no CloudShell e,
portanto, não valida CORS no navegador; o `get-bucket-cors` confirma as regras,
e o teste de navegador deve ser feito a partir de `http://localhost:5173`.

**Pendente:** ainda registrar o resultado da URL direta (`403 AccessDenied`) e
executar o teste do POST pré-assinado com arquivo pequeno e arquivo acima do
limite. As capturas comprovam a execução do script e as configurações mostradas,
mas não essas duas verificações. Não incluir URLs pré-assinadas válidas, campos
do formulário, access keys ou segredos.

### CORS só com a CloudFront (2026-12-09, #90)

Na revisão final (#90), o `http://localhost:5173` saiu do CORS de produção: o
ambiente local usa o storage local (`STORAGE_BACKEND=local`), e o upload ao bucket
só sai do domínio da CloudFront. O `10_s3_media.sh` passou a gravar só a origem de
`CLOUDFRONT_ORIGIN` quando ela é informada (sem ela, continua o `localhost`, para o
bucket criado antes da #84). Executado por José Victor com `OWNER=Pedro`, para manter
a tag `Owner`:

```bash
OWNER=Pedro SUFIXO=grupob31641132 CLOUDFRONT_ORIGIN=https://d650hdzjflpz8.cloudfront.net \
  bash infra/scripts/10_s3_media.sh
```

Pelo Git Bash no Windows, o script parou no `put-bucket-lifecycle-configuration`,
porque o `aws.exe` não lê o caminho `/c/...` do arquivo de lifecycle (o mesmo
problema do report 19, seção 6). O CORS já tinha sido gravado, e o lifecycle
continuou com as duas regras de antes; no CloudShell o script roda até o fim.
Verificação:

```text
$ aws s3api get-bucket-cors --bucket proto2-media-grupob31641132 \
    --query 'CORSRules[0].AllowedOrigins' --output text
https://d650hdzjflpz8.cloudfront.net

$ aws s3api get-bucket-lifecycle-configuration --bucket proto2-media-grupob31641132 \
    --query 'Rules[].[ID,Status]' --output text
abort-incomplete-multipart-uploads  Enabled
expire-staged-media-uploads         Enabled

# preflight do navegador (OPTIONS com Access-Control-Request-Method: POST)
Origin https://d650hdzjflpz8.cloudfront.net -> 200, Access-Control-Allow-Origin igual à origem
Origin http://localhost:5173                -> 403, sem Access-Control-Allow-Origin
```

Tags (`Project=proto2`, `Owner=Pedro`), Block Public Access e versionamento
desligado continuam iguais.

## 7. Referências

- [Arquitetura — seção 8.11](../ARQUITETURA.md#811-bucket-de-mídia-proto2-media-grupob31641132-79)
- [Amazon S3 CORS](https://docs.aws.amazon.com/AmazonS3/latest/userguide/ManageCorsUsing.html)
- [Amazon S3 Block Public Access](https://docs.aws.amazon.com/AmazonS3/latest/userguide/access-control-block-public-access.html)
- [S3 Object Ownership](https://docs.aws.amazon.com/AmazonS3/latest/userguide/about-object-ownership.html)
