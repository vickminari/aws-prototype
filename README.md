# Sistema de Gerenciamento Multimídia (SGM) na AWS

[![CI](https://github.com/vickminari/aws-prototype/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/vickminari/aws-prototype/actions/workflows/ci.yml)
[![Imagens](https://github.com/vickminari/aws-prototype/actions/workflows/images.yml/badge.svg?branch=main)](https://github.com/vickminari/aws-prototype/actions/workflows/images.yml)

Protótipos da disciplina **Tópicos em Engenharia de Software (Engenharia de Software aplicada à AWS)** — UFPI.

O SGM é um "drive" na nuvem: cada usuário envia, organiza, pesquisa e reproduz as **próprias** imagens, áudios e vídeos, com cota de 100 MB. As propriedades de cada arquivo são extraídas automaticamente (dimensões e EXIF das imagens; duração, codecs e taxas de áudio e vídeo), as imagens e os vídeos ganham miniatura e os vídeos ganham versões 1080p, 720p e 480p, escolhidas no player.

Na AWS, a aplicação roda atrás da **CloudFront** (HTTPS) e de um **Application Load Balancer**, num **Auto Scaling group** que escala por CPU, por memória e pelo número de requisições. O processamento de áudio e vídeo vai para uma **fila SQS**, consumida por **workers** com Auto Scaling próprio, que sobe de 0 instância conforme o tamanho da fila. Os arquivos ficam num bucket **S3** privado e os dados no **RDS PostgreSQL**.

**Produção:** encerrada em 26/12/2026, depois do fim da disciplina ([report 08](docs/aws/report_08_teardown.md), #26). O endereço <https://d650hdzjflpz8.cloudfront.net> (região `us-east-2`) não responde mais.

| Sprint | Período | Entrega |
|---|---|---|
| 1 — Protótipo 1 | até 16/11/2026 | Cadastro, login e logout, dashboard, perfil com foto no S3; EC2 + Elastic IP + RDS numa VPC própria, HTTPS com Let's Encrypt |
| 2 — Protótipo 2 (SGM) | 26/11 a 09/12/2026 | Upload, processamento, listagem, pesquisa e visualização de mídia; CloudFront, ALB, Auto Scaling do app e dos workers, SQS, deploy por instance refresh |

O protótipo 1 continua dentro do SGM (cadastro, login e perfil não mudaram de comportamento). A EC2 da sprint 1 foi desligada no cutover (#87, [report 18](docs/aws/report_18_deploy_proto2.md)).

## Sumário

- [Funcionalidades](#funcionalidades)
- [Arquitetura](#arquitetura)
- [Stack](#stack)
- [Como rodar localmente](#como-rodar-localmente)
- [Como rodar os testes](#como-rodar-os-testes)
- [Deploy na AWS](#deploy-na-aws)
- [Reports da AWS](#reports-da-aws)
- [Documentação](#documentação)
- [Equipe e responsabilidades](#equipe-e-responsabilidades)

## Funcionalidades

| Área | O que faz |
|---|---|
| Conta | Cadastro (nome, username, email, senha forte, descrição), login por username **ou** email, logout com revogação do token, perfil com foto, troca de senha |
| Upload | Botão **Novo** ou arrastar e soltar, vários arquivos em fila, barra de progresso; o navegador envia **direto ao S3** por POST pré-assinado (3 passos: iniciar, enviar, concluir) |
| Formatos | Imagens JPEG, PNG, GIF, SVG e WebP; áudios MP3, WAV, OGG e FLAC; vídeos MP4, AVI, MOV e WebM. O tipo real é conferido pelo conteúdo do arquivo (magic bytes), não pela extensão |
| Cota | 100 MB por usuário, reservada no início do upload; barra de uso no menu; arquivo que não cabe é recusado com o espaço livre na mensagem |
| Imagens | Miniatura e propriedades (dimensões, profundidade de cor, DPI, EXIF com câmera, exposição, data e GPS) geradas na conclusão do upload |
| Vídeos | No worker, com FFmpeg: duração, resolução, fps, codecs e taxa de bits, miniatura do 1º quadro e versões 1080p, 720p e 480p (sem aumentar a resolução original) |
| Áudios | No worker, com ffprobe: duração, taxa de bits, taxa de amostragem e canais |
| Meu Drive | Grade com miniatura, filtros por tipo, pesquisa por palavra-chave no nome, na descrição e nas tags (sem diferenciar acento e maiúsculas), ordenação e selo de "Processando" ou "Falhou" |
| Visualização | Prévia conforme o tipo (`<img>`, `<audio>`, player de vídeo com **seleção de qualidade**, padrão 1080p), painel de propriedades, edição de nome, descrição, tags e gênero, download e exclusão (que devolve a cota) |
| Segurança | Bucket privado com URLs pré-assinadas de até 1 h; arquivo de outro usuário responde 404; senhas com Argon2id; JWT em cookie `HttpOnly` com proteção CSRF; ALB alcançável só pela CloudFront (prefix list + header secreto); RDS em subnet privada |
| Interface | Responsiva (celular ao desktop), tema claro e escuro, estados de carregando, vazio e erro |

Requisitos, regras de negócio e RNFs mensuráveis: [`docs/REQUISITOS.md`](docs/REQUISITOS.md).

## Arquitetura

```mermaid
flowchart LR
    U["Navegador"] -- "HTTPS" --> CF["CloudFront proto2-cdn<br/>d650hdzjflpz8.cloudfront.net"]
    U -- "POST e GET pré-assinados" --> S3

    subgraph VPC["VPC proto1-vpc 10.0.0.0/16 — us-east-2"]
      ALB["ALB proto2-alb<br/>só aceita a CloudFront"]
      subgraph APP["ASG proto2-asg-app (1 a 3, CPU, RAM ou requisições)"]
        WEB["Nginx: React + proxy /api"] --> API["FastAPI"]
      end
      subgraph WK["ASG proto2-asg-worker (0 a 3, pela fila)"]
        W["worker: FFmpeg / ffprobe"]
      end
      RDS[("RDS PostgreSQL<br/>subnets privadas")]
    end

    S3[("S3 proto2-media<br/>privado, users/uid/...")]
    SQS[["SQS proto2-media-jobs<br/>+ DLQ"]]

    CF -- "HTTP + X-Origin-Verify" --> ALB --> WEB
    API --> RDS
    API -- "presign, miniatura de imagem" --> S3
    API -- "job de áudio/vídeo" --> SQS
    W -- "long polling" --> SQS
    W --> S3
    W --> RDS
```

O diagrama completo (subnets, security groups, roles, Parameter Store, CloudWatch, GHCR), os fluxos do upload em 3 passos, do processamento de vídeo e do deploy estão na [§2 da ARQUITETURA.md](docs/ARQUITETURA.md#2-visão-geral-da-arquitetura).

O backend segue **MVC + Service** ([§5.2](docs/ARQUITETURA.md#52-camadas-e-responsabilidades)): schemas Pydantic (View), controllers finos, services com as regras de negócio e models SQLAlchemy. O **worker** é um ponto de entrada fino como um controller: lê a mensagem da fila, chama um service e confirma ou devolve a mensagem. Os services de processamento (`services/processing/`) são puros: recebem um caminho de arquivo e devolvem os dados extraídos e os arquivos gerados, sem acessar S3, SQS ou banco. Frontend e API ficam na mesma origem: o Nginx serve o React e encaminha `/api/` para a API, sem CORS.

## Stack

| Camada | Tecnologia |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Alembic, Pydantic v2, PyJWT, Argon2 (pwdlib), boto3, Pillow, filetype, defusedxml |
| Worker | Mesma base do backend + **FFmpeg/ffprobe**, consumindo a fila por long polling |
| Frontend | React 19, TypeScript, Vite, React Router 7, Tailwind CSS 4, React Hook Form + Zod, Axios, Sonner |
| Banco | PostgreSQL 16 (Amazon RDS); SQLite em memória nos testes |
| Fila | Amazon SQS + DLQ; ElasticMQ no desenvolvimento local; implementação em memória nos testes |
| Infraestrutura | AWS `us-east-2`: CloudFront, ALB, EC2 Auto Scaling (launch templates, target tracking e step scaling), SQS, S3 + VPC endpoint, RDS, IAM roles, Parameter Store, Session Manager, CloudWatch (Agent, alarmes e Logs), Budgets |
| Entrega | GitHub Actions publica as imagens `api`, `worker` e `web` no GHCR com tag = SHA; deploy por *instance refresh* dos dois ASGs |
| Qualidade | pytest + cobertura, moto (S3 e SQS falsos), ruff, Vitest + Testing Library, ESLint, Prettier, smoke test das imagens |

## Como rodar localmente

Pré-requisitos: **Docker** (com Compose) e **Node 22**. Python 3.12 só é necessário para rodar o backend fora do Docker.

```bash
git clone https://github.com/vickminari/aws-prototype.git
cd aws-prototype
```

1. **Backend completo** (PostgreSQL, API, fila e worker), na raiz do repositório:

   ```bash
   docker compose up --build
   ```

   Sobem quatro serviços: `db` (PostgreSQL 16), `api` (FastAPI com hot reload), `elasticmq` (fila compatível com o SQS, com a `proto2-media-jobs` e a DLQ de [`infra/dev/elasticmq.conf`](infra/dev/elasticmq.conf)) e `worker` (FFmpeg). API em <http://localhost:8000/api/health> e Swagger em <http://localhost:8000/api/docs>. As migrações rodam ao subir a API. Nenhum `.env` é necessário: os valores de desenvolvimento já funcionam (veja [`backend/.env.example`](backend/.env.example)).

2. **Frontend**, em outro terminal:

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

   Abra <http://localhost:5173>. O Vite encaminha `/api` para a API na porta 8000.

Em desenvolvimento os arquivos ficam no volume `media`, compartilhado pela API e pelo worker (`STORAGE_BACKEND=local`): o "POST pré-assinado" vai para a rota `/api/files/_local-upload`, que simula o S3 com um token assinado. Assim o fluxo inteiro (upload, fila, worker, versões de vídeo) roda sem AWS. Depois de mudar o código do worker: `docker compose up -d --build worker`. Detalhes, como rodar a API sem Docker, inspecionar a fila e criar migrações: [backend/README.md](backend/README.md) e [frontend/README.md](frontend/README.md).

## Como rodar os testes

```bash
cd backend
uv sync --extra dev             # ou: pip install -e ".[dev]"
pytest --cov=app                # testes + cobertura (mínimo exigido: 70%)
ruff check . && ruff format --check .
```

```bash
cd frontend
npm ci
npm run test -- --run           # Vitest
npm run lint && npm run format:check && npm run build
```

Os testes do backend não precisam de PostgreSQL nem de AWS: usam SQLite em memória, `moto` para o S3 e o SQS e a fila em memória. As mídias de teste são geradas dentro dos próprios testes (Pillow e `ffmpeg -f lavfi`); os testes com FFmpeg de verdade são pulados se ele não estiver instalado. Resultado na `dev` em 2026-12-09: **backend com 775 testes e 97% de cobertura**; **frontend com 107 testes em 17 arquivos**.

O CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) roda os mesmos comandos em todo PR e em todo push na `main` e na `dev`, nos jobs **Backend** e **Frontend**. O backend foi feito com TDD: em cada funcionalidade, os commits `test(...)` vêm antes dos `feat(...)` ([§6](docs/ARQUITETURA.md#6-estratégia-de-testes-tdd-simplificado)). Estratégia por camada, rastreabilidade dos requisitos aos testes, teste de carga e validação em produção: [`docs/TESTES.md`](docs/TESTES.md). No teste de carga com Locust (#88, [`backend/tests/load/`](backend/tests/load/)), 20 usuários simultâneos tiveram p95 de 90 ms na listagem e 49 ms no início do upload, sem falhas, e uma rampa até 300 usuários levou o Auto Scaling do app de 1 a 3 instâncias sem nenhuma requisição com erro.

### Imagens Docker (GHCR)

Cada push na `main` ou na `dev` também roda o workflow [`images.yml`](.github/workflows/images.yml), que publica três imagens públicas no GitHub Container Registry (ADR-025). Antes de publicar, ele roda cada imagem e faz um smoke test ([`smoke-test.sh`](.github/scripts/smoke-test.sh), #107); se uma falhar, nenhuma é publicada. Nos PRs roda só o smoke test.

| Imagem | Origem |
|---|---|
| `ghcr.io/vickminari/aws-prototype-api` | `backend/Dockerfile`, target `api` |
| `ghcr.io/vickminari/aws-prototype-worker` | `backend/Dockerfile`, target `worker` (API + FFmpeg) |
| `ghcr.io/vickminari/aws-prototype-web` | `frontend/Dockerfile` (Nginx com o build do React) |

A tag é o **SHA completo do commit** (ex.: `ghcr.io/vickminari/aws-prototype-api:<sha>`); a tag `dev` ou `main` aponta para a última imagem da branch, só para consulta. O pull não precisa de login.

## Deploy na AWS

A infraestrutura foi criada com os scripts AWS CLI de [`infra/scripts/`](infra/scripts/) (executados no CloudShell, em ordem numérica) ou pelo console, sempre documentada nos reports abaixo. As instâncias dos dois ASGs sobem pelo user data ([`infra/ec2/`](infra/ec2/)): instalam Docker, geram o `.env` a partir do Parameter Store (`/proto2/prod/`) e rodam as imagens do GHCR com o [`docker-compose.app.yml`](docker-compose.app.yml) ou o [`docker-compose.worker.yml`](docker-compose.worker.yml). Nada é construído nas máquinas.

O deploy não é automático: um merge só publica as imagens com a tag = SHA do commit. Para colocar uma versão no ar, no **CloudShell**, na raiz do repositório:

```bash
export OWNER=SeuNome
IMAGE_TAG=<sha completo> bash infra/scripts/18_deploy.sh
```

O [`18_deploy.sh`](infra/scripts/18_deploy.sh) confere as imagens e as migrações, grava o SHA em `/proto2/prod/IMAGE_TAG` e troca as instâncias dos dois grupos por *instance refresh*, sem tirar o site do ar. Rollback é o mesmo comando com o SHA anterior. Para saber qual versão está no ar: `aws ssm get-parameter --name /proto2/prod/IMAGE_TAG --query Parameter.Value --output text`. Passo a passo e troubleshooting: [report 18](docs/aws/report_18_deploy_proto2.md).

Fora do horário de uso, ações agendadas deixam o app em 0 instância de madrugada e os workers em 0 quando a fila está vazia (ADR-032); o RDS é parado quando não há uso ([§13](docs/ARQUITETURA.md#13-custos-e-cuidados-com-a-conta)).

## Reports da AWS

Cada recurso tem um report com objetivo, decisões, passo a passo, script equivalente, verificação, custos, problemas encontrados e como desfazer ([template](docs/aws/TEMPLATE_report.md)). Nenhum report ou print contém senhas, chaves ou valores secretos do Parameter Store.

**Sprint 2 (SGM):**

| Report | Tema | Script | Issue | Responsável |
|---|---|---|---|---|
| [09](docs/aws/report_09_plano_custos_sprint2.md) | Plano gratuito, créditos e orçamento da sprint 2 | — (console) | #63 | José Victor |
| [10](docs/aws/report_10_s3_media.md) | Bucket de mídia (privado, CORS e lifecycle) | [`10_s3_media.sh`](infra/scripts/10_s3_media.sh) | #79 | Pedro Emanuel |
| [11](docs/aws/report_11_sqs.md) | Fila SQS de processamento e DLQ | [`11_sqs.sh`](infra/scripts/11_sqs.sh) | #80 | Gabriel Lopes |
| [12](docs/aws/report_12_iam_ssm.md) | Roles do app e do worker e parâmetros `/proto2` | [`12_iam_ssm.sh`](infra/scripts/12_iam_ssm.sh) | #81 | Pedro Emanuel |
| [13](docs/aws/report_13_security_groups_proto2.md) | Security groups da sprint 2 e acesso ao RDS | [`13_security_groups.sh`](infra/scripts/13_security_groups.sh) | #82 | Thalys Yago |
| [14](docs/aws/report_14_alb.md) | Application Load Balancer, target group e listener com header secreto | [`14_alb.sh`](infra/scripts/14_alb.sh) | #83 | Thalys Yago |
| [15](docs/aws/report_15_cloudfront.md) | CloudFront com HTTPS (PoC e versão final) | [`15_cloudfront.sh`](infra/scripts/15_cloudfront.sh) | #84 | Gabriel Lopes |
| [16](docs/aws/report_16_asg_app.md) | Launch template e Auto Scaling da aplicação (CPU e RAM) | [`16_asg_app.sh`](infra/scripts/16_asg_app.sh) | #85 | Jailson Zarur |
| [17](docs/aws/report_17_asg_worker.md) | Auto Scaling dos workers pela fila | [`17_asg_worker.sh`](infra/scripts/17_asg_worker.sh) | #86 | José Victor |
| [18](docs/aws/report_18_deploy_proto2.md) | Deploy por instance refresh e cutover da proto1 | [`18_deploy.sh`](infra/scripts/18_deploy.sh) | #87 | Jailson Zarur |
| [19](docs/aws/report_19_app_resiliencia.md) | Health check tolerante e escala por requisições no ASG do app | [`19_app_resiliencia.sh`](infra/scripts/19_app_resiliencia.sh) | #130 | José Victor |
| [08](docs/aws/report_08_teardown.md) | Teardown e custos (proto1 + proto2) | [`99_teardown.sh`](infra/scripts/99_teardown.sh) | #26 | Gabriel Lopes e José Victor |

**Sprint 1:**

| Report | Tema | Script | Issue | Responsável |
|---|---|---|---|---|
| [00](docs/aws/report_00_conta_equipe_custos.md) | Conta, equipe (AWS Settings) e orçamento | — (console) | #2 | José Victor |
| [01](docs/aws/report_01_vpc_rede.md) | VPC, subnets, Internet Gateway, tabelas de rotas e endpoint do S3 | [`01_vpc.sh`](infra/scripts/01_vpc.sh) | #17 | Gabriel Lopes |
| [02](docs/aws/report_02_security_groups.md) | Security groups | [`02_security_groups.sh`](infra/scripts/02_security_groups.sh) | #18 | Thalys Yago |
| [03](docs/aws/report_03_s3_iam_role.md) | Bucket S3 e IAM role da EC2 | [`03_s3_iam_role.sh`](infra/scripts/03_s3_iam_role.sh) | #19 | Pedro Emanuel |
| [04](docs/aws/report_04_rds.md) | RDS PostgreSQL | [`04_rds.sh`](infra/scripts/04_rds.sh) | #20 | José Victor |
| [05](docs/aws/report_05_ssm_parameters.md) | Segredos no Parameter Store | [`05_ssm_parameters.sh`](infra/scripts/05_ssm_parameters.sh) | #21 | Pedro Emanuel |
| [06](docs/aws/report_06_ec2_elastic_ip.md) | EC2, Elastic IP e Session Manager | [`06_ec2.sh`](infra/scripts/06_ec2.sh) | #22 | Jailson Zarur |
| [07](docs/aws/report_07_deploy.md) | Deploy em produção, HTTPS e atualização (aposentado no cutover) | `deploy.sh` (removido no cutover, #87) | #23 | Jailson Zarur |

A validação em produção está no [checklist de validação](docs/checklist_validacao.md): a sprint 1 na #24 e a sprint 2 na #89.

## Documentação

| Documento | Conteúdo |
|---|---|
| [ARQUITETURA.md](docs/ARQUITETURA.md) | Fonte da verdade: requisitos, diagramas, camadas, endpoints, modelo de dados, fila e worker, AWS, deploy, segurança, custos e as decisões (ADR-001 a ADR-037) |
| [REQUISITOS.md](docs/REQUISITOS.md) | Requisitos do SGM: funcionais, propriedades dos objetos, regras de negócio, não funcionais mensuráveis e rastreabilidade |
| [TESTES.md](docs/TESTES.md) | Estratégia de testes por camada, como executar, rastreabilidade requisito → teste e validação |
| [Checklist de validação](docs/checklist_validacao.md) | Testes manuais em produção das duas sprints, com evidências |
| [Decisão de autenticação](docs/DECISAO_AUTENTICACAO.md) | JWT em cookie `HttpOnly` com proteção CSRF (ADR-010) |
| [backend/README.md](backend/README.md) | Como rodar e testar a API e o worker, fila local, camadas, migrações e variáveis |
| [frontend/README.md](frontend/README.md) | Como rodar e testar o frontend, rotas, sessão, upload e tema |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Fluxo de git (`dev` e `main`), commits, TDD, tags da AWS e checklist do PR |
| [Apresentação da sprint 2](docs/apresentacao/roteiro_sprint2.md) | Roteiro, tabela de contribuições e diagrama didático da arquitetura na AWS ([PNG](docs/apresentacao/arquitetura_sprint2.drawio.png), [PDF](docs/apresentacao/arquitetura_sprint2.drawio.pdf) e [`.drawio`](docs/apresentacao/arquitetura_sprint2.drawio) editável) (#91) |
| [Apresentação da sprint 1](docs/apresentacao/roteiro.md) | Roteiro e tabela de contribuições da sprint 1 (#27) |
| [Swagger](https://d650hdzjflpz8.cloudfront.net/api/docs) | Documentação interativa da API (em produção; localmente em `/api/docs`) |
| [Issues](https://github.com/vickminari/aws-prototype/issues) e [milestones](https://github.com/vickminari/aws-prototype/milestones) | Tarefas, responsáveis, dependências e critérios de aceite |

## Equipe e responsabilidades

**Sprint 2 (SGM, issues #62 a #91 e #26):**

| Membro | Responsabilidades | Issues | GitHub |
|---|---|---|---|
| José Victor | Planejamento, requisitos e ARQUITETURA v2, custos (report 09), modelo de dados e contratos, processamento de vídeo e áudio, Auto Scaling dos workers, smoke test das imagens, correções sob carga (deadlock do pool e escala por requisições), README e apresentação | #62, #63, #64, #73, #74, #86, #107, #129, #130, #90, #91 | [@vickminari](https://github.com/vickminari) |
| Gabriel Lopes | Listagem, pesquisa, edição e exclusão, fila de processamento, worker, SQS, CloudFront, teardown | #70, #71, #72, #80, #84, #26 | [@G4brielLB](https://github.com/G4brielLB) |
| Pedro Emanuel | Storage v2 com POST pré-assinado, processamento de imagens, upload com cota, bucket de mídia, roles e parâmetros `/proto2`, documento de testes e validação em produção, correção do upload de SVG | #67, #68, #69, #79, #81, #89, #131 | [@PedroEmanuelMoreiraCarvalho](https://github.com/PedroEmanuelMoreiraCarvalho) |
| Thalys Yago | Página Meu Drive, visualização do arquivo, security groups da sprint 2, ALB, teste de carga | #75, #77, #82, #83, #88 | [@ThalysYago](https://github.com/ThalysYago) |
| Jailson Zarur | Imagens no GHCR, camada de mídia e layout do Drive, tela de upload, player de vídeo, Auto Scaling do app, deploy por instance refresh e cutover | #65, #66, #76, #78, #85, #87 | [@jailsonzarur](https://github.com/jailsonzarur) |

**Sprint 1 (autenticação e perfil, issues #1 a #53):**

| Membro | Responsabilidades | Issues |
|---|---|---|
| José Victor | Setup do repositório e governança, esqueleto do backend e banco, conta AWS e equipe, RDS, README e diagramas, apresentação | #1, #2, #3, #5, #20, #25, #27 |
| Gabriel Lopes | Autenticação (hash, JWT, registro, login, logout, cookie e CSRF), VPC e rede | #7, #8, #9, #17 |
| Pedro Emanuel | Perfil, troca de senha e upload de imagem, S3 e role da EC2, Parameter Store, validação em produção | #10, #11, #19, #21, #24 |
| Thalys Yago | Frontend base, camada de API e sessão, login, cadastro e perfil, security groups, modo escuro e transições | #4, #12, #13, #15, #18, #37, #53 |
| Jailson Zarur | CI, dashboard e logout, alteração de senha, EC2 e Elastic IP, deploy e HTTPS | #6, #14, #16, #22, #23 |

Cada issue foi feita numa branch própria e entrou na `dev` por PR revisado, com merge commit (sem squash), para preservar a autoria e a sequência dos commits; a `main` só recebe PRs `dev → main` com 2 aprovações (ADR-031). A tabela de contribuições detalhada de cada sprint fica no roteiro da apresentação ([sprint 1](docs/apresentacao/roteiro.md#tabela-de-contribuições), [sprint 2](docs/apresentacao/roteiro_sprint2.md#8-contribuições)).
