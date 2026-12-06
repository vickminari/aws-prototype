import type { FileDetail } from '../../types/media.ts'
import { processingErrorMessage } from '../../utils/formatMedia.ts'
import { MediaTypeIcon } from '../drive/MediaTypeIcon.tsx'

const frameClasses =
  'flex min-h-64 flex-col items-center justify-center gap-3 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-100 dark:bg-slate-900 p-4 text-center'

/** URL da versão padrão do vídeo (`default_variant`), ou a de visualização do original. */
function defaultVideoUrl(file: FileDetail): string | null {
  const variant = file.variants.find((item) => item.label === file.default_variant)
  return variant?.url ?? file.view_url
}

/** Prévia conforme o tipo (RF-5.2, ARQ §7.9), ou o aviso de processando/falhou. */
export function FilePreview({ file }: { file: FileDetail }) {
  if (file.status === 'queued' || file.status === 'processing') {
    return (
      <div className={`${frameClasses} text-slate-600 dark:text-slate-400`}>
        <span
          aria-hidden="true"
          className="size-8 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:animate-none"
        />
        <p className="font-medium text-slate-900 dark:text-slate-100">Processando…</p>
        <p className="text-sm">A página se atualiza sozinha quando o arquivo ficar pronto.</p>
      </div>
    )
  }

  if (file.status === 'failed') {
    return (
      <div
        className={`${frameClasses} border-red-200 dark:border-red-900 bg-red-50 dark:bg-red-950`}
      >
        <MediaTypeIcon type={file.media_type} className="size-10 text-red-400 dark:text-red-500" />
        <p className="font-medium text-red-700 dark:text-red-300">Falha no processamento</p>
        <p className="text-sm text-red-700 dark:text-red-300">
          {processingErrorMessage(file.error_code)}
        </p>
      </div>
    )
  }

  if (file.media_type === 'image' && file.view_url) {
    return (
      <div className={frameClasses}>
        {/* SVG também vai em <img>, onde scripts não executam (ARQ §7.6) */}
        <img
          src={file.view_url}
          alt={file.name}
          className="max-h-[70vh] w-auto max-w-full rounded object-contain"
        />
      </div>
    )
  }

  if (file.media_type === 'audio' && file.view_url) {
    return (
      <div className={frameClasses}>
        {file.thumbnail_url ? (
          <img
            src={file.thumbnail_url}
            alt={`Capa de ${file.name}`}
            className="size-48 rounded object-cover"
          />
        ) : (
          <MediaTypeIcon type="audio" className="size-16 text-slate-400 dark:text-slate-500" />
        )}
        <audio controls preload="metadata" src={file.view_url} className="w-full max-w-md">
          Seu navegador não reproduz este áudio.
        </audio>
      </div>
    )
  }

  const videoUrl = file.media_type === 'video' ? defaultVideoUrl(file) : null
  if (videoUrl) {
    // Provisório: a #78 troca este <video> pelo VideoPlayer com o seletor de qualidade.
    return (
      <div className="overflow-hidden rounded-lg bg-black">
        <video
          controls
          preload="metadata"
          src={videoUrl}
          poster={file.thumbnail_url ?? undefined}
          className="max-h-[70vh] w-full"
        >
          Seu navegador não reproduz este vídeo.
        </video>
      </div>
    )
  }

  return (
    <div className={frameClasses}>
      <MediaTypeIcon
        type={file.media_type}
        className="size-16 text-slate-400 dark:text-slate-500"
      />
      <p className="text-sm text-slate-600 dark:text-slate-400">Prévia indisponível.</p>
    </div>
  )
}
