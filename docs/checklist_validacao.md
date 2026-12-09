# Checklist de validação em produção — fluxo do aplicativo

| Campo | Valor |
|---|---|
| Issue | #24 |
| Data | 2026-11-15 |
| Ambiente | Produção |
| Endereço | `https://52-15-241-143.sslip.io` |

## 1. Objetivo

Registrar a validação do fluxo principal do aplicativo em produção, incluindo
cadastro, perfil, upload de imagem, alteração de dados, troca de senha e logout.

## 2. Fluxo validado

### 2.1 Cadastro de usuário

| Passo | Resultado esperado | Resultado obtido |
|---|---|---|
| Preencher nome, usuário, e-mail, senha e descrição | Formulário aceitar os dados válidos | Aprovado |
| Criar a conta | Usuário ser direcionado para a aplicação autenticada | Aprovado |

![Formulário de cadastro](aws/img/report_24/report_24_cadastro_formulario.jpeg)

![Cadastro concluído e usuário autenticado](aws/img/report_24/report_24_cadastro_confirmado.jpeg)

### 2.2 Alteração da foto de perfil

| Passo | Resultado esperado | Resultado obtido |
|---|---|---|
| Selecionar uma imagem válida | Exibir pré-visualização e permitir envio | Aprovado |
| Enviar a imagem | Foto aparecer no perfil e confirmação ser exibida | Aprovado |

![Pré-visualização da foto selecionada](aws/img/report_24/report_24_perfil_pre_visualizacao.jpeg)

![Foto de perfil atualizada](aws/img/report_24/report_24_perfil_atualizado.jpeg)

### 2.3 Alteração dos dados do usuário

| Passo | Resultado esperado | Resultado obtido |
|---|---|---|
| Editar dados do perfil | Permitir alterar os campos editáveis | Aprovado |
| Salvar as alterações | Exibir confirmação de atualização | Aprovado |

![Dados antes da alteração](aws/img/report_24/report_24_dados_pre_alteracao.jpeg)

![Dados atualizados com confirmação](aws/img/report_24/report_24_dados_atualizados.jpeg)

### 2.4 Validação de imagem inválida

| Passo | Resultado esperado | Resultado obtido |
|---|---|---|
| Selecionar imagem com mais de 2 MB | Impedir o upload e informar o limite | Aprovado |

A aplicação exibiu a mensagem **“A imagem deve ter no máximo 2 MB.”** e não
permitiu o envio da imagem.

![Upload de imagem acima do limite rejeitado](aws/img/report_24/report_24_imagem_invalida.jpeg)

### 2.5 Alteração de senha

| Passo | Resultado esperado | Resultado obtido |
|---|---|---|
| Informar senha atual e nova senha válida | Validar os requisitos da nova senha | Aprovado |
| Salvar a nova senha | Atualizar a senha da conta | Aprovado |

![Formulário de alteração de senha](aws/img/report_24/report_24_senha_formulario.jpeg)

![Senha alterada](aws/img/report_24/report_24_senha_atualizada.jpeg)

### 2.6 Logout

| Passo | Resultado esperado | Resultado obtido |
|---|---|---|
| Selecionar “Sair” | Encerrar a sessão e redirecionar para o login | Aprovado |

![Aplicação autenticada antes do logout](aws/img/report_24/report_24_logout_dashboard.jpeg)

![Tela de login após o logout](aws/img/report_24/report_24_logout_login.jpeg)

## 3. Verificações complementares

As verificações abaixo fazem parte do escopo da issue #24 e devem ser registradas
com seus respectivos resultados antes do fechamento da issue:

- [ ] Cadastro duplicado rejeitado.
- [ ] Login com credenciais incorretas rejeitado.
- [ ] Rota protegida sem autenticação rejeitada.
- [ ] Token invalidado após logout rejeitado pela API.
- [ ] Acesso direto ao objeto no S3 negado.
- [ ] Porta 5432 inacessível a partir da internet.

## 4. Resultado

O fluxo principal do aplicativo foi executado com sucesso em produção: cadastro,
autenticação, edição do perfil, upload de foto, rejeição de imagem acima de 2 MB,
troca de senha e logout. As verificações complementares devem ser concluídas e
anexadas antes do encerramento da task.

## 5. Sprint 2 — Issue #89

| Campo | Valor |
|---|---|
| Data da execução | 2026-12-09 |
| Responsável | Preencher |
| Ambiente | Produção |
| Endereço | `https://d650hdzjflpz8.cloudfront.net` (conforme as capturas; confirmar se vigente) |

Use contas e arquivos descartáveis de teste. Para a validação de cota, prepare
uma conta de teste com 99 MB usados sem alterar manualmente o banco de produção.
Registre o resultado observado e a evidência; não marque um cenário como
concluído antes de executá-lo. Remova ou cubra credenciais, cookies, tokens e
URLs pré-assinadas nas capturas de tela.

As referências a testes automatizados abaixo comprovam o comportamento em
ambiente de teste; não substituem a execução manual em produção nem suas
evidências.

| ID | Passo | Resultado esperado | Resultado obtido / evidência | Status |
|---|---|---|---|---|
| S2-01 | Enviar um arquivo de cada formato suportado, conforme [REQUISITOS.md](REQUISITOS.md) | Cada formato válido é aceito e processado conforme o tipo de mídia | Em 09/12/2026, `maca.png` (358,9 KB), um áudio MP3 (6,5 MB) e vídeos foram listados após o envio; o painel mostrou 61,6 MB usados. A evidência S2-06 identifica outro vídeo como `video/mp4` (25 MB). | Parcial — faltam JPEG, GIF, SVG, WebP, WAV, OGG, FLAC, AVI, MOV e WebM; SVG falhou (#131) |
| S2-02 | Com 99 MB já usados, tentar iniciar upload de arquivo de 2 MB | Interface informa o espaço livre e impede o envio. Se a requisição chegar ao backend, ele responde `413 QUOTA_EXCEEDED`. | Em produção, a interface bloqueou 18,3 MB com 86,6 MB usados (captura abaixo), mas não foi o limite exato. O frontend testa 99 MB + 2 MB sem chamar a API em [UploadPanel.test.tsx](../frontend/src/components/upload/UploadPanel.test.tsx); o backend testa o mesmo limite e `413 QUOTA_EXCEEDED` em [test_upload_endpoints.py](../backend/tests/integration/test_upload_endpoints.py), teste `test_init_upload_reserves_quota_at_exact_boundary`. | Parcial — falta evidência manual de produção no limite exato |
| S2-03 | Enviar formato/extensão não suportada (`main.py`) e arquivo com extensão permitida, mas conteúdo incompatível | O frontend rejeita a extensão não suportada antes da API. Se conteúdo incompatível chegar à conclusão do upload, o backend responde `422 UNSUPPORTED_FILE`. | Em produção, `main.py` foi rejeitado no frontend (captura abaixo); não houve requisição HTTP, conforme também testa [UploadPanel.test.tsx](../frontend/src/components/upload/UploadPanel.test.tsx). O backend testa a rejeição por conteúdo incompatível e HTTP `422` em [test_upload_endpoints.py](../backend/tests/integration/test_upload_endpoints.py), teste `test_complete_rejects_content_mismatch_and_releases_quota`. | Parcial — falta evidência manual do tipo falso em produção |
| S2-04 | Enviar um SVG de teste seguro | SVG aceito como formato suportado e exibido como imagem, sem executar conteúdo ativo | Em 09/12/2026, `vetor.svg` (791 B) e `vetor2.svg` (1,8 KB) foram rejeitados com “O conteúdo do arquivo não corresponde a um formato aceito.” Evidência abaixo; bug [#131](https://github.com/vickminari/aws-prototype/issues/131) aberto com rótulos `bug` e `bloqueante`. | Falhou — #131 |
| S2-05 | Pesquisar arquivos por nome, descrição e tag; depois combinar busca e filtros de tipo/tag | Cada consulta retorna somente os arquivos correspondentes | Em 09/12/2026, `snow` retornou o áudio Snow e a busca por tag `valorant` retornou dois vídeos. `png` retornou `maca.png`, mas essa captura é uma busca textual, não um filtro de tipo. Evidências abaixo. | Parcial — falta busca por descrição e filtro de tipo combinado com busca |
| S2-06 | Reproduzir um vídeo e trocar a qualidade; reproduzir um áudio | Mídias reproduzem; a troca de qualidade funciona sem reiniciar a posição do vídeo | Em 09/12/2026, `play 1` foi reproduzido nas opções 1080p, 720p e 480p; as capturas mostram o tempo avançando de 0:00 para 0:02 e 0:06, e o painel lista as três versões. Evidências abaixo. | Parcial — falta evidência de reprodução de áudio |
| S2-07 | Editar nome, descrição e tags de um arquivo | Alterações persistem e passam a aparecer na listagem e pesquisa | Em 09/12/2026, o nome do áudio foi alterado para `snow - red hot chili peppers`, a interface confirmou “Alterações salvas” e a busca por `snow` encontrou o nome atualizado. Evidências abaixo. | Parcial — falta validar descrição e tags |
| S2-08 | Excluir um arquivo de teste | Arquivo deixa de aparecer e a cota usada diminui pelo tamanho do original | Em 09/12/2026, foi excluído `play 1` (25 MB). A confirmação informou que o espaço voltaria à cota; após excluir, a interface mostrou “Arquivo excluído”, o arquivo não aparece mais na listagem e o uso caiu de 86,6 MB para 61,6 MB. Evidências abaixo. | [x] |
| S2-09 | Autenticado como usuário B, tentar acessar arquivo pertencente ao usuário A | API retorna `404`; nenhum dado do arquivo de A é exposto | Pendente em produção. O status `404` está coberto nos testes de detalhe, edição e exclusão: [test_file_detail.py](../backend/tests/integration/test_file_detail.py), [test_file_update.py](../backend/tests/integration/test_file_update.py) e [test_file_delete.py](../backend/tests/integration/test_file_delete.py). | [ ] |
| S2-10 | Abrir diretamente no S3 a URL do objeto, sem assinatura | S3 responde `AccessDenied` | Em 09/12/2026, ao abrir diretamente a URL do objeto no S3, o navegador exibiu a resposta XML com `Code: AccessDenied` e `Message: Access Denied`. Evidência abaixo. | [x] |
| S2-11 | Acessar diretamente o ALB, sem o header exigido pela aplicação | ALB responde `403` | Verificado em 07/12/2026: após permitir temporariamente apenas o IP do CloudShell no Security Group, o listener respondeu `403` sem `X-Origin-Verify`. A regra temporária foi removida em seguida. Sem essa exceção, o Security Group bloqueia o acesso externo antes do listener (timeout). Evidência e procedimento em [report_14_alb.md](aws/report_14_alb.md#7-verificacao). | [x] |

### Evidências de upload (S2-01)

As capturas mostram um PNG, um MP3 e um vídeo concluídos e listados. Os previews
dos arquivos e a identificação da conta foram desfocados antes de serem
adicionados ao repositório.

![Upload de imagem PNG concluído](aws/img/report_89/upload-imagem.png)

![Upload de áudio MP3 concluído](aws/img/report_89/upload-audio.png)

![Upload de vídeo concluído](aws/img/report_89/upload-video.png)

### Evidência de cota excedida (S2-02)

![Upload bloqueado por espaço insuficiente](aws/img/report_89/quota-excedida.png)

### Evidência de formato inválido (S2-03)

![Formato main.py rejeitado pela aplicação](aws/img/report_89/formato-invalido.png)

### Evidência de SVG rejeitado (S2-04)

![Arquivos SVG rejeitados na aplicação](aws/img/report_89/svg-nao-aceito.png)

### Evidências de busca (S2-05)

![Busca pelo nome snow](aws/img/report_89/busca-nome.png)

![Busca pela tag valorant](aws/img/report_89/busca-tag.png)

![Busca textual por png; não demonstra o filtro de tipo](aws/img/report_89/busca-png.png)

### Evidências de troca de qualidade (S2-06)

![Vídeo reproduzido em 1080p](aws/img/report_89/qualidade-1080p.png)

![Vídeo reproduzido em 720p](aws/img/report_89/qualidade-720p.png)

![Vídeo reproduzido em 480p](aws/img/report_89/qualidade-480p.png)

### Evidências de edição (S2-07)

![Nome do áudio antes da edição](aws/img/report_89/edicao-antes.png)

![Nome alterado e confirmação de salvamento](aws/img/report_89/edicao-salva.png)

![Busca retorna o nome atualizado](aws/img/report_89/edicao-pesquisavel.png)

### Evidências de exclusão (S2-08)

![Confirmação de exclusão do arquivo play 1](aws/img/report_89/exclusao-confirmacao.png)

![Exclusão concluída; arquivo removido e cota reduzida](aws/img/report_89/exclusao-concluida.png)

### Evidência de acesso direto ao S3 (S2-10)

![S3 nega acesso direto ao objeto sem assinatura](aws/img/report_89/s3-access-denied.png)

### Resultado da Sprint 2

- Cenários concluídos: preencher `__/11`.
- Falhas encontradas e issues `bug`/`bloqueante`: preencher; registrar `nenhuma` se aplicável.
- Limpeza da conta e dos arquivos de teste confirmada: preencher.
- Resultado geral: preencher após executar todos os cenários.
