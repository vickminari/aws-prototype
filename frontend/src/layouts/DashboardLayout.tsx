import { useRef, useState, type FormEvent } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate, useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { StorageBar } from '../components/StorageBar.tsx'
import { ThemeToggle } from '../components/ThemeToggle.tsx'
import { Avatar } from '../components/ui/Avatar.tsx'
import { Button } from '../components/ui/Button.tsx'
import { Spinner } from '../components/ui/Spinner.tsx'
import { StorageUsageProvider } from '../contexts/StorageUsageContext.tsx'
import { useAuth } from '../hooks/useAuth.ts'
import { ACCEPTED_CONTENT_TYPES, ACCEPTED_EXTENSIONS, type MediaType } from '../types/media.ts'
import { MEDIA_TYPE_LABELS, parseMediaType } from '../utils/mediaType.ts'

/** Filtros do Drive: todos levam a `/dashboard`, com ou sem `?type=`. */
const DRIVE_ITEMS: { type: MediaType | null; label: string }[] = [
  { type: null, label: 'Meu Drive' },
  { type: 'image', label: MEDIA_TYPE_LABELS.image },
  { type: 'audio', label: MEDIA_TYPE_LABELS.audio },
  { type: 'video', label: MEDIA_TYPE_LABELS.video },
]

const ACCOUNT_ITEMS = [
  { to: '/dashboard/profile', label: 'Meu perfil' },
  { to: '/dashboard/password', label: 'Alterar senha' },
]

const ACCEPT = [...ACCEPTED_CONTENT_TYPES, ...ACCEPTED_EXTENSIONS].join(',')

const itemClasses =
  'flex w-full items-center rounded-md px-3 py-2 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600'

function itemStateClasses(isActive: boolean) {
  return isActive
    ? 'bg-blue-50 dark:bg-blue-950 text-blue-700 dark:text-blue-300'
    : 'text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'
}

/** Botão "Novo": abre o seletor de arquivos. O envio em si chega na #76. */
function NewButton() {
  const inputRef = useRef<HTMLInputElement>(null)

  return (
    <div className="px-3 pt-3">
      <Button onClick={() => inputRef.current?.click()} className="w-full sm:w-auto">
        <svg aria-hidden="true" viewBox="0 0 24 24" className="size-4" fill="none">
          <path d="M12 5v14M5 12h14" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </svg>
        Novo
      </Button>
      <input
        ref={inputRef}
        type="file"
        multiple
        accept={ACCEPT}
        hidden
        tabIndex={-1}
        onChange={(event) => {
          if (event.target.files?.length) {
            toast.info('Envio de arquivos em construção (issue #76).')
          }
          event.target.value = ''
        }}
      />
    </div>
  )
}

interface SidebarNavProps {
  onNavigate: () => void
  onLogout: () => void
  isLoggingOut: boolean
}

/** Itens do menu; usado na sidebar (desktop) e no menu aberto pelo botão (celular). */
function SidebarNav({ onNavigate, onLogout, isLoggingOut }: SidebarNavProps) {
  const { pathname } = useLocation()
  const [searchParams] = useSearchParams()
  const activeType = parseMediaType(searchParams.get('type'))

  return (
    <nav aria-label="Menu principal" className="flex flex-col gap-1 p-3">
      {DRIVE_ITEMS.map((item) => {
        // O NavLink ignora a query; o filtro ativo depende do ?type=
        const isActive = pathname === '/dashboard' && activeType === item.type
        return (
          <Link
            key={item.label}
            to={item.type ? `/dashboard?type=${item.type}` : '/dashboard'}
            onClick={onNavigate}
            aria-current={isActive ? 'page' : undefined}
            className={`${itemClasses} ${itemStateClasses(isActive)}`}
          >
            {item.label}
          </Link>
        )
      })}

      <hr className="my-2 border-slate-200 dark:border-slate-800" />

      {ACCOUNT_ITEMS.map((item) => (
        <NavLink
          key={item.to}
          to={item.to}
          onClick={onNavigate}
          className={({ isActive }) => `${itemClasses} ${itemStateClasses(isActive)}`}
        >
          {item.label}
        </NavLink>
      ))}
      <button
        type="button"
        onClick={onLogout}
        disabled={isLoggingOut}
        aria-busy={isLoggingOut || undefined}
        className={`${itemClasses} gap-2 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950 disabled:cursor-not-allowed disabled:opacity-60`}
      >
        {isLoggingOut && <Spinner label="Saindo" />}
        Sair
      </button>
    </nav>
  )
}

/** Busca na topbar: leva ao Drive com `?q=`, mantendo o filtro de tipo. */
function SearchBox() {
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const [searchParams] = useSearchParams()
  const isDrive = pathname === '/dashboard'
  const currentQuery = isDrive ? (searchParams.get('q') ?? '') : ''

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const query = String(new FormData(event.currentTarget).get('q') ?? '').trim()
    const params = new URLSearchParams()
    const type = isDrive ? parseMediaType(searchParams.get('type')) : null
    if (type) params.set('type', type)
    if (query) params.set('q', query)
    const search = params.toString()
    navigate(search ? `/dashboard?${search}` : '/dashboard')
  }

  return (
    // key: o campo acompanha a URL (ex.: limpa ao trocar de filtro pela sidebar)
    <form
      key={currentQuery}
      role="search"
      onSubmit={handleSubmit}
      className="min-w-0 flex-1 md:max-w-xl"
    >
      <input
        type="search"
        name="q"
        defaultValue={currentQuery}
        maxLength={100}
        placeholder="Pesquisar no Drive"
        aria-label="Pesquisar no Drive"
        className="w-full rounded-md border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 px-3 py-2 text-sm placeholder:text-slate-500 focus-visible:outline-2 focus-visible:outline-blue-600"
      />
    </form>
  )
}

/**
 * Moldura das páginas logadas no estilo "Drive" (ARQ §7.3, #66): botão Novo, filtros por
 * tipo, conta, barra de cota na sidebar e busca na topbar.
 */
export function DashboardLayout() {
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [isMenuOpen, setIsMenuOpen] = useState(false)
  const [isLoggingOut, setIsLoggingOut] = useState(false)

  async function handleLogout() {
    setIsLoggingOut(true)
    try {
      await logout()
      navigate('/login', { replace: true })
    } catch {
      // O logout só limpa a sessão se o servidor confirmar (docs/DECISAO_AUTENTICACAO.md, #14)
      toast.error('Não foi possível sair. Verifique sua conexão e tente novamente.')
      setIsLoggingOut(false)
    }
  }

  // O ProtectedRoute garante o usuário; a checagem só estreita o tipo
  if (!user) return null

  const navProps = {
    onNavigate: () => setIsMenuOpen(false),
    onLogout: handleLogout,
    isLoggingOut,
  }

  return (
    <StorageUsageProvider>
      <div className="flex min-h-screen bg-slate-50 dark:bg-slate-950">
        <aside className="hidden w-60 shrink-0 flex-col border-r border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 md:flex">
          <p className="flex h-16 items-center px-6 text-lg font-semibold text-slate-900 dark:text-slate-100">
            SGM
          </p>
          <NewButton />
          <SidebarNav {...navProps} />
          <div className="mt-auto border-t border-slate-200 dark:border-slate-800">
            <StorageBar />
          </div>
        </aside>

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex h-16 items-center gap-3 border-b border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 px-4 md:px-8">
            <button
              type="button"
              onClick={() => setIsMenuOpen((open) => !open)}
              aria-expanded={isMenuOpen}
              aria-controls="menu-celular"
              aria-label={isMenuOpen ? 'Fechar menu' : 'Abrir menu'}
              className="rounded-md p-2 text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-blue-600 md:hidden"
            >
              <svg aria-hidden="true" viewBox="0 0 24 24" className="size-5" fill="none">
                <path
                  d={isMenuOpen ? 'M6 6l12 12M18 6L6 18' : 'M4 6h16M4 12h16M4 18h16'}
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                />
              </svg>
            </button>
            <span className="hidden font-semibold text-slate-900 dark:text-slate-100 sm:block md:hidden">
              SGM
            </span>

            <SearchBox />

            <div className="ml-auto flex min-w-0 shrink-0 items-center gap-3">
              <ThemeToggle />
              <span className="hidden max-w-48 truncate text-sm font-medium text-slate-700 dark:text-slate-300 lg:block">
                {user.full_name}
              </span>
              <Avatar name={user.full_name} src={user.profile_image_url} size="sm" />
            </div>
          </header>

          {isMenuOpen && (
            <div
              id="menu-celular"
              className="border-b border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 md:hidden"
            >
              <NewButton />
              <SidebarNav {...navProps} />
              <div className="border-t border-slate-200 dark:border-slate-800">
                <StorageBar />
              </div>
            </div>
          )}

          <main className="flex-1 p-4 md:p-8">
            {/* key: a animação de entrada roda de novo a cada troca de página */}
            <div key={location.pathname} className="page-enter">
              <Outlet />
            </div>
          </main>
        </div>
      </div>
    </StorageUsageProvider>
  )
}
