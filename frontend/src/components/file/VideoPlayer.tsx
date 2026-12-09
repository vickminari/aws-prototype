import { useId, useRef, useState } from 'react'
import type { FileDetail } from '../../types/media.ts'
import { processingErrorMessage } from '../../utils/formatMedia.ts'
import { MediaTypeIcon } from '../drive/MediaTypeIcon.tsx'

interface VideoPlayerProps {
  file: FileDetail
  /**
   * Busca o detalhe de novo quando o vídeo não carrega (URL pré-assinada expirada) e
   * devolve as URLs novas; `null` se a busca falhar.
   */
  onRefresh?: () => Promise<FileDetail | null>
}

/** Uma opção do seletor de qualidade. */
interface Source {
  label: string
  text: string
  url: string
}

const linkClasses =
  'font-medium text-blue-600 dark:text-blue-400 hover:underline focus-visible:outline-2 focus-visible:outline-blue-600'

/** Versões que dá para tocar, da maior para a menor; sem versões, sobra o arquivo original. */
function sourcesOf(file: FileDetail): Source[] {
  if (file.variants.length > 0) {
    return file.variants.map((variant) => ({
      label: variant.label,
      text: variant.is_original ? `${variant.label} (original)` : variant.label,
      url: variant.url,
    }))
  }
  return file.view_url ? [{ label: 'original', text: 'Original', url: file.view_url }] : []
}

/** Pôster com o aviso por cima, enquanto o worker gera as versões (a página se atualiza sozinha). */
function ProcessingPoster({ file }: { file: FileDetail }) {
  return (
    <div className="relative overflow-hidden rounded-lg bg-black">
      {file.thumbnail_url ? (
        <img src={file.thumbnail_url} alt="" className="max-h-[70vh] w-full object-contain" />
      ) : (
        <div className="aspect-video max-h-[70vh] w-full" />
      )}
      <div
        role="status"
        className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-black/60 p-4 text-center text-white"
      >
        <span
          aria-hidden="true"
          className="size-8 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:animate-none"
        />
        <p className="font-medium">Gerando versões…</p>
        <p className="text-sm text-slate-200">
          A página se atualiza sozinha quando o vídeo ficar pronto.
        </p>
      </div>
    </div>
  )
}

function FailedNotice({ file }: { file: FileDetail }) {
  return (
    <div className="flex min-h-64 flex-col items-center justify-center gap-3 rounded-lg border border-red-200 dark:border-red-900 bg-red-50 dark:bg-red-950 p-4 text-center">
      <MediaTypeIcon type="video" className="size-10 text-red-400 dark:text-red-500" />
      <p className="font-medium text-red-700 dark:text-red-300">Falha no processamento</p>
      <p className="text-sm text-red-700 dark:text-red-300">
        {processingErrorMessage(file.error_code)}
      </p>
      {file.download_url && (
        <a
          href={file.download_url}
          className="inline-flex items-center justify-center rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-4 py-2 text-sm font-medium text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
        >
          Baixar original
        </a>
      )}
    </div>
  )
}

/** `<video>` com o seletor de qualidade; só é montado com o vídeo pronto. */
function ReadyPlayer({ file, onRefresh }: VideoPlayerProps) {
  const selectId = useId()
  const videoRef = useRef<HTMLVideoElement>(null)
  const sources = sourcesOf(file)
  // A fonte fica no estado: uma edição salva traz URLs novas no `file`, e trocar o `src`
  // por isso recomeçaria o vídeo. Ela só muda pelo seletor ou depois de uma URL expirada
  const [source, setSource] = useState(
    () => sources.find((item) => item.label === file.default_variant) ?? sources[0],
  )
  const [hasFailed, setHasFailed] = useState(false)
  // Posição e estado a retomar quando a fonte nova carregar
  const resume = useRef<{ time: number; wasPlaying: boolean } | null>(null)
  // Uma busca de URLs novas por falha; volta a valer quando o vídeo carrega
  const hasRetried = useRef(false)

  function rememberPosition() {
    const video = videoRef.current
    // Se a troca anterior ainda não carregou, vale a posição guardada nela
    if (!video || resume.current) return
    resume.current = { time: video.currentTime, wasPlaying: !video.paused && !video.ended }
  }

  function handleQualityChange(label: string) {
    const next = sources.find((item) => item.label === label)
    if (!next) return
    rememberPosition()
    setHasFailed(false)
    setSource(next)
  }

  function handleLoadedMetadata() {
    hasRetried.current = false
    const video = videoRef.current
    const pending = resume.current
    resume.current = null
    if (!video || !pending) return
    video.currentTime = pending.time
    // O navegador pode recusar o play() sem gesto do usuário; o vídeo fica pausado no ponto
    if (pending.wasPlaying) video.play().catch(() => {})
  }

  async function handleError() {
    if (hasRetried.current || !onRefresh) {
      setHasFailed(true)
      return
    }
    hasRetried.current = true
    rememberPosition()
    const fresh = await onRefresh()
    const next = fresh ? sourcesOf(fresh).find((item) => item.label === source.label) : undefined
    if (!next) {
      setHasFailed(true)
    } else if (next.url !== source.url) {
      setSource(next)
    } else {
      // Mesma URL (storage local): tenta carregar de novo
      videoRef.current?.load()
    }
  }

  if (!source) {
    return (
      <div className="flex min-h-64 flex-col items-center justify-center gap-3 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-100 dark:bg-slate-900 p-4 text-center">
        <MediaTypeIcon type="video" className="size-16 text-slate-400 dark:text-slate-500" />
        <p className="text-sm text-slate-600 dark:text-slate-400">Prévia indisponível.</p>
      </div>
    )
  }

  return (
    <div className="overflow-hidden rounded-lg bg-black">
      <video
        ref={videoRef}
        controls
        preload="metadata"
        src={source.url}
        poster={file.thumbnail_url ?? undefined}
        onLoadedMetadata={handleLoadedMetadata}
        onError={() => void handleError()}
        className="max-h-[70vh] w-full"
      >
        Seu navegador não reproduz este vídeo.
      </video>

      {hasFailed && (
        <p role="alert" className="bg-red-950 px-4 py-2 text-sm text-red-200">
          Não foi possível reproduzir {sources.length > 1 ? 'esta versão' : 'o vídeo'}.
          {sources.length > 1 && ' Tente outra qualidade.'}
          {file.download_url && (
            <>
              {' '}
              <a href={file.download_url} className={`${linkClasses} text-blue-300`}>
                Baixar original
              </a>
            </>
          )}
        </p>
      )}

      {sources.length > 1 && (
        <div className="flex items-center justify-end gap-2 bg-slate-900 px-4 py-2 text-sm text-slate-200">
          <label htmlFor={selectId}>Qualidade</label>
          <select
            id={selectId}
            value={source.label}
            onChange={(event) => handleQualityChange(event.target.value)}
            className="rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-sm text-slate-100 focus-visible:outline-2 focus-visible:outline-blue-600"
          >
            {sources.map((item) => (
              <option key={item.label} value={item.label}>
                {item.text}
              </option>
            ))}
          </select>
        </div>
      )}
    </div>
  )
}

/**
 * Player de vídeo (RF-2.11, ARQ §7.9, #78): pôster com a miniatura, seletor com as versões
 * que existem (começa na `default_variant`) e troca de qualidade sem perder a posição.
 * Em processamento mostra "Gerando versões…"; em falha, o motivo e o download do original.
 */
export function VideoPlayer({ file, onRefresh }: VideoPlayerProps) {
  if (file.status === 'queued' || file.status === 'processing') {
    return <ProcessingPoster file={file} />
  }
  if (file.status === 'failed') return <FailedNotice file={file} />
  return <ReadyPlayer file={file} onRefresh={onRefresh} />
}
