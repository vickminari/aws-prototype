# Roteiro da apresentação: 2º protótipo (SGM)

| Campo | Valor |
|---|---|
| Issue | #91 |
| Data | 09/12/2026, 14h |
| Duração | ~30 min |
| Formato | Sem slides (ADR-018): aplicação em produção, diagrama, console da AWS, GitHub e código |
| Endereço | <https://d650hdzjflpz8.cloudfront.net> |
| Diagrama | [PNG](arquitetura_sprint2.drawio.png), [PDF](arquitetura_sprint2.drawio.pdf) e o editável [`arquitetura_sprint2.drawio`](arquitetura_sprint2.drawio) (abre no [diagrams.net](https://app.diagrams.net/)) |

![Arquitetura do SGM na AWS: o caminho de uma requisição numerado de 1 a 9](arquitetura_sprint2.drawio.png)

Mesma ideia da sprint 1 ([roteiro](roteiro.md)): primeiro mostrar que funciona, depois onde roda e como foi feito. Todos participam; o nome em cada parte indica quem conduz, seguindo quem fez aquela parte.

## Sumário

1. [Preparação](#1-preparação)
2. [Visão geral](#2-visão-geral)
3. [Abertura](#3-abertura)
4. [Demo ao vivo](#4-demo-ao-vivo)
5. [AWS no console](#5-aws-no-console)
6. [Escala sob carga](#6-escala-sob-carga)
7. [Código](#7-código)
8. [Contribuições](#8-contribuições)
9. [Plano B](#9-plano-b)

## 1. Preparação

### Antes das 14h

- [ ] `dev → main` com a correção do SVG (#131) e deploy pelo `18_deploy.sh` com o SHA novo da `main` ([report 18](../aws/report_18_deploy_proto2.md)). Conferir: `aws ssm get-parameter --name /proto2/prod/IMAGE_TAG --query Parameter.Value --output text`.
- [ ] RDS `proto1-db` em `available` (RDS → Databases).
- [ ] App com 1 instância saudável: `https://d650hdzjflpz8.cloudfront.net/api/health` → `{"status":"ok","db":"ok"}`. A ação `proto2-app-manha` já deixa o mínimo em 1 às 07:00.
- [ ] Worker ligado: a ação agendada `proto2-worker-apresentacao-inicio` deixa o mínimo do `proto2-asg-worker` em 1 das 08:00 às 22:00 de hoje (report 17). Assim o vídeo da demo não espera a partida a frio de ~3–4 min.
- [ ] Não executar o teardown (#26) antes da nota.
- [ ] Mídias de exemplo à mão, todas pequenas: uma imagem JPG, um SVG, um MP3, um **vídeo curto (até 1 min)** e um arquivo acima de 100 MB, para mostrar a recusa.
- [ ] Uma conta de demonstração já criada e com alguns arquivos (para a pesquisa ter o que achar).

### Abas abertas, nesta ordem

1. Diagrama em tela cheia ([PNG](arquitetura_sprint2.drawio.png) ou [PDF](arquitetura_sprint2.drawio.pdf)) e a [ARQUITETURA §1.2](../ARQUITETURA.md#12-requisitos-do-2º-protótipo-ers-do-sgm--solução) (requisito → solução).
2. Aplicação numa **janela anônima**.
3. Console AWS (`us-east-2`): CloudFront, EC2 (Load Balancers, Auto Scaling Groups), SQS, S3, RDS, CloudWatch.
4. [TESTES.md](../TESTES.md#teste-de-carga-issue-88) com o gráfico da rampa.
5. Editor com os arquivos da seção 7 e terminal no repositório.
6. GitHub: *Insights → Contributors*, issues fechadas e PRs.

### O que nunca aparece na tela

- Valores do Parameter Store (não clicar em *Show decrypted value*), principalmente o `ORIGIN_VERIFY_SECRET`.
- DevTools com cookies ou com URLs pré-assinadas do S3 (têm assinatura).
- Senhas digitadas em campo visível.

## 2. Visão geral

| # | Bloco | Tempo | O que mostra |
|---|---|---|---|
| 1 | Abertura | 3 min | O que a ERS pedia e o diagrama da arquitetura |
| 2 | Demo ao vivo | 10 min | Upload dos três tipos, cota, pesquisa, visualização, vídeo com troca de qualidade |
| 3 | AWS no console | 8 min | Os recursos na ordem de uma requisição: CloudFront → ALB → ASG → SQS → workers → S3/RDS |
| 4 | Escala sob carga | 3 min | O teste de carga: o que quebrou, como foi corrigido e o grupo indo de 1 a 3 instâncias |
| 5 | Código | 4 min | Camadas, upload direto ao S3, worker e TDD |
| 6 | Contribuições | 2 min | O que cada membro fez |

## 3. Abertura

**Conduz: José Victor.**

| Mostrar | Dizer |
|---|---|
| [ARQUITETURA §1.2](../ARQUITETURA.md#12-requisitos-do-2º-protótipo-ers-do-sgm--solução) | O SGM é um "Google Drive" de imagens, áudios e vídeos. Cada requisito da ERS tem a solução e a issue ao lado. Os tempos "aceitáveis" viraram RNFs mensuráveis (§1.3) |
| Diagrama ([PNG](arquitetura_sprint2.drawio.png)) | Seguir os números ① a ⑨: HTTPS na CloudFront, ALB que só aceita a CloudFront, app em Auto Scaling, banco sem internet, upload direto ao S3, fila para vídeo e áudio, workers que escalam pela fila, CloudWatch mandando escalar |
| Lista de issues e milestones no GitHub | Como trabalhamos: uma issue = uma branch = um PR revisado; `dev` para integrar e `main` para produção; cada recurso da AWS com report e script |

## 4. Demo ao vivo

Janela anônima, conta de demonstração. Quem construiu a tela narra.

| # | Quem | Ação | O que deve aparecer | Requisito |
|---|---|---|---|---|
| 1 | Thalys | Entrar e abrir o **Meu Drive** | Grade com miniaturas, barra de cota no menu | RF-4.1 |
| 2 | Jailson | **Novo** → enviar a imagem JPG, arrastando para a página | Barra de progresso; a imagem aparece pronta, com miniatura | RF-2.1, RF-2.6 |
| 3 | Pedro | Enviar o SVG e o MP3 | SVG aceito (#131); o áudio aparece como "Processando" e depois pronto | RF-2.1 |
| 4 | Pedro | Tentar o arquivo acima de 100 MB | Recusado antes de enviar, com a mensagem do limite | RNF-10 |
| 5 | Jailson | Enviar o **vídeo curto** | "Processando"; o worker gera as versões em cerca de 1 min (seguir com o passo 6 enquanto isso) | RF-2.8 a RF-2.10 |
| 6 | Gabriel | Pesquisar por uma palavra do nome; filtrar por tipo; combinar os dois | Resultados sem diferenciar acento e maiúsculas | RF-3, RF-4.2, RF-4.3 |
| 7 | Thalys | Abrir a imagem | Prévia e propriedades: dimensões, DPI, EXIF | RF-5, propriedades da imagem |
| 8 | Gabriel | Editar nome, descrição e tags; salvar e pesquisar pela tag nova | Encontrado pela tag | RF-2.4 |
| 9 | Jailson | Abrir o vídeo pronto e trocar 1080p → 480p no meio da reprodução | Continua do mesmo ponto na outra qualidade | RF-2.11 |
| 10 | Gabriel | Excluir um arquivo | Some da grade e a barra de cota diminui | RF-2.5 |

Deixar a sessão aberta: no bloco seguinte o Pedro mostra os arquivos enviados no S3.

## 5. AWS no console

Na ordem de uma requisição, de fora para dentro, apontando no diagrama antes de abrir o console. Cada um cita o próprio report, sem abri-lo.

| Ordem | Quem | Onde clicar | O que apontar | Report |
|---|---|---|---|---|
| ① CloudFront | Gabriel | CloudFront → `proto2-cdn` → Origins e Behaviors | HTTPS sem domínio próprio; origem é o ALB com o header secreto; `/api/*` sem cache, `/assets/*` com cache | [15](../aws/report_15_cloudfront.md) |
| ② ALB | Thalys | EC2 → Load Balancers → `proto2-alb` → Listeners and rules; Security Groups → `proto2-sg-alb` | Regra do header `X-Origin-Verify` → target group; sem o header, 403. SG aceita só a prefix list da CloudFront | [13](../aws/report_13_security_groups_proto2.md), [14](../aws/report_14_alb.md) |
| ③ ASG do app | Jailson | EC2 → Auto Scaling Groups → `proto2-asg-app` → Automatic scaling e Activity | Mínimo 1, máximo 3; três políticas (CPU, memória e requisições); no histórico, as instâncias criadas no teste de carga | [16](../aws/report_16_asg_app.md), [19](../aws/report_19_app_resiliencia.md) |
| Deploy | Jailson | Parameter Store → `/proto2/prod/IMAGE_TAG` (só o nome e a versão) | O deploy grava o SHA e troca as instâncias por *instance refresh*, sem tirar o site do ar (380 de 380 respostas 200) | [18](../aws/report_18_deploy_proto2.md) |
| ⑥ SQS | Gabriel | SQS → `proto2-media-jobs` → Monitoring | Fila de jobs de vídeo e áudio e a DLQ para jobs que falharam 3 vezes; o pico da mensagem do vídeo da demo | [11](../aws/report_11_sqs.md) |
| ⑦ Workers | José Victor | EC2 → Auto Scaling Groups → `proto2-asg-worker` | Escala pelo tamanho da fila, de 0 a 3; hoje com mínimo 1 por ação agendada; por que não pela CPU (um vídeo já usa 100%) | [17](../aws/report_17_asg_worker.md) |
| ⑤⑧ S3 | Pedro | S3 → `proto2-media-grupob31641132` → Permissions e Objects → `users/` | *Block all public access*; os arquivos da demo em `users/<id>/videos/<arquivo>/` com `original`, `thumb.jpg`, `1080p.mp4`, `720p.mp4`, `480p.mp4`; CORS só com a CloudFront | [10](../aws/report_10_s3_media.md), [12](../aws/report_12_iam_ssm.md) |
| ④ RDS | José Victor | RDS → `proto1-db` → Connectivity & security | O banco da sprint 1, numa subnet privada; o SG aceita só o app e o worker | [04](../aws/report_04_rds.md), [13](../aws/report_13_security_groups_proto2.md) |

## 6. Escala sob carga

**Conduz: Thalys (teste de carga) e José Victor (correção).** Na tela, o gráfico da rampa no [TESTES.md](../TESTES.md#teste-de-carga-issue-88).

1. Com 20 usuários simultâneos: p95 de 90 ms na listagem e 49 ms no início do upload, sem falhas (RNF-01 e RNF-02).
2. Rampa até 300 usuários, **antes**: a API travou com a CPU baixa, o health check falhou e o ASG **trocou** a instância três vezes, sem nunca acrescentar outra (89% de falhas).
3. Causa e correção: deadlock entre o threadpool da API e o pool do banco (#129, ADR-038); health check mais tolerante, escala também por requisições e 2 processos da API por instância (#130, report 19).
4. A mesma rampa, **depois**: 0 falhas, e o grupo foi de 1 a 2 (alarme de CPU) e a 3 (alarme de requisições) e voltou a 1 sozinho (RNF-05). O RNF-06 (workers de 0 a 1 em menos de 5 min) está medido no report 17.

## 7. Código

Arquivos curtos, já abertos. Cada um mostra um trecho e diz por que está ali.

| Quem | O que mostrar | Dizer |
|---|---|---|
| Pedro | [`upload_service.py`](../../backend/app/services/upload_service.py) (`init_upload` e `complete_upload`) e [`quota_service.py`](../../backend/app/services/quota_service.py) (`reserve`) | Upload em 3 passos: a API reserva a cota num único `UPDATE` e devolve um formulário assinado; o arquivo vai direto ao S3; no `complete`, o tipo real é conferido pelos primeiros bytes |
| Gabriel | [`worker/runner.py`](../../backend/app/worker/runner.py) (`handle`) | O worker é fino como um controller: lê a mensagem, chama um service, apaga a mensagem; em erro, a mensagem volta e na 3ª falha vai para a DLQ; `SIGTERM` devolve o job em andamento |
| José Victor | [`processing/video.py`](../../backend/app/services/processing/video.py) (`process_video`) | Função pura: recebe um caminho e devolve propriedades, miniatura e versões, sem S3 nem banco; por isso é testada com vídeos gerados pelo próprio teste (`ffmpeg -f lavfi`) |
| Jailson | [`VideoPlayer.tsx`](../../frontend/src/components/file/VideoPlayer.tsx) | Troca de qualidade guardando o ponto do vídeo; o upload ao S3 usa um axios separado, sem cookie nem CSRF ([`mediaService.ts`](../../frontend/src/services/mediaService.ts)) |
| Thalys | [`backend/tests/load/locustfile.py`](../../backend/tests/load/locustfile.py) | O cenário do teste de carga: login, listar, pesquisar, abrir e iniciar upload |

TDD no terminal, com `test` antes de `feat` e `refactor`:

```bash
git log --oneline --no-merges --reverse --grep="(#73)"
```

CI: aba **Actions** com os jobs Backend (775 testes, 97% de cobertura) e Frontend (107 testes), e o `images.yml` com o smoke test das imagens antes de publicar no GHCR.

## 8. Contribuições

Na tela: GitHub → *Insights → Contributors* e a tabela abaixo. Cada um fala em uma frase o que fez e uma lição.

Dados da sprint 2 (26/11 a 09/12) na `dev`, antes do merge desta issue. Commits sem merges, somando os dois emails de quem commitou de duas máquinas.

| Membro | Frentes | Issues | PRs | Commits |
|---|---|---|---|---|
| José Victor (@vickminari) | Planejamento e ARQUITETURA v2, custos, modelo de dados e contratos, vídeo e áudio, Auto Scaling dos workers, smoke test das imagens, correções sob carga, README e apresentação | #62, #63, #64, #73, #74, #86, #107, #129, #130, #90, #91 | #92, #93, #94, #98, #99, #108, #111, #122, #126, #132, #133, #135, #137 | 55 |
| Gabriel Lopes (@G4brielLB) | Listagem, pesquisa, edição e exclusão, fila, worker, SQS, CloudFront, teardown | #70, #71, #72, #80, #84, #26 | #100, #105, #109, #110, #114, #119, #120 | 33 |
| Pedro Emanuel (@PedroEmanuelMoreiraCarvalho) | Storage v2 com POST pré-assinado, imagens, upload com cota, bucket de mídia, roles e parâmetros, testes e validação em produção, correção do SVG | #67, #68, #69, #79, #81, #89, #131 | #95, #96, #97, #106, #115, #134, #136 | 20 |
| Thalys Yago (@ThalysYago) | Meu Drive, visualização, security groups, ALB, teste de carga | #75, #77, #82, #83, #88 | #103, #104, #113, #118, #138 | 26 |
| Jailson Zarur (@jailsonzarur) | Imagens no GHCR, camada de mídia e layout, upload, player de vídeo, Auto Scaling do app, deploy e cutover | #65, #66, #76, #78, #85, #87 | #101, #102, #116, #117, #121, #123, #124, #125, #127, #128 | 40 |

Para regenerar:

```bash
git shortlog -sne --no-merges --since=2026-11-26 origin/dev
gh issue list --state all --assignee <login>
gh pr list --state merged --author <login>
```

## 9. Plano B

| Problema | Plano B |
|---|---|
| Site fora do ar ou `503` | Conferir o RDS e o `proto2-asg-app` (instância saudável no target group); enquanto isso, seguir pelo diagrama e pelos prints do [checklist de validação](../checklist_validacao.md) |
| Vídeo demora a ficar pronto | Seguir a demo e voltar a ele no fim; mostrar um vídeo já processado da conta de demonstração |
| Internet ruim | Prints dos reports em `docs/aws/img/` e do checklist (`docs/aws/img/report_89/`) |
| Console AWS sem acesso | Prints dos reports 14 a 19 (ALB, CloudFront, ASGs, deploy) |
| Diagrama não abre | [PDF do diagrama](arquitetura_sprint2.drawio.pdf) salvo no computador ou o diagrama Mermaid do [README](../../README.md#arquitetura) e da [ARQUITETURA §2.1](../ARQUITETURA.md#21-diagrama-da-infraestrutura-sprint-2-em-produção) |
