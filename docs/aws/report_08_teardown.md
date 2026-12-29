# Report 08 — Teardown e custos (proto1 + proto2)

| Campo | Valor |
|---|---|
| Responsável | Gabriel Lopes (script, inventário e dry-run); José Victor (revisão e execução) |
| Issue | #26 |
| Data | 2026-12-09 (script e dry-run); 2026-12-26 (execução); 2026-12-29 (conferência de custo e budgets) |
| Script relacionado | `infra/scripts/99_teardown.sh` |

> **Situação:** teardown executado em 2026-12-26, das 16:08 às 16:25. Conferência de custo feita em 2026-12-29, sem nada cobrando (seção 7.3); os dois budgets foram apagados em seguida. Não resta nenhum recurso do projeto na conta.

## 1. Objetivo

Apagar todos os recursos das duas sprints depois da apresentação e da nota (#91), para que a conta pare de gastar créditos. O teardown é feito por script, e não pelo console, por três motivos:

- **Ordem:** vários recursos só podem sair depois de outros (seção 3.2). Pelo console, é fácil esquecer uma dependência e ficar com um recurso cobrando.
- **Revisão:** o `--dry-run` (padrão) mostra exatamente o que será apagado, e outro membro confere antes da execução (aceite da #26).
- **Prova:** o script termina repetindo o inventário por tag e falha se sobrar qualquer recurso com `Project=proto1` ou `Project=proto2`.

## 2. Pré-requisitos

- Apresentação feita e nota publicada (#91): depois do teardown a aplicação não volta.
- CloudShell autenticado, `export OWNER=<nome>` e o repositório clonado (o script usa o `00_env.sh` e o `lib.sh`).
- Nenhum deploy ou teste de carga em andamento.

## 3. Decisões e configurações

| Configuração | Valor | Por quê |
|---|---|---|
| Modo padrão | `--dry-run` | Rodar o script sem argumentos nunca apaga nada; só leituras na AWS |
| Execução | `--yes`, com 15 s para cancelar | Única forma de apagar; o aviso mostra a conta, a região e o `OWNER` antes de começar |
| Identificação dos recursos | Nomes fixos da ARQUITETURA §8.1; IDs gerados (VPC, SGs, subnets, distribuições, buckets) procurados na hora | Os nomes são a convenção do projeto (ADR-019) e não dependem do `infra/.state/` de quem criou cada recurso |
| Inventário | `resourcegroupstaggingapi get-resources` com `Project=proto1,proto2` na `us-east-2`; as distribuições, pela API da CloudFront com as mesmas tags | É a lista "por tag" pedida na issue e a prova final. `PreviousProject` aparece numa coluna própria. A CloudFront só aparece na API de tags da `us-east-1`, que a SCP da conta bloqueia (seção 10) |
| Fora da API de tags | IAM, parâmetros, budgets e Elastic IPs listados à parte | A API de tags não lista roles do IAM nem budgets |
| Idempotência | Cada passo procura o recurso antes de apagar | Se o script parar (ex.: sessão do CloudShell expirou), basta rodar `--yes` de novo |
| RDS | `--skip-final-snapshot --delete-automated-backups` | Um snapshot também cobra armazenamento e os dados são de teste. Snapshots manuais `proto*` também saem |
| Buckets | `aws s3 rm --recursive` + `delete-bucket`; o script **para** se o versionamento estiver ligado | Os dois buckets nunca tiveram versionamento (ARQ §8.7 e §8.11); com versões, o `rm` deixaria o bucket não vazio |
| Security groups | Primeiro revoga **todas** as regras dos cinco grupos, depois apaga | Os grupos se referenciam (`proto1-sg-db` ← `proto2-sg-app`/`proto2-sg-worker`, `proto2-sg-app` ← `proto2-sg-alb`, `proto2-sg-alb` → `proto2-sg-app`); um grupo citado numa regra não pode ser apagado |
| Esperas | `wait` da AWS CLI (CloudFront, instâncias, ALB, RDS) e novas tentativas a cada 20 s (SGs, subnets, VPC) | As interfaces de rede do ALB e do RDS levam alguns minutos para sumir depois do recurso |
| Elastic IPs | Liberados os com tag `Project` e os associados a uma interface da `proto1-vpc`; os demais são listados e não tocados | O `proto1-eip` saiu no cutover (#87). As duas entradas sem nome do report 18 (seção 10) estão nas interfaces do `proto2-alb` (dry-run de 15/12). O ALB as gerencia, então o script não chama `disassociate-address`: espera a interface sumir (até 10 min) e libera o endereço se a AWS não o tiver liberado |
| Budgets | Mantidos no `--yes`; só saem com `--yes --budgets` | São o alarme de "algo continua cobrando". Ficam até a conferência de 48 h (seção 7.3). Membros da Equipe não veem faturamento: se a API recusar, o proprietário apaga pelo console |

### 3.1 Inventário (ARQUITETURA §8.1)

| Situação na sprint 2 | Recursos | Tags |
|---|---|---|
| Novos | `proto2-cdn` e `proto2-cdn-poc`; `proto2-asg-app` e `proto2-asg-worker`; `proto2-lt-app` e `proto2-lt-worker`; `proto2-alb` e `proto2-tg-app`; `proto2-media-jobs` e `proto2-media-jobs-dlq`; `proto2-media-grupob31641132`; `proto2-sg-alb`, `proto2-sg-app`, `proto2-sg-worker`; `/proto2/prod/*` e `/proto2/infra/ORIGIN_VERIFY_SECRET`; `proto2-app-role` e `proto2-worker-role`; alarmes `proto2-worker-backlog-*`; log groups `/proto2/app` e `/proto2/worker`; `proto2-budget` | `Project=proto2` |
| Modificados | `proto1-sg-db`; `/proto1/prod/CSRF_TRUSTED_ORIGINS` | `Project=proto2`, `PreviousProject=proto1` |
| Intocados | `proto1-vpc`, quatro subnets, `proto1-igw`, três route tables, `proto1-s3-endpoint`, `proto1-db` e `proto1-db-subnets`, `proto1-avatars-grupob31641132`, `/proto1/rds/MASTER_PASSWORD`; `proto1-budget` | `Project=proto1` |
| Aposentados no cutover (#87) | `proto1-eip` (já liberado) e a regra `proto1-sg-web` → `proto1-sg-db` (já removida). **Ficaram para o teardown:** `proto1-app` (parada desde 08/12), `proto1-sg-web`, `proto1-ec2-role` e `/proto1/prod/*` | `Project=proto1` |

### 3.2 Ordem de exclusão

| # | Passo | Por que nesta posição |
|---|---|---|
| 1 | CloudFront: desabilitar, esperar `Deployed`, apagar (`proto2-cdn`, `proto2-cdn-poc`) | É a porta de entrada: sem ela, ninguém chega ao ALB enquanto o resto sai. Uma distribuição só pode ser apagada desabilitada e propagada (5 a 15 min) |
| 2 | ASGs (`--force-delete`), launch templates e a `proto1-app` | O `--force-delete` encerra as instâncias e leva junto as políticas, os alarmes de target tracking e as ações agendadas. Sem instâncias, nada mais usa ALB, fila, banco ou roles. O launch template só sai sem o grupo que o usa |
| 3 | ALB e `proto2-tg-app` | O target group só pode ser apagado depois do listener do ALB que encaminha para ele |
| 4 | SQS: `proto2-media-jobs` e a DLQ | Produtores (app) e consumidores (workers) já saíram |
| 5 | RDS `proto1-db` e `proto1-db-subnets` | Ninguém mais conecta; o subnet group só sai sem instância e precisa sair antes das subnets |
| 6 | Esvaziar e apagar os buckets | O S3 só apaga bucket vazio. Depois do app e dos workers, para nenhum upload chegar no meio |
| 7 | Security groups (regras, depois grupos) | Só depois do ALB, das instâncias e do RDS, que usam as interfaces de rede ligadas a eles |
| 8 | Endpoint S3, subnets, route tables, IGW, VPC | Uma VPC só sai sem nada dentro; a route table principal, a NACL e o SG default saem com ela |
| 9 | Parâmetros `/proto1/*` e `/proto2/*` | Lidos pelas instâncias e pelos scripts até aqui (o segredo de origem, pela CloudFront) |
| 10 | Roles e instance profiles; alarmes e log groups | As roles eram usadas pelas instâncias; os log groups guardam os logs até o fim, para investigar algum passo que falhe |
| 11 | Budgets (`--budgets`) | Por último: continuam avisando por email se algo esquecido gerar custo |

## 4. Passo a passo

1. **Dry-run no CloudShell**, salvando a saída para a revisão:

   ```bash
   export OWNER=Gabriel
   bash infra/scripts/99_teardown.sh 2>&1 | tee teardown-dry-run.txt
   ```

   Repetido em 26/12, antes da execução, com o mesmo total do dry-run revisado em 15/12:

   ```text
   ==> Inventário por tag antes do teardown
       Total: 61
   ==> Recursos fora da API de tags (procurados pelo nome)
       IAM role proto1-ec2-role
       IAM role proto2-app-role
       IAM role proto2-worker-role
       Parâmetros em /proto1/: 8
       Parâmetros em /proto2/: 13
       Budgets: proto1-budget	proto2-budget
   ```

2. **Revisão:** outro membro confere o `teardown-dry-run.txt` contra a seção 3.1 (nenhum recurso de fora do projeto, nenhum do projeto faltando) e aprova no PR. Revisado por José Victor: dry-run de 15/12 aprovado em comentário na #26.

3. **Execução** (de 30 a 45 min, por causa da CloudFront e do RDS):

   ```bash
   bash infra/scripts/99_teardown.sh --yes 2>&1 | tee teardown-yes.txt
   ```

   Executado em 26/12/2026, das 16:08:39 às 16:25:17 (16 min 38 s), pela AWS CLI local (seção 10). Os 11 passos terminaram sem falha. A conferência final saiu com código 1 porque a API de tags ainda listava 5 recursos já apagados (seção 7.2).

   A `proto2-cdn` foi desabilitada à parte, com o mesmo `update-distribution` do passo 1, enquanto o script esperava a `proto2-cdn-poc`: as duas propagaram ao mesmo tempo.

4. **Conferência de 48 h** (seção 7.3) e, se não houver nada cobrando, os budgets:

   ```bash
   bash infra/scripts/99_teardown.sh --yes --budgets
   ```

   Feito em 29/12. Como só restavam os budgets, foi usado direto o comando do passo 11 (`aws budgets delete-budget`), uma vez para cada um.

## 5. Equivalente via AWS CLI

O script é a própria sequência de comandos da AWS CLI. Os principais de cada passo:

```bash
# 1. CloudFront
aws cloudfront get-distribution-config --id <ID>          # ETag + configuração
aws cloudfront update-distribution --id <ID> --if-match <ETag> --distribution-config file://off.json  # Enabled=false
aws cloudfront wait distribution-deployed --id <ID>
aws cloudfront delete-distribution --id <ID> --if-match <novo ETag>
# 2. Compute
aws autoscaling delete-auto-scaling-group --auto-scaling-group-name proto2-asg-app --force-delete
aws ec2 delete-launch-template --launch-template-name proto2-lt-app
aws ec2 terminate-instances --instance-ids <proto1-app>
# 3. ALB
aws elbv2 delete-load-balancer --load-balancer-arn <ARN> && aws elbv2 wait load-balancers-deleted --load-balancer-arns <ARN>
aws elbv2 delete-target-group --target-group-arn <ARN>
# 4. SQS
aws sqs delete-queue --queue-url <URL>
# 5. RDS
aws rds delete-db-instance --db-instance-identifier proto1-db --skip-final-snapshot --delete-automated-backups
aws rds wait db-instance-deleted --db-instance-identifier proto1-db
aws rds delete-db-subnet-group --db-subnet-group-name proto1-db-subnets
# 6. S3
aws s3 rm s3://<bucket> --recursive && aws s3api delete-bucket --bucket <bucket>
# 7. SGs
aws ec2 revoke-security-group-ingress --group-id <sg> --security-group-rule-ids <regras>
aws ec2 delete-security-group --group-id <sg>
# 8. Rede
aws ec2 delete-vpc-endpoints --vpc-endpoint-ids <vpce>
aws ec2 delete-subnet --subnet-id <subnet>
aws ec2 delete-route-table --route-table-id <rtb>
aws ec2 detach-internet-gateway --internet-gateway-id <igw> --vpc-id <vpc> && aws ec2 delete-internet-gateway --internet-gateway-id <igw>
aws ec2 delete-vpc --vpc-id <vpc>
# 9. Parâmetros (até 10 por chamada)
aws ssm delete-parameters --names <nomes>
# 10. IAM e CloudWatch
aws iam remove-role-from-instance-profile ... && aws iam delete-instance-profile ...
aws iam detach-role-policy ... && aws iam delete-role-policy ... && aws iam delete-role ...
aws cloudwatch delete-alarms --alarm-names proto2-worker-backlog-high proto2-worker-backlog-empty
aws logs delete-log-group --log-group-name /proto2/app
# 11. Budgets
aws budgets delete-budget --account-id <conta> --budget-name proto2-budget
```

## 6. Recursos apagados

Apagados em 26/12/2026, na ordem da seção 3.2:

| Passo | Recursos |
|---|---|
| 1. CloudFront | `proto2-cdn-poc` (`EKBEILLIVPB4U`), `proto2-cdn` (`E1E4PFN2G17WF5`) |
| 2. Compute | `proto2-asg-app` (com a instância `i-05331dca592f6a9c8`), `proto2-asg-worker`, `proto2-lt-app` (`lt-0c7fe1b73c6f2c303`), `proto2-lt-worker` (`lt-0855f22bc0248e9c1`), `proto1-app` (`i-0aef26cfc5b4bbb7f`); os volumes saíram com as instâncias |
| 3. ALB | `proto2-alb` (com o listener e a regra), `proto2-tg-app` |
| 4. SQS | `proto2-media-jobs`, `proto2-media-jobs-dlq` (as duas vazias) |
| 5. RDS | `proto1-db` (com os backups automáticos), `proto1-db-subnets` |
| 6. S3 | `proto1-avatars-grupob31641132` (6 objetos), `proto2-media-grupob31641132` (2034 objetos, 278 MB) |
| 7. Security groups | `proto2-sg-alb` (`sg-06c2cf301fb1fdb9b`), `proto2-sg-app` (`sg-08c0c7801bc208a53`), `proto2-sg-worker` (`sg-0cf3cbd4c92f10d5c`), `proto1-sg-web` (`sg-09b1318a081965dfc`), `proto1-sg-db` (`sg-035eab28e4158d2d8`) |
| 8. Rede | `proto1-s3-endpoint` (`vpce-017bafa392c655d53`), quatro subnets, três route tables, `proto1-igw` (`igw-032cab57d8414bfdf`), `proto1-vpc` (`vpc-0e3944afb658f063f`). Os dois Elastic IPs do ALB já tinham sido liberados pela AWS |
| 9. Parâmetros | 8 em `/proto1/` e 13 em `/proto2/` |
| 10. IAM e CloudWatch | `proto1-ec2-role`, `proto2-app-role`, `proto2-worker-role` e os instance profiles; log groups `/proto2/app` e `/proto2/worker`. Os alarmes já não existiam quando o script chegou aqui |

Apagados em 29/12/2026, depois da conferência de custo (passo 11): `proto1-budget` e `proto2-budget`.

## 7. Verificação

### 7.1 Teste do script fora da AWS

Sem acesso à conta fora do CloudShell, o fluxo do dry-run foi testado com um `aws` falso que devolve um recurso de cada tipo. O script percorreu os 11 passos, imprimiu cada comando como `[dry-run]` e terminou com "Nada foi apagado"; o log do `aws` falso não registrou nenhuma chamada de exclusão. Isso valida a lógica do bash (laços, recursos ausentes, `set -e`), não as respostas reais da AWS.

### 7.2 Inventário por tag depois da execução

```bash
aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=proto1,proto2 --query 'length(ResourceTagMappingList)'
aws resourcegroupstaggingapi get-resources --region us-east-1 --tag-filters Key=Project,Values=proto1,proto2 --query 'length(ResourceTagMappingList)'
```

Esperado: `0` na `us-east-2` (aceite da #26). A consulta na `us-east-1` é bloqueada pela SCP da conta (seção 10); no lugar dela, `aws cloudfront list-distributions` confirma que não há mais distribuições.

Resultado em 26/12, às 16:25: a API de tags ainda listava 5 recursos, já apagados segundo a API do EC2:

| Listado pela API de tags | Estado real no EC2 |
|---|---|
| `i-05331dca592f6a9c8`, `i-0aef26cfc5b4bbb7f` | `terminated` |
| `vol-092eda23658a178c5`, `vol-0e402bc3f8b4f7395` | `InvalidVolume.NotFound` |
| `vpce-017bafa392c655d53` | `InvalidVpcEndpointId.NotFound` |

Também foram consultados, sem nenhum recurso restante do projeto: CloudFront, Auto Scaling, launch templates, ALB, SQS, RDS (com snapshots e backups), S3, Elastic IPs, interfaces de rede, security groups, VPC, Parameter Store, IAM, alarmes e log groups. Sobraram só a VPC padrão da conta e os dois budgets.

**Resultado final:** na consulta de 27/12, às 21:59, a API de tags devolveu `0` recursos com `Project=proto1` ou `Project=proto2`. Na última consulta de 26/12, às 20:47, ela ainda listava dois já apagados: a `proto1-app` e o endpoint S3.

### 7.3 Custos e conferência de 48 h

Custo bruto por serviço (Cost Explorer, créditos excluídos), consultado em 29/12:

| Serviço | Novembro | Dezembro (até 29/12) |
|---|---|---|
| RDS | US$ 7,42 | US$ 11,84 |
| EC2 (instâncias) | US$ 4,04 | US$ 10,44 |
| Elastic Load Balancing | — | US$ 10,20 |
| VPC | US$ 1,94 | US$ 7,28 |
| EC2 (outros) | US$ 0,87 | US$ 2,11 |
| S3 | — | US$ 0,02 |
| Cost Explorer (consultas à API) | — | US$ 0,03 |
| **Total** | **US$ 14,27** | **US$ 41,93** |

O `proto2-budget` (US$ 40 por mês) foi ultrapassado em dezembro: a aplicação ficou no ar depois da entrega, a cerca de US$ 1,82 por dia, até o teardown.

Custo por dia depois da execução:

| Dia | Gasto bruto | Origem |
|---|---|---|
| 26/12 | US$ 1,47 | dia do teardown |
| 27/12 | US$ 0,02 | `RDS:ChargedBackupUsage`: acerto final dos backups do `proto1-db`, já apagados |
| 28/12 | US$ 0,01 | consulta à API do Cost Explorer |
| 29/12 (até 15:36) | US$ 0,00 | — |

Nenhum recurso do projeto continua cobrando. Os valores são estimativas da AWS até o fechamento da fatura; as consultas de 29/12 ao Cost Explorer (US$ 0,01 cada) ainda podem aparecer.

| Período | Gasto bruto | Observação |
|---|---|---|
| Sprint 1 (até 24/11) | US$ 8,97 | |
| Sprint 2 (25/11 a 09/12) | US$ 16,49 | |
| Da entrega ao teardown (10/12 a 26/12) | US$ 30,71 | |
| Depois do teardown (27/12 a 29/12) | US$ 0,03 | backup residual e consultas de custo; nenhum recurso ativo |

## 8. Como conectar / integrar

Não se aplica: depois do teardown não há o que integrar. Para recriar o ambiente, os scripts `01` a `19` continuam no repositório, na ordem da ARQUITETURA §8; os IDs mudam e os endereços públicos (CloudFront) também.

## 9. Custos

O teardown em si é gratuito. Durante a execução, a CloudFront e o RDS continuam cobrando pelo tempo até sumirem (minutos). Depois dele, o único custo possível é de algo fora do inventário; por isso os budgets ficam até a conferência de 48 h.

## 10. Problemas encontrados e soluções

| Problema | Solução |
|---|---|
| `DependencyViolation` ao apagar SG, subnet ou VPC | Interfaces de rede do ALB ou do RDS ainda existem: o script tenta de novo a cada 20 s (até 5 min). Se persistir, `aws ec2 describe-network-interfaces --filters Name=vpc-id,Values=<vpc>` mostra quem ainda usa a VPC |
| Bucket com versionamento | O script para antes de apagar. Esvaziar as versões com `aws s3api delete-objects` (lista de `list-object-versions`) ou pelo console (*Empty*), e rodar o `--yes` de novo |
| `delete-budget` com `AccessDenied` | Membros da Equipe não acessam faturamento: o proprietário apaga em Billing → Budgets |
| Dry-run real (09/12): `AccessDeniedException` em `tag:GetResources` na `us-east-1`, por *explicit deny* de uma SCP da organização | A nova experiência da AWS restringe regiões por SCP. O inventário da CloudFront passou a usar `cloudfront list-distributions` + `list-tags-for-resource` |
| Dry-run real (09/12): a `proto2-cdn-poc` apareceu com `Enabled=Deployed` | A distribuição foi criada pelo console sem comentário, e o `read` do bash junta campos vazios do `--output text`: o estado era lido na coluna errada, e o `--yes` não a desabilitaria antes de apagar. O estado passou a ser lido em JSON com `jq` |
| Dry-run real (09/12): contagem de parâmetros em `/proto2/` impressa como "10" e "3" | A AWS CLI aplica o `--query length(...)` a cada página. A contagem passou a ser feita sobre os nomes (13). A exclusão já pegava os 13 |
| Dry-run real (15/12): os dois Elastic IPs sem nome estão nas interfaces `ELB app/proto2-alb/...`, e um deles mudou desde 09/12 (`77.112.239.4` → `3.137.129.78`) | Confirma a suspeita do report 18: são do ALB, que troca de endereço quando troca de nó. Um `disassociate-address` seria recusado; o passo 8 espera a interface sumir. Se o endereço continuar associado por 10 min, o script para e mostra a associação |
| Inventário final ainda lista recursos apagados | A API de tags demora para atualizar: na execução de 26/12 levou mais de 4 h. Foram as duas instâncias, os dois volumes e o endpoint S3. Consultar o recurso na API do próprio serviço e repetir o inventário depois |
| Execução (26/12): `ResourceInUse` ao apagar o `proto2-tg-app` logo depois do ALB | O listener ainda constava como ativo. O `retry` do script resolveu na segunda tentativa, 20 s depois |
| Execução fora do CloudShell, no Git Bash do Windows | A AWS CLI devolve as linhas com CRLF, o Git Bash converte `/proto1` em caminho do Windows e o `jq` não vem instalado. Solução: remover o `\r` da saída do `aws`, exportar `MSYS_NO_PATHCONV=1` e fornecer um `jq`. O script não mudou; no CloudShell nada disso é necessário |

## 11. Como desfazer

Não há como desfazer: dados do RDS e dos buckets são apagados sem snapshot. Para recriar, rodar os scripts `01` a `19` (seção 8).

## 12. Referências

- Excluir uma distribuição CloudFront: https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/HowToDeleteDistribution.html
- Excluir um Auto Scaling group: https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-process-shutdown.html
- Excluir um Application Load Balancer: https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-delete.html
- Excluir uma instância do RDS: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_DeleteInstance.html
- Excluir um bucket do S3: https://docs.aws.amazon.com/AmazonS3/latest/userguide/delete-bucket.html
- Excluir uma VPC: https://docs.aws.amazon.com/vpc/latest/userguide/delete-vpc.html
- Resource Groups Tagging API: https://docs.aws.amazon.com/resourcegroupstagging/latest/APIReference/API_GetResources.html
