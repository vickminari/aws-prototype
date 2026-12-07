# Report 12 — Roles da aplicação e do worker e parâmetros `/proto2`

| Campo | Valor |
|---|---|
| Responsável | `Pedro Emanuel` |
| Issue | #81 |
| Data | `2026-12-07` |
| Região | `us-east-2` |
| Script relacionado | `infra/scripts/12_iam_ssm.sh` |
| Carregador na EC2 | `infra/ec2/load-env.sh` |

## 1. Objetivo

Separar as permissões da API e dos workers em duas IAM roles de privilégio mínimo.
As EC2 usam os instance profiles dessas roles para obter credenciais temporárias,
ler configuração do Parameter Store, acessar o bucket privado e, conforme a função,
publicar ou consumir jobs SQS. Nenhuma access key humana é armazenada na instância.

O script também prepara `/proto2/prod/` com parâmetros `SecureString`, copiando os
segredos que preservam as contas e o banco da proto1 sem exibi-los. O segredo de
verificação de origem fica em `/proto2/infra/`, fora do caminho lido pelas instâncias.

## 2. Pré-requisitos

- Report 09 (#63): conta e limites de custo conferidos.
- Report 10 (#79): bucket `proto2-media-<sufixo>`.
- Report 11 (#80): fila `proto2-media-jobs`.
- Os parâmetros `/proto1/prod/DATABASE_URL`, `/proto1/prod/JWT_SECRET` e
  `/proto1/prod/CSRF_SECRET` existentes e acessíveis na conta.
- AWS CLI autenticado no CloudShell, `openssl`, `OWNER` e `SUFIXO`.
- Região `us-east-2` e permissão para criar roles, instance profiles, policies e
  parâmetros SSM.

O script verifica a existência do bucket e da fila. Usa os valores SQS em
`infra/.state/outputs.env` quando disponíveis. Se esse arquivo não existir (por
exemplo, quando a fila foi criada pelo console), localiza a fila pelo nome
`proto2-media-jobs` e consulta o ARN na AWS.

## 3. Decisões e configurações

| Recurso/configuração | Valor | Por quê |
|---|---|---|
| Roles | `proto2-app-role`, `proto2-worker-role` | Isolar as ações da API das ações de consumo e processamento |
| Trust policy | `ec2.amazonaws.com` | Permite que instâncias EC2 assumam as roles |
| Policies gerenciadas | `AmazonSSMManagedInstanceCore`, `CloudWatchAgentServerPolicy` | Session Manager, métricas e envio de logs |
| App — S3 | `Put/Get/Delete` em `users/*`, `Get` em `avatars/*`, `ListBucket` no bucket | Upload e ciclo de vida da mídia, leitura de avatares e distinção entre chave inexistente e falta de permissão |
| App — SQS | `SendMessage` somente em `proto2-media-jobs` | Publicar jobs sem consumir a fila |
| Worker — S3 | `Get/Put` em `users/*`, `ListBucket` no bucket | Ler originais e gravar saídas do processamento |
| Worker — SQS | `ReceiveMessage`, `DeleteMessage`, `ChangeMessageVisibility`, `GetQueueAttributes` somente na fila | Consumir e confirmar jobs e estender a visibilidade durante o processamento |
| App e worker — SSM | `GetParametersByPath` e `GetParameter` em `parameter/proto2/prod*` | Ler apenas a configuração de produção da proto2 |
| Parâmetros | `SecureString`, chave gerenciada pela AWS | Evitar valores em texto simples sem administrar uma CMK |
| Segredo de origem | `/proto2/infra/ORIGIN_VERIFY_SECRET`, 32 bytes aleatórios em hexadecimal | Usado pelo ALB/CloudFront; não deve ser carregado no `.env` das instâncias |
| `CSRF_TRUSTED_ORIGINS` | Adicionado após a criação da CloudFront (#84) | A origem pública ainda não existe nesta etapa |
| `IMAGE_TAG` | Gravado pelo deploy (#87) | É a versão implantada, não uma configuração inicial da role |

As policies inline estão em `infra/policies/app-role-policy.json` e
`infra/policies/worker-role-policy.json`. O ARN da fila, região, Account ID e sufixo
são resolvidos no script. `s3:ListBucket` vale somente para o bucket de mídia; as
operações de objetos ficam limitadas aos prefixos acima.

## 4. Passo a passo

### 4.1 Execução inicial no CloudShell

Na raiz do repositório, preencher os valores de contexto:

```bash
export AWS_REGION=us-east-2
export OWNER=<nome>
export SUFIXO=<sufixo-do-bucket>
export AWS_PAGER=""
```

Depois, executar:

```bash
bash infra/scripts/12_iam_ssm.sh
```

O script valida a fila e os três parâmetros de origem antes de criar recursos. Em
seguida, cria ou atualiza as roles e policies, associa cada role ao seu instance
profile e grava os parâmetros como `SecureString`. Parâmetros que já existam são
preservados; os valores nunca são impressos. O segredo de origem também é preservado
se já tiver sido criado pelo report 14 (#83).

A execução no CloudShell foi concluída e as capturas compartilhadas estão na seção
7.2. Elas mostram as policies gerenciadas anexadas, os instance profiles e os
metadados de `/proto2/prod/`. Os IDs/ARNs dos recursos não aparecem nas capturas.

### 4.2 Adicionar a origem após a CloudFront

Depois da #84, executar novamente o script informando a origem. Parâmetros já criados
serão preservados; o script adicionará somente a origem ainda ausente:

```bash
export CSRF_TRUSTED_ORIGINS=https://<dist>.cloudfront.net
bash infra/scripts/12_iam_ssm.sh
```

### 4.3 Carregar o `.env` na instância

O `load-env.sh` usa `/proto2/prod/` por padrão e grava o `.env` na raiz do repositório
onde o script está instalado. Para a proto1 durante a transição, informar explicitamente
`PARAM_PATH=/proto1/prod/` (com `sudo env PARAM_PATH=/proto1/prod/ ...`); o
`infra/ec2/deploy.sh` mantém esse caminho para não alterar o deploy existente.

## 5. Equivalente via AWS CLI

O script pode ser executado novamente para adicionar parâmetros que ainda não existam.
A consulta dos metadados nunca descriptografa os valores:

```bash
aws ssm get-parameters-by-path \
  --path /proto2/prod/ \
  --recursive \
  --query 'Parameters[].{Nome:Name,Tipo:Type,Versao:Version}' \
  --output table
```

Para inspecionar as policies e o instance profile:

```bash
aws iam get-role-policy \
  --role-name proto2-app-role \
  --policy-name proto2-app-policy
aws iam get-role-policy \
  --role-name proto2-worker-role \
  --policy-name proto2-worker-policy
aws iam get-instance-profile --instance-profile-name proto2-app-role
aws iam get-instance-profile --instance-profile-name proto2-worker-role
```

Não executar `get-parameter --with-decryption` no CloudShell para conferir os
segredos. A descriptografia é feita pelo `load-env.sh` na EC2 usando a role da instância.

## 6. Recursos criados

| Recurso | Nome | ID/ARN |
|---|---|---|
| IAM role e instance profile | `proto2-app-role` | Criados; ARN não aparece na captura |
| IAM role e instance profile | `proto2-worker-role` | Criados; ARN não aparece na captura |
| Policies inline | `proto2-app-policy`, `proto2-worker-policy` | Aplicadas pelo script; sem ARN próprio |
| Parâmetros SSM | `/proto2/prod/*` | 10 `SecureString`, versão 1 (captura na seção 7.2) |
| Parâmetro SSM | `/proto2/infra/ORIGIN_VERIFY_SECRET` | `SecureString`, versão 1 (captura na seção 7.3) |

## 7. Verificação

### 7.1 Testes locais

Executar na raiz do repositório:

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m pytest tests\integration\test_iam_ssm_script.py -q
.\.venv\Scripts\ruff.exe check tests\integration\test_iam_ssm_script.py
.\.venv\Scripts\ruff.exe format --check tests\integration\test_iam_ssm_script.py
```

Os testes usam um AWS CLI simulado e verificam as permissões das policies, as roles e
profiles, o armazenamento sem impressão dos segredos, a descoberta da fila sem
`outputs.env`, a inclusão posterior da origem CloudFront e o caminho padrão/override
do `load-env.sh`. Eles não substituem a validação na conta AWS.

### 7.2 Evidências da execução no CloudShell

As capturas confirmam as duas policies gerenciadas anexadas a cada role e a associação
dos roles aos respectivos instance profiles:

![Policies gerenciadas e instance profiles das roles proto2](img/report_12_iam_ssm_01_roles.png)

A listagem de `/proto2/prod/` mostra dez parâmetros `SecureString`, todos na versão 1,
sem exibir valores:

![Metadados dos parâmetros /proto2/prod sem valores descriptografados](img/report_12_iam_ssm_02_parameters.png)

`CSRF_TRUSTED_ORIGINS` ainda não aparece porque será adicionado depois da CloudFront
(#84). A captura também não lista `/proto2/infra/ORIGIN_VERIFY_SECRET`, que fica fora
do caminho `/proto2/prod/`.

### 7.3 Metadados do segredo de origem

O CloudShell confirmou a existência do parâmetro, sem descriptografar nem exibir seu
valor:

```bash
aws ssm get-parameter \
  --name /proto2/infra/ORIGIN_VERIFY_SECRET \
  --query 'Parameter.{Nome:Name,Tipo:Type,Versao:Version}' \
  --output table
```

Resultado: `/proto2/infra/ORIGIN_VERIFY_SECRET`, tipo `SecureString`, versão 1.

![Metadados do segredo de verificação de origem sem exibir seu valor](img/report_12_iam_ssm_03_origin_verify_secret.png)

### 7.4 Permissões efetivas na AWS

Para confirmar que o worker não consegue publicar na fila:

```bash
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
aws iam simulate-principal-policy \
  --policy-source-arn "arn:aws:iam::${ACCOUNT_ID}:role/proto2-worker-role" \
  --action-names sqs:SendMessage \
  --resource-arns "arn:aws:sqs:${AWS_REGION}:${ACCOUNT_ID}:proto2-media-jobs" \
  --query 'EvaluationResults[].{Ação:EvalActionName,Decisão:EvalDecision}' \
  --output table
```

Resultado observado: `explicitDeny` para `sqs:SendMessage`.

![Simulação IAM nega ao worker o envio de mensagens à fila](img/report_12_iam_ssm_04_worker_sqs_deny.png)

Para confirmar que o worker não lê `/proto1/*`:

```bash
aws iam simulate-principal-policy \
  --policy-source-arn "arn:aws:iam::${ACCOUNT_ID}:role/proto2-worker-role" \
  --action-names ssm:GetParameter \
  --resource-arns "arn:aws:ssm:${AWS_REGION}:${ACCOUNT_ID}:parameter/proto1/prod/JWT_SECRET" \
  --query 'EvaluationResults[].{Ação:EvalActionName,Decisão:EvalDecision}' \
  --output table
```

Resultado observado: `explicitDeny` para `ssm:GetParameter` em
`/proto1/prod/JWT_SECRET`.

![Simulação IAM nega ao worker a leitura de parâmetro da proto1](img/report_12_iam_ssm_05_worker_proto1_deny.png)

## 8. Como conectar / integrar

- A API recebe `proto2-app-role`: lê e grava mídia, gera URLs pré-assinadas e publica
  jobs, mas não consome a fila.
- O worker recebe `proto2-worker-role`: consome jobs e processa mídia, sem permissão
  de publicação nem de leitura de parâmetros `/proto1/`.
- Ambas as roles precisam das policies gerenciadas para Session Manager e CloudWatch.
- O user data das instâncias deve executar `infra/ec2/load-env.sh` no diretório do
  projeto. A role de cada instância autoriza o acesso ao caminho `/proto2/prod/`.
- `/proto2/infra/ORIGIN_VERIFY_SECRET` fica fora do caminho da role e nunca entra no
  `.env` da API ou do worker.

## 9. Custos

IAM roles, policies e instance profiles não têm cobrança por si só. Os parâmetros
Standard do Parameter Store não têm custo adicional de armazenamento; chamadas de
serviços associados continuam sujeitas aos limites e preços vigentes da AWS.

## 10. Problemas encontrados e soluções

Preencher após a execução na conta AWS. A validação local não acessa recursos reais.

| Problema | Solução |
|---|---|
| — | Nenhum problema AWS validado até a execução deste report |

## 11. Como desfazer

Remover somente os parâmetros criados por este report, após confirmar que nenhuma
instância ainda depende deles:

```bash
aws ssm delete-parameters \
  --names \
    /proto2/prod/DATABASE_URL \
    /proto2/prod/JWT_SECRET \
    /proto2/prod/CSRF_SECRET \
    /proto2/prod/CSRF_TRUSTED_ORIGINS \
    /proto2/prod/S3_BUCKET \
    /proto2/prod/STORAGE_BACKEND \
    /proto2/prod/AWS_REGION \
    /proto2/prod/LOG_LEVEL \
    /proto2/prod/QUEUE_BACKEND \
    /proto2/prod/SQS_QUEUE_URL \
    /proto2/prod/USER_QUOTA_BYTES \
    /proto2/infra/ORIGIN_VERIFY_SECRET
```

Remover as roles somente depois de desassociar seus instance profiles de todas as
instâncias. Para cada role, remover primeiro o perfil e as policies:

```bash
aws iam remove-role-from-instance-profile \
  --instance-profile-name proto2-app-role --role-name proto2-app-role
aws iam delete-instance-profile --instance-profile-name proto2-app-role
aws iam delete-role-policy --role-name proto2-app-role --policy-name proto2-app-policy
aws iam detach-role-policy --role-name proto2-app-role \
  --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
aws iam detach-role-policy --role-name proto2-app-role \
  --policy-arn arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy
aws iam delete-role --role-name proto2-app-role
```

Repetir para `proto2-worker-role` e `proto2-worker-policy`. Não remover parâmetros
`/proto1/prod/*`, a fila SQS ou o bucket dos reports anteriores.

## 12. Referências

- [AWS IAM roles for Amazon EC2](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/iam-roles-for-amazon-ec2.html)
- [AWS CLI `simulate-principal-policy`](https://docs.aws.amazon.com/cli/latest/reference/iam/simulate-principal-policy.html)
- [AWS CLI `get-parameters-by-path`](https://docs.aws.amazon.com/cli/latest/reference/ssm/get-parameters-by-path.html)
- [AWS CLI `put-parameter`](https://docs.aws.amazon.com/cli/latest/reference/ssm/put-parameter.html)
- [IAM policy elements: actions, resources, and conditions](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_elements.html)

<!-- Nunca incluir senhas, access keys, JWT_SECRET, CSRF_SECRET ou DATABASE_URL completa. -->
