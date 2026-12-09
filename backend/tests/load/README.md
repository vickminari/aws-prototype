# Teste de carga (Locust)

Issue #88 · ARQUITETURA §6.4 · resultados em `docs/TESTES.md`.

Fica fora do `pytest` (os arquivos não seguem o padrão `test_*`) e o `locust` não é
dependência do backend: é instalado só na máquina que dispara a carga.

| Arquivo | Papel |
|---|---|
| `sessao.py` | Login por cookie com CSRF (pré-sessão → login → token da sessão), como o frontend |
| `preparar_usuarios.py` | Cria `carga01`…`cargaNN` (dados fictícios, `@example.com`) e deixa cada um com N imagens `ready`, pelo fluxo real de upload |
| `locustfile.py` | Usuário virtual: lista 50 itens, pesquisa, filtra por tipo, abre o detalhe e inicia um upload (apagado em seguida, devolvendo a cota) |

## Como rodar

A senha dos usuários de teste vem sempre do ambiente (`LOAD_PASSWORD`, mínimo 8 caracteres,
com letra e número). O `--host` é a origem pública, que precisa estar em
`CSRF_TRUSTED_ORIGINS`.

```bash
pip install locust            # ou: uvx --from locust locust ...
cd backend
read -rs LOAD_PASSWORD && export LOAD_PASSWORD

# 1. Usuários e arquivos (pode repetir: reaproveita o que já existe)
python tests/load/preparar_usuarios.py --host https://<dist>.cloudfront.net --usuarios 20 --arquivos 50

# 2. RNF-01 e RNF-02: 20 usuários simultâneos por 5 minutos
locust -f tests/load/locustfile.py --host https://<dist>.cloudfront.net \
  --headless -u 20 -r 2 -t 5m --html relatorio_20.html --csv r20

# 3. RNF-05: carga crescente (1 usuário novo por segundo) até a escala do app disparar
locust -f tests/load/locustfile.py --host https://<dist>.cloudfront.net \
  --headless -u 300 -r 1 -t 15m --html relatorio_rampa.html --csv rampa
```

Em produção, rodar do **CloudShell** (us-east-2): fica perto da origem, então o tempo medido
é o da aplicação, e não o da internet até a CloudFront. Mais usuários virtuais que contas
reaproveitam as contas em rodízio (`LOAD_USERS` diz quantas existem, padrão 20).

Em dev: API com `CSRF_TRUSTED_ORIGINS=http://localhost:8000` e `--host http://localhost:8000`.

## Como ler

- O relatório separa por rota: `/api/files?page_size=50` é o RNF-01 (p95 < 1 s) e
  `/api/files/uploads` é o RNF-02 (p95 < 300 ms). Os valores ficam nas colunas `95%`.
- `/api/auth/*` só aparece no início de cada usuário (login).
- Nenhuma mídia é baixada: as URLs pré-assinadas das respostas não são seguidas.
- Não colar no relatório: a senha, `fields` de upload nem URLs pré-assinadas.
