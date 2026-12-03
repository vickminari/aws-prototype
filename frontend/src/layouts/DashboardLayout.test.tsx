import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { RouterProvider, createMemoryRouter, useLocation } from 'react-router'
import { toast } from 'sonner'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AuthContext } from '../hooks/useAuth.ts'
import * as mediaService from '../services/mediaService.ts'
import { fakeUser, makeAuthValue } from '../test/auth.ts'
import { DashboardLayout } from './DashboardLayout.tsx'

vi.mock('sonner', () => ({ toast: { error: vi.fn(), info: vi.fn() } }))
vi.mock('../services/mediaService.ts')

const MB = 1024 * 1024

/** Conteúdo do Drive nos testes: mostra a query atual para conferir a URL. */
function DriveContent() {
  const { search } = useLocation()
  return <h1>Conteúdo drive {search}</h1>
}

function renderLayout({ path = '/dashboard', logout = vi.fn().mockResolvedValue(undefined) } = {}) {
  const router = createMemoryRouter(
    [
      {
        element: <DashboardLayout />,
        children: [
          { path: '/dashboard', element: <DriveContent /> },
          { path: '/dashboard/profile', element: <h1>Conteúdo perfil</h1> },
        ],
      },
      { path: '/login', element: <h1>Página de login</h1> },
    ],
    { initialEntries: [path] },
  )
  render(
    <AuthContext value={makeAuthValue({ user: fakeUser, logout })}>
      <RouterProvider router={router} />
    </AuthContext>,
  )
  return { logout, user: userEvent.setup() }
}

describe('DashboardLayout', () => {
  beforeEach(() => {
    vi.mocked(mediaService.getStorageUsage).mockResolvedValue({
      used_bytes: 50 * MB,
      quota_bytes: 100 * MB,
    })
  })

  it('mostra o botão Novo, os filtros do Drive, a conta e o conteúdo da rota', async () => {
    renderLayout()

    const nav = screen.getByRole('navigation', { name: 'Menu principal' })
    for (const name of [
      'Meu Drive',
      'Imagens',
      'Áudios',
      'Vídeos',
      'Meu perfil',
      'Alterar senha',
    ]) {
      expect(within(nav).getByRole('link', { name })).toBeInTheDocument()
    }
    expect(within(nav).getByRole('link', { name: 'Imagens' })).toHaveAttribute(
      'href',
      '/dashboard?type=image',
    )
    expect(within(nav).getByRole('button', { name: 'Sair' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Novo' })).toBeInTheDocument()
    expect(screen.getByRole('searchbox', { name: 'Pesquisar no Drive' })).toBeInTheDocument()
    expect(screen.getByText('Maria Silva')).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: /Conteúdo drive/ })).toBeInTheDocument()
  })

  it('destaca o filtro pela query da URL', () => {
    renderLayout({ path: '/dashboard?type=image' })

    expect(screen.getByRole('link', { name: 'Imagens' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'Meu Drive' })).not.toHaveAttribute('aria-current')
  })

  it('nas páginas da conta, nenhum filtro do Drive fica ativo', () => {
    renderLayout({ path: '/dashboard/profile' })

    expect(screen.getByRole('link', { name: 'Meu perfil' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'Meu Drive' })).not.toHaveAttribute('aria-current')
  })

  it('trocar de filtro muda a URL', async () => {
    const { user } = renderLayout()

    await user.click(screen.getByRole('link', { name: 'Vídeos' }))

    expect(
      await screen.findByRole('heading', { name: 'Conteúdo drive ?type=video' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Vídeos' })).toHaveAttribute('aria-current', 'page')
  })

  it('a busca grava ?q= e mantém o filtro de tipo', async () => {
    const { user } = renderLayout({ path: '/dashboard?type=audio' })

    await user.type(screen.getByRole('searchbox', { name: 'Pesquisar no Drive' }), ' praia {Enter}')

    expect(
      await screen.findByRole('heading', { name: 'Conteúdo drive ?type=audio&q=praia' }),
    ).toBeInTheDocument()
  })

  it('mostra o uso da cota', async () => {
    renderLayout()

    expect(await screen.findByText('50 MB de 100 MB')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Armazenamento usado' })).toHaveAttribute(
      'aria-valuenow',
      '50',
    )
    expect(screen.queryByText('Espaço quase esgotado')).not.toBeInTheDocument()
  })

  it('avisa quando a cota passa de 90%', async () => {
    vi.mocked(mediaService.getStorageUsage).mockResolvedValue({
      used_bytes: 95 * MB,
      quota_bytes: 100 * MB,
    })
    renderLayout()

    expect(await screen.findByText('95 MB de 100 MB')).toBeInTheDocument()
    expect(screen.getByText('Espaço quase esgotado')).toBeInTheDocument()
  })

  it('sai e volta para /login', async () => {
    const { logout, user } = renderLayout()

    await user.click(screen.getByRole('button', { name: 'Sair' }))

    expect(logout).toHaveBeenCalledOnce()
    expect(await screen.findByRole('heading', { name: 'Página de login' })).toBeInTheDocument()
  })

  it('continua no dashboard e avisa quando o logout falha', async () => {
    const { user } = renderLayout({ logout: vi.fn().mockRejectedValue(new Error('Network Error')) })

    await user.click(screen.getByRole('button', { name: 'Sair' }))

    expect(toast.error).toHaveBeenCalledWith(
      'Não foi possível sair. Verifique sua conexão e tente novamente.',
    )
    expect(screen.getByRole('heading', { name: /Conteúdo drive/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sair' })).toBeEnabled()
  })

  it('abre e fecha o menu do celular', async () => {
    const { user } = renderLayout()
    const toggle = screen.getByRole('button', { name: 'Abrir menu' })

    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getAllByRole('navigation', { name: 'Menu principal' })).toHaveLength(2)

    // Navegar pelo menu do celular o fecha
    const mobileMenu = screen.getAllByRole('navigation', { name: 'Menu principal' })[1]
    await user.click(within(mobileMenu).getByRole('link', { name: 'Meu perfil' }))
    expect(await screen.findByRole('heading', { name: 'Conteúdo perfil' })).toBeInTheDocument()
    expect(screen.getAllByRole('navigation', { name: 'Menu principal' })).toHaveLength(1)
  })
})
