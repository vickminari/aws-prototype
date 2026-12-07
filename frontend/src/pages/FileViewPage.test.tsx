import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { RouterProvider, createMemoryRouter } from 'react-router'
import { toast } from 'sonner'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { StorageUsageContext } from '../hooks/useStorageUsage.ts'
import * as mediaService from '../services/mediaService.ts'
import { makeApiError } from '../test/apiError.ts'
import type { FileDetail } from '../types/media.ts'
import { FileViewPage } from './FileViewPage.tsx'

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('../services/mediaService.ts')

const MB = 1024 * 1024

function makeImage(overrides: Partial<FileDetail> = {}): FileDetail {
  return {
    id: 'img-1',
    name: 'praia.jpg',
    media_type: 'image',
    mime_type: 'image/jpeg',
    size_bytes: 2 * MB,
    status: 'ready',
    thumbnail_url: 'https://media.example.com/thumb.webp',
    duration_seconds: null,
    tags: ['praia'],
    created_at: '2026-11-27T14:00:00Z',
    original_filename: 'IMG_0001.jpg',
    description: null,
    genre: null,
    error_code: null,
    updated_at: '2026-11-27T14:00:00Z',
    processed_at: '2026-11-27T14:00:01Z',
    view_url: 'https://media.example.com/view/praia.jpg',
    download_url: 'https://media.example.com/download/praia.jpg',
    image: {
      width: 1920,
      height: 1080,
      color_depth_bits: 24,
      dpi_x: 300,
      dpi_y: 300,
      format: 'JPEG',
      is_animated: false,
      exif: null,
      camera_make: 'Canon',
      camera_model: 'EOS R6',
      taken_at: '2026-11-20T10:00:00Z',
      exposure_time: '0.004',
      f_number: 2.8,
      iso: 100,
      gps_lat: -5.08921,
      gps_lon: -42.8016,
    },
    video: null,
    audio: null,
    variants: [],
    default_variant: null,
    ...overrides,
  }
}

function makeAudio(overrides: Partial<FileDetail> = {}): FileDetail {
  return makeImage({
    id: 'aud-1',
    name: 'podcast.mp3',
    media_type: 'audio',
    mime_type: 'audio/mpeg',
    size_bytes: 5 * MB,
    thumbnail_url: null,
    duration_seconds: 65,
    tags: [],
    original_filename: 'podcast.mp3',
    genre: 'Podcast',
    view_url: 'https://media.example.com/view/podcast.mp3',
    download_url: 'https://media.example.com/download/podcast.mp3',
    image: null,
    audio: { duration_seconds: 65, bitrate: 128000, sample_rate: 44100, channels: 2, codec: 'mp3' },
    ...overrides,
  })
}

function makeVideo(overrides: Partial<FileDetail> = {}): FileDetail {
  return makeImage({
    id: 'vid-1',
    name: 'viagem.mp4',
    media_type: 'video',
    mime_type: 'video/mp4',
    size_bytes: 40 * MB,
    duration_seconds: 125,
    tags: [],
    original_filename: 'viagem.mp4',
    view_url: 'https://media.example.com/view/viagem.mp4',
    download_url: 'https://media.example.com/download/viagem.mp4',
    image: null,
    video: {
      duration_seconds: 125,
      width: 1920,
      height: 1080,
      fps: 29.97,
      video_codec: 'h264',
      audio_codec: 'aac',
      bitrate: 2500000,
      container: 'mp4',
    },
    variants: [
      {
        label: '1080p',
        width: 1920,
        height: 1080,
        size_bytes: 40 * MB,
        url: 'https://media.example.com/v/1080p.mp4',
        is_original: true,
      },
      {
        label: '720p',
        width: 1280,
        height: 720,
        size_bytes: 20 * MB,
        url: 'https://media.example.com/v/720p.mp4',
        is_original: false,
      },
    ],
    default_variant: '1080p',
    ...overrides,
  })
}

function renderFile(id = 'img-1') {
  const refresh = vi.fn().mockResolvedValue(undefined)
  const router = createMemoryRouter(
    [
      { path: '/dashboard', element: <h1>Página do Drive</h1> },
      { path: '/dashboard/files/:id', element: <FileViewPage /> },
    ],
    { initialEntries: [`/dashboard/files/${id}`] },
  )
  render(
    <StorageUsageContext value={{ usage: null, isLoading: false, hasError: false, refresh }}>
      <RouterProvider router={router} />
    </StorageUsageContext>,
  )
  return { refresh, router, user: userEvent.setup() }
}

describe('FileViewPage', () => {
  beforeEach(() => {
    vi.mocked(mediaService.getFile).mockReset()
    vi.mocked(mediaService.updateFile).mockReset()
    vi.mocked(mediaService.deleteFile).mockReset()
    vi.mocked(toast.success).mockReset()
    vi.mocked(toast.error).mockReset()
  })

  describe('prévia e propriedades', () => {
    it('mostra a imagem com as propriedades e o EXIF', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage())
      renderFile()

      expect(screen.getByRole('status')).toHaveTextContent('Carregando arquivo')
      expect(await screen.findByRole('heading', { name: 'praia.jpg' })).toBeInTheDocument()
      expect(mediaService.getFile).toHaveBeenCalledWith('img-1')
      expect(screen.getByRole('img', { name: 'praia.jpg' })).toHaveAttribute(
        'src',
        'https://media.example.com/view/praia.jpg',
      )

      const properties = screen.getByRole('region', { name: 'Propriedades' })
      for (const text of [
        'image/jpeg',
        '2 MB',
        'IMG_0001.jpg',
        '27 de novembro de 2026',
        '1920 × 1080 px',
        '24 bits',
        '300 dpi',
        'Canon EOS R6',
        '1/250 s',
        'f/2.8',
        'ISO 100',
      ]) {
        expect(within(properties).getByText(text)).toBeInTheDocument()
      }
      expect(within(properties).getByRole('link', { name: /-5,08921, -42,8016/ })).toHaveAttribute(
        'href',
        'https://www.openstreetmap.org/?mlat=-5.08921&mlon=-42.8016',
      )
    })

    it('mostra o áudio com as propriedades e o campo de gênero', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeAudio())
      renderFile('aud-1')

      await screen.findByRole('heading', { name: 'podcast.mp3' })
      expect(document.querySelector('audio')).toHaveAttribute(
        'src',
        'https://media.example.com/view/podcast.mp3',
      )

      const properties = screen.getByRole('region', { name: 'Propriedades' })
      for (const text of ['1:05', '128 kbps', '44,1 kHz', 'Estéreo', 'mp3']) {
        expect(within(properties).getByText(text)).toBeInTheDocument()
      }
      expect(screen.getByLabelText('Gênero')).toHaveValue('Podcast')
    })

    it('mostra o vídeo na versão padrão, com a miniatura de pôster', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeVideo())
      renderFile('vid-1')

      await screen.findByRole('heading', { name: 'viagem.mp4' })
      const video = document.querySelector('video')
      expect(video).toHaveAttribute('src', 'https://media.example.com/v/1080p.mp4')
      expect(video).toHaveAttribute('poster', 'https://media.example.com/thumb.webp')

      const properties = screen.getByRole('region', { name: 'Propriedades' })
      for (const text of ['2:05', '1920 × 1080 px', '29,97 fps', 'h264', 'aac', '2.500 kbps']) {
        expect(within(properties).getByText(text)).toBeInTheDocument()
      }
    })

    it('a imagem não tem campo de gênero', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage())
      renderFile()

      await screen.findByRole('heading', { name: 'praia.jpg' })
      expect(screen.queryByLabelText('Gênero')).not.toBeInTheDocument()
    })

    it('o botão Baixar usa a URL de download', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage())
      renderFile()

      expect(await screen.findByRole('link', { name: 'Baixar' })).toHaveAttribute(
        'href',
        'https://media.example.com/download/praia.jpg',
      )
    })
  })

  describe('estados', () => {
    it('404 mostra "Arquivo não encontrado"', async () => {
      vi.mocked(mediaService.getFile).mockRejectedValue(
        makeApiError(404, { detail: 'Arquivo não encontrado', code: 'NOT_FOUND' }),
      )
      renderFile()

      expect(
        await screen.findByRole('heading', { name: 'Arquivo não encontrado' }),
      ).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Voltar ao Meu Drive' })).toHaveAttribute(
        'href',
        '/dashboard',
      )
    })

    it('id inválido na URL (422) também é "Arquivo não encontrado"', async () => {
      vi.mocked(mediaService.getFile).mockRejectedValue(
        makeApiError(422, {
          detail: [{ loc: ['path', 'file_id'], msg: 'Input should be a valid UUID' }],
        }),
      )
      renderFile('nao-e-uuid')

      expect(
        await screen.findByRole('heading', { name: 'Arquivo não encontrado' }),
      ).toBeInTheDocument()
    })

    it('outro erro mostra a mensagem e tenta de novo', async () => {
      vi.mocked(mediaService.getFile)
        .mockRejectedValueOnce(new Error('Network Error'))
        .mockResolvedValueOnce(makeImage())
      const { user } = renderFile()

      expect(await screen.findByText('Não foi possível carregar o arquivo.')).toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Tentar de novo' }))

      expect(await screen.findByRole('heading', { name: 'praia.jpg' })).toBeInTheDocument()
    })

    it('mostra o aviso de processamento', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(
        makeVideo({ status: 'processing', variants: [], default_variant: null, video: null }),
      )
      renderFile('vid-1')

      expect(await screen.findByText('Gerando versões…')).toBeInTheDocument()
      expect(document.querySelector('video')).not.toBeInTheDocument()
    })

    it('mostra o motivo da falha', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(
        makeVideo({ status: 'failed', error_code: 'VIDEO_TOO_LONG', variants: [] }),
      )
      renderFile('vid-1')

      expect(await screen.findByText('O vídeo passa do limite de 10 minutos.')).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Baixar' })).toBeInTheDocument()
    })
  })

  describe('edição', () => {
    it('envia só os campos alterados', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage())
      vi.mocked(mediaService.updateFile).mockResolvedValue(
        makeImage({ name: 'praia-2026.jpg', tags: ['praia', 'verão'] }),
      )
      const { user } = renderFile()

      const name = await screen.findByLabelText('Nome')
      await user.clear(name)
      await user.type(name, 'praia-2026.jpg')
      await user.type(screen.getByLabelText('Tags'), 'Verão{Enter}')
      await user.click(screen.getByRole('button', { name: 'Salvar alterações' }))

      expect(mediaService.updateFile).toHaveBeenCalledWith('img-1', {
        name: 'praia-2026.jpg',
        tags: ['praia', 'verão'],
      })
      expect(toast.success).toHaveBeenCalledWith('Alterações salvas.')
      expect(await screen.findByRole('heading', { name: 'praia-2026.jpg' })).toBeInTheDocument()
    })

    it('remove uma tag pelo chip e apaga a descrição com null', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage({ description: 'Férias' }))
      vi.mocked(mediaService.updateFile).mockResolvedValue(makeImage({ tags: [] }))
      const { user } = renderFile()

      await user.click(await screen.findByRole('button', { name: 'Remover a tag praia' }))
      await user.clear(screen.getByLabelText('Descrição'))
      await user.click(screen.getByRole('button', { name: 'Salvar alterações' }))

      expect(mediaService.updateFile).toHaveBeenCalledWith('img-1', {
        description: null,
        tags: [],
      })
    })

    it('sem alterações, o botão salvar fica desabilitado', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage())
      renderFile()

      expect(await screen.findByRole('button', { name: 'Salvar alterações' })).toBeDisabled()
    })

    it('não aceita nome vazio', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage())
      const { user } = renderFile()

      await user.clear(await screen.findByLabelText('Nome'))
      await user.click(screen.getByRole('button', { name: 'Salvar alterações' }))

      expect(await screen.findByText('Informe o nome')).toBeInTheDocument()
      expect(mediaService.updateFile).not.toHaveBeenCalled()
    })

    it('limita a 10 tags', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(
        makeImage({ tags: Array.from({ length: 10 }, (_, i) => `tag${i}`) }),
      )
      renderFile()

      expect(await screen.findByLabelText('Tags')).toBeDisabled()
    })

    it('mostra o erro 422 da API no campo', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeAudio())
      vi.mocked(mediaService.updateFile).mockRejectedValue(
        makeApiError(422, {
          detail: [{ loc: ['body', 'genre'], msg: 'Gênero inválido', type: 'value_error' }],
        }),
      )
      const { user } = renderFile('aud-1')

      const genre = await screen.findByLabelText('Gênero')
      await user.clear(genre)
      await user.type(genre, 'Rock')
      await user.click(screen.getByRole('button', { name: 'Salvar alterações' }))

      expect(await screen.findByText('Gênero inválido')).toBeInTheDocument()
    })
  })

  describe('exclusão', () => {
    it('pede confirmação; cancelar não exclui', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage())
      const { user } = renderFile()

      await user.click(await screen.findByRole('button', { name: 'Excluir' }))
      const dialog = screen.getByRole('dialog', { name: 'Excluir arquivo?' })
      expect(within(dialog).getByText(/praia\.jpg/)).toBeInTheDocument()

      await user.click(within(dialog).getByRole('button', { name: 'Cancelar' }))

      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
      expect(mediaService.deleteFile).not.toHaveBeenCalled()
    })

    it('Esc fecha a confirmação', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage())
      const { user } = renderFile()

      await user.click(await screen.findByRole('button', { name: 'Excluir' }))
      await user.keyboard('{Escape}')

      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    })

    it('confirmar exclui, atualiza a cota e volta ao Drive', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage())
      vi.mocked(mediaService.deleteFile).mockResolvedValue(undefined)
      const { refresh, router, user } = renderFile()

      await user.click(await screen.findByRole('button', { name: 'Excluir' }))
      const dialog = screen.getByRole('dialog', { name: 'Excluir arquivo?' })
      await user.click(within(dialog).getByRole('button', { name: 'Excluir' }))

      expect(mediaService.deleteFile).toHaveBeenCalledWith('img-1')
      expect(await screen.findByRole('heading', { name: 'Página do Drive' })).toBeInTheDocument()
      expect(router.state.location.pathname).toBe('/dashboard')
      expect(refresh).toHaveBeenCalled()
      expect(toast.success).toHaveBeenCalledWith('Arquivo excluído.')
    })

    it('avisa quando a exclusão falha e fica na página', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage())
      vi.mocked(mediaService.deleteFile).mockRejectedValue(new Error('Network Error'))
      const { user } = renderFile()

      await user.click(await screen.findByRole('button', { name: 'Excluir' }))
      const dialog = screen.getByRole('dialog', { name: 'Excluir arquivo?' })
      await user.click(within(dialog).getByRole('button', { name: 'Excluir' }))

      await waitFor(() =>
        expect(toast.error).toHaveBeenCalledWith('Não foi possível excluir o arquivo.'),
      )
      expect(screen.getByRole('heading', { name: 'praia.jpg' })).toBeInTheDocument()
    })
  })

  // Atualização automática enquanto processa: item da #78 adiantado na #77
  describe('atualização automática', () => {
    beforeEach(() => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
    })

    afterEach(() => {
      vi.useRealTimers()
      Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
    })

    it('consulta a cada 5 s enquanto processa e para quando fica pronto', async () => {
      vi.mocked(mediaService.getFile)
        .mockResolvedValueOnce(makeAudio({ status: 'queued', audio: null }))
        .mockResolvedValue(makeAudio())
      renderFile('aud-1')

      expect(await screen.findByText('Processando…')).toBeInTheDocument()
      expect(mediaService.getFile).toHaveBeenCalledTimes(1)

      await act(() => vi.advanceTimersByTimeAsync(5000))
      await waitFor(() => expect(document.querySelector('audio')).toBeInTheDocument())
      expect(screen.queryByText('Processando…')).not.toBeInTheDocument()
      expect(mediaService.getFile).toHaveBeenCalledTimes(2)

      await act(() => vi.advanceTimersByTimeAsync(20000))
      expect(mediaService.getFile).toHaveBeenCalledTimes(2)
    })

    it('não consulta quando o arquivo já está pronto', async () => {
      vi.mocked(mediaService.getFile).mockResolvedValue(makeImage())
      renderFile()

      await screen.findByRole('heading', { name: 'praia.jpg' })
      await act(() => vi.advanceTimersByTimeAsync(20000))

      expect(mediaService.getFile).toHaveBeenCalledTimes(1)
    })

    it('não consulta com a aba oculta', async () => {
      Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
      vi.mocked(mediaService.getFile).mockResolvedValue(makeAudio({ status: 'processing' }))
      renderFile('aud-1')

      await screen.findByText('Processando…')
      await act(() => vi.advanceTimersByTimeAsync(20000))

      expect(mediaService.getFile).toHaveBeenCalledTimes(1)
    })
  })
})
