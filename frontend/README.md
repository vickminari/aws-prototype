# Frontend

SPA em React 19 + TypeScript + Vite, com React Router v7, Tailwind CSS v4, ESLint + Prettier e Vitest + React Testing Library. Decisões completas em `docs/ARQUITETURA.md` (§7 frontend).

## Pré-requisitos

- **Node 22** (`node -v`). É a mesma versão usada no CI.
- Para usar a API localmente: Docker, para subir o backend (ver [backend/README.md](../backend/README.md)).

## Como rodar

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173
```

Requisições para `/api` são encaminhadas pelo Vite para `http://localhost:8000`, sem CORS nem URL diferente por ambiente (ARQ §7.5). Para ter a API respondendo, suba o backend na raiz do repositório:

```bash
docker compose up --build   # API em http://localhost:8000/api/docs
```

Nenhuma variável de ambiente é necessária; veja [`.env.example`](.env.example).

## Como rodar os testes

```bash
npm run test -- --run   # roda os testes uma vez (é o que o CI usa)
npm run test            # modo watch: roda de novo ao salvar
```

Os testes ficam ao lado do arquivo testado (`Componente.test.tsx`) e rodam em jsdom. O [`src/test/setup.ts`](src/test/setup.ts) carrega os matchers do `jest-dom` (`toBeInTheDocument` etc.). O escopo mínimo de testes está na ARQ §7.7.

## Comandos úteis

| Comando                | O que faz                                                |
| ---------------------- | -------------------------------------------------------- |
| `npm run dev`          | Servidor de desenvolvimento com proxy `/api`             |
| `npm run lint`         | ESLint (o CI bloqueia erros)                             |
| `npm run format`       | Formata o código com Prettier                            |
| `npm run format:check` | Só verifica a formatação                                 |
| `npm run build`        | Checagem de tipos (`tsc`) + build de produção em `dist/` |
| `npm run preview`      | Serve o `dist/` localmente                               |

### Imagem de produção

```bash
docker build -t proto1-web ./frontend
```

O [`Dockerfile`](Dockerfile) é multi-stage: `node` gera o `dist/` e `nginx:alpine` serve os arquivos. As configurações do Nginx ficam em [`nginx/`](nginx/):

| Arquivo                                                                             | Papel                                                                                                                                                                                                                                     |
| ----------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [`app.conf`](nginx/app.conf)                                                        | Comum aos dois modos: devolve o `index.html` para qualquer rota da SPA, encaminha `/api/` para `http://api:8000` (serviço `api` do Docker Compose), limita o upload a 3 MB, comprime JS/CSS/JSON com gzip e envia os headers de segurança |
| [`http.conf`](nginx/http.conf)                                                      | **Sem certificado**: a aplicação inteira por HTTP, mais o desafio do Let's Encrypt                                                                                                                                                        |
| [`https.conf`](nginx/https.conf) + [`http-redirect.conf`](nginx/http-redirect.conf) | **Com certificado**: HTTPS na 443 (HTTP/2, HSTS) e o HTTP redirecionando para HTTPS, exceto o desafio do Let's Encrypt e o `/api/health`                                                                                                  |
| [`40-https.sh`](nginx/40-https.sh)                                                  | Roda a cada início do container e ativa um modo ou o outro, conforme exista `/etc/letsencrypt/live/proto1/fullchain.pem`                                                                                                                  |

O certificado é emitido pelo [`infra/ec2/deploy.sh`](../infra/ec2/deploy.sh) e renovado pelo serviço `certbot` do `docker-compose.prod.yml` (#23). Fora do Compose o nome `api` não existe, então o container sozinho não sobe.

## Estrutura de pastas

```
src/
├── main.tsx              Ponto de entrada: monta o <App/>
├── App.tsx               Providers globais + router
├── index.css             Entrada do Tailwind
├── routes/               router.tsx (rotas), ProtectedRoute e PublicOnlyRoute
├── pages/                Uma página por rota
├── layouts/              AuthLayout (login/cadastro) e DashboardLayout (sidebar + topbar)
├── components/ui/        Componentes visuais base: Button, Input, Card, Spinner, Avatar e ConfirmDialog
├── components/           ThemeToggle (switch de tema), PageLoader e PlaceholderPage
├── components/forms/     FormField (label, ajuda e erro para controles que não são o Input) e PasswordRules
├── components/profile/   AvatarUploader (foto de perfil) e ProfileForm (dados do perfil)
├── components/drive/     Meu Drive: FileGrid, FileCard, StatusBadge, MediaTypeIcon e EmptyState
├── components/file/      Visualização do arquivo: FilePreview, FileProperties, FileEditForm e TagInput
├── contexts/             AuthContext.tsx (AuthProvider: mantém a sessão)
├── hooks/                useAuth (hook, tipo e contexto da sessão), useTheme (tema claro/escuro), useFiles (lista do Drive + polling) e useFileDetail (detalhe do arquivo + polling)
├── services/             Chamadas HTTP: api.ts (axios + CSRF + 401), authService, userService
├── schemas/              Schemas Zod dos formulários (authSchemas.ts, profileSchemas.ts, fileSchemas.ts)
├── types/                Tipos espelhando os schemas da API (user.ts)
├── utils/                Funções puras: apiError.ts (lê erros da API) e formatDate.ts (datas)
└── test/                 Configuração e utilitários dos testes (setup.ts, auth.ts, apiError.ts)
```

### Rotas (ARQ §7.3)

| Rota                   | Acesso       | Página                   | Issue que implementa |
| ---------------------- | ------------ | ------------------------ | -------------------- |
| `/login`               | só deslogado | `LoginPage`              | #13                  |
| `/register`            | só deslogado | `RegisterPage`           | #13                  |
| `/dashboard`           | protegida    | `DrivePage` (Meu Drive)  | #75                  |
| `/dashboard/files/:id` | protegida    | `FileViewPage`           | #77                  |
| `/dashboard/profile`   | protegida    | `ProfilePage`            | #15                  |
| `/dashboard/password`  | protegida    | `ChangePasswordPage`     | #16                  |
| `/`                    | —            | `/dashboard` ou `/login` | #12                  |
| `*`                    | —            | `NotFoundPage`           | #14                  |

Rotas "só deslogado" ficam dentro de `PublicOnlyRoute` (com sessão → `/dashboard`); rotas protegidas, dentro de `ProtectedRoute` (sem sessão → `/login`). Nova página do dashboard? Adicione-a nos `children` do `DashboardLayout` em [`router.tsx`](src/routes/router.tsx): ela já aparece com a sidebar e a topbar.

### Dashboard

O [`DashboardLayout`](src/layouts/DashboardLayout.tsx) envolve as rotas `/dashboard/*`: sidebar com **Início**, **Meu perfil**, **Alterar senha** e **Sair** (item da rota atual destacado), topbar com avatar e nome, e o conteúdo da página no `<Outlet />`. No celular a sidebar vira um menu aberto pelo botão da topbar. **Sair** chama `logout()` e só volta para `/login` se o servidor confirmar; em falha de rede mostra um toast e mantém a sessão. Cada página do dashboard tem o próprio `<h1>` e não precisa de `<main>` nem de fundo: o layout já fornece.

### Meu Drive

A [`DrivePage`](src/pages/DrivePage.tsx) lista os arquivos do usuário em cartões (miniatura, ou ícone no áudio; nome, tamanho, data e duração). Os filtros vêm da URL: `?type=image|audio|video` (sidebar) e `?q=` (busca da topbar), combináveis; o seletor **Ordenar por** troca entre recentes, nome e tamanho. A lista vem do hook [`useFiles`](src/hooks/useFiles.ts), que:

- busca páginas de 24 (`PAGE_SIZE`) e junta a próxima no **Carregar mais**;
- enquanto algum item estiver `queued`/`processing` (selo "Processando"), busca de novo as páginas carregadas a cada 5 s (`POLL_INTERVAL_MS`), menos com a aba oculta, e para quando todos ficam `ready` ou `failed` (selo "Falhou").

Trocar filtro, busca ou ordem recomeça a lista (a página troca a `key` do componente da lista). Durações usam `formatDuration(segundos)` de [`utils/formatDuration.ts`](src/utils/formatDuration.ts) (ex.: `65` → `"1:05"`).

### Visualização do arquivo

A [`FileViewPage`](src/pages/FileViewPage.tsx) (`/dashboard/files/:id`) mostra:

- a prévia (`FilePreview`): imagem em `<img>` (SVG também), áudio em `<audio controls>` e vídeo num `<video>` provisório na `default_variant`, que a #78 troca pelo `VideoPlayer`; ou o aviso de "Processando…" / falha (motivo pelo `error_code`);
- as propriedades de cada tipo (`FileProperties`), com unidades de [`utils/formatMedia.ts`](src/utils/formatMedia.ts) (kbps, kHz, fps, mono/estéreo);
- a edição (`FileEditForm`, RHF + Zod de [`schemas/fileSchemas.ts`](src/schemas/fileSchemas.ts)): nome, descrição, tags em chips (`TagInput`, até 10) e gênero (só áudio e vídeo); envia só os campos alterados;
- **Baixar** (`download_url`, com o nome original) e **Excluir** (`ConfirmDialog`; depois atualiza a cota e volta ao Drive).

O detalhe vem do hook [`useFileDetail`](src/hooks/useFileDetail.ts): enquanto o arquivo está `queued`/`processing`, ele busca de novo a cada 5 s (fora com a aba oculta) e para em `ready` ou `failed`. Essa atualização automática é um item da #78 feito na #77; o player pode usar o mesmo hook.

Datas da API chegam em UTC; exiba com `formatDate(iso)` de [`utils/formatDate.ts`](src/utils/formatDate.ts), que usa o fuso `America/Fortaleza` (ex.: `"7 de novembro de 2026"`).

## Autenticação

O JWT fica em um **cookie HttpOnly** definido pelo backend. O frontend não lê, não guarda e não envia o token: o navegador cuida disso. O login responde `{"detail": "..."}` (tipo `LoginResponse`) em vez de `Token`. Essa decisão substitui o `localStorage` e o header Bearer da ARQ §7.4; ver [docs/DECISAO_AUTENTICACAO.md](../docs/DECISAO_AUTENTICACAO.md).

### Como a sessão funciona

1. Ao abrir a aplicação, o `AuthProvider` chama `GET /api/users/me`. Enquanto isso, `isLoading` é `true` e as rotas mostram um spinner. 200 → usuário logado; 401 → visitante.
2. Toda escrita (`POST`, `PUT`, `PATCH`, `DELETE`) leva o header `X-CSRF-Token`. O [`api.ts`](src/services/api.ts) busca o token em `GET /api/auth/csrf` e o guarda **só em memória**. Em 403 `CSRF_INVALID`, ele renova o token e repete a requisição uma vez.
3. Após o login e o logout, o token CSRF é descartado e o próximo é buscado automaticamente.
4. Um 401 em qualquer chamada limpa o usuário. As rotas protegidas levam para `/login` com o toast "Sessão expirada". Exceções: o próprio login (senha errada) e a checagem inicial.

### Como usar nas páginas

Use os services e o `useAuth`. Nunca chame `axios`/`fetch` direto nos componentes.

```tsx
import { useAuth } from '../hooks/useAuth.ts'
import * as userService from '../services/userService.ts'

const { user, isLoading, login, logout, refreshUser } = useAuth()

await login('maria', 'Senha123') // erro 401 → mostrar "usuário ou senha inválidos"
await userService.updateMe({ description: 'Nova descrição' })
await refreshUser() // recarrega o user após salvar
await logout() // só limpa a sessão se o servidor confirmar; erro de rede é relançado
```

| Service                   | Funções                                                               |
| ------------------------- | --------------------------------------------------------------------- |
| `services/authService.ts` | `register`, `login`, `logout`                                         |
| `services/userService.ts` | `getMe`, `updateMe`, `changePassword`, `uploadAvatar`, `deleteAvatar` |

Toasts: `import { toast } from 'sonner'` e `toast.success('...')` / `toast.error('...')`. O `<Toaster />` já está no `App.tsx`.

Em testes, simule a sessão com o `AuthContext` e o `makeAuthValue` de [`src/test/auth.ts`](src/test/auth.ts) (exemplo em [`ProtectedRoute.test.tsx`](src/routes/ProtectedRoute.test.tsx)), e erros da API com o `makeApiError` de [`src/test/apiError.ts`](src/test/apiError.ts).

## Formulários

Padrão usado no login e no cadastro, e o modelo para perfil (#15) e senha (#16): **React Hook Form + Zod** (ARQ §7.1).

1. **Schema** em `src/schemas/`, com as mesmas regras do backend (ARQ §5.5). Exemplo: [`authSchemas.ts`](src/schemas/authSchemas.ts).
2. **`useForm`** com `zodResolver(schema)` e `defaultValues`. Use `noValidate` no `<form>`, para as mensagens do Zod substituírem as do navegador.
3. **Campos:** `<Input label=... error={errors.campo?.message} {...register('campo')} />`. Para textarea e outros controles, use o `FormField`.
4. **Envio:** `<Button type="submit" isLoading={isSubmitting}>`. O botão fica desabilitado com spinner durante o envio.
5. **Erros da API** com [`utils/apiError.ts`](src/utils/apiError.ts):
   - `getApiError(error)` → `{ status, code, detail }`. Um 409 vai para o campo com `setError('email', { message: detail })`.
   - `getValidationErrors(error)` → erros por campo de um 422.
   - Outros erros: `toast.error('...')`.

Exemplos completos: [`LoginPage.tsx`](src/pages/LoginPage.tsx), [`RegisterPage.tsx`](src/pages/RegisterPage.tsx) e [`ChangePasswordPage.tsx`](src/pages/ChangePasswordPage.tsx), com seus testes.

Senha nova (cadastro, troca de senha): as regras de força ficam em `PASSWORD_RULES` e `passwordRule` de [`authSchemas.ts`](src/schemas/authSchemas.ts). Para mostrá-las enquanto o usuário digita, use `<PasswordRules password={valor} />` com o valor vindo de `useWatch` do React Hook Form.

Campos do usuário (cadastro e perfil): as regras ficam em `userFieldRules` de [`authSchemas.ts`](src/schemas/authSchemas.ts), reaproveitadas pelo `profileSchema` de [`profileSchemas.ts`](src/schemas/profileSchemas.ts). Mude num lugar só.

Edição parcial (`PATCH`): envie só o que mudou. O [`ProfileForm`](src/components/profile/ProfileForm.tsx) compara os dados do formulário com o usuário atual e manda um campo de texto apagado como `null`; o botão de salvar fica desabilitado enquanto nada mudou (`isDirty`).

Upload de imagem: valide no navegador com `validateAvatarFile` (JPEG, PNG ou WebP, até 2 MB) antes de enviar; mostre o preview com `URL.createObjectURL` e libere a memória com `URL.revokeObjectURL`. O backend confere de novo pela assinatura real do arquivo (`INVALID_IMAGE`). Exemplo: [`AvatarUploader`](src/components/profile/AvatarUploader.tsx).

## Tema claro e escuro

O switch de tema (`ThemeToggle`, #37) fica no canto superior direito das telas públicas e na barra superior do dashboard.

- O tema é a classe `dark` no `<html>`. O script do [`index.html`](index.html) a aplica antes do React carregar, com a escolha salva em `localStorage` (`proto1.theme`) ou, na primeira visita, o tema do sistema. Preferência visual não é dado sensível; a regra contra Web Storage vale para o JWT.
- [`useTheme`](src/hooks/useTheme.ts) devolve `{ theme, toggleTheme }` e não precisa de Provider.
- Transição: o novo tema se espalha em círculo a partir do switch (View Transitions). Navegadores sem suporte fazem um fade; com "reduzir movimento" ativado, a troca é instantânea.

**Toda cor precisa da variante escura.** Ao usar uma classe de cor, acrescente a `dark:` correspondente, seguindo a tabela usada no projeto:

| Claro                                      | Escuro                                      |
| ------------------------------------------ | ------------------------------------------- |
| `bg-white`                                 | `dark:bg-slate-900`                         |
| `bg-slate-50` (fundo da página)            | `dark:bg-slate-950`                         |
| `hover:bg-slate-50` / `hover:bg-slate-100` | `dark:hover:bg-slate-800`                   |
| `text-slate-900`                           | `dark:text-slate-100`                       |
| `text-slate-700`                           | `dark:text-slate-300`                       |
| `text-slate-600` / `text-slate-500`        | `dark:text-slate-400`                       |
| `border-slate-200`                         | `dark:border-slate-800`                     |
| `border-slate-300`                         | `dark:border-slate-700`                     |
| `text-blue-600` / `text-blue-700`          | `dark:text-blue-400` / `dark:text-blue-300` |
| `bg-blue-50` / `bg-blue-100`               | `dark:bg-blue-950` / `dark:bg-blue-900`     |
| `text-red-600` / `text-red-700`            | `dark:text-red-400` / `dark:text-red-300`   |
| `bg-red-50` / `hover:bg-red-50`            | `dark:bg-red-950` / `dark:hover:bg-red-950` |
| `text-green-700`                           | `dark:text-green-400`                       |

Botões azuis e vermelhos com texto branco (`bg-blue-600`, `bg-red-600`) funcionam nos dois temas e não precisam de variante.

## Boas práticas (ARQ §7.6), checklist antes do PR

- [ ] Componentes pequenos e de função única; páginas compõem componentes.
- [ ] Nenhuma chamada HTTP dentro de componentes de UI: sempre via `services/`.
- [ ] Estados de **carregando**, **erro** e **vazio** tratados em toda tela que busca dados.
- [ ] Botões de submit desabilitados durante o envio (evita duplo clique). Use `<Button isLoading>`.
- [ ] Acessibilidade básica: `label` associado a cada input (o `Input` já faz isso), `alt` na imagem, foco visível, navegação por teclado.
- [ ] Layout responsivo (sidebar vira menu no celular).
- [ ] Preview da imagem antes do upload; validação de tipo e tamanho (2 MB) também no cliente.
- [ ] Sem segredos no frontend; variáveis `VITE_*` são públicas.
- [ ] Cores com variante `dark:` (tabela em [Tema claro e escuro](#tema-claro-e-escuro)); conferir a tela nos dois temas.
- [ ] `npm run lint`, `npm run test -- --run` e `npm run build` passando.
