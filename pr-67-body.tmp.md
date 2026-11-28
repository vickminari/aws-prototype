Closes #67

## O que foi feito
<!-- 2 a 5 itens objetivos -->
- Implementa a interface `StorageService` v2 e as operações de storage local e S3, incluindo POST pré-assinado com chave, tipo e tamanho limitados.
- Adiciona upload local assinado por HMAC, com validade, validação do tipo e tamanho, e exceção CSRF restrita à rota local.
- Adapta o avatar para `BinaryIO` e chaves `users/{uid}/profile/{uuid}.{ext}`; adiciona helpers de chaves de mídia.
- Adiciona testes para S3/Moto, storage local e avatar; atualiza a documentação da arquitetura.

## Como testar
<!-- comandos ou passos para o revisor reproduzir -->
Execute em `backend/`:

- `uv run pytest --cov=app.services.storage --cov-report=term-missing --cov-fail-under=80` — **481 passed**, cobertura de `services/storage/`: **93.75%**.
- `uv run ruff check .` — **passed**.
- `uv run ruff format --check .` — **passed**.

## Evidências
<!-- saída dos testes, prints da tela ou do console AWS (sem segredos!) -->
- O POST pré-assinado válido foi enviado ao MotoServer e aceito; a policy gerada verifica chave e `Content-Type` exatos, além de `content-length-range`.
- Limitação do Moto: o servidor aceita um POST acima de `content-length-range`; por isso o limite é verificado na policy assinada, não por uma resposta de rejeição simulada. A rejeição pela AWS real não foi executada.
- Não foi necessário configurar ou criar recursos na conta AWS.

## Checklist
- [x] Critérios de aceite da issue cumpridos
- [x] Testes passando / verificação colada no report
- [x] README ou report atualizado (se aplicável) — documentação de arquitetura atualizada
- [x] Nenhum segredo em código, docs ou prints
