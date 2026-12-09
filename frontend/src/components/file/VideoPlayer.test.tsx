import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FileDetail } from '../../types/media.ts'
import { VideoPlayer } from './VideoPlayer.tsx'

const MB = 1024 * 1024

function makeVideo(overrides: Partial<FileDetail> = {}): FileDetail {
  return {
    id: 'vid-1',
    name: 'viagem.mp4',
    media_type: 'video',
    mime_type: 'video/mp4',
    size_bytes: 40 * MB,
    status: 'ready',
    thumbnail_url: 'https://media.example.com/thumb.jpg',
    duration_seconds: 125,
    tags: [],
    created_at: '2026-11-27T14:00:00Z',
    original_filename: 'viagem.mp4',
    description: null,
    genre: null,
    error_code: null,
    updated_at: '2026-11-27T14:05:00Z',
    processed_at: '2026-11-27T14:05:00Z',
    view_url: 'https://media.example.com/view/viagem.mp4',
    download_url: 'https://media.example.com/download/viagem.mp4',
    image: null,
    video: null,
    audio: null,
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
  }
}

function getVideo() {
  const video = document.querySelector('video')
  if (!video) throw new Error('Sem <video> na tela')
  return video
}

/** Simula o estado do vídeo: o jsdom não reproduz mídia. */
function setPlayback(video: HTMLVideoElement, { time, paused }: { time: number; paused: boolean }) {
  video.currentTime = time
  Object.defineProperty(video, 'paused', { value: paused, configurable: true })
}

describe('VideoPlayer', () => {
  const play = vi.fn().mockResolvedValue(undefined)
  const load = vi.fn()

  beforeEach(() => {
    play.mockClear()
    load.mockClear()
    // O jsdom não implementa play() nem load()
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(play)
    vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(load)
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('começa na variante padrão, com a miniatura de pôster', () => {
    render(<VideoPlayer file={makeVideo({ default_variant: '720p' })} />)

    expect(getVideo()).toHaveAttribute('src', 'https://media.example.com/v/720p.mp4')
    expect(getVideo()).toHaveAttribute('poster', 'https://media.example.com/thumb.jpg')
    expect(screen.getByRole('combobox', { name: 'Qualidade' })).toHaveValue('720p')
  })

  it('lista só as variantes existentes', () => {
    render(<VideoPlayer file={makeVideo()} />)

    const options = within(screen.getByRole('combobox', { name: 'Qualidade' })).getAllByRole(
      'option',
    )
    expect(options.map((option) => option.textContent)).toEqual(['1080p (original)', '720p'])
  })

  it('a troca de qualidade mantém o currentTime e continua tocando', async () => {
    const user = userEvent.setup()
    render(<VideoPlayer file={makeVideo()} />)
    const video = getVideo()
    setPlayback(video, { time: 42, paused: false })

    await user.selectOptions(screen.getByRole('combobox', { name: 'Qualidade' }), '720p')
    expect(video).toHaveAttribute('src', 'https://media.example.com/v/720p.mp4')

    // Ao trocar o src, o navegador volta a posição para 0 até a fonte nova carregar
    video.currentTime = 0
    fireEvent.loadedMetadata(video)

    expect(video.currentTime).toBe(42)
    expect(play).toHaveBeenCalledOnce()
  })

  it('a troca de qualidade com o vídeo pausado continua pausada', async () => {
    const user = userEvent.setup()
    render(<VideoPlayer file={makeVideo()} />)
    const video = getVideo()
    setPlayback(video, { time: 10, paused: true })

    await user.selectOptions(screen.getByRole('combobox', { name: 'Qualidade' }), '720p')
    video.currentTime = 0
    fireEvent.loadedMetadata(video)

    expect(video.currentTime).toBe(10)
    expect(play).not.toHaveBeenCalled()
  })

  it('o primeiro carregamento não mexe na posição', () => {
    render(<VideoPlayer file={makeVideo()} />)
    const video = getVideo()

    fireEvent.loadedMetadata(video)

    expect(video.currentTime).toBe(0)
    expect(play).not.toHaveBeenCalled()
  })

  it('sem versões geradas, toca o original e não mostra o seletor', () => {
    render(<VideoPlayer file={makeVideo({ variants: [], default_variant: null })} />)

    expect(getVideo()).toHaveAttribute('src', 'https://media.example.com/view/viagem.mp4')
    expect(screen.queryByRole('combobox', { name: 'Qualidade' })).not.toBeInTheDocument()
  })

  it('em processamento, mostra o pôster com "Gerando versões…" e nenhum vídeo', () => {
    render(
      <VideoPlayer
        file={makeVideo({ status: 'processing', variants: [], default_variant: null })}
      />,
    )

    expect(screen.getByRole('status')).toHaveTextContent('Gerando versões…')
    expect(document.querySelector('img')).toHaveAttribute(
      'src',
      'https://media.example.com/thumb.jpg',
    )
    expect(document.querySelector('video')).not.toBeInTheDocument()
  })

  it('em falha, mostra o motivo e o botão para baixar o original', () => {
    render(
      <VideoPlayer
        file={makeVideo({ status: 'failed', error_code: 'VIDEO_TOO_LONG', variants: [] })}
      />,
    )

    expect(screen.getByText('O vídeo passa do limite de 10 minutos.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Baixar original' })).toHaveAttribute(
      'href',
      'https://media.example.com/download/viagem.mp4',
    )
    expect(document.querySelector('video')).not.toBeInTheDocument()
  })

  it('se a URL expirar, busca o detalhe de novo e retoma do mesmo ponto', async () => {
    const fresh = makeVideo({
      variants: makeVideo().variants.map((variant) => ({
        ...variant,
        url: `${variant.url}?assinatura=nova`,
      })),
    })
    const onRefresh = vi.fn().mockResolvedValue(fresh)
    render(<VideoPlayer file={makeVideo()} onRefresh={onRefresh} />)
    const video = getVideo()
    setPlayback(video, { time: 73, paused: false })

    fireEvent.error(video)

    await waitFor(() =>
      expect(video).toHaveAttribute('src', 'https://media.example.com/v/1080p.mp4?assinatura=nova'),
    )
    expect(onRefresh).toHaveBeenCalledOnce()
    video.currentTime = 0
    fireEvent.loadedMetadata(video)
    expect(video.currentTime).toBe(73)
    expect(play).toHaveBeenCalledOnce()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('se continuar falhando, avisa e não entra em laço de buscas', async () => {
    const onRefresh = vi.fn().mockResolvedValue(makeVideo())
    render(<VideoPlayer file={makeVideo()} onRefresh={onRefresh} />)
    const video = getVideo()

    fireEvent.error(video)
    // Mesma URL na resposta: o player manda carregar de novo
    await waitFor(() => expect(load).toHaveBeenCalledOnce())
    fireEvent.error(video)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(
      'Não foi possível reproduzir esta versão. Tente outra qualidade.',
    )
    expect(within(alert).getByRole('link', { name: 'Baixar original' })).toBeInTheDocument()
    expect(onRefresh).toHaveBeenCalledOnce()
  })

  it('se a busca do detalhe falhar, avisa', async () => {
    const onRefresh = vi.fn().mockResolvedValue(null)
    render(<VideoPlayer file={makeVideo()} onRefresh={onRefresh} />)

    fireEvent.error(getVideo())

    expect(await screen.findByRole('alert')).toHaveTextContent(/Não foi possível reproduzir/)
  })
})
