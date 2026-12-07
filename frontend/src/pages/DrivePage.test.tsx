import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { RouterProvider, createMemoryRouter } from 'react-router'
import { toast } from 'sonner'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as mediaService from '../services/mediaService.ts'
import type { FilePage, FileSummary } from '../types/media.ts'
import { notifyFilesChanged } from '../utils/filesChanged.ts'
import { DrivePage } from './DrivePage.tsx'

vi.mock('sonner', () => ({ toast: { error: vi.fn() } }))
vi.mock('../services/mediaService.ts')

const MB = 1024 * 1024

function makeFile(overrides: Partial<FileSummary> = {}): FileSummary {
  return {
    id: 'f-1',
    name: 'praia.jpg',
    media_type: 'image',
    mime_type: 'image/jpeg',
    size_bytes: 2 * MB,
    status: 'ready',
    thumbnail_url: 'https://media.example.com/thumb/praia.webp',
    duration_seconds: null,
    tags: [],
    created_at: '2026-11-27T14:00:00Z',
    ...overrides,
  }
}

function makePage(items: FileSummary[], overrides: Partial<FilePage> = {}): FilePage {
  return { items, total: items.length, page: 1, page_size: 24, ...overrides }
}

function renderDrive(path = '/dashboard') {
  const router = createMemoryRouter(
    [
      { path: '/dashboard', element: <DrivePage /> },
      { path: '/dashboard/files/:id', element: <h1>Página do arquivo</h1> },
    ],
    { initialEntries: [path] },
  )
  render(<RouterProvider router={router} />)
  return { router }
}

describe('DrivePage', () => {
  beforeEach(() => {
    vi.mocked(mediaService.listFiles).mockReset()
    vi.mocked(toast.error).mockReset()
  })

  it('renderiza os cartões da lista mockada', async () => {
    vi.mocked(mediaService.listFiles).mockResolvedValue(
      makePage([
        makeFile(),
        makeFile({
          id: 'f-2',
          name: 'podcast.mp3',
          media_type: 'audio',
          mime_type: 'audio/mpeg',
          size_bytes: 5 * MB,
          thumbnail_url: null,
          duration_seconds: 65,
        }),
        makeFile({
          id: 'f-3',
          name: 'viagem.mp4',
          media_type: 'video',
          mime_type: 'video/mp4',
          status: 'processing',
          thumbnail_url: null,
          duration_seconds: 3725,
        }),
        makeFile({ id: 'f-4', name: 'quebrado.mov', media_type: 'video', status: 'failed' }),
      ]),
    )
    renderDrive()

    expect(await screen.findByRole('heading', { name: 'Meu Drive' })).toBeInTheDocument()

    const image = screen.getByRole('link', { name: /praia\.jpg/ })
    expect(within(image).getByRole('img', { name: 'praia.jpg' })).toHaveAttribute('loading', 'lazy')
    expect(within(image).getByText('2 MB')).toBeInTheDocument()
    expect(within(image).getByText('27 de novembro de 2026')).toBeInTheDocument()

    const audio = screen.getByRole('link', { name: /podcast\.mp3/ })
    expect(within(audio).queryByRole('img', { name: 'podcast.mp3' })).not.toBeInTheDocument()
    expect(within(audio).getByText('1:05')).toBeInTheDocument()

    const video = screen.getByRole('link', { name: /viagem\.mp4/ })
    expect(within(video).getByText('1:02:05')).toBeInTheDocument()
    expect(within(video).getByText('Processando')).toBeInTheDocument()

    expect(
      within(screen.getByRole('link', { name: /quebrado\.mov/ })).getByText('Falhou'),
    ).toBeInTheDocument()
  })

  it('pede a primeira página, ordenada por recentes, sem filtros', async () => {
    vi.mocked(mediaService.listFiles).mockResolvedValue(makePage([makeFile()]))
    renderDrive()

    await screen.findByRole('link', { name: /praia\.jpg/ })
    expect(mediaService.listFiles).toHaveBeenCalledWith({ sort: 'recent', page: 1, page_size: 24 })
  })

  it('o filtro por tipo e a busca da URL chegam ao service e mudam o título', async () => {
    vi.mocked(mediaService.listFiles).mockResolvedValue(makePage([makeFile()]))
    renderDrive('/dashboard?type=image&q=praia')

    expect(await screen.findByRole('heading', { name: 'Imagens' })).toBeInTheDocument()
    expect(screen.getByText('Resultados para “praia”')).toBeInTheDocument()
    expect(mediaService.listFiles).toHaveBeenCalledWith({
      type: 'image',
      q: 'praia',
      sort: 'recent',
      page: 1,
      page_size: 24,
    })
  })

  it('ignora um ?type= desconhecido', async () => {
    vi.mocked(mediaService.listFiles).mockResolvedValue(makePage([makeFile()]))
    renderDrive('/dashboard?type=pdf')

    expect(await screen.findByRole('heading', { name: 'Meu Drive' })).toBeInTheDocument()
    expect(mediaService.listFiles).toHaveBeenCalledWith({ sort: 'recent', page: 1, page_size: 24 })
  })

  it('trocar a ordenação busca de novo', async () => {
    vi.mocked(mediaService.listFiles).mockResolvedValue(makePage([makeFile()]))
    renderDrive('/dashboard?type=video')
    const user = userEvent.setup()

    await screen.findByRole('link', { name: /praia\.jpg/ })
    await user.selectOptions(screen.getByLabelText('Ordenar por'), 'size')

    await waitFor(() =>
      expect(mediaService.listFiles).toHaveBeenLastCalledWith({
        type: 'video',
        sort: 'size',
        page: 1,
        page_size: 24,
      }),
    )
  })

  it('"Carregar mais" busca a próxima página e soma os itens', async () => {
    const firstPage = Array.from({ length: 24 }, (_, i) =>
      makeFile({ id: `a-${i}`, name: `foto-${i}.jpg` }),
    )
    vi.mocked(mediaService.listFiles)
      .mockResolvedValueOnce(makePage(firstPage, { total: 25 }))
      .mockResolvedValueOnce(
        makePage([makeFile({ id: 'b-0', name: 'ultima.jpg' })], { total: 25, page: 2 }),
      )
    renderDrive()
    const user = userEvent.setup()

    await screen.findByRole('link', { name: /foto-0\.jpg/ })
    await user.click(screen.getByRole('button', { name: 'Carregar mais' }))

    expect(await screen.findByRole('link', { name: /ultima\.jpg/ })).toBeInTheDocument()
    expect(mediaService.listFiles).toHaveBeenLastCalledWith({
      sort: 'recent',
      page: 2,
      page_size: 24,
    })
    expect(screen.getAllByRole('link')).toHaveLength(25)
    expect(screen.queryByRole('button', { name: 'Carregar mais' })).not.toBeInTheDocument()
  })

  it('avisa quando "Carregar mais" falha e mantém os itens', async () => {
    vi.mocked(mediaService.listFiles)
      .mockResolvedValueOnce(makePage([makeFile()], { total: 30 }))
      .mockRejectedValueOnce(new Error('Network Error'))
    renderDrive()
    const user = userEvent.setup()

    await screen.findByRole('link', { name: /praia\.jpg/ })
    await user.click(screen.getByRole('button', { name: 'Carregar mais' }))

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('Não foi possível carregar mais arquivos.'),
    )
    expect(screen.getByRole('link', { name: /praia\.jpg/ })).toBeInTheDocument()
  })

  it('mostra o estado vazio', async () => {
    vi.mocked(mediaService.listFiles).mockResolvedValue(makePage([]))
    renderDrive()

    expect(await screen.findByText('Nenhum arquivo ainda — use o botão Novo')).toBeInTheDocument()
  })

  it('com filtro, o vazio diz que nada foi encontrado', async () => {
    vi.mocked(mediaService.listFiles).mockResolvedValue(makePage([]))
    renderDrive('/dashboard?q=inexistente')

    expect(await screen.findByText('Nenhum arquivo encontrado')).toBeInTheDocument()
  })

  it('mostra o carregando e depois o erro, com nova tentativa', async () => {
    vi.mocked(mediaService.listFiles)
      .mockRejectedValueOnce(new Error('Network Error'))
      .mockResolvedValueOnce(makePage([makeFile()]))
    renderDrive()
    const user = userEvent.setup()

    expect(screen.getByRole('status')).toHaveTextContent('Carregando arquivos')
    expect(await screen.findByText('Não foi possível carregar os arquivos.')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Tentar de novo' }))

    expect(await screen.findByRole('link', { name: /praia\.jpg/ })).toBeInTheDocument()
  })

  it('um envio concluído atualiza a lista sem voltar ao carregando', async () => {
    vi.mocked(mediaService.listFiles).mockResolvedValueOnce(makePage([]))
    renderDrive()
    expect(await screen.findByText(/Nenhum arquivo ainda/)).toBeInTheDocument()

    vi.mocked(mediaService.listFiles).mockResolvedValueOnce(makePage([makeFile()]))
    act(() => notifyFilesChanged())

    expect(await screen.findByText('praia.jpg')).toBeInTheDocument()
    expect(mediaService.listFiles).toHaveBeenCalledTimes(2)
  })

  it('clicar num cartão abre a página do arquivo', async () => {
    vi.mocked(mediaService.listFiles).mockResolvedValue(makePage([makeFile({ id: 'abc' })]))
    const { router } = renderDrive()
    const user = userEvent.setup()

    await user.click(await screen.findByRole('link', { name: /praia\.jpg/ }))

    expect(await screen.findByRole('heading', { name: 'Página do arquivo' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/dashboard/files/abc')
  })

  describe('polling', () => {
    beforeEach(() => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
    })

    afterEach(() => {
      vi.useRealTimers()
      Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
    })

    it('consulta a cada 5 s e para quando nada mais está em processamento', async () => {
      vi.mocked(mediaService.listFiles)
        .mockResolvedValueOnce(makePage([makeFile({ status: 'queued' })]))
        .mockResolvedValue(makePage([makeFile({ status: 'ready' })]))
      renderDrive()

      expect(await screen.findByText('Processando')).toBeInTheDocument()
      expect(mediaService.listFiles).toHaveBeenCalledTimes(1)

      await act(() => vi.advanceTimersByTimeAsync(5000))
      await waitFor(() => expect(screen.queryByText('Processando')).not.toBeInTheDocument())
      expect(mediaService.listFiles).toHaveBeenCalledTimes(2)
      expect(mediaService.listFiles).toHaveBeenLastCalledWith({
        sort: 'recent',
        page: 1,
        page_size: 24,
      })

      await act(() => vi.advanceTimersByTimeAsync(20000))
      expect(mediaService.listFiles).toHaveBeenCalledTimes(2)
    })

    it('não consulta quando nada está em processamento', async () => {
      vi.mocked(mediaService.listFiles).mockResolvedValue(makePage([makeFile()]))
      renderDrive()

      await screen.findByRole('link', { name: /praia\.jpg/ })
      await act(() => vi.advanceTimersByTimeAsync(20000))

      expect(mediaService.listFiles).toHaveBeenCalledTimes(1)
    })

    it('não consulta com a aba oculta', async () => {
      Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
      vi.mocked(mediaService.listFiles).mockResolvedValue(
        makePage([makeFile({ status: 'processing' })]),
      )
      renderDrive()

      await screen.findByText('Processando')
      await act(() => vi.advanceTimersByTimeAsync(20000))

      expect(mediaService.listFiles).toHaveBeenCalledTimes(1)
    })
  })
})
